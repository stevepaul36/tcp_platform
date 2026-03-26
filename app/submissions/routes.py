"""Submission Routes."""
from flask import render_template, request
from flask_login import login_required, current_user
from ..models import Submission
from . import submissions_bp


@submissions_bp.route('/')
@login_required
def index():
    status = request.args.get('status', '')
    query = Submission.query.filter_by(user_id=current_user.id)
    if status:
        query = query.filter_by(status=status)
    submissions = query.order_by(Submission.created_at.desc()).all()
    return render_template('submissions/index.html',
                           submissions=submissions, current_status=status)
