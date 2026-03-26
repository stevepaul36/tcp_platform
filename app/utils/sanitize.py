"""TCP Platform - Input Sanitization Utilities.

Sanitizes user input to prevent XSS and injection attacks.
Uses bleach for HTML sanitization.
"""
import re
import bleach

# Allowed HTML tags for rich text fields (messages, descriptions)
ALLOWED_TAGS = ['b', 'i', 'u', 'em', 'strong', 'a', 'p', 'br', 'ul', 'ol', 'li', 'code', 'pre']
ALLOWED_ATTRS = {'a': ['href', 'title', 'rel']}
ALLOWED_PROTOCOLS = ['http', 'https', 'mailto']


def sanitize_html(text):
    """Sanitize HTML input, allowing only safe tags."""
    if not text:
        return ''
    return bleach.clean(
        text,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRS,
        protocols=ALLOWED_PROTOCOLS,
        strip=True
    )


def sanitize_text(text):
    """Strip all HTML tags, returning plain text only."""
    if not text:
        return ''
    return bleach.clean(text, tags=[], strip=True).strip()


def validate_github_url(url):
    """Validate that a URL is a valid GitHub repository or PR link."""
    if not url:
        return False
    pattern = r'^https?://github\.com/[a-zA-Z0-9._-]+/[a-zA-Z0-9._-]+'
    return bool(re.match(pattern, url))


def validate_url(url):
    """Validate a general URL format."""
    if not url:
        return False
    pattern = r'^https?://[^\s<>"{}|\\^`\[\]]+$'
    return bool(re.match(pattern, url))


def validate_email(email):
    """Basic email format validation."""
    if not email:
        return False
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return bool(re.match(pattern, email))


def truncate_text(text, max_length=500):
    """Safely truncate text to a maximum length."""
    if not text:
        return ''
    text = str(text).strip()
    if len(text) <= max_length:
        return text
    return text[:max_length - 3] + '...'
