"""Certificate Routes."""
import os
import io
import qrcode
from datetime import datetime, timezone, timedelta
from flask import render_template, request, flash, redirect, url_for, send_file, current_app
from flask_login import login_required, current_user
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import inch, mm
from reportlab.lib.colors import HexColor
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
from ..models import (db, Certificate, QueueEntry, CourseProgress, Task,
                      create_notification, utcnow)
from . import certificates_bp


@certificates_bp.route('/')
@login_required
def index():
    certs = Certificate.query.filter_by(user_id=current_user.id)\
        .order_by(Certificate.created_at.desc()).all()
    return render_template('certificates/index.html', certificates=certs)


@certificates_bp.route('/request', methods=['GET', 'POST'])
@login_required
def request_cert():
    from ..models import PlatformSettings
    min_credits = PlatformSettings.get_int('min_credits_for_cert', 100)
    min_courses = PlatformSettings.get_int('min_courses_for_cert', 3)
    min_tasks = PlatformSettings.get_int('min_tasks_for_cert', 5)

    user_credits = current_user.credits
    user_courses = CourseProgress.query.filter_by(
        user_id=current_user.id, completed=True).count()
    user_tasks = Task.query.filter_by(
        intern_id=current_user.id, status='completed').count()

    eligible = (user_credits >= min_credits and
                user_courses >= min_courses and
                user_tasks >= min_tasks)

    existing_pending = Certificate.query.filter_by(
        user_id=current_user.id, status='pending').first()

    if request.method == 'POST' and eligible and not existing_pending:
        cert = Certificate(
            user_id=current_user.id,
            credits_at_issue=user_credits,
            courses_at_issue=user_courses,
            tasks_at_issue=user_tasks
        )
        db.session.add(cert)
        db.session.flush()

        # Add to queue
        position = QueueEntry.query.filter_by(
            queue_type='standard', status='waiting').count() + 1
        queue_entry = QueueEntry(
            user_id=current_user.id,
            certificate_id=cert.id,
            queue_type='standard',
            position=position,
            estimated_date=utcnow() + timedelta(days=PlatformSettings.get_int('standard_queue_days', 14))
        )
        db.session.add(queue_entry)
        db.session.commit()

        flash('Certificate request submitted! Check queue status for updates.', 'success')
        return redirect(url_for('certificates.queue_status'))

    return render_template('certificates/request.html',
                           eligible=eligible,
                           existing_pending=existing_pending,
                           stats={
                               'credits': user_credits,
                               'courses': user_courses,
                               'tasks': user_tasks
                           },
                           requirements={
                               'credits': min_credits,
                               'courses': min_courses,
                               'tasks': min_tasks
                           })


@certificates_bp.route('/queue')
@login_required
def queue_status():
    entries = QueueEntry.query.filter_by(user_id=current_user.id)\
        .order_by(QueueEntry.created_at.desc()).all()
    return render_template('certificates/queue.html', entries=entries)


@certificates_bp.route('/download/<int:cert_id>')
@login_required
def download(cert_id):
    cert = Certificate.query.get_or_404(cert_id)
    if cert.user_id != current_user.id and not current_user.is_admin():
        flash('Access denied.', 'error')
        return redirect(url_for('certificates.index'))

    if cert.status != 'issued':
        flash('Certificate not yet issued.', 'warning')
        return redirect(url_for('certificates.index'))

    pdf_buffer = generate_certificate_pdf(cert)
    return send_file(
        pdf_buffer,
        mimetype='application/pdf',
        as_attachment=True,
        download_name=f'certificate_{cert.certificate_number}.pdf'
    )


@certificates_bp.route('/verify', methods=['GET', 'POST'])
def verify():
    """Public certificate verification page."""
    result = None
    token = request.args.get('token') or request.form.get('token', '').strip()

    if token:
        cert = Certificate.query.filter_by(verification_token=token, status='issued').first()
        if cert:
            result = {
                'valid': True,
                'certificate_number': cert.certificate_number,
                'name': cert.user.full_name,
                'issued_at': cert.issued_at,
                'credits': cert.credits_at_issue,
                'courses': cert.courses_at_issue,
                'tasks': cert.tasks_at_issue
            }
        else:
            result = {'valid': False}

    return render_template('certificates/verify.html', result=result, token=token)


@certificates_bp.route('/upgrade/<int:entry_id>', methods=['POST'])
@login_required
def upgrade_priority(entry_id):
    entry = QueueEntry.query.get_or_404(entry_id)
    if entry.user_id != current_user.id:
        flash('Access denied.', 'error')
        return redirect(url_for('certificates.queue_status'))

    if entry.queue_type == 'priority':
        flash('Already in priority queue.', 'info')
        return redirect(url_for('certificates.queue_status'))

    config = current_app.config
    from ..models import PlatformSettings
    entry.queue_type = 'priority'
    entry.payment_status = 'pending'
    entry.payment_amount = PlatformSettings.get_float('priority_upgrade_fee', 10.0)
    entry.estimated_date = utcnow() + timedelta(days=PlatformSettings.get_int('priority_queue_days', 7))
    db.session.commit()

    flash('Priority upgrade requested. An admin will process your payment.', 'success')
    return redirect(url_for('certificates.queue_status'))


def generate_certificate_pdf(cert):
    """Generate a professional certificate PDF."""
    buffer = io.BytesIO()
    width, height = A4[1], A4[0]  # Landscape
    c = canvas.Canvas(buffer, pagesize=(width, height))

    # Background
    c.setFillColor(HexColor('#F8FAFC'))
    c.rect(0, 0, width, height, fill=1, stroke=0)

    # Border
    c.setStrokeColor(HexColor('#1E3A5F'))
    c.setLineWidth(3)
    c.rect(20, 20, width - 40, height - 40, fill=0, stroke=1)
    c.setStrokeColor(HexColor('#3B82F6'))
    c.setLineWidth(1)
    c.rect(30, 30, width - 60, height - 60, fill=0, stroke=1)

    # Header
    c.setFillColor(HexColor('#1E3A5F'))
    c.setFont('Helvetica-Bold', 28)
    c.drawCentredString(width / 2, height - 80, 'CERTIFICATE OF COMPLETION')

    c.setFont('Helvetica', 12)
    c.setFillColor(HexColor('#64748B'))
    c.drawCentredString(width / 2, height - 100, 'TCP Internship Platform')

    # Decorative line
    c.setStrokeColor(HexColor('#3B82F6'))
    c.setLineWidth(2)
    c.line(width / 2 - 100, height - 115, width / 2 + 100, height - 115)

    # Body
    c.setFillColor(HexColor('#475569'))
    c.setFont('Helvetica', 14)
    c.drawCentredString(width / 2, height - 155, 'This is to certify that')

    c.setFillColor(HexColor('#1E3A5F'))
    c.setFont('Helvetica-Bold', 24)
    c.drawCentredString(width / 2, height - 190, cert.user.full_name)

    c.setFillColor(HexColor('#475569'))
    c.setFont('Helvetica', 14)
    c.drawCentredString(width / 2, height - 225,
                        'has successfully completed the internship program')

    # Stats
    y = height - 275
    c.setFont('Helvetica', 11)
    stats = [
        f'Credits Earned: {cert.credits_at_issue}',
        f'Courses Completed: {cert.courses_at_issue}',
        f'Tasks Completed: {cert.tasks_at_issue}'
    ]
    for stat in stats:
        c.drawCentredString(width / 2, y, stat)
        y -= 20

    # Certificate info
    y -= 30
    c.setFont('Helvetica', 10)
    c.setFillColor(HexColor('#64748B'))
    c.drawCentredString(width / 2, y,
                        f'Certificate Number: {cert.certificate_number}')
    y -= 18
    if cert.issued_at:
        c.drawCentredString(width / 2, y,
                            f'Issued: {cert.issued_at.strftime("%B %d, %Y")}')

    # QR Code for verification
    verify_url = f'{current_app.config["PLATFORM_URL"]}/certificates/verify?token={cert.verification_token}'
    qr = qrcode.make(verify_url, box_size=4, border=1)
    qr_buffer = io.BytesIO()
    qr.save(qr_buffer, format='PNG')
    qr_buffer.seek(0)
    qr_img = ImageReader(qr_buffer)
    c.drawImage(qr_img, width - 120, 45, 70, 70)

    c.setFont('Helvetica', 7)
    c.drawCentredString(width - 85, 38, 'Scan to verify')

    # Verification token
    c.setFont('Helvetica', 8)
    c.drawString(45, 50, f'Verification: {cert.verification_token[:20]}...')

    c.save()
    buffer.seek(0)
    return buffer
