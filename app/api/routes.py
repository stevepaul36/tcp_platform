"""REST API Routes - JWT auth, search, AJAX operations, and data export."""
from datetime import datetime, timezone, timedelta
from functools import wraps
from flask import jsonify, request, current_app
from flask_login import login_required, current_user
import jwt as pyjwt

from ..models import (db, User, Notification, Message, Course, Task,
                      Submission, CourseProgress)
from . import api_bp


# ──────────────────────────────────────────────
# JWT AUTHENTICATION (for external/mobile API)
# ──────────────────────────────────────────────
def generate_jwt(user):
    """Generate JWT token for API authentication."""
    payload = {
        'user_id': user.id,
        'email': user.email,
        'role': user.role,
        'exp': datetime.now(timezone.utc) + timedelta(hours=24),
        'iat': datetime.now(timezone.utc),
    }
    return pyjwt.encode(payload, current_app.config['SECRET_KEY'], algorithm='HS256')


def jwt_required(f):
    """Decorator requiring valid JWT token in Authorization header."""
    @wraps(f)
    def decorated(*args, **kwargs):
        token = None
        auth_header = request.headers.get('Authorization', '')
        if auth_header.startswith('Bearer '):
            token = auth_header[7:]

        if not token:
            return jsonify({'error': 'Token required', 'code': 'MISSING_TOKEN'}), 401

        try:
            payload = pyjwt.decode(token, current_app.config['SECRET_KEY'], algorithms=['HS256'])
            user = db.session.get(User, payload['user_id'])
            if not user or not user.is_active:
                return jsonify({'error': 'Invalid or deactivated user'}), 401
            request.api_user = user
        except pyjwt.ExpiredSignatureError:
            return jsonify({'error': 'Token expired', 'code': 'TOKEN_EXPIRED'}), 401
        except pyjwt.InvalidTokenError:
            return jsonify({'error': 'Invalid token', 'code': 'INVALID_TOKEN'}), 401

        return f(*args, **kwargs)
    return decorated


def admin_jwt_required(f):
    """JWT required + admin role."""
    @wraps(f)
    @jwt_required
    def decorated(*args, **kwargs):
        if not request.api_user.is_admin():
            return jsonify({'error': 'Admin access required'}), 403
        return f(*args, **kwargs)
    return decorated


# ──────────────────────────────────────────────
# AUTH ENDPOINTS
# ──────────────────────────────────────────────
@api_bp.route('/auth/token', methods=['POST'])
def api_login():
    """Exchange email/password for JWT token."""
    data = request.get_json() or {}
    email = data.get('email', '').strip().lower()
    password = data.get('password', '')

    if not email or not password:
        return jsonify({'error': 'Email and password required'}), 400

    user = User.query.filter_by(email=email).first()
    if not user or not user.check_password(password):
        return jsonify({'error': 'Invalid credentials'}), 401
    if user.is_locked():
        return jsonify({'error': 'Account locked'}), 423
    if not user.is_active:
        return jsonify({'error': 'Account deactivated'}), 403

    user.record_successful_login()
    token = generate_jwt(user)

    return jsonify({
        'token': token,
        'user': {
            'id': user.id,
            'email': user.email,
            'name': user.full_name,
            'role': user.role,
            'credits': user.credits,
        }
    })


@api_bp.route('/auth/me')
@jwt_required
def api_me():
    """Get current user profile via JWT."""
    u = request.api_user
    return jsonify({
        'id': u.id,
        'email': u.email,
        'name': u.full_name,
        'role': u.role,
        'credits': u.credits,
        'bio': u.bio,
        'github_url': u.github_url,
        'linkedin_url': u.linkedin_url,
        'courses_completed': u.completed_courses_count,
        'tasks_completed': u.completed_tasks_count,
    })


# ──────────────────────────────────────────────
# SESSION-BASED AJAX ENDPOINTS (web UI)
# ──────────────────────────────────────────────
@api_bp.route('/notifications/count')
@login_required
def notification_count():
    count = Notification.query.filter_by(
        user_id=current_user.id, is_read=False).count()
    msg_count = Message.query.filter_by(
        recipient_id=current_user.id, is_read=False).count()
    return jsonify({'notifications': count, 'messages': msg_count})


@api_bp.route('/progress', methods=['POST'])
@login_required
def update_progress():
    data = request.get_json()
    course_id = data.get('course_id')
    percentage = data.get('percentage', 0)

    if not course_id:
        return jsonify({'error': 'course_id required'}), 400

    progress = CourseProgress.query.filter_by(
        user_id=current_user.id, course_id=course_id).first()
    if not progress:
        progress = CourseProgress(user_id=current_user.id, course_id=course_id)
        db.session.add(progress)

    progress.watch_percentage = max(progress.watch_percentage, float(percentage))
    db.session.commit()

    return jsonify({
        'success': True,
        'percentage': progress.watch_percentage,
        'completed': progress.completed
    })


# ──────────────────────────────────────────────
# SEARCH (Full-text across courses, tasks, users)
# ──────────────────────────────────────────────
@api_bp.route('/search')
@login_required
def search():
    """Global search across courses, tasks, and users (admin-only for users)."""
    q = request.args.get('q', '').strip()
    if not q or len(q) < 2:
        return jsonify({'results': [], 'query': q})

    results = []
    search_term = f'%{q}%'

    # Search courses
    courses = Course.query.filter(
        Course.is_published == True,
        (Course.title.ilike(search_term)) | (Course.description.ilike(search_term))
    ).limit(5).all()
    for c in courses:
        results.append({
            'type': 'course', 'id': c.id, 'title': c.title,
            'subtitle': f'{c.category} · {c.credits} credits',
            'url': f'/courses/{c.id}',
        })

    # Search tasks
    task_query = Task.query.filter(
        (Task.title.ilike(search_term)) | (Task.description.ilike(search_term))
    )
    if not current_user.is_admin():
        task_query = task_query.filter_by(intern_id=current_user.id)
    tasks = task_query.limit(5).all()
    for t in tasks:
        results.append({
            'type': 'task', 'id': t.id, 'title': t.title,
            'subtitle': f'{t.status} · {t.credits} credits',
            'url': f'/tasks/{t.id}',
        })

    # Search users (admin only)
    if current_user.is_admin():
        users = User.query.filter(
            User.role == 'intern',
            (User.first_name.ilike(search_term)) |
            (User.last_name.ilike(search_term)) |
            (User.email.ilike(search_term))
        ).limit(5).all()
        for u in users:
            results.append({
                'type': 'user', 'id': u.id, 'title': u.full_name,
                'subtitle': f'{u.email} · {u.credits} credits',
                'url': f'/admin/interns/{u.id}',
            })

    return jsonify({'results': results, 'query': q, 'count': len(results)})


# ──────────────────────────────────────────────
# DATA EXPORT (JWT-authenticated)
# ──────────────────────────────────────────────
@api_bp.route('/export/interns')
@admin_jwt_required
def export_interns():
    """Export intern data as JSON."""
    interns = User.query.filter_by(role='intern').all()
    return jsonify({
        'count': len(interns),
        'interns': [{
            'id': u.id, 'email': u.email, 'name': u.full_name,
            'credits': u.credits, 'is_active': u.is_active,
            'courses_completed': u.completed_courses_count,
            'tasks_completed': u.completed_tasks_count,
            'joined': u.created_at.isoformat() if u.created_at else None,
            'last_login': u.last_login.isoformat() if u.last_login else None,
        } for u in interns]
    })


@api_bp.route('/stats')
@admin_jwt_required
def api_stats():
    """Platform statistics for dashboards/integrations."""
    return jsonify({
        'total_interns': User.query.filter_by(role='intern').count(),
        'active_interns': User.query.filter_by(role='intern', is_active=True).count(),
        'total_courses': Course.query.count(),
        'total_tasks': Task.query.count(),
        'pending_submissions': Submission.query.filter_by(status='pending').count(),
        'total_credits_awarded': db.session.query(
            db.func.coalesce(db.func.sum(User.credits), 0)
        ).filter(User.role == 'intern').scalar(),
    })


# ──────────────────────────────────────────────
# HEALTH CHECK
# ──────────────────────────────────────────────
@api_bp.route('/health')
def health():
    """Health check with database connectivity test."""
    try:
        db.session.execute(db.text('SELECT 1'))
        db_status = 'connected'
    except Exception:
        db_status = 'error'

    return jsonify({
        'status': 'healthy' if db_status == 'connected' else 'degraded',
        'version': '12.0.0',
        'database': db_status,
    })


# ──────────────────────────────────────────────
# MAINTENANCE (Render Free Tier — replaces Celery beat)
# ──────────────────────────────────────────────
@api_bp.route('/maintenance/run')
def run_maintenance():
    """Trigger scheduled maintenance tasks.

    Render Free Tier has no Celery beat scheduler, so this endpoint is
    designed to be hit by a free external cron service (e.g. cron-job.org)
    once or twice a day.

    Authentication: ?key=<MAINTENANCE_SECRET> query param.
    The secret is set via the MAINTENANCE_SECRET env var in render.yaml.

    Example cron-job.org config:
      URL:    https://your-app.onrender.com/api/maintenance/run?key=<secret>
      Method: GET
      Schedule: daily at 03:00 UTC
    """
    import os
    secret   = os.getenv('MAINTENANCE_SECRET', '')
    provided = request.args.get('key', '')

    if not secret or not provided or provided != secret:
        return jsonify({'error': 'Unauthorized'}), 401

    from app.utils.celery_tasks import run_all_maintenance
    results = run_all_maintenance()
    return jsonify({'status': 'ok', 'results': results})
