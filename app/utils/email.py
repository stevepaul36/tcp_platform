"""Email utilities — transactional emails via Resend HTTP API.

Why Resend instead of SMTP:
  Render Free Tier blocks all outbound SMTP connections (ports 25, 465, 587)
  at the network level — [Errno 101] Network is unreachable.
  Resend uses HTTPS (port 443) which is never blocked.

  Free tier: 3,000 emails/month, 100/day — plenty for an internship platform.
  Sign up: https://resend.com
  Set RESEND_API_KEY in Render environment variables.

Fallback:
  If RESEND_API_KEY is not set, emails are skipped gracefully (dev mode).
"""
import json
import logging
import urllib.request
import urllib.error
from flask import current_app, render_template_string

logger = logging.getLogger('tcp.email')

# ── HTML email base wrapper ────────────────────────────────────────────────────
_BASE = """
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  body{margin:0;padding:0;background:#f3f4f6;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;}
  .wrap{max-width:560px;margin:32px auto;background:#fff;border-radius:16px;overflow:hidden;box-shadow:0 4px 24px rgba(0,0,0,.08);}
  .header{background:linear-gradient(135deg,#1e3a5f,#2563eb);padding:32px 36px;text-align:center;}
  .header h1{margin:0;color:#fff;font-size:22px;font-weight:700;}
  .header p{margin:6px 0 0;color:#bfdbfe;font-size:14px;}
  .body{padding:32px 36px;}
  .body p{color:#374151;line-height:1.6;margin:0 0 16px;}
  .btn{display:inline-block;padding:14px 32px;background:#2563eb;color:#fff!important;
       text-decoration:none;border-radius:10px;font-weight:600;font-size:15px;margin:8px 0;}
  .otp-box{background:#f0f9ff;border:2px solid #bfdbfe;border-radius:12px;padding:20px;
           text-align:center;margin:16px 0;}
  .otp-code{font-size:36px;font-weight:800;letter-spacing:10px;color:#1d4ed8;font-family:monospace;}
  .otp-note{color:#6b7280;font-size:13px;margin-top:8px;}
  .footer{padding:20px 36px;background:#f9fafb;border-top:1px solid #f3f4f6;text-align:center;}
  .footer p{color:#9ca3af;font-size:12px;margin:0;}
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <h1>{{ platform_name }}</h1>
    <p>Internship Platform</p>
  </div>
  <div class="body">{{ body | safe }}</div>
  <div class="footer"><p>&copy; {{ platform_name }} &middot; This is an automated email, please do not reply.</p></div>
</div>
</body>
</html>
"""


def _send(to: str, subject: str, body_html: str) -> bool:
    """Send email via Resend HTTP API (works on Render free tier).

    Uses urllib (stdlib only — no extra dependency needed).
    Returns True on success, False on any failure (never raises).
    """
    try:
        platform  = current_app.config.get('PLATFORM_NAME', 'TCP Platform')
        api_key   = (current_app.config.get('RESEND_API_KEY') or '').strip()
        sender    = current_app.config.get('MAIL_DEFAULT_SENDER') or \
                    current_app.config.get('MAIL_USERNAME') or \
                    f'noreply@{_get_domain()}'

        if not api_key:
            logger.warning(
                'RESEND_API_KEY not set — skipping email to %s. '
                'Add it in Render → Environment Variables.', to
            )
            return False

        html = render_template_string(_BASE, platform_name=platform, body=body_html)

        payload = json.dumps({
            'from':    sender,
            'to':      [to],
            'subject': f'[{platform}] {subject}',
            'html':    html,
        }).encode('utf-8')

        req = urllib.request.Request(
            'https://api.resend.com/emails',
            data=payload,
            headers={
                'Authorization': f'Bearer {api_key}',
                'Content-Type':  'application/json',
                'User-Agent':    'TCPPlatform/1.0',
            },
            method='POST',
        )

        with urllib.request.urlopen(req, timeout=30) as resp:
            resp_body = resp.read().decode()
            resp_data = json.loads(resp_body)
            email_id  = resp_data.get('id', 'unknown')
            logger.info('Email sent via Resend → %s | %s | id=%s', to, subject, email_id)
            return True

    except urllib.error.HTTPError as exc:
        body = exc.read().decode() if exc.fp else ''
        logger.error('Resend API error %s → %s (%s): %s', exc.code, to, subject, body)
        if exc.code == 401:
            logger.error('Check RESEND_API_KEY — authentication failed')
        elif exc.code == 422:
            logger.error('Invalid sender — verify your domain at resend.com/domains')
        return False
    except urllib.error.URLError as exc:
        logger.error('Resend network error → %s: %s', to, exc.reason)
        return False
    except Exception as exc:
        logger.error('Email send failed → %s (%s): %s', to, subject, exc)
        return False


def _get_domain() -> str:
    """Extract domain from PLATFORM_URL for use as sender domain."""
    url = current_app.config.get('PLATFORM_URL', '')
    if url:
        return url.replace('https://', '').replace('http://', '').split('/')[0]
    return 'localhost'


# ── Public API ─────────────────────────────────────────────────────────────────

def send_verification_email(user) -> bool:
    from flask import url_for
    link = url_for('auth.verify_email', token=user.verification_token, _external=True)
    body = f"""
    <p>Hi <strong>{user.first_name}</strong>,</p>
    <p>Welcome to the platform! Please verify your email address to activate your account.</p>
    <p style="text-align:center"><a class="btn" href="{link}">Verify My Email</a></p>
    <p>Or copy this link into your browser:<br>
    <span style="color:#6b7280;font-size:13px;word-break:break-all">{link}</span></p>
    <p>This link expires in <strong>48 hours</strong>.</p>
    <p>If you did not create this account, please ignore this email.</p>
    """
    return _send(user.email, 'Verify Your Email Address', body)


def send_password_reset_email(user) -> bool:
    from flask import url_for
    link = url_for('auth.reset_password', token=user.reset_token, _external=True)
    body = f"""
    <p>Hi <strong>{user.first_name}</strong>,</p>
    <p>We received a request to reset the password for your account.</p>
    <p style="text-align:center"><a class="btn" href="{link}">Reset My Password</a></p>
    <p>Or copy this link:<br>
    <span style="color:#6b7280;font-size:13px;word-break:break-all">{link}</span></p>
    <p>This link expires in <strong>1 hour</strong>. If you did not request this, you can safely ignore this email.</p>
    """
    return _send(user.email, 'Reset Your Password', body)


def send_otp_email(user) -> bool:
    body = f"""
    <p>Hi <strong>{user.first_name}</strong>,</p>
    <p>Your one-time login code is:</p>
    <div class="otp-box">
      <div class="otp-code">{user.otp_code}</div>
      <div class="otp-note">Expires in <strong>10 minutes</strong></div>
    </div>
    <p>Enter this code on the login page to complete sign-in.</p>
    <p>If you did not request this, your account may be at risk &mdash; change your password immediately.</p>
    """
    return _send(user.email, 'Your Login Verification Code', body)


def send_notification_email(to_email: str, subject: str, message_html: str) -> bool:
    """Generic notification email — called by celery_tasks.py."""
    return _send(to_email, subject, message_html)
