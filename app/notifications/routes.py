"""Notification Routes."""
from flask import render_template, redirect, url_for, jsonify, request
from flask_login import login_required, current_user
from ..models import db, Notification
from . import notifications_bp


@notifications_bp.route('/')
@login_required
def index():
    notifications = Notification.query.filter_by(user_id=current_user.id)\
        .order_by(Notification.created_at.desc()).limit(50).all()
    return render_template('notifications/index.html', notifications=notifications)


@notifications_bp.route('/<int:notif_id>/read', methods=['POST'])
@login_required
def mark_read(notif_id):
    notif = Notification.query.get_or_404(notif_id)
    if notif.user_id == current_user.id:
        notif.is_read = True
        db.session.commit()
    if notif.link:
        return redirect(notif.link)
    return redirect(url_for('notifications.index'))


@notifications_bp.route('/mark-all-read', methods=['POST'])
@login_required
def mark_all_read():
    Notification.query.filter_by(
        user_id=current_user.id, is_read=False
    ).update({'is_read': True})
    db.session.commit()
    return jsonify({'success': True})


@notifications_bp.route('/count')
@login_required
def count():
    c = Notification.query.filter_by(
        user_id=current_user.id, is_read=False).count()
    return jsonify({'count': c})
