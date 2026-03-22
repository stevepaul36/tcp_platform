"""TCP Platform - Logging Configuration (Render Free Tier edition).

Render Free Tier has an EPHEMERAL filesystem — any file written to disk
is lost the moment the service restarts or redeploys.  File-based log
handlers therefore provide no value and clutter the build with write errors.

This module writes ALL log output to stdout only, which Render captures
and displays in the service's "Logs" tab.  Every log line includes the
timestamp, level, module, and (within a request) the user + IP — giving
you the same structured context without touching the disk.

Health-check noise (/api/health) is suppressed below DEBUG to keep logs
readable.

Upgrade path:
  • On Render Starter (paid) you can add a persistent disk at /opt/render/project
    and re-enable RotatingFileHandler by setting LOG_TO_FILE=true.
"""
import logging
import sys
from flask import request, has_request_context
from flask_login import current_user


class _RequestFormatter(logging.Formatter):
    """Formatter that injects request context (user, IP, method, path)."""

    def format(self, record):
        if has_request_context():
            record.url         = request.path          # path only — no query string in every line
            record.remote_addr = request.remote_addr
            record.method      = request.method
            try:
                record.user_id    = current_user.id if current_user.is_authenticated else '-'
                record.user_email = current_user.email if current_user.is_authenticated else '-'
            except Exception:
                record.user_id    = '-'
                record.user_email = '-'
        else:
            record.url         = '-'
            record.remote_addr = '-'
            record.method      = '-'
            record.user_id     = '-'
            record.user_email  = '-'
        return super().format(record)


class _HealthCheckFilter(logging.Filter):
    """Drop GET /api/health records below DEBUG level to reduce noise."""

    def filter(self, record):
        msg = record.getMessage()
        if '/api/health' in msg and record.levelno < logging.DEBUG:
            return False
        return True


_FMT = (
    '%(asctime)s | %(levelname)-8s | %(name)-22s | '
    'uid=%(user_id)s ip=%(remote_addr)s %(method)s %(url)s | %(message)s'
)


def configure_logging(app):
    """Attach a single stdout handler to the Flask app and all tcp.* loggers.

    All Render log output goes to stdout/stderr — Render captures both and
    shows them in the Logs tab.  We use stdout for everything so log lines
    appear in insertion order without interleaving between the two streams.
    """
    log_level = logging.DEBUG if app.debug else logging.INFO

    formatter = _RequestFormatter(_FMT, datefmt='%Y-%m-%d %H:%M:%S')

    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setLevel(log_level)
    stdout_handler.setFormatter(formatter)
    stdout_handler.addFilter(_HealthCheckFilter())

    # Flask app logger
    app.logger.handlers.clear()
    app.logger.addHandler(stdout_handler)
    app.logger.setLevel(log_level)
    app.logger.propagate = False

    # Root tcp.* logger (covers tcp.email, tcp.tasks, tcp.security, etc.)
    root_tcp = logging.getLogger('tcp')
    root_tcp.handlers.clear()
    root_tcp.addHandler(stdout_handler)
    root_tcp.setLevel(log_level)
    root_tcp.propagate = False

    app.logger.info(
        'Logging configured: level=%s, output=stdout (Render ephemeral-fs mode)',
        logging.getLevelName(log_level)
    )


# ── Convenience loggers (import these in other modules) ───────────────────────
def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f'tcp.{name}')

security_log = get_logger('security')
auth_log      = get_logger('auth')
admin_log     = get_logger('admin')
task_log      = get_logger('tasks')
cert_log      = get_logger('certificates')
