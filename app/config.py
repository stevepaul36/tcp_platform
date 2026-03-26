"""TCP Platform Configuration."""
import os
from datetime import timedelta
from dotenv import load_dotenv

load_dotenv()


def _fix_database_url(url):
    """Fix Render's postgres:// scheme to postgresql:// for SQLAlchemy 2.x.
    Render (and Heroku) provide DATABASE_URL starting with 'postgres://'
    but SQLAlchemy 2.x requires 'postgresql://'.
    """
    if url and url.startswith('postgres://'):
        return url.replace('postgres://', 'postgresql://', 1)
    return url


class Config:
    """Base configuration."""
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-secret-change-in-production')
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        'pool_pre_ping': True,
        'pool_recycle': 300,
    }

    # Security
    WTF_CSRF_ENABLED = True
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

    # Platform
    PLATFORM_NAME = os.getenv('PLATFORM_NAME', 'TCP Internship Platform')
    PLATFORM_URL = os.getenv('PLATFORM_URL', 'http://localhost:5000')
    ADMIN_EMAIL = os.getenv('ADMIN_EMAIL', 'admin@localhost')

    # Super Admin (first-run seed credentials)
    SUPER_ADMIN_EMAIL = os.getenv('SUPER_ADMIN_EMAIL', os.getenv('ADMIN_EMAIL', 'admin@tcplatform.com'))
    SUPER_ADMIN_PASSWORD = os.getenv('SUPER_ADMIN_PASSWORD', 'Admin@1234')
    SUPER_ADMIN_FIRST_NAME = os.getenv('SUPER_ADMIN_FIRST_NAME', 'Super')
    SUPER_ADMIN_LAST_NAME = os.getenv('SUPER_ADMIN_LAST_NAME', 'Admin')

    # File Upload
    MAX_CONTENT_LENGTH = int(os.getenv('MAX_CONTENT_LENGTH', 16 * 1024 * 1024))
    UPLOAD_FOLDER = os.getenv('UPLOAD_FOLDER', 'uploads')
    ALLOWED_EXTENSIONS = {'pdf', 'doc', 'docx', 'ppt', 'pptx', 'txt', 'md', 'png', 'jpg', 'jpeg', 'gif', 'zip'}

    # Email — via Resend HTTP API (works on Render free tier)
    # Render blocks SMTP (ports 25/465/587). Resend uses HTTPS — never blocked.
    # Sign up free at https://resend.com → get API key → add domain
    RESEND_API_KEY = os.getenv('RESEND_API_KEY')

    # Legacy SMTP settings kept for reference / self-hosted deployments
    MAIL_SERVER   = os.getenv('MAIL_SERVER', 'smtp.gmail.com')
    MAIL_PORT     = int(os.getenv('MAIL_PORT', 587))
    # Store as raw strings — email.py compares with .lower() == 'true'
    # so 'false' is never accidentally truthy
    MAIL_USE_TLS  = os.getenv('MAIL_USE_TLS', 'true')
    MAIL_USE_SSL  = os.getenv('MAIL_USE_SSL', 'false')
    MAIL_USERNAME = os.getenv('MAIL_USERNAME')
    MAIL_PASSWORD = os.getenv('MAIL_PASSWORD')
    MAIL_DEFAULT_SENDER = os.getenv('MAIL_DEFAULT_SENDER', 'noreply@localhost')
    MAIL_TIMEOUT  = int(os.getenv('MAIL_TIMEOUT', 45))
    MAIL_MAX_EMAILS       = None
    MAIL_ASCII_ATTACHMENTS = False

    # Certificate Requirements
    MIN_CREDITS_FOR_CERT = int(os.getenv('MIN_CREDITS_FOR_CERT', 100))
    MIN_COURSES_FOR_CERT = int(os.getenv('MIN_COURSES_FOR_CERT', 3))
    MIN_TASKS_FOR_CERT = int(os.getenv('MIN_TASKS_FOR_CERT', 5))
    STANDARD_QUEUE_DAYS = int(os.getenv('STANDARD_QUEUE_DAYS', 14))
    PRIORITY_QUEUE_DAYS = int(os.getenv('PRIORITY_QUEUE_DAYS', 7))
    PRIORITY_UPGRADE_FEE = float(os.getenv('PRIORITY_UPGRADE_FEE', 10.00))

    # OpenRouter LLM (free Gemma 3 27B model)
    OPENROUTER_API_KEY = os.getenv('OPENROUTER_API_KEY', '')

    # Razorpay
    RAZORPAY_KEY_ID     = os.getenv('RAZORPAY_KEY_ID', '')
    RAZORPAY_KEY_SECRET = os.getenv('RAZORPAY_KEY_SECRET', '')

    # Rate Limiting
    RATELIMIT_STORAGE_URI = os.getenv('REDIS_URL') or 'memory://'

    # Caching
    CACHE_TYPE = 'simple'
    CACHE_DEFAULT_TIMEOUT = 300

    # Backup
    BACKUP_DIR = os.getenv('BACKUP_DIR', 'backups')
    BACKUP_RETENTION_DAYS = int(os.getenv('BACKUP_RETENTION_DAYS', 30))


class DevelopmentConfig(Config):
    """Development configuration."""
    DEBUG = True
    SQLALCHEMY_DATABASE_URI = _fix_database_url(
        os.getenv('DATABASE_URL', 'sqlite:///tcp_platform.db')
    )
    SESSION_COOKIE_SECURE = False


class ProductionConfig(Config):
    """Production configuration — self-hosted Docker deployment."""
    DEBUG = False
    SQLALCHEMY_DATABASE_URI = _fix_database_url(os.getenv('DATABASE_URL'))
    SESSION_COOKIE_SECURE = True
    REMEMBER_COOKIE_SECURE = True
    REMEMBER_COOKIE_HTTPONLY = True
    # Gracefully degrade to SimpleCache when Redis is unavailable
    CACHE_TYPE = 'simple' if not os.getenv('REDIS_URL') else 'redis'
    CACHE_REDIS_URL = os.getenv('REDIS_URL', '')


class RenderConfig(Config):
    """Render.com deployment configuration.

    Key differences from self-hosted production:
    - No Redis available on free tier (uses in-memory caching/rate limiting)
    - DATABASE_URL needs postgres:// → postgresql:// fix
    - Uploads use ephemeral disk (persists between deploys on paid, lost on free)
    - No Celery workers (sync email fallback)
    """
    DEBUG = False
    SQLALCHEMY_DATABASE_URI = _fix_database_url(os.getenv('DATABASE_URL'))
    SESSION_COOKIE_SECURE = True
    REMEMBER_COOKIE_SECURE = True
    REMEMBER_COOKIE_HTTPONLY = True

    # No Redis on Render free tier — use memory-based alternatives
    CACHE_TYPE = 'simple'
    RATELIMIT_STORAGE_URI = 'memory://'

    # Render provides /opt/render/project/src as writable
    UPLOAD_FOLDER = os.getenv('UPLOAD_FOLDER', 'uploads')


class TestingConfig(Config):
    """Testing configuration."""
    TESTING = True
    SQLALCHEMY_DATABASE_URI = 'sqlite:///:memory:'
    WTF_CSRF_ENABLED = False


config_map = {
    'development': DevelopmentConfig,
    'production': ProductionConfig,
    'render': RenderConfig,
    'testing': TestingConfig,
    'default': DevelopmentConfig,
}
