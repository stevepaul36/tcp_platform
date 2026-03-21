"""Sales & Marketing Routes."""
from functools import wraps
from flask import render_template, request, flash, redirect, url_for
from flask_login import login_required, current_user
from ..models import db, User, Notification, create_notification, utcnow
from . import sales_bp


def sales_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role not in (
                'sales_marketing', 'admin', 'super_admin'):
            flash('Sales access required.', 'error')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated


@sales_bp.route('/dashboard')
@login_required
@sales_required
def dashboard():
    total_interns = User.query.filter_by(role='intern', is_active=True).count()
    total_team    = User.query.filter_by(role='sales_marketing', is_active=True).count()
    return render_template('sales/dashboard.html',
                           total_interns=total_interns,
                           total_team=total_team)
