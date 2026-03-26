"""Dashboard Routes."""
from flask import render_template, redirect, url_for, jsonify
from flask_login import login_required, current_user
from ..models import (db, User, Task, Course, CourseProgress, Submission,
                      Contribution, Certificate, Notification, QueueEntry,
                      Announcement, CourseAssignment, CourseGroup,
                      CourseGroupCompletion)
from . import dashboard_bp


@dashboard_bp.route('/')
def home():
    if current_user.is_authenticated:
        return redirect(current_user.dashboard_url())
    return redirect(url_for('auth.login'))


@dashboard_bp.route('/dashboard')
@login_required
def index():
    if current_user.is_admin():
        return redirect(url_for('admin.dashboard'))
    if current_user.role == 'manager':
        return redirect(url_for('manager.dashboard'))
    if current_user.role == 'product_owner':
        return redirect(url_for('product_owner.dashboard'))
    if current_user.role == 'sales_marketing':
        return redirect(url_for('sales.dashboard'))

    uid = current_user.id

    courses_completed = CourseProgress.query.filter_by(user_id=uid, completed=True).count()
    courses_total = Course.query.filter_by(is_published=True).count()
    tasks_total = Task.query.filter_by(intern_id=uid).count()
    tasks_completed = Task.query.filter_by(intern_id=uid, status='completed').count()
    tasks_pending = Task.query.filter_by(intern_id=uid, status='pending').count()

    stats = {
        'credits': current_user.credits,
        'courses_completed': courses_completed,
        'courses_total': courses_total,
        'tasks_total': tasks_total,
        'tasks_completed': tasks_completed,
        'tasks_pending': tasks_pending,
        'submissions_pending': Submission.query.filter_by(user_id=uid, status='pending').count(),
        'contributions_count': Contribution.query.filter_by(user_id=uid).count(),
        'has_certificate': Certificate.query.filter_by(user_id=uid, status='issued').first() is not None,
    }

    # In-progress courses for "Resume" action
    in_progress_courses = db.session.query(CourseProgress, Course).join(
        Course, CourseProgress.course_id == Course.id
    ).filter(
        CourseProgress.user_id == uid,
        CourseProgress.completed == False,
        CourseProgress.watch_percentage > 0
    ).order_by(CourseProgress.updated_at.desc()).limit(3).all()

    recent_tasks = Task.query.filter_by(intern_id=uid)\
        .order_by(Task.created_at.desc()).limit(5).all()

    next_task = Task.query.filter_by(intern_id=uid, status='pending')\
        .order_by(Task.due_date.asc().nullslast()).first()

    recent_notifications = Notification.query.filter_by(user_id=uid)\
        .order_by(Notification.created_at.desc()).limit(8).all()

    queue_entry = QueueEntry.query.filter_by(user_id=uid, status='waiting').first()

    # Leaderboard top 10
    leaderboard = User.query.filter_by(role='intern', is_active=True)\
        .order_by(User.credits.desc()).limit(10).all()

    user_rank = db.session.query(db.func.count(User.id)).filter(
        User.role == 'intern', User.is_active == True,
        User.credits > current_user.credits
    ).scalar() + 1

    announcements = Announcement.active_announcements()

    return render_template('dashboard/index.html',
                           stats=stats,
                           in_progress_courses=in_progress_courses,
                           recent_tasks=recent_tasks,
                           next_task=next_task,
                           recent_notifications=recent_notifications,
                           queue_entry=queue_entry,
                           leaderboard=leaderboard,
                           user_rank=user_rank,
                           announcements=announcements)


@dashboard_bp.route('/leaderboard')
@login_required
def leaderboard():
    all_interns = User.query.filter_by(role='intern', is_active=True)\
        .order_by(User.credits.desc()).all()
    user_rank = None
    for i, u in enumerate(all_interns):
        if u.id == current_user.id:
            user_rank = i + 1
            break
    return render_template('dashboard/leaderboard.html',
                           interns=all_interns, user_rank=user_rank)


@dashboard_bp.route('/credits')
@login_required
def credits_history():
    """XP history — every credit-earning event for the current user."""
    from ..models import (CourseProgress, Course, Task, Contribution,
                          CourseGroup, CourseGroupCompletion, Notification)

    uid = current_user.id
    events = []

    # 1. Course completions
    rows = (db.session.query(CourseProgress, Course)
            .join(Course, CourseProgress.course_id == Course.id)
            .filter(CourseProgress.user_id == uid, CourseProgress.completed == True,
                    CourseProgress.credits_awarded == True)
            .order_by(CourseProgress.completed_at.desc()).all())
    for cp, c in rows:
        events.append({
            'type':    'course',
            'icon':    'fa-graduation-cap',
            'color':   'blue',
            'title':   f'Course completed: {c.title}',
            'xp':      c.credits,
            'date':    cp.completed_at or cp.updated_at,
            'link':    f'/courses/{c.id}',
        })

    # 2. Task completions (credits awarded on submission approve)
    tasks = Task.query.filter_by(intern_id=uid, status='completed').all()
    for t in tasks:
        events.append({
            'type':  'task',
            'icon':  'fa-tasks',
            'color': 'green',
            'title': f'Task completed: {t.title}',
            'xp':    t.credits,
            'date':  t.completed_at or t.updated_at,
            'link':  f'/tasks/{t.id}',
        })

    # 3. Approved contributions
    contribs = Contribution.query.filter_by(user_id=uid, status='approved').filter(
        Contribution.credits_awarded > 0).all()
    for c in contribs:
        events.append({
            'type':  'contribution',
            'icon':  'fa-gift',
            'color': 'purple',
            'title': f'Contribution approved: {c.title}',
            'xp':    c.credits_awarded,
            'date':  c.reviewed_at or c.updated_at,
            'link':  '/contributions/',
        })

    # 4. Group completions (bonus XP)
    grp_rows = (db.session.query(CourseGroupCompletion, CourseGroup)
                .join(CourseGroup, CourseGroupCompletion.group_id == CourseGroup.id)
                .filter(CourseGroupCompletion.user_id == uid,
                        CourseGroupCompletion.credits_awarded > 0)
                .order_by(CourseGroupCompletion.completed_at.desc()).all())
    for gc, g in grp_rows:
        events.append({
            'type':  'group',
            'icon':  'fa-layer-group',
            'color': 'indigo',
            'title': f'Learning path completed: {g.title}',
            'xp':    gc.credits_awarded,
            'date':  gc.completed_at,
            'link':  f'/courses/groups/{g.id}',
        })

    # 5. Admin credit adjustments (from notifications)
    adj_notifs = Notification.query.filter_by(
        user_id=uid, notification_type='credit_awarded').order_by(
        Notification.created_at.desc()).all()
    # We'll use these for display below if no direct record exists

    # Sort all events by date descending
    events.sort(key=lambda e: e['date'] if e['date'] else __import__('datetime').datetime.min.replace(
        tzinfo=__import__('datetime').timezone.utc), reverse=True)

    total_xp = current_user.credits

    return render_template('dashboard/credits_history.html',
                           events=events,
                           total_xp=total_xp,
                           adj_notifs=adj_notifs)
