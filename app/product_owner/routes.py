"""Product Owner Routes — approvals, manager oversight, promotions, reports."""
import json
from datetime import datetime, timezone
from functools import wraps
from flask import render_template, request, flash, redirect, url_for
from flask_login import login_required, current_user
from ..models import (db, User, Task, Course, Certificate, ApprovalRequest,
                      ManagerInternAssignment, MonthlyReport, Notification,
                      create_notification, log_activity, utcnow)
from . import product_owner_bp


def po_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role not in ('product_owner', 'admin', 'super_admin'):
            flash('Product Owner access required.', 'error')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated


# ── DASHBOARD ──────────────────────────────────────────────────────────────────

@product_owner_bp.route('/dashboard')
@login_required
@po_required
def dashboard():
    pending_approvals = ApprovalRequest.query.filter_by(status='pending').count()
    total_managers    = User.query.filter_by(role='manager', is_active=True).count()
    total_interns     = User.query.filter_by(role='intern', is_active=True).count()
    suspended_interns = User.query.filter_by(role='intern', suspended=True).count()

    recent_requests = ApprovalRequest.query.filter_by(status='pending')\
        .order_by(ApprovalRequest.created_at.desc()).limit(10).all()

    # Manager performance snapshot — single batched query, no N+1
    managers = User.query.filter_by(role='manager', is_active=True).all()
    from sqlalchemy import func
    counts = dict(db.session.query(
        ManagerInternAssignment.manager_id,
        func.count(ManagerInternAssignment.intern_id)
    ).group_by(ManagerInternAssignment.manager_id).all())
    mgr_stats = [{'manager': m, 'interns': counts.get(m.id, 0)} for m in managers]

    return render_template('product_owner/dashboard.html',
                           pending_approvals=pending_approvals,
                           total_managers=total_managers,
                           total_interns=total_interns,
                           suspended_interns=suspended_interns,
                           recent_requests=recent_requests,
                           mgr_stats=mgr_stats)


# ── APPROVALS ──────────────────────────────────────────────────────────────────

@product_owner_bp.route('/approvals')
@login_required
@po_required
def approvals():
    type_filter   = request.args.get('type', '')
    status_filter = request.args.get('status', 'pending')
    query = ApprovalRequest.query
    if type_filter:
        query = query.filter_by(request_type=type_filter)
    if status_filter:
        query = query.filter_by(status=status_filter)
    requests = query.order_by(ApprovalRequest.created_at.desc()).all()
    return render_template('product_owner/approvals.html',
                           requests=requests,
                           type_filter=type_filter,
                           status_filter=status_filter,
                           type_labels=ApprovalRequest.TYPE_LABELS)


@product_owner_bp.route('/approvals/<int:req_id>/decide', methods=['POST'])
@login_required
@po_required
def decide_approval(req_id):
    ar     = ApprovalRequest.query.get_or_404(req_id)
    action = request.form.get('action')   # approve | reject
    reason = request.form.get('reason', '').strip()

    ar.reviewer_id  = current_user.id
    ar.reviewed_at  = utcnow()
    ar.reason       = reason

    if action == 'approve':
        ar.status = 'approved'
        _execute_approval(ar)
        flash(f'{ar.type_label} approved.', 'success')
    elif action == 'reject':
        ar.status = 'rejected'
        _execute_rejection(ar, reason)
        flash(f'{ar.type_label} rejected.', 'warning')

    db.session.commit()
    return redirect(url_for('product_owner.approvals'))


def _execute_approval(ar: ApprovalRequest):
    """Side-effects when PO approves a request."""
    if ar.request_type == 'task_creation':
        # Make task visible (status = pending means assigned but not yet active)
        task = db.session.get(Task, ar.reference_id)
        if task:
            create_notification(task.intern_id, f'New Task Assigned: {task.title}',
                                f'You have a new task from your manager.',
                                notification_type='task_assigned',
                                link=url_for('tasks.view', task_id=task.id))
        create_notification(ar.requester_id, f'Task Approved: {ar.title}',
                            'Your task was approved by the Product Owner.',
                            notification_type='info', link=url_for('manager.dashboard'))

    elif ar.request_type == 'course_creation':
        course = db.session.get(Course, ar.reference_id)
        if course:
            course.is_published = True
        create_notification(ar.requester_id, f'Course Approved: {ar.title}',
                            'Your course was approved and is now live.',
                            notification_type='info', link=url_for('manager.dashboard'))

    elif ar.request_type == 'certificate':
        create_notification(ar.target_user_id, 'Certificate Request Approved',
                            'Your certificate request has been approved! It will be issued shortly.',
                            notification_type='certificate_issued',
                            link=url_for('certificates.index'))
        create_notification(ar.requester_id, 'Certificate Approved',
                            f'Certificate for intern approved.',
                            notification_type='info', link=url_for('manager.dashboard'))

    elif ar.request_type == 'suspension':
        intern = db.session.get(User, ar.target_user_id)
        if intern:
            intern.suspended        = True
            intern.suspended_reason = ar.description
        create_notification(ar.requester_id, 'Suspension Approved',
                            f'Suspension request approved.',
                            notification_type='info', link=url_for('manager.dashboard'))

    elif ar.request_type == 'promotion':
        data = ar.data
        intern = db.session.get(User, ar.target_user_id)
        if intern:
            intern.role = data.get('new_role', 'manager')
        create_notification(ar.target_user_id, 'Congratulations! Role Promoted',
                            f'You have been promoted to {intern.role_label() if intern else "a new role"}!',
                            notification_type='credit_awarded', link='/')
        create_notification(ar.requester_id, 'Promotion Approved',
                            'The promotion request was approved.',
                            notification_type='info', link=url_for('product_owner.dashboard'))


def _execute_rejection(ar: ApprovalRequest, reason: str):
    if ar.request_type == 'task_creation':
        task = db.session.get(Task, ar.reference_id)
        if task:
            db.session.delete(task)
    create_notification(ar.requester_id, f'{ar.type_label} Rejected',
                        f'Your request was rejected. Reason: {reason[:120]}',
                        notification_type='info', link=url_for('manager.dashboard'))


# ── ASSIGN INTERNS TO MANAGERS ─────────────────────────────────────────────────

@product_owner_bp.route('/assign-intern', methods=['GET', 'POST'])
@login_required
@po_required
def assign_intern():
    managers = User.query.filter_by(role='manager', is_active=True).all()
    interns  = User.query.filter_by(role='intern', is_active=True).all()

    if request.method == 'POST':
        manager_id = request.form.get('manager_id', 0, 0, type=int)
        intern_ids = request.form.getlist('intern_ids')

        manager = db.session.get(User, manager_id)
        if not manager or manager.role not in ('manager',):
            flash('Invalid manager.', 'error')
            return render_template('product_owner/assign_intern.html',
                                   managers=managers, interns=interns)

        # Batch-check existing to avoid N+1 (one query instead of one per intern)
        iid_ints = [int(i) for i in intern_ids]
        existing_ids = set(
            a.intern_id for a in ManagerInternAssignment.query.filter_by(
                manager_id=manager_id
            ).filter(ManagerInternAssignment.intern_id.in_(iid_ints)).all()
        )
        added = 0
        for iid in iid_ints:
            if iid not in existing_ids:
                db.session.add(ManagerInternAssignment(
                    manager_id=manager_id, intern_id=iid, assigned_by=current_user.id))
                intern = db.session.get(User, iid)
                if intern:
                    intern.manager_id = manager_id
                create_notification(iid, 'Manager Assigned',
                                    f'You have been assigned to manager {manager.full_name}.',
                                    notification_type='info', link='/')
                added += 1

        db.session.commit()
        flash(f'{added} intern(s) assigned to {manager.full_name}.', 'success')
        return redirect(url_for('product_owner.assign_intern'))

    # Build current assignments
    assignments = ManagerInternAssignment.query.order_by(
        ManagerInternAssignment.manager_id).all()
    return render_template('product_owner/assign_intern.html',
                           managers=managers, interns=interns, assignments=assignments)


@product_owner_bp.route('/assign-intern/<int:assign_id>/remove', methods=['POST'])
@login_required
@po_required
def remove_assignment(assign_id):
    a = ManagerInternAssignment.query.get_or_404(assign_id)
    intern = db.session.get(User, a.intern_id)
    if intern and intern.manager_id == a.manager_id:
        intern.manager_id = None
    db.session.delete(a)
    db.session.commit()
    flash('Assignment removed.', 'success')
    return redirect(url_for('product_owner.assign_intern'))


# ── PROMOTE USER ───────────────────────────────────────────────────────────────

@product_owner_bp.route('/promote', methods=['GET', 'POST'])
@login_required
@po_required
def promote_user():
    candidates = User.query.filter(
        User.role.in_(['intern', 'manager']), User.is_active == True
    ).order_by(User.role, User.first_name).all()

    if request.method == 'POST':
        user_id  = request.form.get('user_id', 0, 0, type=int)
        new_role = request.form.get('new_role', '')
        reason   = request.form.get('reason', '').strip()
        user     = db.session.get(User, user_id)

        VALID = {
            'intern': ['manager'],
            'manager': ['product_owner'],
        }
        if not user or new_role not in VALID.get(user.role, []):
            flash('Invalid promotion.', 'error')
            return render_template('product_owner/promote.html', candidates=candidates)

        ar = ApprovalRequest(
            request_type='promotion',
            requester_id=current_user.id,
            target_user_id=user_id,
            title=f'Promote {user.full_name} to {new_role.replace("_", " ").title()}',
            description=reason,
            status='pending',
        )
        ar.set_data({'new_role': new_role, 'current_role': user.role})
        db.session.add(ar)

        # For intern→manager PO can self-approve; for manager→PO needs super admin
        if new_role == 'manager':
            # PO can directly approve intern→manager
            ar.status      = 'approved'
            ar.reviewer_id = current_user.id
            ar.reviewed_at = utcnow()
            user.role      = 'manager'
            create_notification(user_id, 'You have been promoted to Manager!',
                                f'Congratulations! You are now a Manager on the platform.',
                                notification_type='credit_awarded', link='/')
            flash(f'{user.full_name} promoted to Manager.', 'success')
        else:
            # manager→product_owner needs super admin
            for sa in User.query.filter_by(role='super_admin', is_active=True).all():
                create_notification(sa.id, f'Promotion Request: {user.full_name}',
                                    f'PO {current_user.full_name} requests promotion to Product Owner.',
                                    notification_type='info', link=url_for('admin.dashboard'))
            flash('Promotion request sent to Super Admin for approval.', 'success')

        db.session.commit()
        return redirect(url_for('product_owner.dashboard'))

    return render_template('product_owner/promote.html', candidates=candidates)


# ── MONTHLY REPORTS ────────────────────────────────────────────────────────────

@product_owner_bp.route('/reports', methods=['GET', 'POST'])
@login_required
@po_required
def reports():
    if request.method == 'POST':
        title   = request.form.get('title', '').strip()
        month   = request.form.get('month', '').strip()
        summary = request.form.get('summary', '').strip()
        if not title or not month:
            flash('Title and month are required.', 'error')
            return redirect(url_for('product_owner.reports'))

        # Snapshot metrics
        metrics = {
            'total_interns':  User.query.filter_by(role='intern').count(),
            'total_managers': User.query.filter_by(role='manager').count(),
            'active_tasks':   Task.query.filter(Task.status.in_(['pending', 'in_progress'])).count(),
            'approved_subs':  0,
        }
        report = MonthlyReport(
            author_id=current_user.id, title=title, month=month,
            summary=summary, metrics_json=json.dumps(metrics),
            status='submitted', submitted_at=utcnow(),
        )
        db.session.add(report)

        for admin in User.query.filter(User.role.in_(['admin', 'super_admin']), User.is_active == True).all():
            create_notification(admin.id, f'Monthly Report Submitted: {month}',
                                f'Product Owner {current_user.full_name} submitted the {month} report.',
                                notification_type='info', link=url_for('admin.dashboard'))
        db.session.commit()
        flash('Report submitted to Admin.', 'success')
        return redirect(url_for('product_owner.reports'))

    my_reports = MonthlyReport.query.filter_by(author_id=current_user.id)\
        .order_by(MonthlyReport.created_at.desc()).all()
    return render_template('product_owner/reports.html', reports=my_reports)


# ── MANAGER OVERVIEW ───────────────────────────────────────────────────────────

@product_owner_bp.route('/managers')
@login_required
@po_required
def managers():
    mgrs = User.query.filter_by(role='manager', is_active=True).all()
    stats = []
    for m in mgrs:
        intern_count = ManagerInternAssignment.query.filter_by(manager_id=m.id).count()
        stats.append({'manager': m, 'interns': intern_count})
    return render_template('product_owner/managers.html', manager_stats=stats)
