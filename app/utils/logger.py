"""TCP Platform - Structured Logging Configuration.

Provides consistent, structured logging across all modules.
Logs include: timestamp, level, module, request context (user, IP).
"""
import os
import sys
import logging
from logging.handlers import RotatingFileHandler, TimedRotatingFileHandler
from flask import request, has_request_context
from flask_login import current_user


class RequestFormatter(logging.Formatter):
    """Custom formatter that includes request context when available."""

    def format(self, record):
        if has_request_context():
            record.url = request.url
            record.remote_addr = request.remote_addr
            record.method = request.method
            try:
                record.user_id = current_user.id if current_user.is_authenticated else '-'
                record.user_email = current_user.email if current_user.is_authenticated else '-'
            except Exception:
                record.user_id = '-'
                record.user_email = '-'
        else:
            record.url = '-'
            record.remote_addr = '-'
            record.method = '-'
            record.user_id = '-'
            record.user_email = '-'
        return super().format(record)


def configure_logging(app):
    """Configure application logging with file rotation and structured output."""
    log_level = logging.DEBUG if app.debug else logging.INFO
    log_dir = os.path.join(app.root_path, '..', 'logs')
    os.makedirs(log_dir, exist_ok=True)

    # Log format
    fmt = (
        '%(asctime)s | %(levelname)-8s | %(name)-20s | '
        'user=%(user_id)s | %(remote_addr)s %(method)s %(url)s | '
        '%(message)s'
    )
    formatter = RequestFormatter(fmt, datefmt='%Y-%m-%d %H:%M:%S')

    # Console handler (always)
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(log_level)
    console.setFormatter(formatter)

    # Rotating file handler (production)
    file_handler = RotatingFileHandler(
        os.path.join(log_dir, 'tcp_platform.log'),
        maxBytes=10 * 1024 * 1024,  # 10 MB
        backupCount=10,
        encoding='utf-8'
    )
    file_handler.setLevel(log_level)
    file_handler.setFormatter(formatter)

    # Error-only file handler
    error_handler = RotatingFileHandler(
        os.path.join(log_dir, 'tcp_errors.log'),
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding='utf-8'
    )
    error_handler.setLevel(logging.ERROR)
    error_handler.setFormatter(formatter)

    # Security events log (login, registration, permission denied)
    security_handler = RotatingFileHandler(
        os.path.join(log_dir, 'tcp_security.log'),
        maxBytes=5 * 1024 * 1024,
        backupCount=10,
        encoding='utf-8'
    )
    security_handler.setLevel(logging.INFO)
    security_handler.setFormatter(formatter)
    security_logger = logging.getLogger('tcp.security')
    security_logger.addHandler(security_handler)

    # Apply to Flask app logger
    app.logger.handlers.clear()
    app.logger.addHandler(console)
    app.logger.addHandler(file_handler)
    app.logger.addHandler(error_handler)
    app.logger.setLevel(log_level)

    # Apply to all tcp.* loggers
    root_tcp = logging.getLogger('tcp')
    root_tcp.handlers.clear()
    root_tcp.addHandler(console)
    root_tcp.addHandler(file_handler)
    root_tcp.addHandler(error_handler)
    root_tcp.setLevel(log_level)

    app.logger.info('TCP Platform logging configured (level=%s)', logging.getLevelName(log_level))


def get_logger(name):
    """Get a named logger under the tcp namespace."""
    return logging.getLogger(f'tcp.{name}')


# Convenience loggers
security_log = get_logger('security')
auth_log = get_logger('auth')
admin_log = get_logger('admin')
task_log = get_logger('tasks')
cert_log = get_logger('certificates')
