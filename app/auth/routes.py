"""Authentication Routes — login, register, email verify, forgot/reset password, OTP."""
import re
import random
import secrets
from datetime import datetime, timezone, timedelta

from flask import render_template, redirect, url_for, flash, request, current_app, session
from flask_login import login_user, logout_user, login_required, current_user

from .. import limiter
from ..models import db, User, create_notification, log_activity
from ..utils.logger import security_log, auth_log
from ..utils.sanitize import sanitize_text
from ..utils.email import (send_verification_email, send_password_reset_email,
                            send_otp_email)
from . import auth_bp


def validate_password(password):
    if len(password) < 8:
        return False, 'Password must be at least 8 characters.'
    if not re.search(r'[A-Z]', password):
        return False, 'Password must contain at least one uppercase letter.'
    if not re.search(r'[a-z]', password):
        return False, 'Password must contain at least one lowercase letter.'
    if not re.search(r'[0-9]', password):
        return False, 'Password must contain at least one number.'
    return True, ''


# ── LOGIN ──────────────────────────────────────────────────────────────────────

@auth_bp.route('/login', methods=['GET', 'POST'])
@limiter.limit('10/15minutes', methods=['POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard.index'))

    if request.method == 'POST':
        email    = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        remember = bool(request.form.get('remember'))

        user = User.query.filter_by(email=email).first()

        if not user or not user.check_password(password):
            if user:
                user.record_failed_login()
                remaining = max(0, 5 - user.login_attempts)
                flash(f'Invalid password. {remaining} attempt(s) remaining.', 'error')
            else:
                flash('Invalid email or password.', 'error')
            security_log.warning('Failed login for %s from %s', email, request.remote_addr)
            return render_template('auth/login.html')

        if user.is_locked():
            flash('Account temporarily locked. Try again in 15 minutes.', 'error')
            return render_template('auth/login.html')

        if not user.is_active:
            flash('Account deactivated. Contact admin.', 'error')
            return render_template('auth/login.html')

        # Admin/super admin always allowed in even without email verified
        # (they are seeded directly with email_verified=True, but belt-and-suspenders)
        if not user.email_verified and user.role not in ('admin', 'super_admin', 'manager', 'product_owner', 'sales_marketing'):
            flash('Please verify your email first. Check your inbox for the verification link.', 'warning')
            return render_template('auth/login.html')

        # ── OTP step — skip entirely for admin roles and when email is not configured ──
        mail_configured = bool((current_app.config.get('RESEND_API_KEY') or current_app.config.get('MAIL_USERNAME') or '').strip())
        skip_otp = not mail_configured or user.role in ('admin', 'super_admin')

        if not skip_otp:
            otp = f'{random.randint(0, 999999):06d}'
            user.otp_code    = otp
            user.otp_expires = datetime.now(timezone.utc) + timedelta(minutes=10)
            user.otp_verified = False
            db.session.commit()
            session['otp_user_id'] = user.id
            session['otp_remember'] = remember
            sent = send_otp_email(user)
            if sent:
                flash(f'A 6-digit verification code has been sent to {email}.', 'info')
                return redirect(url_for('auth.verify_otp'))
            # Email send failed — fall through to direct login
        
        # Direct login (no OTP)
        _complete_login(user, remember)
        return redirect(_after_login(user))

    return render_template('auth/login.html')


def _complete_login(user, remember):
    user.record_successful_login()
    login_user(user, remember=remember)
    log_activity(user.id, 'login', ip_address=request.remote_addr)
    auth_log.info('Login: %s', user.email)


def _after_login(user):
    next_page = request.args.get('next')
    if next_page and next_page.startswith('/'):
        return next_page
    routes = {
        'intern':          'dashboard.index',
        'manager':         'manager.dashboard',
        'product_owner':   'product_owner.dashboard',
        'sales_marketing': 'sales.dashboard',
        'admin':           'admin.dashboard',
        'super_admin':     'admin.dashboard',
    }
    return url_for(routes.get(user.role, 'dashboard.index'))


# ── OTP VERIFY ─────────────────────────────────────────────────────────────────

@auth_bp.route('/verify-otp', methods=['GET', 'POST'])
@limiter.limit('10/15minutes', methods=['POST'])
def verify_otp():
    user_id = session.get('otp_user_id')
    if not user_id:
        return redirect(url_for('auth.login'))

    user = db.session.get(User, user_id)
    if not user:
        return redirect(url_for('auth.login'))

    if request.method == 'POST':
        entered = request.form.get('otp', '').strip()

        if not user.otp_code or not user.otp_expires:
            flash('OTP expired. Please log in again.', 'error')
            return redirect(url_for('auth.login'))

        if datetime.now(timezone.utc) > user.otp_expires:
            flash('OTP has expired. Please log in again.', 'error')
            return redirect(url_for('auth.login'))

        if entered != user.otp_code:
            flash('Incorrect code. Please try again.', 'error')
            return render_template('auth/verify_otp.html', email=user.email)

        # Success — clear OTP, complete login
        user.otp_code    = None
        user.otp_expires = None
        user.otp_verified = True
        remember = session.pop('otp_remember', False)
        session.pop('otp_user_id', None)
        _complete_login(user, remember)
        return redirect(_after_login(user))

    return render_template('auth/verify_otp.html', email=user.email)


@auth_bp.route('/resend-otp', methods=['POST'])
@limiter.limit('3/15minutes', methods=['POST'])
def resend_otp():
    user_id = session.get('otp_user_id')
    if not user_id:
        return redirect(url_for('auth.login'))
    user = db.session.get(User, user_id)
    if user:
        otp = f'{random.randint(0, 999999):06d}'
        user.otp_code    = otp
        user.otp_expires = datetime.now(timezone.utc) + timedelta(minutes=10)
        db.session.commit()
        send_otp_email(user)
        flash('A new code has been sent to your email.', 'success')
    return redirect(url_for('auth.verify_otp'))


# ── REGISTER ───────────────────────────────────────────────────────────────────

@auth_bp.route('/register', methods=['GET', 'POST'])
@limiter.limit('3/hour', methods=['POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard.index'))

    if request.method == 'POST':
        email      = request.form.get('email', '').strip().lower()
        first_name = request.form.get('first_name', '').strip()
        last_name  = request.form.get('last_name', '').strip()
        password   = request.form.get('password', '')
        confirm    = request.form.get('confirm_password', '')

        errors = []
        if not all([email, first_name, last_name]):
            errors.append('All fields are required.')
        if not re.match(r'^[^@]+@[^@]+\.[^@]+$', email):
            errors.append('Invalid email address.')
        if password != confirm:
            errors.append('Passwords do not match.')
        valid, msg = validate_password(password)
        if not valid:
            errors.append(msg)
        if User.query.filter_by(email=email).first():
            errors.append('Email already registered.')

        if errors:
            for e in errors:
                flash(e, 'error')
            return render_template('auth/register.html',
                                   email=email, first_name=first_name, last_name=last_name)

        token = secrets.token_urlsafe(32)
        user  = User(
            email=email, first_name=first_name, last_name=last_name,
            role='intern', email_verified=False, verification_token=token,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        create_notification(user.id, f'Welcome to the Platform!',
                            f'Hello {first_name}! Verify your email to get started.',
                            notification_type='welcome', link=url_for('dashboard.index'))
        log_activity(user.id, 'register', ip_address=request.remote_addr)

        sent = send_verification_email(user)
        if sent:
            flash('Account created! Check your email to verify your account before logging in.', 'success')
        else:
            # Email not configured — auto-verify so users are never blocked
            user.email_verified = True
            db.session.commit()
            flash('Account created! You can now log in.', 'success')

        return redirect(url_for('auth.login'))

    return render_template('auth/register.html')


# ── EMAIL VERIFICATION ─────────────────────────────────────────────────────────

@auth_bp.route('/verify-email/<token>')
def verify_email(token):
    user = User.query.filter_by(verification_token=token).first()
    if not user:
        flash('Invalid or expired verification link.', 'error')
        return redirect(url_for('auth.login'))
    if user.email_verified:
        flash('Email already verified. Please log in.', 'info')
        return redirect(url_for('auth.login'))

    user.email_verified   = True
    user.verification_token = secrets.token_urlsafe(32)   # rotate token
    db.session.commit()
    flash('Email verified successfully! You can now log in.', 'success')
    return redirect(url_for('auth.login'))


@auth_bp.route('/resend-verification', methods=['GET', 'POST'])
def resend_verification():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        user  = User.query.filter_by(email=email).first()
        # Always show success message (don't reveal if email exists)
        if user and not user.email_verified:
            send_verification_email(user)
        flash('If that email is registered and unverified, we\'ve sent a new link.', 'info')
        return redirect(url_for('auth.login'))
    return render_template('auth/resend_verification.html')


# ── FORGOT PASSWORD ────────────────────────────────────────────────────────────

@auth_bp.route('/forgot-password', methods=['GET', 'POST'])
@limiter.limit('5/hour', methods=['POST'])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard.index'))

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        user  = User.query.filter_by(email=email).first()
        # Always show success (don't reveal if email exists)
        if user and user.is_active:
            token = secrets.token_urlsafe(32)
            user.reset_token         = token
            user.reset_token_expires = datetime.now(timezone.utc) + timedelta(hours=1)
            db.session.commit()
            send_password_reset_email(user)
            log_activity(user.id, 'password_reset_request', ip_address=request.remote_addr)

        flash('If that email is registered, you\'ll receive a reset link shortly.', 'info')
        return redirect(url_for('auth.login'))

    return render_template('auth/forgot_password.html')


# ── RESET PASSWORD ─────────────────────────────────────────────────────────────

@auth_bp.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    user = User.query.filter_by(reset_token=token).first()

    if not user or not user.reset_token_expires:
        flash('Invalid or expired reset link. Please request a new one.', 'error')
        return redirect(url_for('auth.forgot_password'))

    if datetime.now(timezone.utc) > user.reset_token_expires:
        flash('This reset link has expired. Please request a new one.', 'error')
        return redirect(url_for('auth.forgot_password'))

    if request.method == 'POST':
        password = request.form.get('password', '')
        confirm  = request.form.get('confirm_password', '')

        if password != confirm:
            flash('Passwords do not match.', 'error')
            return render_template('auth/reset_password.html', token=token)

        valid, msg = validate_password(password)
        if not valid:
            flash(msg, 'error')
            return render_template('auth/reset_password.html', token=token)

        user.set_password(password)
        user.reset_token         = None
        user.reset_token_expires = None
        user.login_attempts      = 0
        user.locked_until        = None
        db.session.commit()
        log_activity(user.id, 'password_reset', ip_address=request.remote_addr)

        flash('Password reset successfully! You can now log in.', 'success')
        return redirect(url_for('auth.login'))

    return render_template('auth/reset_password.html', token=token)


# ── LOGOUT ─────────────────────────────────────────────────────────────────────

@auth_bp.route('/logout')
@login_required
def logout():
    log_activity(current_user.id, 'logout', ip_address=request.remote_addr)
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('auth.login'))


# ── PROFILE ────────────────────────────────────────────────────────────────────

@auth_bp.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        current_user.first_name   = request.form.get('first_name', '').strip() or current_user.first_name
        current_user.last_name    = request.form.get('last_name', '').strip() or current_user.last_name
        current_user.bio          = request.form.get('bio', '').strip()
        current_user.github_url   = request.form.get('github_url', '').strip()
        current_user.linkedin_url = request.form.get('linkedin_url', '').strip()

        new_password = request.form.get('new_password', '')
        if new_password:
            if not current_user.check_password(request.form.get('current_password', '')):
                flash('Current password is incorrect.', 'error')
                return render_template('auth/profile.html')
            valid, msg = validate_password(new_password)
            if not valid:
                flash(msg, 'error')
                return render_template('auth/profile.html')
            current_user.set_password(new_password)

        db.session.commit()
        flash('Profile updated successfully.', 'success')
        return redirect(url_for('auth.profile'))

    return render_template('auth/profile.html')


# ── REQUEST ADMIN ──────────────────────────────────────────────────────────────

@auth_bp.route('/request-admin', methods=['GET', 'POST'])
@login_required
def request_admin_access():
    if current_user.is_admin():
        return redirect(url_for('admin.dashboard'))
    if current_user.admin_request_status == 'pending':
        flash('Your request is already pending.', 'info')
        return redirect(url_for('dashboard.index'))

    if request.method == 'POST':
        reason = request.form.get('reason', '').strip()
        if not reason or len(reason) < 20:
            flash('Please provide a detailed reason (at least 20 characters).', 'error')
            return render_template('auth/request_admin.html')

        current_user.admin_request_status = 'pending'
        current_user.admin_request_reason = reason
        current_user.admin_requested_at   = datetime.now(timezone.utc)
        db.session.commit()

        for sa in User.query.filter_by(role='super_admin', is_active=True).all():
            create_notification(sa.id, f'Admin Request: {current_user.full_name}',
                                f'{current_user.full_name} requested admin access.',
                                notification_type='info', link='/admin/admin-requests')

        flash('Request submitted. A super admin will review it.', 'success')
        return redirect(url_for('dashboard.index'))

    return render_template('auth/request_admin.html')
