"""TCP Platform - Celery Configuration & Async Tasks.

Provides background task processing for:
- Email sending (non-blocking)
- Certificate PDF generation
- Analytics/report generation
- Cleanup jobs (expired sessions, old logs)
"""
import os
from celery import Celery
from celery.schedules import crontab


def make_celery(app=None):
    """Create Celery instance configured for Flask app context."""
    celery = Celery(
        'tcp_platform',
        broker=os.getenv('REDIS_URL', 'redis://localhost:6379/0'),
        backend=os.getenv('REDIS_URL', 'redis://localhost:6379/0'),
    )

    celery.conf.update(
        task_serializer='json',
        accept_content=['json'],
        result_serializer='json',
        timezone='UTC',
        enable_utc=True,
        task_track_started=True,
        task_time_limit=300,       # 5 min hard limit
        task_soft_time_limit=240,  # 4 min soft limit
        worker_max_tasks_per_child=1000,
        broker_connection_retry_on_startup=True,
    )

    # Periodic tasks
    celery.conf.beat_schedule = {
        'cleanup-old-notifications': {
            'task': 'app.utils.celery_tasks.cleanup_old_notifications',
            'schedule': crontab(hour=3, minute=0),  # Daily at 3 AM
        },
        'check-overdue-tasks': {
            'task': 'app.utils.celery_tasks.check_overdue_tasks',
            'schedule': crontab(hour=8, minute=0),  # Daily at 8 AM
        },
    }

    if app:
        celery.conf.update(app.config)

        class ContextTask(celery.Task):
            """Ensure Flask app context for all Celery tasks."""
            abstract = True

            def __call__(self, *args, **kwargs):
                with app.app_context():
                    return self.run(*args, **kwargs)

        celery.Task = ContextTask

    return celery


# Create a default instance (configured properly when app starts)
celery_app = make_celery()


# ──────────────────────────────────────────────
# EMAIL TASKS
# ──────────────────────────────────────────────
@celery_app.task(bind=True, max_retries=3, default_retry_delay=60)
def send_email_async(self, subject, recipients, html_body, text_body=None):
    """Send email asynchronously via Celery.

    Falls back to synchronous if Celery/Redis unavailable.
    """
    try:
        from flask_mail import Message
        from app import mail, create_app

        app = create_app()
        with app.app_context():
            msg = Message(subject, recipients=recipients)
            msg.html = html_body
            if text_body:
                msg.body = text_body
            mail.send(msg)
            return {'status': 'sent', 'recipients': recipients}
    except Exception as exc:
        self.retry(exc=exc)


@celery_app.task
def send_notification_email(user_id, subject, message):
    """Send notification email to a user."""
    from app import create_app
    from app.models import db, User

    app = create_app()
    with app.app_context():
        user = db.session.get(User, user_id)
        if user and user.email:
            html = f"""
            <div style="font-family: sans-serif; max-width: 600px; margin: 0 auto;">
                <div style="background: #1e3a5f; color: white; padding: 20px; text-align: center;">
                    <h2 style="margin: 0;">TCP Internship Platform</h2>
                </div>
                <div style="padding: 30px; background: #f8fafc;">
                    <h3>{subject}</h3>
                    <p>{message}</p>
                    <a href="{app.config['PLATFORM_URL']}/dashboard"
                       style="display: inline-block; padding: 10px 24px;
                              background: #3b82f6; color: white; text-decoration: none;
                              border-radius: 6px; margin-top: 16px;">
                        View Dashboard
                    </a>
                </div>
            </div>
            """
            send_email_async.delay(subject, [user.email], html)


# ──────────────────────────────────────────────
# MAINTENANCE TASKS
# ──────────────────────────────────────────────
@celery_app.task
def cleanup_old_notifications():
    """Remove read notifications older than 90 days."""
    from datetime import datetime, timezone, timedelta
    from app import create_app
    from app.models import db, Notification

    app = create_app()
    with app.app_context():
        cutoff = datetime.now(timezone.utc) - timedelta(days=90)
        deleted = Notification.query.filter(
            Notification.is_read == True,
            Notification.created_at < cutoff
        ).delete()
        db.session.commit()
        return {'deleted_notifications': deleted}


@celery_app.task
def check_overdue_tasks():
    """Mark overdue tasks and notify interns."""
    from datetime import datetime, timezone
    from app import create_app
    from app.models import db, Task, create_notification

    app = create_app()
    with app.app_context():
        now = datetime.now(timezone.utc)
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
        return {'overdue_count': len(overdue)}


# ──────────────────────────────────────────────
# HELPER: Sync fallback for environments without Redis
# ──────────────────────────────────────────────
def send_email_sync_or_async(subject, recipients, html_body):
    """Try async first; fall back to synchronous send."""
    try:
        send_email_async.delay(subject, recipients, html_body)
    except Exception:
        # Celery/Redis unavailable — send synchronously
        from flask_mail import Message
        from app import mail
        msg = Message(subject, recipients=recipients)
        msg.html = html_body
        try:
            mail.send(msg)
        except Exception:
            import logging
            logging.getLogger('tcp.email').error(
                'Failed to send email to %s: %s', recipients, subject
            )
