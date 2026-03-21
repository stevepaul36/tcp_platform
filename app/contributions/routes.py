"""Contribution Routes — monthly limits + Razorpay payment."""
import secrets
from datetime import datetime, timezone

from flask import render_template, request, flash, redirect, url_for, current_app, jsonify
from flask_login import login_required, current_user
from ..models import db, Contribution, Payment, PlatformSettings, create_notification
from ..utils.files import safe_save_file
from ..utils.sanitize import sanitize_text, validate_url
from ..utils.payments import create_razorpay_order, verify_razorpay_signature
from . import contributions_bp


def _month_start():
    now = datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _get_monthly_contributions(user_id):
    return (Contribution.query.filter_by(user_id=user_id)
            .filter(Contribution.created_at >= _month_start())
            .order_by(Contribution.created_at.asc()).all())


def _contribution_eligibility(user_id):
    monthly     = _get_monthly_contributions(user_id)
    contrib_fee = PlatformSettings.get_float('contribution_fee', 5.00)
    retry_fee   = PlatformSettings.get_float('contribution_retry_fee', 3.00)

    if len(monthly) == 0:
        return dict(allowed=True, requires_pay=True, pay_type='contribution_fee',
                    pay_amount=contrib_fee, is_free_second=False,
                    reason=f'A submission fee of ₹{contrib_fee:.2f} is required.')

    first = monthly[0]
    if len(monthly) == 1:
        if first.status == 'pending':
            return dict(allowed=False, requires_pay=False, pay_type='', pay_amount=0,
                        is_free_second=False, reason='Your contribution is under review. Wait for it to be approved or rejected.')
        if first.status == 'approved':
            return dict(allowed=True, requires_pay=False, pay_type='', pay_amount=0,
                        is_free_second=True, reason='Your first contribution was approved — submit one more this month for free!')
        if first.status == 'rejected':
            return dict(allowed=True, requires_pay=True, pay_type='contribution_retry_fee',
                        pay_amount=retry_fee, is_free_second=False,
                        reason=f'Your first contribution was rejected. Pay ₹{retry_fee:.2f} to retry, or wait until next month.')

    return dict(allowed=False, requires_pay=False, pay_type='', pay_amount=0,
                is_free_second=False, reason='You have reached the monthly contribution limit. Please wait until next month.')


# ── LIST ───────────────────────────────────────────────────────────────────────

@contributions_bp.route('/')
@login_required
def index():
    status = request.args.get('status', '')
    query  = Contribution.query.filter_by(user_id=current_user.id)
    if status:
        query = query.filter_by(status=status)
    contributions = query.order_by(Contribution.created_at.desc()).all()
    eligibility   = _contribution_eligibility(current_user.id)
    return render_template('contributions/index.html',
                           contributions=contributions,
                           current_status=status,
                           eligibility=eligibility)


# ── CREATE (GET: form  |  POST: validate + create Razorpay order) ──────────────

@contributions_bp.route('/new', methods=['GET', 'POST'])
@login_required
def create():
    eligibility = _contribution_eligibility(current_user.id)
    if not eligibility['allowed']:
        flash(eligibility['reason'], 'warning')
        return redirect(url_for('contributions.index'))

    if request.method == 'POST':
        title             = sanitize_text(request.form.get('title', ''))
        description       = sanitize_text(request.form.get('description', ''))
        contribution_type = request.form.get('type', 'link')
        url_val           = request.form.get('url', '').strip()

        if not title or not description:
            flash('Title and description are required.', 'error')
            return render_template('contributions/create.html', eligibility=eligibility)

        if contribution_type == 'link' and url_val and not validate_url(url_val):
            flash('Please provide a valid URL.', 'error')
            return render_template('contributions/create.html', eligibility=eligibility)

        # Handle file upload first (needed for both free and paid)
        file_path = original_filename = ''
        if contribution_type == 'file':
            file = request.files.get('file')
            if not file or not file.filename:
                flash('Please select a file to upload.', 'error')
                return render_template('contributions/create.html', eligibility=eligibility)
            fpath, fname = safe_save_file(file, current_app.config['UPLOAD_FOLDER'], subfolder='contributions')
            if fpath is None:
                flash(f'Upload failed: {fname}', 'error')
                return render_template('contributions/create.html', eligibility=eligibility)
            file_path, original_filename = fpath, fname

        if eligibility['requires_pay']:
            # Create Razorpay order — redirect to payment page
            amount  = eligibility['pay_amount']
            receipt = f"contrib_{current_user.id}_{secrets.token_hex(4)}"
            order_id, key_id = create_razorpay_order(amount, receipt, {
                'user_id':   str(current_user.id),
                'pay_type':  eligibility['pay_type'],
            })
            if order_id is None:
                flash('Payment service unavailable. Please try again.', 'error')
                return render_template('contributions/create.html', eligibility=eligibility)

            return render_template('contributions/payment_checkout.html',
                                   eligibility=eligibility,
                                   order_id=order_id,
                                   key_id=key_id,
                                   amount=amount,
                                   title=title,
                                   description=description,
                                   contribution_type=contribution_type,
                                   url_val=url_val,
                                   file_path=file_path,
                                   original_filename=original_filename)

        # Free submission
        _save_contribution(title, description, contribution_type, url_val, file_path, original_filename)
        flash('Contribution submitted for review!', 'success')
        return redirect(url_for('contributions.index'))

    return render_template('contributions/create.html', eligibility=eligibility)


# ── PAYMENT CALLBACK (Razorpay returns here after payment) ─────────────────────

@contributions_bp.route('/payment-success', methods=['POST'])
@login_required
def payment_success():
    """Called by Razorpay JS after successful payment."""
    razorpay_order_id   = request.form.get('razorpay_order_id', '')
    razorpay_payment_id = request.form.get('razorpay_payment_id', '')
    razorpay_signature  = request.form.get('razorpay_signature', '')

    # Form fields passed through hidden inputs on the checkout page
    title             = sanitize_text(request.form.get('title', ''))
    description       = sanitize_text(request.form.get('description', ''))
    contribution_type = request.form.get('contribution_type', 'link')
    url_val           = request.form.get('url_val', '')
    file_path         = request.form.get('file_path', '')
    original_filename = request.form.get('original_filename', '')
    pay_type          = request.form.get('pay_type', 'contribution_fee')
    pay_amount        = float(request.form.get('pay_amount', 0))

    # Verify signature
    if not verify_razorpay_signature(razorpay_order_id, razorpay_payment_id, razorpay_signature):
        flash('Payment verification failed. Please contact support.', 'error')
        return redirect(url_for('contributions.index'))

    # Save contribution + payment record
    contrib = _save_contribution(title, description, contribution_type, url_val, file_path, original_filename)

    payment = Payment(
        user_id=current_user.id,
        payment_type=pay_type,
        amount=pay_amount,
        status='completed',
        reference_id=contrib.id,
        reference_type='contribution',
        notes=f'Razorpay payment for contribution: {title}',
        transaction_id=razorpay_payment_id,
    )
    db.session.add(payment)
    db.session.commit()

    flash('Payment successful! Your contribution has been submitted for review.', 'success')
    return redirect(url_for('contributions.index'))


@contributions_bp.route('/payment-failed')
@login_required
def payment_failed():
    flash('Payment was cancelled or failed. Your contribution was not submitted.', 'warning')
    return redirect(url_for('contributions.create'))


def _save_contribution(title, description, contribution_type, url_val, file_path, original_filename):
    contrib = Contribution(
        user_id=current_user.id, title=title, description=description,
        contribution_type=contribution_type, url=url_val,
        file_path=file_path, original_filename=original_filename,
    )
    db.session.add(contrib)
    db.session.commit()
    create_notification(current_user.id, 'Contribution Submitted',
                        f'Your contribution "{title}" is under review.',
                        notification_type='contribution_reviewed',
                        link=url_for('contributions.index'))
    return contrib


# ── PAYMENT HISTORY ────────────────────────────────────────────────────────────

@contributions_bp.route('/payments')
@login_required
def payment_history():
    payments = (Payment.query.filter_by(user_id=current_user.id)
                .order_by(Payment.created_at.desc()).all())
    return render_template('contributions/payments.html', payments=payments)


# ── LINKEDIN CREDIT CLAIM (intern submits) ────────────────────────────────────

@contributions_bp.route('/linkedin', methods=['GET', 'POST'])
@login_required
def linkedin_claim():
    from ..models import LinkedInCreditClaim
    if request.method == 'POST':
        post_url = request.form.get('post_url', '').strip()
        notes    = request.form.get('notes', '').strip()
        if not post_url or 'linkedin.com' not in post_url:
            flash('Please provide a valid LinkedIn post URL.', 'error')
            return render_template('contributions/linkedin_claim.html')

        # One pending claim at a time
        existing = LinkedInCreditClaim.query.filter_by(
            user_id=current_user.id, status='pending').first()
        if existing:
            flash('You already have a pending LinkedIn claim. Wait for it to be reviewed.', 'warning')
            return redirect(url_for('contributions.linkedin_claim'))

        claim = LinkedInCreditClaim(
            user_id=current_user.id, post_url=post_url, notes=notes)
        db.session.add(claim)
        db.session.commit()
        flash('LinkedIn claim submitted! Your manager will review it.', 'success')
        return redirect(url_for('contributions.linkedin_claim'))

    my_claims = LinkedInCreditClaim.query.filter_by(
        user_id=current_user.id).order_by(
        LinkedInCreditClaim.created_at.desc()).all()
    return render_template('contributions/linkedin_claim.html', claims=my_claims)
