"""TCP Platform - Background Tasks (Render Free Tier edition).

Render Free Tier has NO Redis and NO persistent workers, so Celery is
completely unavailable. This module replaces all async Celery tasks with
Python daemon threads — fire-and-forget within the same gunicorn process.

Thread-based tasks:
  • Are non-blocking from the request's perspective.
  • Share the gunicorn process memory (no serialisation overhead).
  • Are lost if the process restarts mid-flight (acceptable for emails /
    notifications — retried at next user action or scheduled maintenance).
  • Automatically inherit the Flask app context via app._get_current_object().

Maintenance tasks (cleanup, overdue checks):
  • Cannot be scheduled by Celery beat — trigger them from the admin panel
    or a free external cron service (e.g. cron-job.org → /api/maintenance/run).
  • See app/api/routes.py for the /api/maintenance/run endpoint.

Upgrade path:
  • When you move to Render Starter (paid) + Redis, replace the threading
    calls here with proper Celery .delay() / .apply_async() calls and
    uncomment the Celery config below.
"""
import logging
import threading
from datetime import datetime, timezone, timedelta

logger = logging.getLogger('tcp.tasks')


# ──────────────────────────────────────────────────────────────────────────────
# Internal helpers
# ──────────────────────────────────────────────────────────────────────────────

def _thread(fn, *args, **kwargs):
    """Run *fn* in a daemon thread.  Logs uncaught exceptions."""
    def _wrapper():
        try:
            fn(*args, **kwargs)
        except Exception as exc:
            logger.error('Background thread %s failed: %s', fn.__name__, exc, exc_info=True)

    t = threading.Thread(target=_wrapper, daemon=True)
    t.start()
    return t


def _get_app():
    """Return the real Flask app object (not the LocalProxy)."""
    from flask import current_app
    return current_app._get_current_object()


# ──────────────────────────────────────────────────────────────────────────────
# Email tasks
# ──────────────────────────────────────────────────────────────────────────────

def queue_notification_email(user_id: int, subject: str, message: str) -> None:
    """Send a notification email to *user_id* in a background thread.

    Named queue_notification_email (not send_notification_email) to avoid
    shadowing the synchronous send_notification_email() in utils/email.py.
    """
    app = _get_app()

    def _send():
        with app.app_context():
            from app.models import db, User
            from app.utils.email import send_notification_email

            user = db.session.get(User, user_id)
            if not user or not user.email:
                logger.warning('queue_notification_email: user %s not found or has no email', user_id)
                return

            platform_url = app.config.get('PLATFORM_URL', '')
            html = f"""
            <p>Hi <strong>{user.first_name}</strong>,</p>
            <p>{message}</p>
            <p style="text-align:center">
              <a class="btn"
                 href="{platform_url}/dashboard"
                 style="display:inline-block;padding:12px 28px;background:#2563eb;
                        color:#fff;text-decoration:none;border-radius:8px;font-weight:600">
                View Dashboard
              </a>
            </p>
            """
            ok = send_notification_email(user.email, subject, html)
            if not ok:
                logger.warning('Notification email failed for user %s: %s', user_id, subject)

    _thread(_send)
    logger.debug('Queued notification email for user %s: %s', user_id, subject)


# ──────────────────────────────────────────────────────────────────────────────
# Maintenance tasks  (called synchronously — trigger via admin/cron endpoint)
# ──────────────────────────────────────────────────────────────────────────────

def cleanup_old_notifications() -> dict:
    """Delete read notifications older than 90 days.

    Returns a summary dict so the caller can log / return it via JSON.
    """
    from app.models import db, Notification

    cutoff  = datetime.now(timezone.utc) - timedelta(days=90)
    deleted = Notification.query.filter(
        Notification.is_read == True,
        Notification.created_at < cutoff
    ).delete(synchronize_session=False)
    db.session.commit()
    logger.info('cleanup_old_notifications: deleted %d records', deleted)
    return {'deleted_notifications': deleted}


def check_overdue_tasks() -> dict:
    """Mark pending/in-progress tasks past their due date as overdue.

    Creates an in-app notification for each affected intern.
    Returns a summary dict.
    """
    from app.models import db, Task, create_notification

    now     = datetime.now(timezone.utc)
    overdue = Task.query.filter(
        Task.status.in_(['pending', 'in_progress']),
        Task.due_date < now
    ).all()

    for task in overdue:
        task.status = 'overdue'
        create_notification(
            task.intern_id,
            f'Task Overdue: {task.title}',
            'This task has passed its due date. Please complete it as soon as possible.',
            notification_type='task_assigned',
            link=f'/tasks/{task.id}'
        )

    db.session.commit()
    logger.info('check_overdue_tasks: marked %d tasks overdue', len(overdue))
    return {'overdue_count': len(overdue)}


def run_all_maintenance() -> dict:
    """Run all maintenance tasks sequentially and return a combined summary.

    Called by the /api/maintenance/run endpoint (admin + secret key auth).
    """
    results = {}
    for fn in (cleanup_old_notifications, check_overdue_tasks):
        try:
            results[fn.__name__] = fn()
        except Exception as exc:
            logger.error('Maintenance task %s failed: %s', fn.__name__, exc, exc_info=True)
            results[fn.__name__] = {'error': str(exc)}
    return results
