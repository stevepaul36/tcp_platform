"""Manager Routes — oversees assigned interns, reviews work, raises requests."""
import json
from datetime import datetime, timezone, timedelta
from functools import wraps
from flask import render_template, request, flash, redirect, url_for, jsonify
from flask_login import login_required, current_user
from ..models import (db, User, Task, Submission, Contribution, Course, CourseProgress,
                      Certificate, Ticket, Notification, ApprovalRequest,
                      ManagerInternAssignment, LinkedInCreditClaim,
                      create_notification, log_activity, utcnow)
from . import manager_bp


def manager_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role not in ('manager', 'admin', 'super_admin'):
            flash('Manager access required.', 'error')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return decorated


def _my_intern_ids():
    """Return list of intern IDs assigned to current manager (request-scoped cache)."""
    from flask import g
    if hasattr(g, '_cached_intern_ids'):
        return g._cached_intern_ids
    if current_user.role in ('admin', 'super_admin'):
        # Admins see all interns — use column-only query for efficiency
        from sqlalchemy import select
        rows = db.session.execute(
            select(User.id).where(User.role == 'intern', User.is_active == True)
        ).scalars().all()
        result = list(rows)
    else:
        from sqlalchemy import select
        rows = db.session.execute(
            select(ManagerInternAssignment.intern_id).where(
                ManagerInternAssignment.manager_id == current_user.id)
        ).scalars().all()
        result = list(rows)
    g._cached_intern_ids = result
    return result


# ── DASHBOARD ──────────────────────────────────────────────────────────────────

@manager_bp.route('/dashboard')
@login_required
@manager_required
def dashboard():
    intern_ids = _my_intern_ids()
    interns    = User.query.filter(User.id.in_(intern_ids)).all() if intern_ids else []

    # Quick stats
    total_interns     = len(interns)
    pending_subs      = Submission.query.filter(
        Submission.user_id.in_(intern_ids), Submission.status == 'pending').count() if intern_ids else 0
    pending_contribs  = Contribution.query.filter(
        Contribution.user_id.in_(intern_ids), Contribution.status == 'pending').count() if intern_ids else 0
    pending_approvals = ApprovalRequest.query.filter_by(
        reviewer_id=current_user.id, status='pending').count()
    pending_linkedin  = LinkedInCreditClaim.query.filter(
        LinkedInCreditClaim.user_id.in_(intern_ids),
        LinkedInCreditClaim.status == 'pending').count() if intern_ids else 0

    # Recent submissions needing review
    recent_subs = Submission.query.filter(
        Submission.user_id.in_(intern_ids), Submission.status == 'pending'
    ).order_by(Submission.created_at.desc()).limit(8).all() if intern_ids else []

    # Pending approval requests for this manager
    my_approvals = ApprovalRequest.query.filter_by(
        reviewer_id=current_user.id, status='pending'
    ).order_by(ApprovalRequest.created_at.desc()).limit(5).all()

    return render_template('manager/dashboard.html',
                           interns=interns,
                           total_interns=total_interns,
                           pending_subs=pending_subs,
                           pending_contribs=pending_contribs,
                           pending_approvals=pending_approvals,
                           pending_linkedin=pending_linkedin,
                           recent_subs=recent_subs,
                           my_approvals=my_approvals)


# ── INTERNS LIST ───────────────────────────────────────────────────────────────

@manager_bp.route('/interns')
@login_required
@manager_required
def interns():
    intern_ids = _my_intern_ids()
    q = request.args.get('q', '').strip()
    query = User.query.filter(User.id.in_(intern_ids)) if intern_ids else User.query.filter_by(id=None)
    if q:
        query = query.filter(
            db.or_(User.first_name.ilike(f'%{q}%'),
                   User.last_name.ilike(f'%{q}%'),
                   User.email.ilike(f'%{q}%')))
    interns = query.order_by(User.created_at.desc()).all()

    # Batch queries — 3 queries total instead of 3×N (no N+1)
    summaries = {}
    if intern_ids and interns:
        from sqlalchemy import func, case
        shown_ids = [i.id for i in interns]
        task_rows = db.session.query(
            Task.intern_id,
            func.count(Task.id).label('total'),
            func.sum(case((Task.status == 'completed', 1), else_=0)).label('done')
        ).filter(Task.intern_id.in_(shown_ids)).group_by(Task.intern_id).all()
        task_map = {r.intern_id: r for r in task_rows}

        sub_rows = db.session.query(
            Submission.user_id, func.count(Submission.id)
        ).filter(Submission.user_id.in_(shown_ids),
                 Submission.status == 'pending').group_by(Submission.user_id).all()
        sub_map = dict(sub_rows)

        for intern in interns:
            r = task_map.get(intern.id)
            summaries[intern.id] = {
                'tasks_done':   int(r.done  if r else 0),
                'tasks_total':  int(r.total if r else 0),
                'pending_subs': sub_map.get(intern.id, 0),
            }
    return render_template('manager/interns.html', interns=interns, summaries=summaries, q=q)


# ── INTERN DETAIL ──────────────────────────────────────────────────────────────

@manager_bp.route('/interns/<int:intern_id>')
@login_required
@manager_required
def intern_detail(intern_id):
    if intern_id not in _my_intern_ids():
        flash('Access denied.', 'error')
        return redirect(url_for('manager.interns'))
    intern = User.query.get_or_404(intern_id)
    tasks  = Task.query.filter_by(intern_id=intern_id).order_by(Task.created_at.desc()).all()
    subs   = Submission.query.filter_by(user_id=intern_id).order_by(Submission.created_at.desc()).limit(10).all()
    contribs = Contribution.query.filter_by(user_id=intern_id).order_by(Contribution.created_at.desc()).all()
    linkedin = LinkedInCreditClaim.query.filter_by(user_id=intern_id).order_by(LinkedInCreditClaim.created_at.desc()).all()
    return render_template('manager/intern_detail.html',
                           intern=intern, tasks=tasks, subs=subs,
                           contribs=contribs, linkedin=linkedin)


# ── REVIEW SUBMISSION ──────────────────────────────────────────────────────────

@manager_bp.route('/submissions')
@login_required
@manager_required
def submissions():
    intern_ids  = _my_intern_ids()
    status_f    = request.args.get('status', 'pending')
    query = Submission.query.filter(Submission.user_id.in_(intern_ids)) if intern_ids else Submission.query.filter_by(id=None)
    if status_f:
        query = query.filter_by(status=status_f)
    subs = query.order_by(Submission.created_at.desc()).all()
    return render_template('manager/submissions.html', submissions=subs, status_filter=status_f)


@manager_bp.route('/submissions/<int:sub_id>/review', methods=['POST'])
@login_required
@manager_required
def review_submission(sub_id):
    sub = Submission.query.get_or_404(sub_id)
    if sub.user_id not in _my_intern_ids():
        flash('Access denied.', 'error')
        return redirect(url_for('manager.submissions'))

    action   = request.form.get('action')
    feedback = request.form.get('feedback', '').strip()

    if action == 'approve':
        sub.status      = 'approved'
        sub.feedback    = feedback
        sub.reviewed_by = current_user.id
        sub.reviewed_at = utcnow()
        task = sub.task
        if task:
            task.status       = 'completed'
            task.completed_at = utcnow()
            sub.user.credits += task.credits
        create_notification(sub.user_id, 'Submission Approved',
                            f'Your submission was approved! +{task.credits if task else 0} XP.',
                            notification_type='submission_reviewed',
                            link=url_for('tasks.view', task_id=sub.task_id))
        flash('Submission approved and credits awarded.', 'success')

    elif action == 'reject':
        sub.status      = 'rejected'
        sub.feedback    = feedback
        sub.reviewed_by = current_user.id
        sub.reviewed_at = utcnow()
        create_notification(sub.user_id, 'Submission Rejected',
                            f'Your submission was rejected. Feedback: {feedback[:100]}',
                            notification_type='submission_reviewed',
                            link=url_for('tasks.view', task_id=sub.task_id))
        flash('Submission rejected.', 'warning')

    db.session.commit()
    return redirect(url_for('manager.submissions'))


# ── GRANT EXTENSION (manager authority, no payment) ───────────────────────────

@manager_bp.route('/tasks/<int:task_id>/grant-extension', methods=['POST'])
@login_required
@manager_required
def grant_extension(task_id):
    task = Task.query.get_or_404(task_id)
    if task.intern_id not in _my_intern_ids():
        flash('Access denied.', 'error')
        return redirect(url_for('manager.interns'))

    days = request.form.get('days', 7, 0, type=int)
    reason = request.form.get('reason', '').strip()
    base = task.due_date if (task.due_date and task.due_date > utcnow()) else utcnow()
    task.due_date = base + timedelta(days=days)
    if task.status == 'overdue':
        task.status = 'in_progress'
    db.session.commit()

    create_notification(task.intern_id, 'Deadline Extended by Manager',
                        f'Your manager granted a {days}-day extension for "{task.title}". New due: {task.due_date.strftime("%B %d, %Y")}.',
                        notification_type='task_assigned',
                        link=url_for('tasks.view', task_id=task_id))
    log_activity(current_user.id, 'grant_extension',
                 f'Granted {days}d extension on task {task_id} to intern {task.intern_id}. Reason: {reason}')
    flash(f'Extension of {days} days granted.', 'success')
    return redirect(url_for('manager.intern_detail', intern_id=task.intern_id))


# ── ASSIGN TASK ────────────────────────────────────────────────────────────────

@manager_bp.route('/tasks/assign', methods=['GET', 'POST'])
@login_required
@manager_required
def assign_task():
    intern_ids = _my_intern_ids()
    interns    = User.query.filter(User.id.in_(intern_ids)).all() if intern_ids else []

    if request.method == 'POST':
        title       = request.form.get('title', '').strip()
        description = request.form.get('description', '').strip()
        intern_id   = request.form.get('intern_id', 0, 0, type=int)
        credits     = request.form.get('credits', 10, 0, type=int)
        priority    = request.form.get('priority', 'normal')
        due_str     = request.form.get('due_date', '')
        needs_approval = True  # always goes to PO first

        if not title or intern_id not in intern_ids:
            flash('Title and a valid intern are required.', 'error')
            return render_template('manager/assign_task.html', interns=interns)

        due_date = None
        if due_str:
            try:
                due_date = datetime.fromisoformat(due_str).replace(tzinfo=timezone.utc)
            except ValueError:
                pass

        # Create task in draft state, pending PO approval
        task = Task(
            title=title, description=description, intern_id=intern_id,
            assigned_by=current_user.id, credits=credits, priority=priority,
            due_date=due_date, status='pending',
        )
        db.session.add(task)
        db.session.flush()

        # Create approval request for PO
        ar = ApprovalRequest(
            request_type='task_creation',
            requester_id=current_user.id,
            target_user_id=intern_id,
            reference_id=task.id,
            reference_type='task',
            title=f'New Task: {title}',
            description=description,
            status='pending',
        )
        ar.set_data({'task_id': task.id, 'intern_id': intern_id,
                     'credits': credits, 'priority': priority})
        db.session.add(ar)

        # Notify all product owners
        for po in User.query.filter_by(role='product_owner', is_active=True).all():
            create_notification(po.id, f'Task Approval Needed: {title}',
                                f'Manager {current_user.full_name} created a task needing your approval.',
                                notification_type='info',
                                link=url_for('product_owner.approvals'))
        db.session.commit()

        flash(f'Task created and sent to Product Owner for approval.', 'success')
        return redirect(url_for('manager.dashboard'))

    return render_template('manager/assign_task.html', interns=interns)


# ── RAISE SUSPENSION REQUEST ───────────────────────────────────────────────────

@manager_bp.route('/suspension/request', methods=['GET', 'POST'])
@login_required
@manager_required
def request_suspension():
    intern_ids = _my_intern_ids()
    interns    = User.query.filter(User.id.in_(intern_ids)).all() if intern_ids else []

    if request.method == 'POST':
        intern_id = request.form.get('intern_id', 0, 0, type=int)
        reason    = request.form.get('reason', '').strip()
        if intern_id not in intern_ids or not reason:
            flash('Select a valid intern and provide a reason.', 'error')
            return render_template('manager/request_suspension.html', interns=interns)

        intern = db.session.get(User, intern_id)
        ar = ApprovalRequest(
            request_type='suspension',
            requester_id=current_user.id,
            target_user_id=intern_id,
            title=f'Suspension Request: {intern.full_name}',
            description=reason,
            status='pending',
        )
        db.session.add(ar)

        for po in User.query.filter_by(role='product_owner', is_active=True).all():
            create_notification(po.id, f'Suspension Request: {intern.full_name}',
                                f'Manager {current_user.full_name} raised a suspension request.',
                                notification_type='info',
                                link=url_for('product_owner.approvals'))
        db.session.commit()
        flash('Suspension request submitted to Product Owner.', 'success')
        return redirect(url_for('manager.dashboard'))

    return render_template('manager/request_suspension.html', interns=interns)


# ── REVIEW LINKEDIN CLAIMS ─────────────────────────────────────────────────────

@manager_bp.route('/linkedin-claims')
@login_required
@manager_required
def linkedin_claims():
    intern_ids = _my_intern_ids()
    claims = LinkedInCreditClaim.query.filter(
        LinkedInCreditClaim.user_id.in_(intern_ids)
    ).order_by(LinkedInCreditClaim.created_at.desc()).all() if intern_ids else []
    return render_template('manager/linkedin_claims.html', claims=claims)


@manager_bp.route('/linkedin-claims/<int:claim_id>/review', methods=['POST'])
@login_required
@manager_required
def review_linkedin(claim_id):
    claim = LinkedInCreditClaim.query.get_or_404(claim_id)
    if claim.user_id not in _my_intern_ids():
        flash('Access denied.', 'error')
        return redirect(url_for('manager.linkedin_claims'))

    action   = request.form.get('action')
    feedback = request.form.get('feedback', '').strip()
    LINKEDIN_CREDITS = 3

    if action == 'approve' and claim.status == 'pending':
        claim.status          = 'approved'
        claim.credits_awarded = LINKEDIN_CREDITS
        claim.reviewed_by     = current_user.id
        claim.reviewed_at     = utcnow()
        claim.feedback        = feedback
        claim.user.credits   += LINKEDIN_CREDITS
        create_notification(claim.user_id, 'LinkedIn Credit Approved!',
                            f'Your LinkedIn post was verified. +{LINKEDIN_CREDITS} XP awarded!',
                            notification_type='credit_awarded',
                            link=url_for('contributions.index'))
        flash(f'{LINKEDIN_CREDITS} credits awarded.', 'success')

    elif action == 'reject':
        claim.status      = 'rejected'
        claim.reviewed_by = current_user.id
        claim.reviewed_at = utcnow()
        claim.feedback    = feedback
        create_notification(claim.user_id, 'LinkedIn Claim Rejected',
                            f'Your LinkedIn post claim was rejected. {feedback[:100]}',
                            notification_type='info',
                            link=url_for('contributions.index'))
        flash('Claim rejected.', 'warning')

    db.session.commit()
    return redirect(url_for('manager.linkedin_claims'))
