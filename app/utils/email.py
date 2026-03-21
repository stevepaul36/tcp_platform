"""Email utilities — transactional emails via Flask-Mail (Hostinger SMTP)."""
import logging
from flask import current_app, render_template_string
from flask_mail import Message
from .. import mail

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
  <div class="footer"><p>© {{ platform_name }} · This is an automated email, please do not reply.</p></div>
</div>
</body>
</html>
"""


def _send(to, subject, body_html):
    """Core send helper — swallows errors so a mail failure never breaks a request."""
    try:
        platform = current_app.config.get('PLATFORM_NAME', 'TCP Platform')
        html = render_template_string(_BASE, platform_name=platform, body=body_html)
        msg = Message(
            subject=f'[{platform}] {subject}',
            recipients=[to],
            html=html,
            sender=current_app.config.get('MAIL_DEFAULT_SENDER',
                                           current_app.config.get('MAIL_USERNAME', 'noreply@localhost')),
        )
        mail.send(msg)
        logger.info('Email sent to %s: %s', to, subject)
        return True
    except Exception as exc:
        logger.error('Email failed to %s (%s): %s', to, subject, exc)
        return False


# ── Verification email ─────────────────────────────────────────────────────────

def send_verification_email(user):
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


# ── Password reset email ───────────────────────────────────────────────────────

def send_password_reset_email(user):
    from flask import url_for
    link = url_for('auth.reset_password', token=user.reset_token, _external=True)
    body = f"""
    <p>Hi <strong>{user.first_name}</strong>,</p>
    <p>We received a request to reset the password for your account.</p>
    <p style="text-align:center"><a class="btn" href="{link}">Reset My Password</a></p>
    <p>Or copy this link:<br>
    <span style="color:#6b7280;font-size:13px;word-break:break-all">{link}</span></p>
    <p>This link expires in <strong>1 hour</strong>. If you didn't request this, you can safely ignore this email.</p>
    """
    return _send(user.email, 'Reset Your Password', body)


# ── OTP email ──────────────────────────────────────────────────────────────────

def send_otp_email(user):
    body = f"""
    <p>Hi <strong>{user.first_name}</strong>,</p>
    <p>Your one-time login code is:</p>
    <div class="otp-box">
      <div class="otp-code">{user.otp_code}</div>
      <div class="otp-note">Expires in <strong>10 minutes</strong></div>
    </div>
    <p>Enter this code on the login page to complete sign-in.</p>
    <p>If you did not request this, your account may be at risk — change your password immediately.</p>
    """
    return _send(user.email, 'Your Login Verification Code', body)


# ── Generic notification email ─────────────────────────────────────────────────

def send_notification_email(to_email, subject, message_html):
    return _send(to_email, subject, message_html)
