"""Task Routes."""
from flask import render_template, request, flash, redirect, url_for, jsonify
from flask_login import login_required, current_user
from ..models import db, Task, Submission, PlatformSettings, Payment, create_notification
from . import tasks_bp


@tasks_bp.route('/')
@login_required
def index():
    status = request.args.get('status', '')
    priority = request.args.get('priority', '')

    # Interns only see tasks that have been approved by Manager/PM
    query = Task.query.filter_by(intern_id=current_user.id)
    if not current_user.is_admin():
        query = query.filter_by(approval_status='approved')
    if status:
        query = query.filter_by(status=status)
    if priority:
        query = query.filter_by(priority=priority)

    tasks = query.order_by(Task.due_date.asc().nullslast(), Task.created_at.desc()).all()
    return render_template('tasks/index.html', tasks=tasks,
                           current_status=status, current_priority=priority)


@tasks_bp.route('/<int:task_id>')
@login_required
def view(task_id):
    task = Task.query.get_or_404(task_id)
    if task.intern_id != current_user.id and not current_user.is_admin():
        flash('Access denied.', 'error')
        return redirect(url_for('tasks.index'))

    submissions = Submission.query.filter_by(
        task_id=task_id, user_id=current_user.id
    ).order_by(Submission.created_at.desc()).all()

    return render_template('tasks/view.html', task=task, submissions=submissions, settings=PlatformSettings)


@tasks_bp.route('/<int:task_id>/submit', methods=['POST'])
@login_required
def submit(task_id):
    import re
    task = Task.query.get_or_404(task_id)
    if task.intern_id != current_user.id:
        flash('Access denied.', 'error')
        return redirect(url_for('tasks.index'))

    # Check profile verification
    require_profile = PlatformSettings.get('require_profile_for_submission', 'true') == 'true'
    if require_profile and not current_user.has_verified_profile():
        flash('Please add your GitHub profile URL before submitting work. Go to Profile to update.', 'warning')
        return redirect(url_for('auth.profile'))

    github_url = request.form.get('github_url', '').strip()
    notes = request.form.get('notes', '').strip()

    if not github_url:
        flash('GitHub URL is required.', 'error')
        return redirect(url_for('tasks.view', task_id=task_id))

    if not re.match(r'^https?://github\.com/.+', github_url):
        flash('Please provide a valid GitHub URL.', 'error')
        return redirect(url_for('tasks.view', task_id=task_id))

    # Check for existing pending submission
    existing = Submission.query.filter_by(
        task_id=task_id, user_id=current_user.id, status='pending').first()
    if existing:
        flash('You already have a pending submission for this task.', 'warning')
        return redirect(url_for('tasks.view', task_id=task_id))

    submission = Submission(
        user_id=current_user.id,
        task_id=task_id,
        github_url=github_url,
        notes=notes
    )
    db.session.add(submission)

    if task.status == 'pending':
        task.status = 'in_progress'

    db.session.commit()
    flash('Submission sent successfully!', 'success')
    return redirect(url_for('tasks.view', task_id=task_id))


# ─────────────────────────────────────────────────────────────
# TASK GROUPS  (roadmap-style grouped tasks with subtasks)
# ─────────────────────────────────────────────────────────────
@tasks_bp.route('/groups')
@login_required
def group_list():
    """List all task groups assigned to the current intern."""
    from ..models import TaskGroup
    groups = TaskGroup.query.filter_by(intern_id=current_user.id)\
        .order_by(TaskGroup.created_at.desc()).all()
    return render_template('tasks/group_list.html', groups=groups)


@tasks_bp.route('/groups/<int:group_id>')
@login_required
def group_detail(group_id):
    """Roadmap view: show all subtasks inside the group."""
    from ..models import TaskGroup
    grp = TaskGroup.query.get_or_404(group_id)
    if grp.intern_id != current_user.id and not current_user.is_admin():
        flash('Access denied.', 'error')
        return redirect(url_for('tasks.group_list'))
    subtasks = grp.subtasks.all()
    return render_template('tasks/group_detail.html', group=grp, subtasks=subtasks)


@tasks_bp.route('/groups/<int:group_id>/subtask/<int:subtask_id>/toggle', methods=['POST'])
@login_required
def toggle_subtask(group_id, subtask_id):
    """Mark a subtask as completed (or revert to pending)."""
    from ..models import TaskGroup, SubTask
    from datetime import datetime, timezone
    grp = TaskGroup.query.get_or_404(group_id)
    if grp.intern_id != current_user.id:
        return jsonify({'error': 'Access denied'}), 403

    sub = SubTask.query.get_or_404(subtask_id)
    if sub.group_id != group_id:
        return jsonify({'error': 'Not found'}), 404

    if sub.status == 'pending':
        sub.status = 'completed'
        sub.completed_at = datetime.now(timezone.utc)
    else:
        sub.status = 'pending'
        sub.completed_at = None

    db.session.commit()

    # Check if all subtasks are done → award credits once
    if grp.status == 'completed':
        # Award credits to intern if not already awarded
        from ..models import Notification
        already_notified = Notification.query.filter_by(
            user_id=current_user.id,
            notification_type='task_group_completed',
            link=url_for('tasks.group_detail', group_id=group_id)
        ).first()
        if not already_notified:
            current_user.credits += grp.credits
            from ..models import create_notification
            create_notification(
                current_user.id,
                f'Task Group Completed: {grp.title}',
                f'All subtasks done! You earned {grp.credits} credits.',
                notification_type='task_group_completed',
                link=url_for('tasks.group_detail', group_id=group_id)
            )
            db.session.commit()

    return jsonify({
        'status': sub.status,
        'group_progress': grp.progress_pct,
        'group_status': grp.status,
        'completed': grp.completed_subtasks,
        'total': grp.total_subtasks
    })


# ─────────────────────────────────────────────────────────────
# DEADLINE EXTENSION  (intern pays to extend a task due date)
# ─────────────────────────────────────────────────────────────
@tasks_bp.route('/<int:task_id>/extend-deadline', methods=['POST'])
@login_required
def extend_deadline(task_id):
    import secrets as _secrets
    from ..utils.payments import create_razorpay_order, verify_razorpay_signature
    task = Task.query.get_or_404(task_id)
    if task.intern_id != current_user.id:
        flash('Access denied.', 'error')
        return redirect(url_for('tasks.index'))
    if task.status == 'completed':
        flash('Cannot extend deadline for a completed task.', 'warning')
        return redirect(url_for('tasks.view', task_id=task_id))

    fee  = PlatformSettings.get_float('deadline_extension_fee', 5.00)
    days = PlatformSettings.get_int('deadline_extension_days', 7)

    # Step 1 — initiate: create Razorpay order and show checkout
    if request.form.get('action') == 'initiate':
        receipt  = f"ext_{task_id}_{_secrets.token_hex(4)}"
        order_id, key_id = create_razorpay_order(fee, receipt, {
            'task_id': str(task_id), 'type': 'deadline_extension'})
        if order_id is None:
            flash('Payment service unavailable. Please try again.', 'error')
            return redirect(url_for('tasks.view', task_id=task_id))
        return render_template('tasks/extension_checkout.html',
                               task=task, fee=fee, days=days,
                               order_id=order_id, key_id=key_id)

    # Step 2 — verify: Razorpay POSTs back here
    razorpay_order_id   = request.form.get('razorpay_order_id', '')
    razorpay_payment_id = request.form.get('razorpay_payment_id', '')
    razorpay_signature  = request.form.get('razorpay_signature', '')

    if not verify_razorpay_signature(razorpay_order_id, razorpay_payment_id, razorpay_signature):
        flash('Payment verification failed. Please contact support.', 'error')
        return redirect(url_for('tasks.view', task_id=task_id))

    from datetime import datetime, timezone, timedelta
    base       = task.due_date if (task.due_date and task.due_date > datetime.now(timezone.utc)) else datetime.now(timezone.utc)
    task.due_date = base + timedelta(days=days)
    if task.status == 'overdue':
        task.status = 'in_progress'

    payment = Payment(
        user_id=current_user.id, payment_type='deadline_extension',
        amount=fee, status='completed',
        reference_id=task_id, reference_type='task',
        notes=f'Deadline extended {days}d for: {task.title}',
        transaction_id=razorpay_payment_id,
    )
    db.session.add(payment)
    db.session.commit()

    create_notification(current_user.id, 'Deadline Extended',
                        f'Deadline for "{task.title}" extended by {days} days.',
                        notification_type='task_assigned',
                        link=url_for('tasks.view', task_id=task_id))

    flash(f'Payment successful! Deadline extended by {days} days — new due date: {task.due_date.strftime("%B %d, %Y")}.', 'success')
    return redirect(url_for('tasks.view', task_id=task_id))
