"""Email utilities — transactional emails via direct smtplib.

Render Free Tier notes:
  • No Celery/Redis available — all sends are synchronous (called from a
    background thread by the caller when non-blocking behaviour is needed).
  • Supports STARTTLS (port 587, default) and SSL (port 465).
  • MAIL_USE_TLS / MAIL_USE_SSL are read as strings from env vars — "false"
    is always compared explicitly to avoid Python string truthiness bugs.
  • socket.timeout is caught alongside TimeoutError (they differ pre-3.11).
"""
import logging
import smtplib
import socket
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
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
    """Send a single transactional email via smtplib.

    Supports:
      STARTTLS  port 587  MAIL_USE_TLS=true  (default)
      SSL       port 465  MAIL_USE_SSL=true
      Plain     port 25   both false (dev only)

    Returns True on success, False on any failure (never raises).
    """
    # Read server early so it's available in except blocks.
    server = 'smtp.gmail.com'
    port   = 587
    try:
        platform = current_app.config.get('PLATFORM_NAME', 'TCP Platform')
        username = current_app.config.get('MAIL_USERNAME') or ''
        password = current_app.config.get('MAIL_PASSWORD') or ''
        server   = current_app.config.get('MAIL_SERVER', 'smtp.gmail.com')
        port     = int(current_app.config.get('MAIL_PORT', 587))
        sender   = current_app.config.get('MAIL_DEFAULT_SENDER') or username or 'noreply@localhost'
        timeout  = int(current_app.config.get('MAIL_TIMEOUT', 45))  # 45 s for Render cold starts

        # ── FIX 1: env vars arrive as strings — "false" is truthy in Python,
        #           so never trust the raw value; always compare explicitly. ──
        use_tls = str(current_app.config.get('MAIL_USE_TLS', 'true')).lower() == 'true'
        use_ssl = str(current_app.config.get('MAIL_USE_SSL', 'false')).lower() == 'true'

        if not username or not password:
            logger.warning('Email not configured (MAIL_USERNAME/PASSWORD unset) — skipping send to %s', to)
            return False

        html = render_template_string(_BASE, platform_name=platform, body=body_html)

        msg = MIMEMultipart('alternative')
        msg['Subject'] = f'[{platform}] {subject}'
        msg['From']    = sender
        msg['To']      = to
        msg.attach(MIMEText(html, 'html', 'utf-8'))

        # ── FIX 2: SMTP_SSL (port 465) is a separate class from SMTP (587). ──
        #   Using smtplib.SMTP on port 465 produces a silent SMTPConnectError.
        if use_ssl:
            ctx = smtplib.SMTP_SSL(server, port, timeout=timeout)
        else:
            ctx = smtplib.SMTP(server, port, timeout=timeout)

        with ctx as smtp:
            smtp.ehlo()
            if not use_ssl and use_tls:
                smtp.starttls()
                smtp.ehlo()
            smtp.login(username, password)
            smtp.sendmail(sender, [to], msg.as_string())

        logger.info('Email sent → %s | %s', to, subject)
        return True

    except smtplib.SMTPAuthenticationError as exc:
        logger.error('SMTP auth failed (check MAIL_USERNAME / MAIL_PASSWORD): %s', exc)
        return False
    except smtplib.SMTPConnectError as exc:
        logger.error('SMTP connect failed %s:%s — %s', server, port, exc)
        return False
    # ── FIX 3: smtplib raises socket.timeout, not the builtin TimeoutError.
    #   On Python < 3.11 these are distinct types; catching only TimeoutError
    #   lets SMTP timeouts fall through to the generic handler silently. ──
    except (TimeoutError, socket.timeout) as exc:
        logger.error('SMTP timeout to %s (Render cold start?) — increase MAIL_TIMEOUT: %s', server, exc)
        return False
    except Exception as exc:
        logger.error('Email send failed → %s (%s): %s', to, subject, exc)
        return False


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
    """Send a generic notification email. Called by queue_notification_email in tasks.py."""
    return _send(to_email, subject, message_html)
