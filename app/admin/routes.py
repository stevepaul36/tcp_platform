"""Admin Routes - Full administration panel."""
import json
import logging
from datetime import datetime, timezone, timedelta
from functools import wraps
from flask import render_template, request, flash, redirect, url_for, current_app, jsonify
from flask_login import login_required, current_user

logger = logging.getLogger('tcp.admin')
from ..models import (db, User, Course, CourseProgress, Task, Submission,
                      Contribution, Message, Ticket, TicketReply, Certificate,
                      QueueEntry, Notification, ActivityLog, PlatformSettings,
                      CourseAssignment, Payment, CourseGroup, CourseGroupItem,
                      CourseGroupCompletion, ApprovalRequest, MonthlyReport,
                      ManagerInternAssignment, LinkedInCreditClaim,
                      create_notification, log_activity, utcnow)
from ..utils.llm_service import (generate_task_from_use_case, generate_course_from_url,
                                  suggest_courses_for_task, check_duplicate_course,
                                  analyze_urls_and_generate_course_group)
from . import admin_bp


def admin_required(f):
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if not current_user.is_admin():
            flash('Admin access required.', 'error')
            return redirect(url_for('dashboard.index'))
        return f(*args, **kwargs)
    return decorated


def super_admin_required(f):
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if not current_user.is_super_admin():
            flash('Super Admin access required.', 'error')
            return redirect(url_for('admin.dashboard'))
        return f(*args, **kwargs)
    return decorated


# ──────────────────────────────────────────
# DASHBOARD
# ──────────────────────────────────────────
@admin_bp.route('/')
@admin_required
def dashboard():
    # Batch role counts - single query instead of 6 separate
    from sqlalchemy import func
    _rc = dict(db.session.query(User.role, func.count(User.id)).group_by(User.role).all())
    stats = {
        'total_interns':         _rc.get('intern', 0),
        'active_interns':        User.query.filter_by(role='intern', is_active=True).count(),
        'total_managers':        _rc.get('manager', 0),
        'total_product_owners':  _rc.get('product_owner', 0),
        'total_sales':           _rc.get('sales_marketing', 0),
        'total_courses':         Course.query.count(),
        'total_tasks':           Task.query.count(),
        'pending_submissions':   Submission.query.filter_by(status='pending').count(),
        'pending_contributions': Contribution.query.filter_by(status='pending').count(),
        'open_tickets':          Ticket.query.filter(Ticket.status.in_(['open', 'in_progress'])).count(),
        'pending_certificates':  Certificate.query.filter_by(status='pending').count(),
        'pending_approvals':     ApprovalRequest.query.filter_by(status='pending').count(),
        'queue_standard':        QueueEntry.query.filter_by(queue_type='standard', status='waiting').count(),
        'queue_priority':        QueueEntry.query.filter_by(queue_type='priority', status='waiting').count(),
        'admin_team_count':      _rc.get('admin', 0) + _rc.get('super_admin', 0),
        'pending_admin_requests': User.query.filter_by(admin_request_status='pending').count(),
        'suspended_users':       User.query.filter_by(suspended=True).count(),
    }
    recent_activity = ActivityLog.query.order_by(
        ActivityLog.created_at.desc()).limit(20).all()
    return render_template('admin/dashboard.html', stats=stats, recent_activity=recent_activity)


# ──────────────────────────────────────────
# INTERN MANAGEMENT
# ──────────────────────────────────────────
@admin_bp.route('/interns')
@admin_required
def interns():
    search    = request.args.get('search', '')
    role_f    = request.args.get('role', '')
    status_f  = request.args.get('status', '')

    query = User.query.filter(User.role != 'super_admin')
    if role_f:
        query = query.filter_by(role=role_f)
    else:
        # Default: exclude super_admin but show everyone else
        pass
    if status_f == 'active':
        query = query.filter_by(is_active=True)
    elif status_f == 'inactive':
        query = query.filter_by(is_active=False)
    elif status_f == 'suspended':
        query = query.filter_by(suspended=True)
    if search:
        query = query.filter(
            db.or_(
                User.first_name.ilike(f'%{search}%'),
                User.last_name.ilike(f'%{search}%'),
                User.email.ilike(f'%{search}%')
            )
        )
    interns = query.order_by(User.role, User.created_at.desc()).all()

    # Single grouped query for role counts instead of 5 separate queries
    from sqlalchemy import func
    _role_rows = db.session.query(User.role, func.count(User.id)).group_by(User.role).all()
    role_counts = {r: c for r, c in _role_rows}
    return render_template('admin/interns.html', interns=interns, search=search,
                           role_filter=role_f, status_filter=status_f,
                           role_counts=role_counts)


@admin_bp.route('/interns/<int:user_id>')
@admin_required
def intern_detail(user_id):
    user = User.query.get_or_404(user_id)
    tasks = Task.query.filter_by(intern_id=user_id).order_by(Task.created_at.desc()).all()
    submissions = Submission.query.filter_by(user_id=user_id).order_by(Submission.created_at.desc()).all()
    contributions = Contribution.query.filter_by(user_id=user_id).order_by(Contribution.created_at.desc()).all()
    courses_completed = CourseProgress.query.filter_by(user_id=user_id, completed=True).count()
    return render_template('admin/intern_detail.html', intern=user, tasks=tasks,
                           submissions=submissions, contributions=contributions,
                           courses_completed=courses_completed)


@admin_bp.route('/interns/<int:user_id>/toggle', methods=['POST'])
@super_admin_required
def toggle_intern(user_id):
    """Deactivate/activate a user — super_admin only."""
    user = User.query.get_or_404(user_id)
    if user.is_super_admin() and user.id != current_user.id:
        flash('Cannot deactivate another super admin.', 'error')
        return redirect(url_for('admin.interns'))
    user.is_active = not user.is_active
    db.session.commit()
    status = 'activated' if user.is_active else 'deactivated'
    log_activity(current_user.id, 'toggle_user', f'{user.full_name} {status}')
    flash(f'User {user.full_name} has been {status}.', 'success')
    return redirect(url_for('admin.interns'))


@admin_bp.route('/interns/<int:user_id>/verify-email', methods=['POST'])
@admin_required
def verify_email(user_id):
    """Manually verify a user's email — admin only."""
    user = User.query.get_or_404(user_id)
    if user.email_verified:
        flash(f'{user.full_name} email is already verified.', 'info')
    else:
        user.email_verified = True
        db.session.commit()
        log_activity(current_user.id, 'verify_email', f'Manually verified {user.full_name} ({user.email})')
        flash(f'Email verified for {user.full_name}.', 'success')
    return redirect(url_for('admin.intern_detail', user_id=user_id))


@admin_bp.route('/interns/<int:user_id>/credits', methods=['POST'])
@admin_required
def adjust_credits(user_id):
    user = User.query.get_or_404(user_id)
    amount = request.form.get('amount', 0, type=int)
    reason = request.form.get('reason', '').strip()
    user.credits += amount
    db.session.commit()
    create_notification(user_id, 'Credits Updated',
                        f'Your credits have been adjusted by {amount}. Reason: {reason}',
                        notification_type='credit_awarded')
    log_activity(current_user.id, 'adjust_credits',
                 f'User {user_id}: {amount} credits. Reason: {reason}')
    flash(f'Credits adjusted by {amount} for {user.full_name}.', 'success')
    return redirect(url_for('admin.intern_detail', user_id=user_id))


# ──────────────────────────────────────────
# COURSE MANAGEMENT
# ──────────────────────────────────────────
@admin_bp.route('/courses')
@admin_required
def courses():
    status_filter = request.args.get('status', '')
    query = Course.query
    if status_filter:
        query = query.filter_by(status=status_filter)
    all_courses = query.order_by(Course.order, Course.created_at.desc()).all()
    return render_template('admin/courses.html', courses=all_courses,
                           status_filter=status_filter)


@admin_bp.route('/courses/new', methods=['GET', 'POST'])
@admin_required
def create_course():
    """
    Create a course in DRAFT state, then submit an ApprovalRequest to the
    Product Manager. Course becomes Published only after PM approval.
    """
    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        description = request.form.get('description', '').strip()
        content_type = request.form.get('content_type', 'video')
        video_url = request.form.get('video_url', '').strip()
        text_content = request.form.get('text_content', '').strip()
        source_url = request.form.get('source_url', '').strip()
        llm_flag = request.form.get('llm_generated') == '1'

        if not title or not description:
            flash('Title and description are required.', 'error')
            return render_template('admin/course_form.html', course=None)
        if content_type in ('video', 'mixed') and not video_url and not source_url:
            flash('Please provide a video URL or source URL for video/mixed content.', 'error')
            return render_template('admin/course_form.html', course=None)

        course = Course(
            title=title,
            description=description,
            content_type=content_type,
            video_url=video_url,
            text_content=text_content,
            source_url=source_url,
            thumbnail_url=request.form.get('thumbnail_url', '').strip(),
            credits=request.form.get('credits', 10, type=int),
            duration_minutes=request.form.get('duration_minutes', 0, type=int),
            category=request.form.get('category', 'General').strip(),
            difficulty=request.form.get('difficulty', 'beginner'),
            status='pending_approval',
            is_published=False,
            llm_generated=llm_flag,
            llm_prompt_used=request.form.get('llm_prompt_used', ''),
            created_by=current_user.id
        )
        db.session.add(course)
        db.session.flush()  # get course.id

        # ── Super Admin: auto-publish (no approval needed) ──────────────────
        if current_user.is_super_admin():
            course.status = 'published'
            course.is_published = True
            db.session.commit()
            log_activity(current_user.id, 'create_course',
                         f'Auto-published by Super Admin: {course.title} (UID:{course.course_uid})')
            flash(f'Course "{course.title}" published immediately (Super Admin). UID: {course.course_uid}', 'success')
            return redirect(url_for('admin.courses'))

        # ── Regular Admin: submit for Product Manager approval ───────────────
        ar = ApprovalRequest(
            request_type='course_creation',
            requester_id=current_user.id,
            reference_id=course.id,
            reference_type='course',
            title=f'Course Draft: {course.title}',
            description=f'New course submitted for review. Content type: {content_type}. '
                        f'Category: {course.category}. Difficulty: {course.difficulty}.',
        )
        db.session.add(ar)
        db.session.commit()

        # Notify all product owners
        for pm in User.query.filter(User.role.in_(['product_owner', 'admin', 'super_admin'])).all():
            if pm.id != current_user.id:
                create_notification(
                    pm.id,
                    f'Course Approval Required: {course.title}',
                    f'{current_user.full_name} submitted a new course draft for approval.',
                    notification_type='info',
                    link=url_for('admin.approval_requests')
                )

        log_activity(current_user.id, 'create_course',
                     f'Draft submitted: {course.title} (UID:{course.course_uid})')
        flash(f'Course "{course.title}" submitted for approval (UID: {course.course_uid}).', 'success')
        return redirect(url_for('admin.courses'))

    return render_template('admin/course_form.html', course=None)


@admin_bp.route('/courses/<int:course_id>/edit', methods=['GET', 'POST'])
@admin_required
def edit_course(course_id):
    """Only admin/super_admin can edit courses."""
    course = Course.query.get_or_404(course_id)
    if request.method == 'POST':
        course.title = request.form.get('title', '').strip()
        course.description = request.form.get('description', '').strip()
        course.content_type = request.form.get('content_type', course.content_type)
        course.video_url = request.form.get('video_url', '').strip()
        course.text_content = request.form.get('text_content', '').strip()
        course.source_url = request.form.get('source_url', '').strip()
        course.thumbnail_url = request.form.get('thumbnail_url', '').strip()
        course.credits = request.form.get('credits', 10, type=int)
        course.duration_minutes = request.form.get('duration_minutes', 0, type=int)
        course.category = request.form.get('category', 'General').strip()
        course.difficulty = request.form.get('difficulty', 'beginner')
        db.session.commit()
        log_activity(current_user.id, 'edit_course', f'Edited: {course.title}')
        flash('Course updated.', 'success')
        return redirect(url_for('admin.courses'))
    return render_template('admin/course_form.html', course=course)


@admin_bp.route('/courses/<int:course_id>/request-delete', methods=['POST'])
@admin_required
def request_delete_course(course_id):
    """
    Soft-delete workflow:
    1. Admin submits a delete request → course status becomes delete_requested
    2. Admin approves in approval panel  → status becomes 'awaiting_super_admin'
    3. Super Admin gives final approval  → course is permanently deleted
    """
    course = Course.query.get_or_404(course_id)
    if course.status == 'delete_requested':
        flash('A deletion request already exists for this course.', 'warning')
        return redirect(url_for('admin.courses'))

    reason = request.form.get('reason', '').strip()
    course.status = 'delete_requested'
    course.is_published = False

    ar = ApprovalRequest(
        request_type='course_deletion',
        requester_id=current_user.id,
        reference_id=course.id,
        reference_type='course',
        title=f'Delete Course: {course.title}',
        description=f'Requesting permanent deletion of course "{course.title}" '
                    f'(UID: {course.course_uid}). Reason: {reason or "Not specified"}',
        reason=reason,
    )
    db.session.add(ar)
    db.session.commit()

    # Notify super admins
    for sa in User.query.filter_by(role='super_admin').all():
        create_notification(
            sa.id,
            f'Course Deletion Request: {course.title}',
            f'{current_user.full_name} requested deletion of "{course.title}".',
            notification_type='info',
            link=url_for('admin.approval_requests')
        )

    log_activity(current_user.id, 'request_delete_course',
                 f'Deletion requested: {course.title}')
    flash(f'Deletion request submitted for "{course.title}". Awaiting Admin + Super Admin approval.', 'info')
    return redirect(url_for('admin.courses'))


@admin_bp.route('/courses/<int:course_id>/delete', methods=['POST'])
@super_admin_required
def delete_course(course_id):
    """
    Permanent deletion — super_admin only, and only after a deletion
    approval request has been approved by BOTH admin and super_admin.
    """
    course = Course.query.get_or_404(course_id)

    # Verify a deletion approval exists and is approved
    ar = ApprovalRequest.query.filter_by(
        request_type='course_deletion',
        reference_id=course_id,
        status='approved'
    ).first()

    if not ar:
        flash('Permanent deletion requires an approved deletion request. '
              'Please go through the approval workflow first.', 'error')
        return redirect(url_for('admin.courses'))

    log_activity(current_user.id, 'delete_course',
                 f'Permanently deleted: {course.title} (UID:{course.course_uid})')
    db.session.delete(course)
    db.session.commit()
    flash(f'Course "{course.title}" permanently deleted.', 'success')
    return redirect(url_for('admin.courses'))


# ── LLM ENDPOINTS ─────────────────────────────────────────────────────────────

@admin_bp.route('/llm/generate-task', methods=['POST'])
@admin_required
def llm_generate_task():
    """AJAX: Generate structured task data from a use-case description."""
    data = request.get_json(silent=True) or {}
    use_case = data.get('use_case', '').strip()
    intern_name = data.get('intern_name', '')
    if not use_case:
        return jsonify({'error': 'use_case is required'}), 400
    result = generate_task_from_use_case(use_case, intern_name)
    if 'error' in result:
        return jsonify(result), 502
    return jsonify(result)


@admin_bp.route('/llm/generate-course', methods=['POST'])
@admin_required
def llm_generate_course():
    """AJAX: Analyze a course URL and return structured course data."""
    data = request.get_json(silent=True) or {}
    url = data.get('url', '').strip()
    if not url:
        return jsonify({'error': 'url is required'}), 400
    result = generate_course_from_url(url)
    if 'error' in result:
        return jsonify(result), 502
    return jsonify(result)


@admin_bp.route('/llm/suggest-courses', methods=['POST'])
@admin_required
def llm_suggest_courses():
    """AJAX: Suggest existing published courses relevant to a task description."""
    data = request.get_json(silent=True) or {}
    description = data.get('description', '').strip()
    if not description:
        return jsonify([])

    existing = [
        {'id': c.id, 'title': c.title,
         'category': c.category, 'description': c.description[:120]}
        for c in Course.query.filter_by(status='published').all()
    ]
    ids = suggest_courses_for_task(description, existing)
    matched = Course.query.filter(Course.id.in_(ids)).all() if ids else []
    return jsonify([
        {'id': c.id, 'title': c.title,
         'course_uid': c.course_uid, 'category': c.category}
        for c in matched
    ])


@admin_bp.route('/llm/check-duplicate', methods=['POST'])
@admin_required
def llm_check_duplicate():
    """AJAX: Check if a proposed course title/description duplicates an existing course."""
    data = request.get_json(silent=True) or {}
    title = data.get('title', '').strip()
    description = data.get('description', '').strip()
    if not title:
        return jsonify({'is_duplicate': False, 'similar_course_ids': [], 'reason': ''})

    existing = [
        {'id': c.id, 'title': c.title, 'description': c.description[:120]}
        for c in Course.query.filter(Course.status.in_(['draft', 'published', 'pending_approval'])).all()
    ]
    result = check_duplicate_course(title, description, existing)
    return jsonify(result)


# ──────────────────────────────────────────
# TASK MANAGEMENT
# ──────────────────────────────────────────
@admin_bp.route('/tasks')
@admin_required
def tasks():
    status = request.args.get('status', '')
    approval = request.args.get('approval', '')
    query = Task.query
    if status:
        query = query.filter_by(status=status)
    if approval:
        query = query.filter_by(approval_status=approval)
    all_tasks = query.order_by(Task.created_at.desc()).all()
    return render_template('admin/tasks.html', tasks=all_tasks,
                           current_status=status, current_approval=approval)


@admin_bp.route('/tasks/new', methods=['GET', 'POST'])
@admin_required
def create_task():
    """
    Task creation workflow:
    1. Admin fills form (optionally using LLM to auto-generate from a use case).
    2. Task is saved with approval_status='awaiting_approval'.
    3. An ApprovalRequest is created for Manager / Product Manager.
    4. Task becomes active (visible to intern) only once approved.
    """
    interns = User.query.filter_by(role='intern', is_active=True).all()
    published_courses = Course.query.filter_by(status='published').order_by(Course.title).all()

    if request.method == 'POST':
        intern_id = request.form.get('intern_id', type=int)
        title = request.form.get('title', '').strip()
        description = request.form.get('description', '').strip()
        priority = request.form.get('priority', 'normal')
        credits_val = request.form.get('credits', 10, type=int)
        course_id = request.form.get('course_id', type=int) or None
        llm_flag = request.form.get('llm_generated') == '1'
        due_date_str = request.form.get('due_date', '')

        if not title or not description or not intern_id:
            flash('Title, description and intern are required.', 'error')
            return render_template('admin/task_form.html', task=None,
                                   interns=interns, courses=published_courses)

        due_date = None
        if due_date_str:
            try:
                due_date = datetime.fromisoformat(due_date_str).replace(tzinfo=timezone.utc)
            except ValueError:
                pass

        # Create task in awaiting_approval state — NOT yet visible to intern
        task = Task(
            title=title,
            description=description,
            intern_id=intern_id,
            assigned_by=current_user.id,
            credits=credits_val,
            priority=priority,
            due_date=due_date,
            course_id=course_id,
            llm_generated=llm_flag,
            approval_status='awaiting_approval',
            status='pending',
        )
        db.session.add(task)
        db.session.flush()

        # Create approval request for Manager / Product Owner
        intern = db.session.get(User, intern_id)
        ar = ApprovalRequest(
            request_type='task_creation',
            requester_id=current_user.id,
            target_user_id=intern_id,
            reference_id=task.id,
            reference_type='task',
            title=f'Task Approval: {task.title}',
            description=(
                f'New task for {intern.full_name if intern else intern_id}. '
                f'Priority: {priority}. Credits: {credits_val}. '
                f'{"[LLM Generated] " if llm_flag else ""}'
                f'{description[:200]}'
            ),
        )
        db.session.add(ar)
        db.session.commit()

        # Notify managers and product owners
        reviewers = User.query.filter(
            User.role.in_(['manager', 'product_owner', 'admin', 'super_admin']),
            User.is_active == True
        ).all()
        for reviewer in reviewers:
            if reviewer.id != current_user.id:
                create_notification(
                    reviewer.id,
                    f'Task Approval Required: {task.title}',
                    f'{current_user.full_name} created a task for {intern.full_name if intern else "an intern"}. Approval needed.',
                    notification_type='info',
                    link=url_for('admin.approval_requests')
                )

        log_activity(current_user.id, 'create_task',
                     f'Task submitted for approval: {task.title}')
        flash(f'Task "{task.title}" submitted for Manager/PM approval. It will be activated once approved.', 'success')
        return redirect(url_for('admin.tasks'))

    return render_template('admin/task_form.html', task=None,
                           interns=interns, courses=published_courses)


# ──────────────────────────────────────────
# SUBMISSION REVIEW
# ──────────────────────────────────────────
@admin_bp.route('/submissions')
@admin_required
def submissions():
    status = request.args.get('status', 'pending')
    query = Submission.query
    if status:
        query = query.filter_by(status=status)
    all_subs = query.order_by(Submission.created_at.desc()).all()
    return render_template('admin/submissions.html', submissions=all_subs, current_status=status)


@admin_bp.route('/submissions/<int:sub_id>/review', methods=['POST'])
@admin_required
def review_submission(sub_id):
    sub = Submission.query.get_or_404(sub_id)
    action = request.form.get('action')  # approve or reject
    feedback = request.form.get('feedback', '').strip()

    sub.feedback = feedback
    sub.reviewed_by = current_user.id
    sub.reviewed_at = utcnow()

    if action == 'approve':
        sub.status = 'approved'
        task = sub.task
        task.status = 'completed'
        task.completed_at = utcnow()
        # Award credits
        user = db.session.get(User, sub.user_id)
        user.credits += task.credits
        create_notification(
            sub.user_id,
            f'Submission Approved: {task.title}',
            f'Your submission was approved! +{task.credits} credits.',
            notification_type='submission_reviewed',
            link=url_for('tasks.view', task_id=task.id)
        )
    elif action == 'reject':
        sub.status = 'rejected'
        create_notification(
            sub.user_id,
            f'Submission Needs Revision',
            f'Your submission requires changes. Feedback: {feedback[:100]}',
            notification_type='submission_reviewed',
            link=url_for('tasks.view', task_id=sub.task_id)
        )

    db.session.commit()
    flash(f'Submission {action}d.', 'success')
    return redirect(url_for('admin.submissions'))


# ──────────────────────────────────────────
# CONTRIBUTION REVIEW
# ──────────────────────────────────────────
@admin_bp.route('/contributions')
@admin_required
def contributions():
    status = request.args.get('status', 'pending')
    query = Contribution.query
    if status:
        query = query.filter_by(status=status)
    all_contribs = query.order_by(Contribution.created_at.desc()).all()
    return render_template('admin/contributions.html',
                           contributions=all_contribs, current_status=status)


@admin_bp.route('/contributions/<int:contrib_id>/review', methods=['POST'])
@admin_required
def review_contribution(contrib_id):
    contrib = Contribution.query.get_or_404(contrib_id)
    action = request.form.get('action')
    feedback = request.form.get('feedback', '').strip()
    credits = request.form.get('credits', 0, type=int)

    contrib.feedback = feedback
    contrib.reviewed_by = current_user.id
    contrib.reviewed_at = utcnow()

    if action == 'approve':
        contrib.status = 'approved'
        contrib.credits_awarded = credits
        user = db.session.get(User, contrib.user_id)
        user.credits += credits
        create_notification(
            contrib.user_id,
            f'Contribution Approved: {contrib.title}',
            f'Your contribution was approved! +{credits} credits.',
            notification_type='contribution_reviewed'
        )
    elif action == 'reject':
        contrib.status = 'rejected'
        create_notification(
            contrib.user_id,
            f'Contribution Not Approved',
            f'Feedback: {feedback[:100]}',
            notification_type='contribution_reviewed'
        )

    db.session.commit()
    flash(f'Contribution {action}d.', 'success')
    return redirect(url_for('admin.contributions'))


# ──────────────────────────────────────────
# MESSAGING (admin side)
# ──────────────────────────────────────────
@admin_bp.route('/messages')
@admin_required
def messages():
    return redirect(url_for('messages.index'))


# ──────────────────────────────────────────
# TICKET MANAGEMENT
# ──────────────────────────────────────────
@admin_bp.route('/tickets')
@admin_required
def tickets():
    status = request.args.get('status', '')
    query = Ticket.query
    if status:
        query = query.filter_by(status=status)
    all_tickets = query.order_by(Ticket.created_at.desc()).all()
    return render_template('admin/tickets.html', tickets=all_tickets, current_status=status)


@admin_bp.route('/tickets/<int:ticket_id>/status', methods=['POST'])
@admin_required
def update_ticket_status(ticket_id):
    ticket = Ticket.query.get_or_404(ticket_id)
    new_status = request.form.get('status')
    if new_status in ('open', 'in_progress', 'resolved', 'closed'):
        ticket.status = new_status
        if new_status == 'resolved':
            ticket.resolved_at = utcnow()
        db.session.commit()
        create_notification(
            ticket.user_id,
            f'Ticket #{ticket.id} Status: {new_status.replace("_", " ").title()}',
            f'Your support ticket "{ticket.subject}" status has been updated.',
            notification_type='ticket_update',
            link=url_for('tickets.view', ticket_id=ticket.id)
        )
    flash('Ticket status updated.', 'success')
    return redirect(url_for('tickets.view', ticket_id=ticket_id))


# ──────────────────────────────────────────
# CERTIFICATE PROCESSING
# ──────────────────────────────────────────
@admin_bp.route('/certificates')
@admin_required
def certificates():
    pending = Certificate.query.filter_by(status='pending')\
        .order_by(Certificate.created_at.asc()).all()
    issued = Certificate.query.filter_by(status='issued')\
        .order_by(Certificate.issued_at.desc()).limit(50).all()
    return render_template('admin/certificates.html',
                           pending=pending, issued=issued)


@admin_bp.route('/certificates/<int:cert_id>/issue', methods=['POST'])
@admin_required
def issue_certificate(cert_id):
    cert = Certificate.query.get_or_404(cert_id)
    cert.status = 'issued'
    cert.issued_at = utcnow()

    # Update queue entry
    queue = QueueEntry.query.filter_by(certificate_id=cert_id).first()
    if queue:
        queue.status = 'completed'

    db.session.commit()

    create_notification(
        cert.user_id,
        'Certificate Issued!',
        f'Your certificate {cert.certificate_number} has been issued. Download it now!',
        notification_type='certificate_issued',
        link=url_for('certificates.index')
    )

    flash(f'Certificate {cert.certificate_number} issued to {cert.user.full_name}.', 'success')
    return redirect(url_for('admin.certificates'))


# ──────────────────────────────────────────
# QUEUE MANAGEMENT
# ──────────────────────────────────────────
@admin_bp.route('/queue')
@admin_required
def queue():
    standard = QueueEntry.query.filter_by(queue_type='standard', status='waiting')\
        .order_by(QueueEntry.position).all()
    priority = QueueEntry.query.filter_by(queue_type='priority', status='waiting')\
        .order_by(QueueEntry.position).all()
    return render_template('admin/queue.html', standard=standard, priority=priority)


# ──────────────────────────────────────────
# SETTINGS (Dynamic, DB-backed)
# ──────────────────────────────────────────
@admin_bp.route('/settings', methods=['GET', 'POST'])
@super_admin_required
def settings():
    """Platform settings — super_admin only."""
    if request.method == 'POST':
        # Update each setting from form
        all_settings = PlatformSettings.query.all()
        for s in all_settings:
            new_val = request.form.get(f'setting_{s.key}', '').strip()
            if new_val != s.value:
                s.value = new_val
        db.session.commit()
        flash('Settings updated successfully.', 'success')
        return redirect(url_for('admin.settings'))

    all_settings = PlatformSettings.query.order_by(PlatformSettings.category, PlatformSettings.key).all()

    # Group by category
    grouped = {}
    for s in all_settings:
        cat = s.category or 'general'
        if cat not in grouped:
            grouped[cat] = []
        grouped[cat].append(s)

    return render_template('admin/settings.html', grouped_settings=grouped)


# ──────────────────────────────────────────
# COURSE ASSIGNMENT (assign courses to interns)
# ──────────────────────────────────────────
@admin_bp.route('/courses/assign', methods=['GET', 'POST'])
@admin_required
def assign_course():
    interns = User.query.filter_by(role='intern', is_active=True).all()
    courses = Course.query.filter_by(is_published=True).order_by(Course.title).all()

    if request.method == 'POST':
        course_id = request.form.get('course_id', type=int)
        intern_ids = request.form.getlist('intern_ids')
        is_mandatory = request.form.get('is_mandatory') == 'on'
        due_date_str = request.form.get('due_date', '')
        due_date = None
        if due_date_str:
            try:
                due_date = datetime.fromisoformat(due_date_str).replace(tzinfo=timezone.utc)
            except ValueError:
                pass

        if not course_id or not intern_ids:
            flash('Select a course and at least one intern.', 'error')
            return render_template('admin/assign_course.html', interns=interns, courses=courses)

        count = 0
        course = db.session.get(Course, course_id)
        for iid in intern_ids:
            iid = int(iid)
            existing = CourseAssignment.query.filter_by(course_id=course_id, intern_id=iid).first()
            if not existing:
                assignment = CourseAssignment(
                    course_id=course_id, intern_id=iid,
                    assigned_by=current_user.id, is_mandatory=is_mandatory,
                    due_date=due_date
                )
                db.session.add(assignment)
                create_notification(
                    iid,
                    f'Course Assigned: {course.title}',
                    f'You have been assigned the course "{course.title}".' +
                    (' This is mandatory.' if is_mandatory else ''),
                    notification_type='task_assigned',
                    link=url_for('courses.view', course_id=course_id)
                )
                count += 1

        db.session.commit()
        flash(f'Course assigned to {count} intern(s).', 'success')
        return redirect(url_for('admin.courses'))

    return render_template('admin/assign_course.html', interns=interns, courses=courses)


# ──────────────────────────────────────────
# ROLE MANAGEMENT (Super Admin only)
# ──────────────────────────────────────────
@admin_bp.route('/interns/<int:user_id>/role', methods=['POST'])
@admin_required
def change_role(user_id):
    user = User.query.get_or_404(user_id)
    new_role = request.form.get('role', 'intern')
    VALID_ROLES = ('intern', 'manager', 'product_owner', 'sales_marketing', 'admin', 'super_admin')

    # Hierarchy guard: Admin cannot touch Super Admin
    if not current_user.is_super_admin() and user.is_super_admin():
        flash('Admins cannot change the role of a Super Admin.', 'error')
        return redirect(url_for('admin.intern_detail', user_id=user_id))

    # Only Super Admin can promote to super_admin
    if new_role == 'super_admin' and not current_user.is_super_admin():
        flash('Only Super Admins can promote to Super Admin.', 'error')
        return redirect(url_for('admin.intern_detail', user_id=user_id))

    if new_role in VALID_ROLES:
        old_role = user.role
        user.role = new_role
        db.session.commit()
        log_activity(current_user.id, 'role_change',
                     f'Changed {user.email} from {old_role} to {new_role}')
        create_notification(user.id, 'Your Role Has Changed',
                            f'Your role has been updated to {user.role_label()}.',
                            notification_type='info', link='/')
        flash(f'{user.full_name} role changed to {new_role}.', 'success')
    return redirect(url_for('admin.intern_detail', user_id=user_id))


# ──────────────────────────────────────────
# ACTIVITY LOG
# ──────────────────────────────────────────
@admin_bp.route('/activity')
@super_admin_required
def activity():
    """Activity log — super_admin only."""
    logs = ActivityLog.query.order_by(ActivityLog.created_at.desc()).limit(200).all()
    return render_template('admin/activity.html', logs=logs)


# ──────────────────────────────────────────
# ADMIN ACCESS REQUESTS (Super Admin reviews)
# ──────────────────────────────────────────
@admin_bp.route('/admin-requests')
@super_admin_required
def admin_requests():
    """View pending admin access requests — super_admin only."""
    pending = User.query.filter_by(admin_request_status='pending')\
        .order_by(User.admin_requested_at.desc()).all()
    history = User.query.filter(
        User.admin_request_status.in_(['approved', 'rejected'])
    ).order_by(User.admin_requested_at.desc()).limit(30).all()
    return render_template('admin/admin_requests.html', pending=pending, history=history)


@admin_bp.route('/admin-requests/<int:user_id>/approve', methods=['POST'])
@super_admin_required
def approve_admin_request(user_id):
    """Approve an admin access request."""
    user = User.query.get_or_404(user_id)
    if user.admin_request_status != 'pending':
        flash('No pending request for this user.', 'warning')
        return redirect(url_for('admin.admin_requests'))

    user.role = 'admin'
    user.admin_request_status = 'approved'
    db.session.commit()

    create_notification(
        user.id,
        'Admin Access Granted!',
        'Your request for admin access has been approved. You now have admin privileges.',
        notification_type='welcome',
        link=url_for('admin.dashboard')
    )
    log_activity(current_user.id, 'approve_admin_request',
                 f'Approved admin access for {user.full_name} ({user.email})')
    flash(f'Admin access granted to {user.full_name}.', 'success')
    return redirect(url_for('admin.admin_requests'))


@admin_bp.route('/admin-requests/<int:user_id>/reject', methods=['POST'])
@super_admin_required
def reject_admin_request(user_id):
    """Reject an admin access request."""
    user = User.query.get_or_404(user_id)
    if user.admin_request_status != 'pending':
        flash('No pending request for this user.', 'warning')
        return redirect(url_for('admin.admin_requests'))

    reason = request.form.get('reason', '').strip()
    user.admin_request_status = 'rejected'
    db.session.commit()

    create_notification(
        user.id,
        'Admin Access Request Update',
        f'Your admin access request was not approved.{" Reason: " + reason if reason else ""}',
        notification_type='info'
    )
    log_activity(current_user.id, 'reject_admin_request',
                 f'Rejected admin access for {user.full_name}. Reason: {reason}')
    flash(f'Admin request from {user.full_name} rejected.', 'info')
    return redirect(url_for('admin.admin_requests'))


# ──────────────────────────────────────────
# ADMIN TEAM VIEW (manage other admins)
# ──────────────────────────────────────────
@admin_bp.route('/team')
@super_admin_required
def admin_team():
    """View all admins and super_admins — super_admin only."""
    admins = User.query.filter(User.role.in_(['admin', 'super_admin']))\
        .order_by(User.role.desc(), User.created_at).all()
    return render_template('admin/team.html', admins=admins)


@admin_bp.route('/team/<int:user_id>/demote', methods=['POST'])
@super_admin_required
def demote_admin(user_id):
    """Demote an admin back to intern — super_admin only."""
    user = User.query.get_or_404(user_id)
    if user.id == current_user.id:
        flash('Cannot demote yourself.', 'error')
        return redirect(url_for('admin.admin_team'))
    if user.is_super_admin():
        flash('Cannot demote another Super Admin.', 'error')
        return redirect(url_for('admin.admin_team'))

    user.role = 'intern'
    db.session.commit()
    create_notification(user.id, 'Role Updated',
                        'Your admin access has been revoked.',
                        notification_type='info')
    log_activity(current_user.id, 'demote_admin', f'Demoted {user.full_name} to intern')
    flash(f'{user.full_name} demoted to intern.', 'success')
    return redirect(url_for('admin.admin_team'))


@admin_bp.route('/users/<int:user_id>/terminate', methods=['POST'])
@admin_required
def terminate_user(user_id):
    """
    Terminate (deactivate + suspend) a user account.
    - Super Admin can terminate anyone except themselves.
    - Admin can terminate anyone EXCEPT Super Admins.
    """
    user = User.query.get_or_404(user_id)

    if not current_user.can_terminate(user):
        if user.id == current_user.id:
            flash('You cannot terminate your own account.', 'error')
        elif user.is_super_admin():
            flash('Admins cannot terminate a Super Admin account.', 'error')
        else:
            flash('You do not have permission to terminate this user.', 'error')
        return redirect(request.referrer or url_for('admin.dashboard'))

    reason = request.form.get('reason', '').strip()
    user.is_active = False
    user.suspended = True
    user.suspended_reason = reason or 'Account terminated by administrator.'
    db.session.commit()

    create_notification(
        user.id,
        'Account Terminated',
        f'Your account has been terminated. {reason}',
        notification_type='info'
    )
    log_activity(current_user.id, 'terminate_user',
                 f'Terminated {user.full_name} ({user.email}). Reason: {reason}')
    flash(f'{user.full_name}\'s account has been terminated.', 'success')
    return redirect(url_for('admin.admin_team') if user.is_admin() else url_for('admin.interns'))


# ─────────────────────────────────────────────────────────────
# COURSE GROUPS — admin management
# ─────────────────────────────────────────────────────────────
@admin_bp.route('/course-groups')
@admin_required
def course_groups():
    groups = CourseGroup.query.order_by(CourseGroup.order, CourseGroup.created_at.desc()).all()
    return render_template('admin/course_groups.html', groups=groups)


@admin_bp.route('/course-groups/analyze-urls', methods=['POST'])
@admin_required
def analyze_course_urls():
    """
    JSON endpoint: accept a list of URLs, scrape them, and return an AI-generated
    course-group plan (title, description, modules with content-type badges).
    """
    data = request.get_json(force=True, silent=True) or {}
    urls = [u.strip() for u in data.get('urls', []) if u.strip()]
    if not urls:
        return jsonify({'error': 'No URLs provided.'}), 400
    if len(urls) > 8:
        return jsonify({'error': 'Maximum 8 URLs per analysis.'}), 400

    plan = analyze_urls_and_generate_course_group(urls)
    if 'error' in plan and not plan.get('modules'):
        return jsonify({'error': plan['error']}), 500
    return jsonify(plan)


@admin_bp.route('/course-groups/create', methods=['GET', 'POST'])
@admin_required
def create_course_group():
    from ..models import TaskGroup, SubTask  # noqa
    all_courses = Course.query.filter_by(is_published=True).order_by(Course.title).all()
    all_groups  = CourseGroup.query.filter_by(parent_id=None).order_by(CourseGroup.title).all()

    if request.method == 'POST':
        title        = request.form.get('title', '').strip()
        description  = request.form.get('description', '').strip()
        order        = request.form.get('order', 0, type=int)
        is_published = request.form.get('is_published') == 'on'
        credits      = request.form.get('credits', 0, type=int)
        content_type = request.form.get('content_type', 'mixed')
        parent_id    = request.form.get('parent_id', None, type=int)
        course_ids   = request.form.getlist('course_ids')

        # Sub-group JSON payload from AI planner (optional)
        ai_plan_raw  = request.form.get('ai_plan_json', '').strip()

        if not title:
            flash('Title is required.', 'error')
            return render_template('admin/course_group_form.html',
                                   group=None, all_courses=all_courses, all_groups=all_groups)

        grp = CourseGroup(
            title=title, description=description, order=order,
            is_published=is_published, credits=credits,
            content_type=content_type,
            parent_id=parent_id if parent_id else None,
            ai_generated=bool(ai_plan_raw),
            created_by=current_user.id
        )
        db.session.add(grp)
        db.session.flush()

        # Manually selected courses
        for pos, cid in enumerate(course_ids):
            try:
                item = CourseGroupItem(group_id=grp.id, course_id=int(cid), position=pos)
                db.session.add(item)
            except (ValueError, TypeError):
                pass

        # If AI plan submitted, create sub-groups + stub courses automatically
        if ai_plan_raw:
            try:
                plan = json.loads(ai_plan_raw)
                for mod_idx, mod in enumerate(plan.get('modules', [])):
                    if mod.get('is_sub_group') and mod.get('sub_modules'):
                        # Create child CourseGroup
                        child_grp = CourseGroup(
                            title=mod.get('title', f'Module {mod_idx+1}'),
                            description=mod.get('description', ''),
                            order=mod_idx,
                            is_published=is_published,
                            credits=mod.get('credits', 0),
                            content_type=mod.get('content_type', 'mixed'),
                            source_url=mod.get('source_url', ''),
                            parent_id=grp.id,
                            ai_generated=True,
                            created_by=current_user.id
                        )
                        db.session.add(child_grp)
                        db.session.flush()
                        # Create stub courses for each sub-module
                        for sm_idx, sm in enumerate(mod.get('sub_modules', [])):
                            stub = Course(
                                title=sm.get('title', f'Sub-module {sm_idx+1}'),
                                description=sm.get('description', ''),
                                content_type=sm.get('content_type', 'text'),
                                source_url=sm.get('source_url', ''),
                                video_url=sm.get('source_url', '') if sm.get('content_type') == 'video' else '',
                                credits=sm.get('credits', 10),
                                status='published' if current_user.is_super_admin() else 'pending_approval',
                                is_published=current_user.is_super_admin(),
                                llm_generated=True,
                                created_by=current_user.id
                            )
                            db.session.add(stub)
                            db.session.flush()
                            db.session.add(CourseGroupItem(group_id=child_grp.id,
                                                           course_id=stub.id, position=sm_idx))
                    else:
                        # Flat module → stub course directly under parent group
                        stub = Course(
                            title=mod.get('title', f'Module {mod_idx+1}'),
                            description=mod.get('description', ''),
                            content_type=mod.get('content_type', 'text'),
                            source_url=mod.get('source_url', ''),
                            video_url=mod.get('source_url', '') if mod.get('content_type') == 'video' else '',
                            credits=mod.get('credits', 10),
                            status='published' if current_user.is_super_admin() else 'pending_approval',
                            is_published=current_user.is_super_admin(),
                            llm_generated=True,
                            created_by=current_user.id
                        )
                        db.session.add(stub)
                        db.session.flush()
                        db.session.add(CourseGroupItem(group_id=grp.id,
                                                       course_id=stub.id, position=mod_idx))
            except (json.JSONDecodeError, Exception) as exc:
                logger.warning('AI plan parse failed during course group create: %s', exc)

        db.session.commit()
        log_activity(current_user.id, 'create_course_group', f'Created group: {title}')
        flash(f'Course group "{title}" created successfully.', 'success')
        return redirect(url_for('admin.course_groups'))

    return render_template('admin/course_group_form.html',
                           group=None, all_courses=all_courses, all_groups=all_groups)


@admin_bp.route('/course-groups/<int:group_id>/edit', methods=['GET', 'POST'])
@admin_required
def edit_course_group(group_id):
    grp = CourseGroup.query.get_or_404(group_id)
    all_courses = Course.query.filter_by(is_published=True).order_by(Course.title).all()
    # Exclude self and descendants from parent choices to avoid cycles
    all_groups  = CourseGroup.query.filter(
        CourseGroup.parent_id == None,  # noqa
        CourseGroup.id != group_id
    ).order_by(CourseGroup.title).all()
    selected_ids = [item.course_id for item in grp.items.all()]

    if request.method == 'POST':
        grp.title        = request.form.get('title', '').strip()
        grp.description  = request.form.get('description', '').strip()
        grp.order        = request.form.get('order', 0, type=int)
        grp.is_published = request.form.get('is_published') == 'on'
        grp.credits      = request.form.get('credits', 0, type=int)
        grp.content_type = request.form.get('content_type', 'mixed')
        new_parent       = request.form.get('parent_id', None, type=int)
        grp.parent_id    = new_parent if new_parent else None
        course_ids       = request.form.getlist('course_ids')

        CourseGroupItem.query.filter_by(group_id=grp.id).delete()
        for pos, cid in enumerate(course_ids):
            try:
                db.session.add(CourseGroupItem(group_id=grp.id, course_id=int(cid), position=pos))
            except (ValueError, TypeError):
                pass

        db.session.commit()
        log_activity(current_user.id, 'edit_course_group', f'Edited group: {grp.title}')
        flash('Course group updated.', 'success')
        return redirect(url_for('admin.course_groups'))

    return render_template('admin/course_group_form.html', group=grp,
                           all_courses=all_courses, selected_ids=selected_ids,
                           all_groups=all_groups)


@admin_bp.route('/course-groups/<int:group_id>/delete', methods=['POST'])
@super_admin_required
def delete_course_group(group_id):
    grp = CourseGroup.query.get_or_404(group_id)
    db.session.delete(grp)
    db.session.commit()
    flash('Course group deleted.', 'success')
    return redirect(url_for('admin.course_groups'))


# ─────────────────────────────────────────────────────────────
# TASK GROUPS — admin management
# ─────────────────────────────────────────────────────────────
@admin_bp.route('/task-groups')
@admin_required
def task_groups():
    from ..models import TaskGroup
    groups = TaskGroup.query.order_by(TaskGroup.created_at.desc()).all()
    return render_template('admin/task_groups.html', groups=groups)


@admin_bp.route('/task-groups/create', methods=['GET', 'POST'])
@admin_required
def create_task_group():
    from ..models import TaskGroup, SubTask
    interns = User.query.filter_by(role='intern', is_active=True).order_by(User.first_name).all()
    if request.method == 'POST':
        title        = request.form.get('title', '').strip()
        description  = request.form.get('description', '').strip()
        intern_id    = request.form.get('intern_id', 0, type=int)
        credits      = request.form.get('credits', 0, type=int)
        priority     = request.form.get('priority', 'normal')
        due_date_str = request.form.get('due_date', '').strip()

        subtask_titles  = request.form.getlist('subtask_titles[]')
        subtask_descs   = request.form.getlist('subtask_descs[]')
        subtask_notes   = request.form.getlist('subtask_notes[]')
        subtask_credits = request.form.getlist('subtask_credits[]')

        due_date = None
        if due_date_str:
            try:
                due_date = datetime.strptime(due_date_str, '%Y-%m-%dT%H:%M').replace(tzinfo=timezone.utc)
            except ValueError:
                pass

        grp = TaskGroup(title=title, description=description, intern_id=intern_id,
                        assigned_by=current_user.id, credits=credits,
                        priority=priority, due_date=due_date)
        db.session.add(grp)
        db.session.flush()

        for pos, st_title in enumerate(subtask_titles):
            st_title = st_title.strip()
            if st_title:
                st_desc    = subtask_descs[pos].strip()    if pos < len(subtask_descs)   else ''
                st_notes   = subtask_notes[pos].strip()    if pos < len(subtask_notes)   else ''
                st_credits = int(subtask_credits[pos])     if pos < len(subtask_credits) and subtask_credits[pos].isdigit() else 0
                db.session.add(SubTask(
                    group_id=grp.id, title=st_title,
                    description=st_desc, notes=st_notes,
                    credits=st_credits, position=pos
                ))

        db.session.commit()

        create_notification(
            intern_id,
            f'New Task Group Assigned: {title}',
            f'You have been assigned a new task group with {len([t for t in subtask_titles if t.strip()])} subtasks.',
            notification_type='task_assigned',
            link=url_for('tasks.group_detail', group_id=grp.id)
        )
        log_activity(current_user.id, 'create_task_group', f'Created task group: {title}')
        flash(f'Task group "{title}" created and assigned.', 'success')
        return redirect(url_for('admin.task_groups'))

    return render_template('admin/task_group_form.html', group=None, interns=interns)


@admin_bp.route('/task-groups/<int:group_id>')
@admin_required
def view_task_group(group_id):
    from ..models import TaskGroup
    grp = TaskGroup.query.get_or_404(group_id)
    return render_template('admin/task_group_detail.html', group=grp, subtasks=grp.subtasks.all())


# ─────────────────────────────────────────────────────────────
# ANNOUNCEMENTS / NOTICE BOARD — admin management
# ─────────────────────────────────────────────────────────────
@admin_bp.route('/announcements')
@admin_required
def announcements():
    """List all announcements."""
    from ..models import Announcement
    all_ann = Announcement.query.order_by(
        Announcement.is_pinned.desc(), Announcement.created_at.desc()
    ).all()
    return render_template('admin/announcements.html', announcements=all_ann)


@admin_bp.route('/announcements/create', methods=['GET', 'POST'])
@admin_required
def create_announcement():
    """Create a new announcement."""
    from ..models import Announcement
    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        body = request.form.get('body', '').strip()
        priority = request.form.get('priority', 'normal')
        is_pinned = request.form.get('is_pinned') == 'on'
        is_published = request.form.get('is_published') == 'on'
        expires_str = request.form.get('expires_at', '').strip()

        if not title or not body:
            flash('Title and body are required.', 'error')
            return render_template('admin/announcement_form.html', ann=None)

        expires_at = None
        if expires_str:
            try:
                from datetime import datetime, timezone
                expires_at = datetime.fromisoformat(expires_str).replace(tzinfo=timezone.utc)
            except ValueError:
                pass

        ann = Announcement(
            title=title, body=body, priority=priority,
            is_pinned=is_pinned, is_published=is_published,
            published_by=current_user.id, expires_at=expires_at
        )
        db.session.add(ann)
        db.session.commit()
        log_activity(current_user.id, 'create_announcement', f'Created: {title}')
        flash('Announcement published.', 'success')
        return redirect(url_for('admin.announcements'))

    return render_template('admin/announcement_form.html', ann=None)


@admin_bp.route('/announcements/<int:ann_id>/edit', methods=['GET', 'POST'])
@admin_required
def edit_announcement(ann_id):
    """Edit existing announcement."""
    from ..models import Announcement
    ann = Announcement.query.get_or_404(ann_id)

    if request.method == 'POST':
        ann.title = request.form.get('title', '').strip()
        ann.body = request.form.get('body', '').strip()
        ann.priority = request.form.get('priority', 'normal')
        ann.is_pinned = request.form.get('is_pinned') == 'on'
        ann.is_published = request.form.get('is_published') == 'on'
        expires_str = request.form.get('expires_at', '').strip()
        if expires_str:
            try:
                from datetime import datetime, timezone
                ann.expires_at = datetime.fromisoformat(expires_str).replace(tzinfo=timezone.utc)
            except ValueError:
                pass
        else:
            ann.expires_at = None

        db.session.commit()
        flash('Announcement updated.', 'success')
        return redirect(url_for('admin.announcements'))

    return render_template('admin/announcement_form.html', ann=ann)


@admin_bp.route('/announcements/<int:ann_id>/delete', methods=['POST'])
@admin_required
def delete_announcement(ann_id):
    from ..models import Announcement
    ann = Announcement.query.get_or_404(ann_id)
    db.session.delete(ann)
    db.session.commit()
    flash('Announcement deleted.', 'success')
    return redirect(url_for('admin.announcements'))


# ──────────────────────────────────────────────
# PAYMENTS — admin view of all platform payments
# ──────────────────────────────────────────────
@admin_bp.route('/payments')
@admin_required
def payments():
    page = request.args.get('page', 1, type=int)
    payment_type = request.args.get('type', '')
    status_filter = request.args.get('status', '')

    query = Payment.query.join(User, Payment.user_id == User.id)
    if payment_type:
        query = query.filter(Payment.payment_type == payment_type)
    if status_filter:
        query = query.filter(Payment.status == status_filter)

    payments = query.order_by(Payment.created_at.desc()).paginate(page=page, per_page=30)

    # Summary stats
    from sqlalchemy import func
    total_revenue = db.session.query(func.sum(Payment.amount)).filter(
        Payment.status == 'completed',
        Payment.payment_type != 'refund'
    ).scalar() or 0
    total_refunds = db.session.query(func.sum(Payment.amount)).filter(
        Payment.status.in_(['refunded']),
    ).scalar() or 0
    total_count = Payment.query.count()

    return render_template('admin/payments.html',
                           payments=payments,
                           total_revenue=total_revenue,
                           total_refunds=total_refunds,
                           total_count=total_count,
                           current_type=payment_type,
                           current_status=status_filter)


@admin_bp.route('/payments/<int:payment_id>/refund', methods=['POST'])
@admin_required
def refund_payment(payment_id):
    payment = Payment.query.get_or_404(payment_id)

    if payment.status != 'completed':
        flash('Only completed payments can be refunded.', 'warning')
        return redirect(url_for('admin.payments'))

    # Mark original as refunded
    payment.status = 'refunded'

    # Create a refund record
    refund = Payment(
        user_id=payment.user_id,
        payment_type='refund',
        amount=payment.amount,
        status='completed',
        reference_id=payment.id,
        reference_type='refund',
        notes=f'Refund for payment #{payment.id}: {payment.label}',
        transaction_id=f'TCR-{__import__("secrets").token_hex(8).upper()}',
    )
    db.session.add(refund)
    db.session.commit()

    create_notification(
        payment.user_id,
        'Payment Refunded',
        f'Your payment of ${payment.amount:.2f} for "{payment.label}" has been refunded.',
        notification_type='credit_awarded',
        link='/contributions/payments',
    )

    flash(f'Refund of ${payment.amount:.2f} issued successfully.', 'success')
    return redirect(url_for('admin.payments'))


# ──────────────────────────────────────────────
# MONTHLY REPORTS — admin view
# ──────────────────────────────────────────────
@admin_bp.route('/reports')
@admin_required
def monthly_reports():
    reports = MonthlyReport.query.order_by(MonthlyReport.created_at.desc()).all()
    return render_template('admin/monthly_reports.html', reports=reports)


@admin_bp.route('/reports/<int:report_id>/acknowledge', methods=['POST'])
@admin_required
def acknowledge_report(report_id):
    report = MonthlyReport.query.get_or_404(report_id)
    report.status = 'acknowledged'
    db.session.commit()
    create_notification(report.author_id, 'Monthly Report Acknowledged',
                        f'Your report "{report.title}" has been acknowledged by admin.',
                        notification_type='info',
                        link=url_for('product_owner.reports'))
    flash('Report acknowledged.', 'success')
    return redirect(url_for('admin.monthly_reports'))


# ──────────────────────────────────────────────
# APPROVAL REQUESTS — admin/super_admin view
# ──────────────────────────────────────────────
@admin_bp.route('/approvals')
@admin_required
def approval_requests():
    type_f   = request.args.get('type', '')
    status_f = request.args.get('status', 'pending')
    query = ApprovalRequest.query
    if type_f:
        query = query.filter_by(request_type=type_f)
    if status_f:
        query = query.filter_by(status=status_f)
    reqs = query.order_by(ApprovalRequest.created_at.desc()).all()
    return render_template('admin/approval_requests.html',
                           requests=reqs,
                           type_filter=type_f,
                           status_filter=status_f,
                           type_labels=ApprovalRequest.TYPE_LABELS)


@admin_bp.route('/approvals/<int:req_id>/decide', methods=['POST'])
@admin_required
def decide_approval(req_id):
    """
    Unified approval decision handler supporting:
      - task_creation   → activates Task on approval
      - course_creation → publishes Course on approval
      - course_deletion → soft-delete pipeline (admin then super_admin)
      - promotion       → upgrades user role
      - all others      → generic notify
    """
    ar     = ApprovalRequest.query.get_or_404(req_id)
    action = request.form.get('action')
    reason = request.form.get('reason', '').strip()

    ar.reviewer_id = current_user.id
    ar.reviewed_at = utcnow()
    ar.reason      = reason

    if action == 'approve':
        ar.status = 'approved'

        # ── Task creation approval ─────────────────────────────────────────
        if ar.request_type == 'task_creation':
            task = db.session.get(Task, ar.reference_id)
            if task:
                task.approval_status = 'approved'
                # Notify the intern their task is now active
                create_notification(
                    task.intern_id,
                    f'New Task Assigned: {task.title}',
                    f'You have a new {task.priority} priority task ready to start.',
                    notification_type='task_assigned',
                    link=url_for('tasks.view', task_id=task.id)
                )
            create_notification(
                ar.requester_id, f'Task Creation Approved',
                f'Your task "{ar.title}" has been approved and is now active.',
                notification_type='info', link=url_for('admin.tasks')
            )

        # ── Course creation approval ───────────────────────────────────────
        elif ar.request_type == 'course_creation':
            course = db.session.get(Course, ar.reference_id)
            if course:
                course.status = 'published'
                course.is_published = True
                log_activity(current_user.id, 'approve_course',
                             f'Published: {course.title}')
            create_notification(
                ar.requester_id, f'Course Published: {ar.title}',
                f'Your course draft has been approved and is now published.',
                notification_type='info', link=url_for('admin.courses')
            )

        # ── Course deletion approval ───────────────────────────────────────
        elif ar.request_type == 'course_deletion':
            course = db.session.get(Course, ar.reference_id)
            if course:
                if current_user.is_super_admin():
                    # Super admin gives final approval → permanent delete
                    log_activity(current_user.id, 'delete_course',
                                 f'Permanently deleted after dual approval: {course.title}')
                    db.session.delete(course)
                    flash(f'Course permanently deleted after dual approval.', 'success')
                    db.session.commit()
                    return redirect(url_for('admin.courses'))
                else:
                    # Admin approved → escalate to super_admin
                    course.status = 'awaiting_super_admin_delete'
                    # Create a new escalated approval for super_admin
                    escalated = ApprovalRequest(
                        request_type='course_deletion',
                        requester_id=current_user.id,
                        reference_id=course.id,
                        reference_type='course',
                        title=f'[Super Admin Required] Delete: {course.title}',
                        description=f'Admin approved deletion. Super Admin final sign-off required.',
                        reason=reason,
                    )
                    db.session.add(escalated)
                    for sa in User.query.filter_by(role='super_admin').all():
                        create_notification(
                            sa.id,
                            f'Final Deletion Approval Needed: {course.title}',
                            f'Admin approved course deletion. Your sign-off is required.',
                            notification_type='info',
                            link=url_for('admin.approval_requests')
                        )
                    flash(f'Admin approval recorded. Escalated to Super Admin for final deletion.', 'info')
            create_notification(
                ar.requester_id, 'Course Deletion — Admin Approved',
                'Course deletion approved by Admin. Awaiting Super Admin.',
                notification_type='info', link=url_for('admin.courses')
            )

        # ── Role promotion approval ────────────────────────────────────────
        elif ar.request_type == 'promotion':
            data = ar.data
            user = db.session.get(User, ar.target_user_id)
            if user:
                user.role = data.get('new_role', user.role)
                create_notification(
                    user.id, 'Role Promoted!',
                    f'Congratulations! You are now a {user.role_label()}.',
                    notification_type='credit_awarded', link='/'
                )
            create_notification(
                ar.requester_id, f'{ar.type_label} Approved',
                'Promotion approved by admin.',
                notification_type='info', link='/'
            )

        # ── Generic approvals ─────────────────────────────────────────────
        else:
            create_notification(
                ar.requester_id, f'{ar.type_label} Approved',
                f'Your request has been approved.',
                notification_type='info', link='/'
            )

        flash(f'{ar.type_label} approved.', 'success')

    elif action == 'reject':
        ar.status = 'rejected'

        # Revert task/course status on rejection
        if ar.request_type == 'task_creation':
            task = db.session.get(Task, ar.reference_id)
            if task:
                task.approval_status = 'rejected'

        elif ar.request_type == 'course_creation':
            course = db.session.get(Course, ar.reference_id)
            if course:
                course.status = 'draft'

        elif ar.request_type == 'course_deletion':
            course = db.session.get(Course, ar.reference_id)
            if course and course.status in ('delete_requested', 'awaiting_super_admin_delete'):
                course.status = 'published' if course.is_published else 'draft'

        create_notification(
            ar.requester_id, f'{ar.type_label} Rejected',
            f'Your request was rejected. Reason: {reason[:150]}',
            notification_type='info', link='/'
        )
        flash(f'{ar.type_label} rejected.', 'warning')

    db.session.commit()
    return redirect(url_for('admin.approval_requests'))
