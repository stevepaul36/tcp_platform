"""TCP Platform Database Models."""
import uuid
import secrets
import logging
from datetime import datetime, timezone, timedelta
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from flask_bcrypt import Bcrypt

db = SQLAlchemy()
bcrypt = Bcrypt()

logger = logging.getLogger('tcp.models')


def utcnow():
    return datetime.now(timezone.utc)


def generate_token():
    return secrets.token_urlsafe(32)


def generate_cert_number():
    return f"TCP-{datetime.now().strftime('%Y%m')}-{uuid.uuid4().hex[:8].upper()}"


def generate_course_uid():
    """Generate a unique course identifier like CRS-2024-ABCD1234."""
    return f"CRS-{datetime.now().strftime('%Y%m')}-{uuid.uuid4().hex[:8].upper()}"


# ──────────────────────────────────────────────
# USER MODEL
# ──────────────────────────────────────────────
class User(UserMixin, db.Model):
    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    first_name = db.Column(db.String(100), nullable=False)
    last_name = db.Column(db.String(100), nullable=False)
    role = db.Column(db.String(20), nullable=False, default='intern')
    # roles: intern, manager, product_owner, sales_marketing, admin, super_admin
    manager_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    department = db.Column(db.String(100), default='')
    phone = db.Column(db.String(30), default='')
    suspended = db.Column(db.Boolean, default=False)
    suspended_reason = db.Column(db.Text, default='')
    admin_request_status = db.Column(db.String(20), default='none')  # none, pending, approved, rejected
    admin_request_reason = db.Column(db.Text, default='')
    admin_requested_at = db.Column(db.DateTime(timezone=True), nullable=True)
    bio = db.Column(db.Text, default='')
    github_url = db.Column(db.String(255), default='')
    linkedin_url = db.Column(db.String(255), default='')
    avatar_path = db.Column(db.String(255), default='')
    profile_verified = db.Column(db.Boolean, default=False)
    credits = db.Column(db.Integer, default=0)
    is_active = db.Column(db.Boolean, default=True)
    email_verified = db.Column(db.Boolean, default=False)
    verification_token = db.Column(db.String(255), default=generate_token)
    # Password reset
    reset_token = db.Column(db.String(255), nullable=True)
    reset_token_expires = db.Column(db.DateTime(timezone=True), nullable=True)
    # OTP login
    otp_code = db.Column(db.String(6), nullable=True)
    otp_expires = db.Column(db.DateTime(timezone=True), nullable=True)
    otp_verified = db.Column(db.Boolean, default=False)
    login_attempts = db.Column(db.Integer, default=0)
    locked_until = db.Column(db.DateTime(timezone=True), nullable=True)
    last_login = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    # Relationships
    progress = db.relationship('CourseProgress', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    tasks = db.relationship('Task', backref='assignee', lazy='dynamic', foreign_keys='Task.intern_id')
    submissions = db.relationship('Submission', backref='user', lazy='dynamic', cascade='all, delete-orphan', foreign_keys='Submission.user_id')
    contributions = db.relationship('Contribution', backref='user', lazy='dynamic', cascade='all, delete-orphan', foreign_keys='Contribution.user_id')
    sent_messages = db.relationship('Message', backref='sender', lazy='dynamic', foreign_keys='Message.sender_id')
    received_messages = db.relationship('Message', backref='recipient', lazy='dynamic', foreign_keys='Message.recipient_id')
    tickets = db.relationship('Ticket', backref='creator', lazy='dynamic', cascade='all, delete-orphan', foreign_keys='Ticket.user_id')
    certificates = db.relationship('Certificate', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    queue_entries = db.relationship('QueueEntry', backref='user', lazy='dynamic', cascade='all, delete-orphan')
    notifications = db.relationship('Notification', backref='user', lazy='dynamic', cascade='all, delete-orphan')

    def set_password(self, password):
        self.password_hash = bcrypt.generate_password_hash(password).decode('utf-8')

    def check_password(self, password):
        return bcrypt.check_password_hash(self.password_hash, password)

    def is_admin(self):
        return self.role in ('admin', 'super_admin')

    def is_super_admin(self):
        return self.role == 'super_admin'

    def is_manager(self):
        return self.role == 'manager'

    def is_product_owner(self):
        return self.role == 'product_owner'

    def is_sales(self):
        return self.role == 'sales_marketing'

    # ── Role Hierarchy (higher = more authority) ──────────────────────────────
    ROLE_LEVEL = {
        'intern':          1,
        'sales_marketing': 2,
        'manager':         3,
        'product_owner':   4,
        'admin':           5,
        'super_admin':     6,
    }

    @property
    def role_level(self):
        return self.ROLE_LEVEL.get(self.role, 0)

    def outranks(self, other_user):
        """Return True if this user has a higher role level than other_user."""
        return self.role_level > other_user.role_level

    def can_terminate(self, target_user):
        """
        Termination rules:
        - Super Admin can terminate anyone (including other admins, never themselves).
        - Admin can terminate anyone EXCEPT Super Admins.
        - Others cannot terminate.
        """
        if self.id == target_user.id:
            return False  # never self-terminate
        if self.is_super_admin():
            return True   # super admin can terminate anyone else
        if self.is_admin():
            return not target_user.is_super_admin()  # admin cannot terminate super admin
        return False

    def can_manage_interns(self):
        """True for roles that can see and manage intern data."""
        return self.role in ('manager', 'product_owner', 'admin', 'super_admin')

    def can_approve_tasks(self):
        return self.role in ('product_owner', 'admin', 'super_admin')

    def role_label(self):
        labels = {
            'intern': 'Intern', 'manager': 'Manager',
            'product_owner': 'Product Owner', 'sales_marketing': 'Sales & Marketing',
            'admin': 'Admin', 'super_admin': 'Super Admin',
        }
        return labels.get(self.role, self.role.title())

    def dashboard_url(self):
        from flask import url_for
        routes = {
            'intern': 'dashboard.index', 'manager': 'manager.dashboard',
            'product_owner': 'product_owner.dashboard', 'sales_marketing': 'sales.dashboard',
            'admin': 'admin.dashboard', 'super_admin': 'admin.dashboard',
        }
        return url_for(routes.get(self.role, 'dashboard.index'))

    def has_verified_profile(self):
        """Check if profile has GitHub URL set (required for task submissions)."""
        return bool(self.github_url and self.github_url.strip())

    def is_locked(self):
        if not self.locked_until:
            return False
        now = utcnow()
        # Handle both timezone-aware (PostgreSQL) and timezone-naive (SQLite) datetimes
        locked = self.locked_until
        if locked.tzinfo is None:
            from datetime import timezone
            locked = locked.replace(tzinfo=timezone.utc)
        if locked > now:
            return True
        self.locked_until = None
        self.login_attempts = 0
        db.session.commit()
        return False

    def record_failed_login(self):
        self.login_attempts += 1
        if self.login_attempts >= 5:
            self.locked_until = utcnow() + timedelta(minutes=15)
        db.session.commit()

    def record_successful_login(self):
        self.login_attempts = 0
        self.locked_until = None
        self.last_login = utcnow()
        db.session.commit()

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    @property
    def completed_courses_count(self):
        return self.progress.filter(CourseProgress.completed == True).count()

    @property
    def completed_tasks_count(self):
        return self.tasks.filter(Task.status == 'completed').count()

    def __repr__(self):
        return f'<User {self.email}>'


# ──────────────────────────────────────────────
# PLATFORM SETTINGS (Dynamic, Admin-Editable)
# ──────────────────────────────────────────────
class PlatformSettings(db.Model):
    """Key-value store for dynamic platform settings editable by admin."""
    __tablename__ = 'platform_settings'

    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(100), unique=True, nullable=False, index=True)
    value = db.Column(db.String(500), nullable=False, default='')
    label = db.Column(db.String(200), default='')
    category = db.Column(db.String(50), default='general')
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    @staticmethod
    def get(key, default=None):
        """Get a setting value by key."""
        setting = PlatformSettings.query.filter_by(key=key).first()
        return setting.value if setting else default

    @staticmethod
    def get_int(key, default=0):
        """Get a setting as integer."""
        val = PlatformSettings.get(key)
        try:
            return int(val) if val is not None else default
        except (ValueError, TypeError):
            return default

    @staticmethod
    def get_float(key, default=0.0):
        """Get a setting as float."""
        val = PlatformSettings.get(key)
        try:
            return float(val) if val is not None else default
        except (ValueError, TypeError):
            return default

    @staticmethod
    def set(key, value, label='', category='general'):
        """Set a setting value (create or update)."""
        setting = PlatformSettings.query.filter_by(key=key).first()
        if setting:
            setting.value = str(value)
            if label:
                setting.label = label
        else:
            setting = PlatformSettings(key=key, value=str(value), label=label, category=category)
            db.session.add(setting)
        db.session.commit()
        return setting

    @staticmethod
    def seed_defaults():
        """Seed default settings if they don't exist."""
        defaults = [
            ('min_credits_for_cert', '100', 'Minimum Credits for Certificate', 'certificate'),
            ('min_courses_for_cert', '3', 'Minimum Courses for Certificate', 'certificate'),
            ('min_tasks_for_cert', '5', 'Minimum Tasks for Certificate', 'certificate'),
            ('standard_queue_days', '14', 'Standard Queue Wait (days)', 'certificate'),
            ('priority_queue_days', '7', 'Priority Queue Wait (days)', 'certificate'),
            ('priority_upgrade_fee', '10.00', 'Priority Upgrade Fee ($)', 'certificate'),
            ('platform_name', 'TCP Internship Platform', 'Platform Name', 'general'),
            ('require_profile_for_submission', 'true', 'Require GitHub Profile for Submissions', 'general'),
            ('course_completion_threshold', '90', 'Course Completion Threshold (%)', 'course'),
            # Payment settings
            ('contribution_fee', '5.00', 'Contribution Submission Fee ($)', 'payment'),
            ('contribution_retry_fee', '3.00', 'Contribution Retry Fee (after rejection) ($)', 'payment'),
            ('deadline_extension_fee', '5.00', 'Task Deadline Extension Fee ($)', 'payment'),
            ('deadline_extension_days', '7', 'Task Deadline Extension Days', 'payment'),
        ]
        for key, value, label, category in defaults:
            if not PlatformSettings.query.filter_by(key=key).first():
                db.session.add(PlatformSettings(key=key, value=value, label=label, category=category))
        db.session.commit()


# ──────────────────────────────────────────────
# COURSE ASSIGNMENT (Admin assigns courses to interns)
# ──────────────────────────────────────────────
course_prerequisites = db.Table('course_prerequisites',
    db.Column('course_id', db.Integer, db.ForeignKey('courses.id'), primary_key=True),
    db.Column('prerequisite_id', db.Integer, db.ForeignKey('courses.id'), primary_key=True)
)


class CourseAssignment(db.Model):
    """Admin assigns specific courses to interns."""
    __tablename__ = 'course_assignments'

    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey('courses.id'), nullable=False, index=True)
    intern_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    assigned_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    is_mandatory = db.Column(db.Boolean, default=True)
    due_date = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        db.UniqueConstraint('course_id', 'intern_id', name='uq_course_intern'),
        db.Index('idx_assignment_intern', 'intern_id'),
    )

    course = db.relationship('Course', foreign_keys=[course_id])
    intern = db.relationship('User', foreign_keys=[intern_id])
    assigner = db.relationship('User', foreign_keys=[assigned_by])


# ──────────────────────────────────────────────
# COURSE MODELS
# ──────────────────────────────────────────────
class Course(db.Model):
    __tablename__ = 'courses'

    id = db.Column(db.Integer, primary_key=True)
    # ── Unique human-readable course identifier (e.g. CRS-202403-ABCD1234)
    course_uid = db.Column(db.String(50), unique=True, nullable=False, default=generate_course_uid, index=True)
    title = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=False)
    # ── Content & format ──────────────────────────────────────────────────
    content_type = db.Column(db.String(20), default='video')  # video | text | mixed
    video_url = db.Column(db.String(500), default='')
    text_content = db.Column(db.Text, default='')             # markdown / HTML rich text
    source_url = db.Column(db.String(500), default='')        # freeCodeCamp / external URL
    # ── Meta ──────────────────────────────────────────────────────────────
    thumbnail_url = db.Column(db.String(500), default='')
    credits = db.Column(db.Integer, default=10)
    duration_minutes = db.Column(db.Integer, default=0)
    category = db.Column(db.String(100), default='General')
    difficulty = db.Column(db.String(20), default='beginner')  # beginner, intermediate, advanced
    # ── Lifecycle status ──────────────────────────────────────────────────
    # draft | pending_approval | published | delete_requested | deleted
    status = db.Column(db.String(30), default='draft', nullable=False, index=True)
    # Keep legacy is_published for backward compatibility (derived from status)
    is_published = db.Column(db.Boolean, default=False)
    # ── LLM generation metadata ───────────────────────────────────────────
    llm_generated = db.Column(db.Boolean, default=False)
    llm_prompt_used = db.Column(db.Text, default='')
    # ── Ordering / ownership ──────────────────────────────────────────────
    order = db.Column(db.Integer, default=0)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    progress = db.relationship('CourseProgress', backref='course', lazy='dynamic', cascade='all, delete-orphan')
    assignments = db.relationship('CourseAssignment', backref='assigned_course', lazy='dynamic',
                                  foreign_keys='CourseAssignment.course_id', cascade='all, delete-orphan',
                                  overlaps='course,assigned_course')
    prerequisites = db.relationship(
        'Course', secondary=course_prerequisites,
        primaryjoin='Course.id == course_prerequisites.c.course_id',
        secondaryjoin='Course.id == course_prerequisites.c.prerequisite_id',
        backref='required_for'
    )

    @property
    def completion_count(self):
        return self.progress.filter(CourseProgress.completed == True).count()

    def __repr__(self):
        return f'<Course {self.title}>'


class CourseProgress(db.Model):
    __tablename__ = 'course_progress'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    course_id = db.Column(db.Integer, db.ForeignKey('courses.id'), nullable=False)
    watch_percentage = db.Column(db.Float, default=0.0)
    completed = db.Column(db.Boolean, default=False)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    credits_awarded = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (db.UniqueConstraint('user_id', 'course_id', name='uq_user_course'),)


# ──────────────────────────────────────────────
# TASK MODEL
# ──────────────────────────────────────────────
class Task(db.Model):
    __tablename__ = 'tasks'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=False)
    intern_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    assigned_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    credits = db.Column(db.Integer, default=10)
    priority = db.Column(db.String(20), default='normal')  # normal, high, urgent
    status = db.Column(db.String(20), default='pending', index=True)
    # pending, in_progress, completed, overdue
    due_date = db.Column(db.DateTime(timezone=True), nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.Index('idx_task_intern_status', 'intern_id', 'status'),
        db.Index('idx_task_status_due', 'status', 'due_date'),
    )

    # ── Approval workflow ─────────────────────────────────────────────────
    approval_status = db.Column(db.String(20), default='awaiting_approval', index=True)
    # awaiting_approval | approved | rejected
    # ── Course mapping ────────────────────────────────────────────────────
    course_id = db.Column(db.Integer, db.ForeignKey('courses.id'), nullable=True)
    # ── LLM metadata ─────────────────────────────────────────────────────
    llm_generated = db.Column(db.Boolean, default=False)

    submissions = db.relationship('Submission', backref='task', lazy='dynamic', cascade='all, delete-orphan')
    assigner = db.relationship('User', foreign_keys=[assigned_by])
    linked_course = db.relationship('Course', foreign_keys=[course_id])

    @property
    def is_overdue(self):
        if self.due_date and self.status not in ('completed',) and self.due_date < utcnow():
            return True
        return False

    @property
    def is_active(self):
        """Task is active/visible to intern only after approval."""
        return self.approval_status == 'approved'

    def __repr__(self):
        return f'<Task {self.title}>'


# ──────────────────────────────────────────────
# SUBMISSION MODEL
# ──────────────────────────────────────────────
class Submission(db.Model):
    __tablename__ = 'submissions'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    task_id = db.Column(db.Integer, db.ForeignKey('tasks.id'), nullable=False, index=True)
    github_url = db.Column(db.String(500), nullable=False)
    notes = db.Column(db.Text, default='')
    status = db.Column(db.String(20), default='pending', index=True)  # pending, approved, rejected
    feedback = db.Column(db.Text, default='')
    reviewed_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    reviewed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        db.Index('idx_submission_user_status', 'user_id', 'status'),
        db.Index('idx_submission_task_status', 'task_id', 'status'),
    )

    reviewer = db.relationship('User', foreign_keys=[reviewed_by])

    def __repr__(self):
        return f'<Submission {self.id} for Task {self.task_id}>'


# ──────────────────────────────────────────────
# CONTRIBUTION MODEL
# ──────────────────────────────────────────────
class Contribution(db.Model):
    __tablename__ = 'contributions'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    title = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=False)
    contribution_type = db.Column(db.String(20), nullable=False)  # link, file
    url = db.Column(db.String(500), default='')
    file_path = db.Column(db.String(500), default='')
    original_filename = db.Column(db.String(255), default='')
    status = db.Column(db.String(20), default='pending')  # pending, approved, rejected
    credits_awarded = db.Column(db.Integer, default=0)
    feedback = db.Column(db.Text, default='')
    reviewed_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    reviewed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    reviewer = db.relationship('User', foreign_keys=[reviewed_by])

    def __repr__(self):
        return f'<Contribution {self.title}>'


# ──────────────────────────────────────────────
# MESSAGE MODEL
# ──────────────────────────────────────────────
class Message(db.Model):
    __tablename__ = 'messages'

    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    recipient_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    subject = db.Column(db.String(255), nullable=False)
    body = db.Column(db.Text, nullable=False)
    is_read = db.Column(db.Boolean, default=False)
    parent_id = db.Column(db.Integer, db.ForeignKey('messages.id'), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        db.Index('idx_msg_recipient_read', 'recipient_id', 'is_read'),
        db.Index('idx_msg_conversation', 'sender_id', 'recipient_id', 'created_at'),
    )

    replies = db.relationship('Message', backref=db.backref('parent', remote_side=[id]), lazy='dynamic')

    def __repr__(self):
        return f'<Message {self.subject}>'


# ──────────────────────────────────────────────
# TICKET MODELS
# ──────────────────────────────────────────────
class Ticket(db.Model):
    __tablename__ = 'tickets'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    subject = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=False)
    priority = db.Column(db.String(20), default='normal')   # low, normal, high, urgent
    status = db.Column(db.String(20), default='open', index=True)        # open, in_progress, resolved, closed
    assigned_to = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    resolved_at = db.Column(db.DateTime(timezone=True), nullable=True)

    __table_args__ = (
        db.Index('idx_ticket_user_status', 'user_id', 'status'),
    )

    replies = db.relationship('TicketReply', backref='ticket', lazy='dynamic', cascade='all, delete-orphan',
                              order_by='TicketReply.created_at')
    assignee = db.relationship('User', foreign_keys=[assigned_to])

    def __repr__(self):
        return f'<Ticket #{self.id}: {self.subject}>'


class TicketReply(db.Model):
    __tablename__ = 'ticket_replies'

    id = db.Column(db.Integer, primary_key=True)
    ticket_id = db.Column(db.Integer, db.ForeignKey('tickets.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    author = db.relationship('User', foreign_keys=[user_id])


# ──────────────────────────────────────────────
# CERTIFICATE MODELS
# ──────────────────────────────────────────────
class Certificate(db.Model):
    __tablename__ = 'certificates'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    certificate_number = db.Column(db.String(50), unique=True, nullable=False, default=generate_cert_number)
    verification_token = db.Column(db.String(100), unique=True, nullable=False, default=generate_token)
    status = db.Column(db.String(20), default='pending')   # pending, processing, issued, revoked
    issued_at = db.Column(db.DateTime(timezone=True), nullable=True)
    revoked_at = db.Column(db.DateTime(timezone=True), nullable=True)
    pdf_path = db.Column(db.String(500), default='')
    credits_at_issue = db.Column(db.Integer, default=0)
    courses_at_issue = db.Column(db.Integer, default=0)
    tasks_at_issue = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    def __repr__(self):
        return f'<Certificate {self.certificate_number}>'


# ──────────────────────────────────────────────
# QUEUE MODEL
# ──────────────────────────────────────────────
class QueueEntry(db.Model):
    __tablename__ = 'queue_entries'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    certificate_id = db.Column(db.Integer, db.ForeignKey('certificates.id'), nullable=True)
    queue_type = db.Column(db.String(20), default='standard')  # standard, priority
    position = db.Column(db.Integer, default=0)
    status = db.Column(db.String(20), default='waiting')      # waiting, processing, completed
    estimated_date = db.Column(db.DateTime(timezone=True), nullable=True)
    payment_status = db.Column(db.String(20), default='none')  # none, pending, completed
    payment_amount = db.Column(db.Float, default=0.0)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    certificate = db.relationship('Certificate', backref='queue_entry', uselist=False)


# ──────────────────────────────────────────────
# NOTIFICATION MODEL
# ──────────────────────────────────────────────
class Notification(db.Model):
    __tablename__ = 'notifications'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    title = db.Column(db.String(255), nullable=False)
    message = db.Column(db.Text, nullable=False)
    notification_type = db.Column(db.String(50), default='info')
    # Types: welcome, task_assigned, submission_reviewed, certificate_issued,
    #        message_received, ticket_update, contribution_reviewed, credit_awarded
    link = db.Column(db.String(500), default='')
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        db.Index('idx_notif_user_read', 'user_id', 'is_read'),
        db.Index('idx_notif_user_created', 'user_id', 'created_at'),
    )

    def __repr__(self):
        return f'<Notification {self.title}>'


# ──────────────────────────────────────────────
# ACTIVITY LOG MODEL
# ──────────────────────────────────────────────
class ActivityLog(db.Model):
    __tablename__ = 'activity_logs'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    action = db.Column(db.String(100), nullable=False)
    details = db.Column(db.Text, default='')
    ip_address = db.Column(db.String(45), default='')
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    user = db.relationship('User', backref='activity_logs')


# ──────────────────────────────────────────────
# HELPER: Create Notification
# ──────────────────────────────────────────────
def create_notification(user_id, title, message, notification_type='info', link=''):
    """Helper to create a notification for a user."""
    notif = Notification(
        user_id=user_id,
        title=title,
        message=message,
        notification_type=notification_type,
        link=link
    )
    db.session.add(notif)
    db.session.commit()
    return notif


def log_activity(user_id, action, details='', ip_address=''):
    """Helper to log user activity."""
    log = ActivityLog(
        user_id=user_id,
        action=action,
        details=details,
        ip_address=ip_address
    )
    db.session.add(log)
    db.session.commit()
    return log


# ──────────────────────────────────────────────
# COURSE GROUP MODELS
# ──────────────────────────────────────────────
class CourseGroup(db.Model):
    """A curated playlist / cluster of courses.
    Progress = courses completed ÷ total courses × 100.
    Group is 'done' when every course inside is completed (100%).
    Group-level bonus credits are awarded once when the group is fully completed.
    Supports sub-groups via parent_id for nested learning paths.
    """
    __tablename__ = 'course_groups'

    id          = db.Column(db.Integer, primary_key=True)
    title       = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, default='')
    order       = db.Column(db.Integer, default=0)
    is_published = db.Column(db.Boolean, default=True)
    credits     = db.Column(db.Integer, default=0)   # bonus credits on full completion
    # Sub-group support: if parent_id is set, this is a child module of the parent group
    parent_id   = db.Column(db.Integer, db.ForeignKey('course_groups.id'), nullable=True, index=True)
    content_type = db.Column(db.String(20), default='mixed')  # text, video, mixed
    source_url  = db.Column(db.String(500), default='')       # originating URL if AI-generated
    ai_generated = db.Column(db.Boolean, default=False)
    created_by  = db.Column(db.Integer, db.ForeignKey('users.id'))
    created_at  = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at  = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    items    = db.relationship('CourseGroupItem', backref='group',
                               lazy='dynamic', cascade='all, delete-orphan',
                               order_by='CourseGroupItem.position')
    creator  = db.relationship('User', foreign_keys=[created_by])
    # Self-referential: sub_groups are child CourseGroups that belong to this parent
    sub_groups = db.relationship('CourseGroup', backref=db.backref('parent', remote_side='CourseGroup.id'),
                                 lazy='dynamic', cascade='all, delete-orphan',
                                 foreign_keys='CourseGroup.parent_id',
                                 order_by='CourseGroup.order')

    @property
    def courses(self):
        """Return ordered Course objects in this group."""
        return [item.course for item in self.items.all() if item.course]

    def progress_for(self, user_id):
        """Return (completed_count, total_count, pct) for a given user."""
        course_ids = [item.course_id for item in self.items.all()]
        total = len(course_ids)
        if total == 0:
            return 0, 0, 0
        completed = CourseProgress.query.filter(
            CourseProgress.user_id == user_id,
            CourseProgress.course_id.in_(course_ids),
            CourseProgress.completed == True
        ).count()
        return completed, total, round(completed / total * 100)

    def __repr__(self):
        return f'<CourseGroup {self.title}>'


class CourseGroupItem(db.Model):
    """Ordered membership of a Course inside a CourseGroup."""
    __tablename__ = 'course_group_items'

    id        = db.Column(db.Integer, primary_key=True)
    group_id  = db.Column(db.Integer, db.ForeignKey('course_groups.id'), nullable=False, index=True)
    course_id = db.Column(db.Integer, db.ForeignKey('courses.id'), nullable=False, index=True)
    position  = db.Column(db.Integer, default=0)

    course = db.relationship('Course', backref='group_items')

    __table_args__ = (
        db.UniqueConstraint('group_id', 'course_id', name='uq_group_course'),
    )


class CourseGroupCompletion(db.Model):
    """Tracks when a user completes an entire CourseGroup (to award bonus credits once)."""
    __tablename__ = 'course_group_completions'

    id          = db.Column(db.Integer, primary_key=True)
    user_id     = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    group_id    = db.Column(db.Integer, db.ForeignKey('course_groups.id'), nullable=False, index=True)
    credits_awarded = db.Column(db.Integer, default=0)
    completed_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    user  = db.relationship('User', foreign_keys=[user_id])
    group = db.relationship('CourseGroup', foreign_keys=[group_id])

    __table_args__ = (
        db.UniqueConstraint('user_id', 'group_id', name='uq_user_group_completion'),
    )


# ──────────────────────────────────────────────
# TASK GROUP + SUBTASK MODELS
# ──────────────────────────────────────────────
class TaskGroup(db.Model):
    """A parent task that contains an ordered list of SubTasks.
    The group is complete only when ALL subtasks reach 'completed' status —
    like a roadmap where every step must be done before the group is done.
    """
    __tablename__ = 'task_groups'

    id          = db.Column(db.Integer, primary_key=True)
    title       = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, default='')
    intern_id   = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    assigned_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    credits     = db.Column(db.Integer, default=0)
    priority    = db.Column(db.String(20), default='normal')   # normal, high, urgent
    due_date    = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at  = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at  = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    subtasks = db.relationship('SubTask', backref='group', lazy='dynamic',
                               cascade='all, delete-orphan',
                               order_by='SubTask.position')
    intern   = db.relationship('User', foreign_keys=[intern_id], backref='task_groups')
    assigner = db.relationship('User', foreign_keys=[assigned_by])

    @property
    def total_subtasks(self):
        return self.subtasks.count()

    @property
    def completed_subtasks(self):
        return self.subtasks.filter_by(status='completed').count()

    @property
    def progress_pct(self):
        total = self.total_subtasks
        return round(self.completed_subtasks / total * 100) if total else 0

    @property
    def status(self):
        total = self.total_subtasks
        if total == 0:
            return 'pending'
        done = self.completed_subtasks
        if done == 0:
            return 'pending'
        if done == total:
            return 'completed'
        return 'in_progress'

    @property
    def is_overdue(self):
        if self.due_date and self.status != 'completed' and self.due_date < utcnow():
            return True
        return False

    def __repr__(self):
        return f'<TaskGroup {self.title}>'


class SubTask(db.Model):
    """One step inside a TaskGroup roadmap."""
    __tablename__ = 'subtasks'

    id          = db.Column(db.Integer, primary_key=True)
    group_id    = db.Column(db.Integer, db.ForeignKey('task_groups.id'), nullable=False, index=True)
    title       = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, default='')   # detailed instructions / acceptance criteria
    notes       = db.Column(db.Text, default='')   # admin notes / hints for the intern
    credits     = db.Column(db.Integer, default=0) # per-subtask credits (optional breakdown)
    position    = db.Column(db.Integer, default=0)
    status      = db.Column(db.String(20), default='pending')  # pending, completed
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at  = db.Column(db.DateTime(timezone=True), default=utcnow)

    def __repr__(self):
        return f'<SubTask {self.title}>'


# ──────────────────────────────────────────────
# PAYMENT MODEL
# ──────────────────────────────────────────────
class Payment(db.Model):
    """Tracks all payments made by users (contribution fees, retries, deadline extensions)."""
    __tablename__ = 'payments'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    payment_type = db.Column(db.String(50), nullable=False)
    # Types: contribution_fee, contribution_retry_fee, deadline_extension, priority_queue, refund
    amount = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(20), default='completed', index=True)
    # Status: pending, completed, refunded, failed
    reference_id = db.Column(db.Integer, nullable=True)   # contribution_id or task_id
    reference_type = db.Column(db.String(50), default='')  # 'contribution' or 'task'
    notes = db.Column(db.Text, default='')
    transaction_id = db.Column(db.String(100), default='')  # future payment gateway ref
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    user = db.relationship('User', foreign_keys=[user_id], backref='payments')

    PAYMENT_TYPE_LABELS = {
        'contribution_fee': 'Contribution Submission Fee',
        'contribution_retry_fee': 'Contribution Retry Fee',
        'deadline_extension': 'Task Deadline Extension',
        'priority_queue': 'Priority Queue Upgrade',
        'refund': 'Refund',
    }

    @property
    def label(self):
        return self.PAYMENT_TYPE_LABELS.get(self.payment_type, self.payment_type.replace('_', ' ').title())

    def __repr__(self):
        return f'<Payment {self.payment_type} ${self.amount:.2f}>'


# ──────────────────────────────────────────────
# ANNOUNCEMENT / NOTICE BOARD
# ──────────────────────────────────────────────
class Announcement(db.Model):
    """Admin-posted announcements visible on the intern dashboard."""
    __tablename__ = 'announcements'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(255), nullable=False)
    body = db.Column(db.Text, nullable=False)
    priority = db.Column(db.String(20), default='normal')  # normal, important, urgent
    is_pinned = db.Column(db.Boolean, default=False)
    is_published = db.Column(db.Boolean, default=True)
    published_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    author = db.relationship('User', foreign_keys=[published_by])

    @staticmethod
    def active_announcements():
        """Return published, non-expired announcements ordered by pin then date."""
        from sqlalchemy import or_
        return Announcement.query.filter(
            Announcement.is_published == True,
            or_(Announcement.expires_at == None, Announcement.expires_at > utcnow())
        ).order_by(
            Announcement.is_pinned.desc(),
            Announcement.created_at.desc()
        ).limit(10).all()

    def __repr__(self):
        return f'<Announcement {self.title}>'


# ──────────────────────────────────────────────
# MANAGER ↔ INTERN ASSIGNMENT
# ──────────────────────────────────────────────
class ManagerInternAssignment(db.Model):
    """Product owner / admin assigns a specific intern to a specific manager."""
    __tablename__ = 'manager_intern_assignments'

    id          = db.Column(db.Integer, primary_key=True)
    manager_id  = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    intern_id   = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    assigned_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    notes       = db.Column(db.Text, default='')
    created_at  = db.Column(db.DateTime(timezone=True), default=utcnow)

    manager  = db.relationship('User', foreign_keys=[manager_id], backref='assigned_interns')
    intern   = db.relationship('User', foreign_keys=[intern_id],  backref='manager_assignment')
    assigner = db.relationship('User', foreign_keys=[assigned_by])

    __table_args__ = (
        db.UniqueConstraint('manager_id', 'intern_id', name='uq_manager_intern'),
    )


# ──────────────────────────────────────────────
# APPROVAL REQUEST  (generic workflow table)
# ──────────────────────────────────────────────
class ApprovalRequest(db.Model):
    """
    Generic approval workflow used for:
      task_creation, course_creation, certificate, suspension,
      promotion, capacity_increase, linkedin_credit
    """
    __tablename__ = 'approval_requests'

    id           = db.Column(db.Integer, primary_key=True)
    request_type = db.Column(db.String(50), nullable=False, index=True)
    # Types: task_creation | course_creation | certificate | suspension |
    #        promotion | capacity_increase | linkedin_credit | extension

    requester_id   = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    target_user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    # target_user: the intern being suspended/promoted, or the cert recipient, etc.

    reviewer_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    reference_id   = db.Column(db.Integer, nullable=True)   # task_id / course_id / cert_id etc.
    reference_type = db.Column(db.String(50), default='')

    status  = db.Column(db.String(20), default='pending', index=True)
    # pending | approved | rejected | cancelled

    title       = db.Column(db.String(255), default='')
    description = db.Column(db.Text, default='')
    reason      = db.Column(db.Text, default='')        # rejection reason / notes
    data_json   = db.Column(db.Text, default='{}')      # extra payload (JSON string)

    created_at  = db.Column(db.DateTime(timezone=True), default=utcnow)
    reviewed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    updated_at  = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    requester   = db.relationship('User', foreign_keys=[requester_id],   backref='approval_requests_made')
    target_user = db.relationship('User', foreign_keys=[target_user_id], backref='approval_requests_about')
    reviewer    = db.relationship('User', foreign_keys=[reviewer_id],    backref='approval_requests_reviewed')

    TYPE_LABELS = {
        'task_creation':     'Task Creation',
        'course_creation':   'Course Creation',
        'certificate':       'Certificate Issuance',
        'suspension':        'Intern Suspension',
        'promotion':         'Role Promotion',
        'capacity_increase': 'Intern Capacity Increase',
        'linkedin_credit':   'LinkedIn Credit Claim',
        'extension':         'Deadline Extension',
        'course_deletion':   'Course Deletion Request',
    }

    @property
    def type_label(self):
        return self.TYPE_LABELS.get(self.request_type, self.request_type.replace('_', ' ').title())

    @property
    def data(self):
        import json
        try:
            return json.loads(self.data_json or '{}')
        except Exception:
            return {}

    def set_data(self, d: dict):
        import json
        self.data_json = json.dumps(d)

    def __repr__(self):
        return f'<ApprovalRequest {self.request_type} #{self.id} [{self.status}]>'


# ──────────────────────────────────────────────
# LINKEDIN CREDIT CLAIM
# ──────────────────────────────────────────────
class LinkedInCreditClaim(db.Model):
    """Intern submits a LinkedIn post URL to earn 3 credits."""
    __tablename__ = 'linkedin_credit_claims'

    id           = db.Column(db.Integer, primary_key=True)
    user_id      = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    post_url     = db.Column(db.String(500), nullable=False)
    screenshot_path = db.Column(db.String(500), default='')
    notes        = db.Column(db.Text, default='')
    status       = db.Column(db.String(20), default='pending', index=True)
    # pending | approved | rejected
    credits_awarded = db.Column(db.Integer, default=0)
    reviewed_by  = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    reviewed_at  = db.Column(db.DateTime(timezone=True), nullable=True)
    feedback     = db.Column(db.Text, default='')
    created_at   = db.Column(db.DateTime(timezone=True), default=utcnow)

    user     = db.relationship('User', foreign_keys=[user_id],     backref='linkedin_claims')
    reviewer = db.relationship('User', foreign_keys=[reviewed_by])

    def __repr__(self):
        return f'<LinkedInClaim {self.user_id} [{self.status}]>'


# ──────────────────────────────────────────────
# MONTHLY REPORT
# ──────────────────────────────────────────────
class MonthlyReport(db.Model):
    """Product owner submits monthly reports to admin."""
    __tablename__ = 'monthly_reports'

    id          = db.Column(db.Integer, primary_key=True)
    author_id   = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    title       = db.Column(db.String(255), nullable=False)
    month       = db.Column(db.String(7), nullable=False)   # "2025-03"
    summary     = db.Column(db.Text, default='')
    metrics_json = db.Column(db.Text, default='{}')         # JSON metrics snapshot
    status      = db.Column(db.String(20), default='draft') # draft | submitted | acknowledged
    submitted_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at  = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at  = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    author = db.relationship('User', foreign_keys=[author_id], backref='reports')

    def __repr__(self):
        return f'<MonthlyReport {self.month} by {self.author_id}>'
