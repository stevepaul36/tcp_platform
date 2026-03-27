"""TCP Platform - Application Factory."""
import os
from flask import Flask, render_template, request
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect
from flask_migrate import Migrate
from flask_mail import Mail
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_caching import Cache
from flask_bcrypt import Bcrypt
#00
from .models import db, User, bcrypt as model_bcrypt
from .config import config_map

login_manager = LoginManager()
csrf = CSRFProtect()
migrate = Migrate()
mail = Mail()
limiter = Limiter(key_func=get_remote_address)
cache = Cache()
flask_bcrypt = Bcrypt()


def create_app(config_name=None):
    """Create and configure the Flask application."""
    if config_name is None:
        config_name = os.getenv('FLASK_ENV', 'default')

    app = Flask(__name__,
                template_folder='templates',
                static_folder='static')
    app.config.from_object(config_map.get(config_name, config_map['default']))

    # Ensure directories exist
    os.makedirs(app.config.get('UPLOAD_FOLDER', 'uploads'), exist_ok=True)
    os.makedirs(app.config.get('BACKUP_DIR', 'backups'), exist_ok=True)
    os.makedirs(os.path.join(app.root_path, '..', 'logs'), exist_ok=True)

    # Initialize extensions
    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    migrate.init_app(app, db)
    mail.init_app(app)
    limiter.init_app(app)
    cache.init_app(app)
    flask_bcrypt.init_app(app)
    model_bcrypt.init_app(app)

    # Configure structured logging
    from .utils.logger import configure_logging
    configure_logging(app)

    login_manager.login_view = 'auth.login'
    login_manager.login_message_category = 'info'

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    # Register blueprints
    from .auth import auth_bp
    from .dashboard import dashboard_bp
    from .courses import courses_bp
    from .tasks import tasks_bp
    from .submissions import submissions_bp
    from .contributions import contributions_bp
    from .messages import messages_bp
    from .tickets import tickets_bp
    from .certificates import certificates_bp
    from .admin import admin_bp
    from .notifications import notifications_bp
    from .api import api_bp
    from .manager import manager_bp
    from .product_owner import product_owner_bp
    from .sales import sales_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(courses_bp, url_prefix='/courses')
    app.register_blueprint(tasks_bp, url_prefix='/tasks')
    app.register_blueprint(submissions_bp, url_prefix='/submissions')
    app.register_blueprint(contributions_bp, url_prefix='/contributions')
    app.register_blueprint(messages_bp, url_prefix='/messages')
    app.register_blueprint(tickets_bp, url_prefix='/tickets')
    app.register_blueprint(certificates_bp, url_prefix='/certificates')
    app.register_blueprint(admin_bp, url_prefix='/admin')
    app.register_blueprint(notifications_bp, url_prefix='/notifications')
    app.register_blueprint(api_bp, url_prefix='/api')
    app.register_blueprint(manager_bp, url_prefix='/manager')
    app.register_blueprint(product_owner_bp, url_prefix='/product-owner')
    app.register_blueprint(sales_bp, url_prefix='/sales')

    # Exempt JWT API endpoints from CSRF (they use Bearer tokens, not cookies)
    csrf.exempt(api_bp)

    # Request/response logging for production
    @app.after_request
    def log_request(response):
        if not request.path.startswith('/static') and not request.path.startswith('/api/health'):
            app.logger.debug('%s %s %s %s', request.method, request.path,
                             response.status_code, response.content_length or 0)
        return response

    # Error handlers
    @app.errorhandler(404)
    def not_found(e):
        return render_template('errors/404.html'), 404

    @app.errorhandler(403)
    def forbidden(e):
        return render_template('errors/403.html'), 403

    @app.errorhandler(500)
    def server_error(e):
        return render_template('errors/500.html'), 500

    # Context processor for templates
    @app.context_processor
    def inject_globals():
        from flask_login import current_user
        unread_count = 0
        notif_count = 0
        pending_admin_reqs = 0
        pending_approvals_count = 0
        if current_user.is_authenticated:
            from .models import Message, Notification, User, ApprovalRequest, ManagerInternAssignment, Submission
            uid = current_user.id
            # Batch both counts in minimal queries
            unread_count = Message.query.filter_by(recipient_id=uid, is_read=False).count()
            notif_count  = Notification.query.filter_by(user_id=uid, is_read=False).count()
            role = getattr(current_user, 'role', 'intern')
            if role == 'super_admin':
                pending_admin_reqs = User.query.filter_by(admin_request_status='pending').count()
            if role in ('product_owner', 'admin', 'super_admin'):
                pending_approvals_count = ApprovalRequest.query.filter_by(status='pending').count()
            elif role == 'manager':
                # Single optimised subquery instead of Python-side list
                from sqlalchemy import select
                iid_sub = select(ManagerInternAssignment.intern_id).where(
                    ManagerInternAssignment.manager_id == uid)
                pending_approvals_count = Submission.query.filter(
                    Submission.user_id.in_(iid_sub),
                    Submission.status == 'pending').count()
        return dict(
            platform_name=app.config['PLATFORM_NAME'],
            unread_messages=unread_count,
            unread_notifications=notif_count,
            pending_admin_requests=pending_admin_reqs,
            pending_approvals_count=pending_approvals_count,
        )

    # Create tables on first run
    with app.app_context():
        db.create_all()
        _migrate_schema()
        _seed_admin(app)
        _seed_settings()

    return app


def _migrate_schema():
    """Safely add any missing columns to existing tables using ALTER TABLE IF NOT EXISTS.
    This handles schema drift when db.create_all() won't update existing tables.
    """
    migrations = [
        # course groups
        "CREATE TABLE IF NOT EXISTS course_groups (id SERIAL PRIMARY KEY, title VARCHAR(255) NOT NULL, description TEXT DEFAULT '', \"order\" INTEGER DEFAULT 0, is_published BOOLEAN DEFAULT TRUE, created_by INTEGER REFERENCES users(id), created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(), updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW())",
        "CREATE TABLE IF NOT EXISTS course_group_items (id SERIAL PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES course_groups(id) ON DELETE CASCADE, course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE, position INTEGER DEFAULT 0, UNIQUE(group_id, course_id))",
        # task groups and subtasks
        "CREATE TABLE IF NOT EXISTS task_groups (id SERIAL PRIMARY KEY, title VARCHAR(255) NOT NULL, description TEXT DEFAULT '', intern_id INTEGER NOT NULL REFERENCES users(id), assigned_by INTEGER REFERENCES users(id), credits INTEGER DEFAULT 0, priority VARCHAR(20) DEFAULT 'normal', due_date TIMESTAMP WITH TIME ZONE, created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(), updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW())",
        "CREATE TABLE IF NOT EXISTS subtasks (id SERIAL PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES task_groups(id) ON DELETE CASCADE, title VARCHAR(255) NOT NULL, description TEXT DEFAULT '', position INTEGER DEFAULT 0, status VARCHAR(20) DEFAULT 'pending', completed_at TIMESTAMP WITH TIME ZONE, created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW())",
        # admin request fields
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS admin_request_status VARCHAR(20) DEFAULT 'none'",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS admin_request_reason TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS admin_requested_at TIMESTAMP WITH TIME ZONE",
        # profile fields
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS bio TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS github_url VARCHAR(255) DEFAULT ''",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS linkedin_url VARCHAR(255) DEFAULT ''",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS avatar_path VARCHAR(255) DEFAULT ''",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_verified BOOLEAN DEFAULT FALSE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS credits INTEGER DEFAULT 0",
        # auth / security fields
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified BOOLEAN DEFAULT FALSE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS verification_token VARCHAR(255)",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS login_attempts INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS locked_until TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login TIMESTAMP WITH TIME ZONE",
        # payments
        """CREATE TABLE IF NOT EXISTS payments (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            payment_type VARCHAR(50) NOT NULL,
            amount FLOAT NOT NULL,
            status VARCHAR(20) DEFAULT 'completed',
            reference_id INTEGER,
            reference_type VARCHAR(50) DEFAULT '',
            notes TEXT DEFAULT '',
            transaction_id VARCHAR(100) DEFAULT '',
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )""",
        "CREATE INDEX IF NOT EXISTS idx_payments_user_id ON payments(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_payments_status ON payments(status)",
        # course group credits bonus field
        "ALTER TABLE course_groups ADD COLUMN IF NOT EXISTS credits INTEGER DEFAULT 0",
        # course group completion tracking
        """CREATE TABLE IF NOT EXISTS course_group_completions (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            group_id INTEGER NOT NULL REFERENCES course_groups(id) ON DELETE CASCADE,
            credits_awarded INTEGER DEFAULT 0,
            completed_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            UNIQUE(user_id, group_id)
        )""",
        "CREATE INDEX IF NOT EXISTS idx_cgc_user ON course_group_completions(user_id)",
        # performance indexes
        "CREATE INDEX IF NOT EXISTS idx_users_role ON users(role)",
        "CREATE INDEX IF NOT EXISTS idx_users_role_active ON users(role, is_active)",
        "CREATE INDEX IF NOT EXISTS idx_submissions_status ON submissions(status)",
        "CREATE INDEX IF NOT EXISTS idx_contributions_status ON contributions(status)",
        "CREATE INDEX IF NOT EXISTS idx_approval_requests_status ON approval_requests(status)",
        "CREATE INDEX IF NOT EXISTS idx_notifications_user_read ON notifications(user_id, is_read)",
        "CREATE INDEX IF NOT EXISTS idx_messages_recipient_read ON messages(recipient_id, is_read)",
        # password reset + OTP columns
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS reset_token VARCHAR(255)",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS reset_token_expires TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS otp_code VARCHAR(6)",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS otp_expires TIMESTAMP WITH TIME ZONE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS otp_verified BOOLEAN DEFAULT FALSE",
        # new role fields on users
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS manager_id INTEGER REFERENCES users(id)",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS department VARCHAR(100) DEFAULT ''",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS phone VARCHAR(30) DEFAULT ''",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS suspended BOOLEAN DEFAULT FALSE",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS suspended_reason TEXT DEFAULT ''",
        # manager intern assignments
        """CREATE TABLE IF NOT EXISTS manager_intern_assignments (
            id SERIAL PRIMARY KEY,
            manager_id INTEGER NOT NULL REFERENCES users(id),
            intern_id  INTEGER NOT NULL REFERENCES users(id),
            assigned_by INTEGER REFERENCES users(id),
            notes TEXT DEFAULT '',
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            UNIQUE(manager_id, intern_id)
        )""",
        # approval requests
        """CREATE TABLE IF NOT EXISTS approval_requests (
            id SERIAL PRIMARY KEY,
            request_type VARCHAR(50) NOT NULL,
            requester_id INTEGER NOT NULL REFERENCES users(id),
            target_user_id INTEGER REFERENCES users(id),
            reviewer_id INTEGER REFERENCES users(id),
            reference_id INTEGER,
            reference_type VARCHAR(50) DEFAULT '',
            status VARCHAR(20) DEFAULT 'pending',
            title VARCHAR(255) DEFAULT '',
            description TEXT DEFAULT '',
            reason TEXT DEFAULT '',
            data_json TEXT DEFAULT '{}',
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            reviewed_at TIMESTAMP WITH TIME ZONE,
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )""",
        "CREATE INDEX IF NOT EXISTS idx_ar_status ON approval_requests(status)",
        "CREATE INDEX IF NOT EXISTS idx_ar_type ON approval_requests(request_type)",
        # linkedin claims
        """CREATE TABLE IF NOT EXISTS linkedin_credit_claims (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            post_url VARCHAR(500) NOT NULL,
            screenshot_path VARCHAR(500) DEFAULT '',
            notes TEXT DEFAULT '',
            status VARCHAR(20) DEFAULT 'pending',
            credits_awarded INTEGER DEFAULT 0,
            reviewed_by INTEGER REFERENCES users(id),
            reviewed_at TIMESTAMP WITH TIME ZONE,
            feedback TEXT DEFAULT '',
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )""",
        # monthly reports
        """CREATE TABLE IF NOT EXISTS monthly_reports (
            id SERIAL PRIMARY KEY,
            author_id INTEGER NOT NULL REFERENCES users(id),
            title VARCHAR(255) NOT NULL,
            month VARCHAR(7) NOT NULL,
            summary TEXT DEFAULT '',
            metrics_json TEXT DEFAULT '{}',
            status VARCHAR(20) DEFAULT 'draft',
            submitted_at TIMESTAMP WITH TIME ZONE,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
        )""",

        # ── v13: LLM + Approval Workflow additions ──────────────────────────
        # Course: unique UID, lifecycle status, content type, text content, source URL, LLM flags
        "ALTER TABLE courses ADD COLUMN IF NOT EXISTS course_uid VARCHAR(50) UNIQUE",
        "ALTER TABLE courses ADD COLUMN IF NOT EXISTS status VARCHAR(30) DEFAULT 'published'",
        "ALTER TABLE courses ADD COLUMN IF NOT EXISTS content_type VARCHAR(20) DEFAULT 'video'",
        "ALTER TABLE courses ADD COLUMN IF NOT EXISTS text_content TEXT DEFAULT ''",
        "ALTER TABLE courses ADD COLUMN IF NOT EXISTS source_url VARCHAR(500) DEFAULT ''",
        "ALTER TABLE courses ADD COLUMN IF NOT EXISTS llm_generated BOOLEAN DEFAULT FALSE",
        "ALTER TABLE courses ADD COLUMN IF NOT EXISTS llm_prompt_used TEXT DEFAULT ''",
        "CREATE INDEX IF NOT EXISTS idx_courses_status ON courses(status)",
        "CREATE INDEX IF NOT EXISTS idx_courses_uid ON courses(course_uid)",
        # Backfill: existing published courses get proper status + uid
        "UPDATE courses SET status='published' WHERE is_published=TRUE AND status IS NULL",
        "UPDATE courses SET status='draft' WHERE is_published=FALSE AND status IS NULL",
        """UPDATE courses SET course_uid = 'CRS-' || TO_CHAR(created_at, 'YYYYMM') || '-' || UPPER(SUBSTRING(MD5(RANDOM()::TEXT) FROM 1 FOR 8))
           WHERE course_uid IS NULL""",
        # Task: approval workflow columns + course mapping + LLM flag
        "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS approval_status VARCHAR(20) DEFAULT 'approved'",
        "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS course_id INTEGER REFERENCES courses(id)",
        "ALTER TABLE tasks ADD COLUMN IF NOT EXISTS llm_generated BOOLEAN DEFAULT FALSE",
        "CREATE INDEX IF NOT EXISTS idx_tasks_approval_status ON tasks(approval_status)",
        # Backfill: existing tasks are already 'approved' (pre-workflow)
        "UPDATE tasks SET approval_status='approved' WHERE approval_status IS NULL",

        # ── v15: Sub-groups, AI course builder, richer subtasks ─────────────
        # CourseGroup: sub-group nesting via parent_id + AI metadata columns
        "ALTER TABLE course_groups ADD COLUMN IF NOT EXISTS parent_id INTEGER REFERENCES course_groups(id)",
        "ALTER TABLE course_groups ADD COLUMN IF NOT EXISTS content_type VARCHAR(20) DEFAULT 'mixed'",
        "ALTER TABLE course_groups ADD COLUMN IF NOT EXISTS source_url VARCHAR(500) DEFAULT ''",
        "ALTER TABLE course_groups ADD COLUMN IF NOT EXISTS ai_generated BOOLEAN DEFAULT FALSE",
        "CREATE INDEX IF NOT EXISTS idx_course_groups_parent ON course_groups(parent_id)",
        # SubTask: per-step description, hints/notes, and credit breakdown
        "ALTER TABLE subtasks ADD COLUMN IF NOT EXISTS notes TEXT DEFAULT ''",
        "ALTER TABLE subtasks ADD COLUMN IF NOT EXISTS credits INTEGER DEFAULT 0",
    ]
    from sqlalchemy import text
    import logging
    logger = logging.getLogger(__name__)
    for sql in migrations:
        try:
            db.session.execute(text(sql))
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.warning(f"Migration skipped: {e}")
    logger.info("Schema migration complete.")

def _seed_admin(app):
    """Create OR update the super_admin from environment variables.

    Env variables read:
      SUPER_ADMIN_EMAIL      – login email  (falls back to ADMIN_EMAIL)
      SUPER_ADMIN_PASSWORD   – login password
      SUPER_ADMIN_FIRST_NAME
      SUPER_ADMIN_LAST_NAME
      FORCE_ADMIN_SEED       – set to "true" to force-update an existing super_admin
                               (needed on Render when the DB already has a stale admin)

    Behaviour:
      • First deploy / empty DB  → creates the super_admin record.
      • Subsequent deploys       → skips (safe default).
      • FORCE_ADMIN_SEED=true    → overwrites the existing super_admin's email,
                                   password, and name with the current env values.
                                   Set it once, redeploy, then remove the var.
    """
    from .models import User
    import logging
    import sys
    logger = logging.getLogger(__name__)

    email     = app.config.get('SUPER_ADMIN_EMAIL', 'admin@tcplatform.co')
    password  = app.config.get('SUPER_ADMIN_PASSWORD', 'Admin@1234')
    first     = app.config.get('SUPER_ADMIN_FIRST_NAME', 'Super')
    last      = app.config.get('SUPER_ADMIN_LAST_NAME', 'Admin')
    force_raw = os.getenv('FORCE_ADMIN_SEED', 'false')
    force     = force_raw.strip().lower() == 'true'

    existing_super = User.query.filter_by(role='super_admin').first()
    existing_admin = User.query.filter(User.role.in_(['admin', 'super_admin'])).first()

    logger.warning("[TCP] Seed check: force=%s (raw='%s'), existing_super=%s, existing_admin=%s, target=%s",
                   force, force_raw,
                   existing_super.email if existing_super else 'NONE',
                   existing_admin.email if existing_admin else 'NONE',
                   email)

    if force and existing_super:
        # Force-update the existing super admin's credentials from env vars
        existing_super.email       = email
        existing_super.first_name  = first
        existing_super.last_name   = last
        existing_super.email_verified = True
        existing_super.is_active   = True
        existing_super.set_password(password)
        db.session.commit()
        logger.warning("[TCP] ✅ Super Admin UPDATED via FORCE_ADMIN_SEED: email=%s", email)
        return

    if force and existing_admin and not existing_super:
        # There's an admin but no super_admin — upgrade it
        existing_admin.email       = email
        existing_admin.first_name  = first
        existing_admin.last_name   = last
        existing_admin.role        = 'super_admin'
        existing_admin.email_verified = True
        existing_admin.is_active   = True
        existing_admin.set_password(password)
        db.session.commit()
        logger.warning("[TCP] ✅ Admin upgraded to Super Admin via FORCE_ADMIN_SEED: email=%s", email)
        return

    if force and not existing_admin:
        # Force is set but no admin exists at all — create one
        admin = User(
            email=email, first_name=first, last_name=last,
            role='super_admin', email_verified=True, is_active=True
        )
        admin.set_password(password)
        db.session.add(admin)
        db.session.commit()
        logger.warning("[TCP] ✅ Super Admin CREATED via FORCE_ADMIN_SEED: email=%s", email)
        return

    if existing_admin:
        logger.warning("[TCP] Admin already exists (%s) — skipping seed. Set FORCE_ADMIN_SEED=true to override.", existing_admin.email)
        return  # Admin already exists and FORCE_ADMIN_SEED is not set — skip

    # Fresh database: create the super admin
    admin = User(
        email=email,
        first_name=first,
        last_name=last,
        role='super_admin',
        email_verified=True,
        is_active=True
    )
    admin.set_password(password)
    db.session.add(admin)
    db.session.commit()
    logger.warning("[TCP] ✅ Super Admin created (fresh DB): email=%s", email)


def _seed_settings():
    """Seed default platform settings."""
    from .models import PlatformSettings
    PlatformSettings.seed_defaults()
