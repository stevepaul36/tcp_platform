"""Support Ticket Routes."""
from flask import render_template, request, flash, redirect, url_for
from flask_login import login_required, current_user
from ..models import db, Ticket, TicketReply, create_notification
from . import tickets_bp


@tickets_bp.route('/')
@login_required
def index():
    status = request.args.get('status', '')
    query = Ticket.query.filter_by(user_id=current_user.id)
    if status:
        query = query.filter_by(status=status)
    tickets = query.order_by(Ticket.created_at.desc()).all()
    return render_template('tickets/index.html', tickets=tickets, current_status=status)


@tickets_bp.route('/new', methods=['GET', 'POST'])
@login_required
def create():
    if request.method == 'POST':
        subject = request.form.get('subject', '').strip()
        description = request.form.get('description', '').strip()
        priority = request.form.get('priority', 'normal')

        if not subject or not description:
            flash('Subject and description are required.', 'error')
            return render_template('tickets/create.html')

        ticket = Ticket(
            user_id=current_user.id,
            subject=subject,
            description=description,
            priority=priority
        )
        db.session.add(ticket)
        db.session.commit()
        flash('Support ticket created.', 'success')
        return redirect(url_for('tickets.view', ticket_id=ticket.id))

    return render_template('tickets/create.html')


@tickets_bp.route('/<int:ticket_id>', methods=['GET', 'POST'])
@login_required
def view(ticket_id):
    ticket = Ticket.query.get_or_404(ticket_id)
    if ticket.user_id != current_user.id and not current_user.is_admin():
        flash('Access denied.', 'error')
        return redirect(url_for('tickets.index'))

    if request.method == 'POST':
        body = request.form.get('body', '').strip()
        if body:
            reply = TicketReply(
                ticket_id=ticket_id,
                user_id=current_user.id,
                body=body
            )
            db.session.add(reply)

            if ticket.status == 'open':
                ticket.status = 'in_progress'

            db.session.commit()

            # Notify the other party
            notify_user = ticket.user_id if current_user.is_admin() else (ticket.assigned_to or None)
            if notify_user:
                create_notification(
                    notify_user,
                    f'Ticket #{ticket.id} updated',
                    f'New reply on: {ticket.subject}',
                    notification_type='ticket_update',
                    link=url_for('tickets.view', ticket_id=ticket.id)
                )

    replies = ticket.replies.order_by(TicketReply.created_at.asc()).all()
    return render_template('tickets/view.html', ticket=ticket, replies=replies)
