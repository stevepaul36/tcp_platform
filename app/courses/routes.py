"""Course Routes."""
from flask import render_template, request, jsonify, flash, redirect, url_for
from flask_login import login_required, current_user
from ..models import (db, Course, CourseProgress, CourseAssignment,
                      CourseGroup, CourseGroupItem, CourseGroupCompletion,
                      create_notification)
from . import courses_bp


# ── INDEX ─────────────────────────────────────────────────────────────────────

@courses_bp.route('/')
@login_required
def index():
    category   = request.args.get('category', '')
    difficulty = request.args.get('difficulty', '')
    query = Course.query.filter_by(status='published', is_published=True)
    if category:
        query = query.filter_by(category=category)
    if difficulty:
        query = query.filter_by(difficulty=difficulty)
    courses    = query.order_by(Course.order, Course.created_at.desc()).all()
    categories = [c[0] for c in db.session.query(Course.category).distinct().all()]

    progress_map = {}
    assigned_ids = set()
    if current_user.is_authenticated:
        for p in CourseProgress.query.filter_by(user_id=current_user.id).all():
            progress_map[p.course_id] = p
        if not current_user.is_admin():
            assigned_ids = {a.course_id for a in CourseAssignment.query.filter_by(intern_id=current_user.id).all()}

    return render_template('courses/index.html', courses=courses, categories=categories,
                           progress_map=progress_map, assigned_ids=assigned_ids,
                           current_category=category, current_difficulty=difficulty)


# ── VIEW (standalone) ─────────────────────────────────────────────────────────

@courses_bp.route('/<int:course_id>')
@login_required
def view(course_id):
    course   = Course.query.get_or_404(course_id)
    progress = CourseProgress.query.filter_by(user_id=current_user.id, course_id=course_id).first()
    return render_template('courses/view.html', course=course, progress=progress)


# ── UPDATE PROGRESS (AJAX) ────────────────────────────────────────────────────

@courses_bp.route('/<int:course_id>/progress', methods=['POST'])
@login_required
def update_progress(course_id):
    """AJAX / sendBeacon endpoint — updates watch %, awards credits, checks group completion."""
    course = Course.query.get_or_404(course_id)

    data = request.get_json(silent=True) or {}
    try:
        percentage = min(max(float(data.get('percentage', 0)), 0), 100)
    except (TypeError, ValueError):
        percentage = 0

    # Snap near-100% to 100 (players never fire exactly 100)
    if percentage >= 95:
        percentage = 100.0

    progress = CourseProgress.query.filter_by(user_id=current_user.id, course_id=course_id).first()
    if not progress:
        progress = CourseProgress(user_id=current_user.id, course_id=course_id)
        db.session.add(progress)
        db.session.flush()

    # Never decrease stored progress
    progress.watch_percentage = max(progress.watch_percentage, percentage)

    course_just_completed = False
    from ..models import PlatformSettings
    threshold = PlatformSettings.get_int('course_completion_threshold', 90)

    if percentage >= threshold and not progress.completed:
        from datetime import datetime, timezone
        progress.completed    = True
        progress.completed_at = datetime.now(timezone.utc)

        if not progress.credits_awarded:
            current_user.credits   += course.credits
            progress.credits_awarded = True
            course_just_completed    = True
            create_notification(
                current_user.id,
                f'Course Completed: {course.title}',
                f'You earned {course.credits} XP for completing "{course.title}"!',
                notification_type='credit_awarded',
                link=url_for('courses.view', course_id=course_id)
            )

    db.session.commit()

    # ── Check if this course's completion finishes any CourseGroup ──
    group_completed_info = None
    if course_just_completed:
        group_completed_info = _check_group_completion(course_id)

    return jsonify({
        'success':           True,
        'percentage':        progress.watch_percentage,
        'completed':         progress.completed,
        'credits_awarded':   progress.credits_awarded,
        'group_completed':   group_completed_info,
    })


def _check_group_completion(course_id):
    """After completing course_id, check every group it belongs to for full completion."""
    items = CourseGroupItem.query.filter_by(course_id=course_id).all()
    result = None
    for item in items:
        group = item.group
        if not group or not group.is_published:
            continue
        # Already awarded?
        existing = CourseGroupCompletion.query.filter_by(
            user_id=current_user.id, group_id=group.id).first()
        if existing:
            continue
        # Are ALL courses in the group completed?
        completed, total, pct = group.progress_for(current_user.id)
        if pct < 100:
            continue
        # Full group completion!
        bonus = group.credits or 0
        if bonus > 0:
            current_user.credits += bonus
        comp = CourseGroupCompletion(
            user_id=current_user.id,
            group_id=group.id,
            credits_awarded=bonus,
        )
        db.session.add(comp)
        db.session.commit()
        create_notification(
            current_user.id,
            f'🎓 Learning Path Completed: {group.title}',
            f'You finished all {total} modules! You earned {bonus} bonus XP.',
            notification_type='credit_awarded',
            link=url_for('courses.view_group', group_id=group.id)
        )
        result = {'group_id': group.id, 'group_title': group.title, 'bonus_credits': bonus}
    return result


# ── COURSE GROUPS LIST ─────────────────────────────────────────────────────────

@courses_bp.route('/groups')
@login_required
def groups():
    grps = CourseGroup.query.filter_by(is_published=True).order_by(
        CourseGroup.order, CourseGroup.created_at.desc()).all()
    group_progress = {}
    group_completions = {c.group_id for c in
                         CourseGroupCompletion.query.filter_by(user_id=current_user.id).all()}
    for g in grps:
        completed, total, pct = g.progress_for(current_user.id)
        group_progress[g.id] = {'completed': completed, 'total': total, 'pct': pct,
                                 'fully_done': g.id in group_completions}
    return render_template('courses/groups.html', groups=grps, group_progress=group_progress)


# ── COURSE GROUP PLAYER (Udemy-style) ─────────────────────────────────────────

@courses_bp.route('/groups/<int:group_id>')
@login_required
def view_group(group_id):
    """Udemy-style group player: sidebar + video panel."""
    group = CourseGroup.query.get_or_404(group_id)
    if not group.is_published and not current_user.is_admin():
        flash('This learning path is not available.', 'warning')
        return redirect(url_for('courses.groups'))

    courses_in_group = group.courses
    if not courses_in_group:
        flash('This learning path has no modules yet.', 'info')
        return redirect(url_for('courses.groups'))

    # Build progress map
    ids = [c.id for c in courses_in_group]
    progress_map = {}
    for p in CourseProgress.query.filter(
            CourseProgress.user_id == current_user.id,
            CourseProgress.course_id.in_(ids)).all():
        progress_map[p.course_id] = p

    # Active module: ?module=<id>  OR first incomplete  OR first
    active_id = request.args.get('module', type=int)
    if active_id and active_id in ids:
        active_course = next(c for c in courses_in_group if c.id == active_id)
    else:
        # Auto-select: first incomplete, else last
        active_course = next(
            (c for c in courses_in_group
             if not (progress_map.get(c.id) and progress_map[c.id].completed)),
            courses_in_group[-1]
        )

    active_progress = progress_map.get(active_course.id)
    completed, total, pct = group.progress_for(current_user.id)
    group_completion = CourseGroupCompletion.query.filter_by(
        user_id=current_user.id, group_id=group.id).first()

    # Next/prev module
    active_idx = courses_in_group.index(active_course)
    prev_course = courses_in_group[active_idx - 1] if active_idx > 0 else None
    next_course  = courses_in_group[active_idx + 1] if active_idx < len(courses_in_group) - 1 else None

    return render_template('courses/group_player.html',
                           group=group,
                           courses=courses_in_group,
                           progress_map=progress_map,
                           active_course=active_course,
                           active_progress=active_progress,
                           active_idx=active_idx,
                           prev_course=prev_course,
                           next_course=next_course,
                           completed=completed,
                           total=total,
                           pct=pct,
                           group_completion=group_completion)
