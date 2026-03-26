"""Messaging Routes."""
from flask import render_template, request, flash, redirect, url_for, jsonify
from flask_login import login_required, current_user
from ..models import db, User, Message, create_notification
from . import messages_bp


@messages_bp.route('/')
@login_required
def index():
    # Get conversations - group by the other user
    if current_user.is_admin():
        # Admins see messages from all interns
        messages = Message.query.filter(
            (Message.recipient_id == current_user.id) | (Message.sender_id == current_user.id)
        ).order_by(Message.created_at.desc()).all()
    else:
        messages = Message.query.filter(
            (Message.sender_id == current_user.id) | (Message.recipient_id == current_user.id)
        ).order_by(Message.created_at.desc()).all()

    # Build conversation list
    conversations = {}
    for msg in messages:
        other_id = msg.recipient_id if msg.sender_id == current_user.id else msg.sender_id
        if other_id not in conversations:
            other_user = db.session.get(User, other_id)
            unread = Message.query.filter_by(
                sender_id=other_id, recipient_id=current_user.id, is_read=False
            ).count()
            conversations[other_id] = {
                'user': other_user,
                'last_message': msg,
                'unread': unread
            }

    return render_template('messages/index.html', conversations=conversations)


@messages_bp.route('/conversation/<int:user_id>', methods=['GET', 'POST'])
@login_required
def conversation(user_id):
    other_user = User.query.get_or_404(user_id)

    if request.method == 'POST':
        body = request.form.get('body', '').strip()
        subject = request.form.get('subject', 'Direct Message').strip()

        if not body:
            flash('Message body cannot be empty.', 'error')
        else:
            msg = Message(
                sender_id=current_user.id,
                recipient_id=user_id,
                subject=subject,
                body=body
            )
            db.session.add(msg)
            db.session.commit()

            create_notification(
                user_id,
                f'New message from {current_user.full_name}',
                body[:100] + ('...' if len(body) > 100 else ''),
                notification_type='message_received',
                link=url_for('messages.conversation', user_id=current_user.id)
            )

    # Mark messages as read
    Message.query.filter_by(
        sender_id=user_id, recipient_id=current_user.id, is_read=False
    ).update({'is_read': True})
    db.session.commit()

    # Get all messages in this conversation
    msgs = Message.query.filter(
        ((Message.sender_id == current_user.id) & (Message.recipient_id == user_id)) |
        ((Message.sender_id == user_id) & (Message.recipient_id == current_user.id))
    ).order_by(Message.created_at.asc()).all()

    return render_template('messages/conversation.html',
                           other_user=other_user, messages=msgs)


@messages_bp.route('/new', methods=['GET', 'POST'])
@login_required
def new():
    if current_user.is_admin():
        recipients = User.query.filter_by(role='intern', is_active=True).all()
    else:
        recipients = User.query.filter_by(role='admin', is_active=True).all()

    if request.method == 'POST':
        recipient_id = request.form.get('recipient_id', type=int)
        subject = request.form.get('subject', '').strip()
        body = request.form.get('body', '').strip()

        if not recipient_id or not subject or not body:
            flash('All fields are required.', 'error')
            return render_template('messages/new.html', recipients=recipients)

        msg = Message(
            sender_id=current_user.id,
            recipient_id=recipient_id,
            subject=subject,
            body=body
        )
        db.session.add(msg)
        db.session.commit()

        create_notification(
            recipient_id,
            f'New message from {current_user.full_name}',
            body[:100],
            notification_type='message_received',
            link=url_for('messages.conversation', user_id=current_user.id)
        )

        flash('Message sent!', 'success')
        return redirect(url_for('messages.conversation', user_id=recipient_id))

    return render_template('messages/new.html', recipients=recipients)
