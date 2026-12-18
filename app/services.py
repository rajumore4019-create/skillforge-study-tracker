from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from app import db
from app.models import (
    QuizAttempt,
    Skill,
    Task,
    TaskCompletionLog,
    Topic,
    User,
    UserAchievement,
    ensure_utc,
    format_duration,
    utcnow,
)

ACHIEVEMENT_CATALOG: list[tuple[str, str, str]] = [
    ("FIRST_TOPIC", "First Milestone", "Completed your first study task or topic"),
    ("FIRST_SKILL", "Skill Finisher", "Marked your first skill as Completed"),
    ("SESSIONS_10", "Consistent Scholar", "Recorded 10 completed study sessions"),
    ("STREAK_7", "7-Day Streak", "Learned actively for 7 consecutive days"),
    ("WEEKLY_GOAL", "Goal Crusher", "Hit 5x your daily goal in a single week"),
    ("FIRST_QUIZ", "Quiz Challenger", "Completed your first Knowledge Test"),
]


def start_task_session(task: Task, now: datetime | None = None) -> None:
    """Start an active learning timer on a task."""
    timestamp = ensure_utc(now) or utcnow()
    task.started_at = timestamp
    task.accumulated_seconds = 0
    task.is_paused = False
    task.status = "In Progress"


def pause_task_session(task: Task, now: datetime | None = None) -> int:
    """Pause an active timer cleanly without losing elapsed active seconds."""
    timestamp = ensure_utc(now) or utcnow()
    started = ensure_utc(task.started_at)
    if started is not None:
        chunk = max(0, int((timestamp - started).total_seconds()))
        task.accumulated_seconds = int(task.accumulated_seconds or 0) + chunk
    task.started_at = None
    task.is_paused = True
    return int(task.accumulated_seconds or 0)


def resume_task_session(task: Task, now: datetime | None = None) -> None:
    """Resume a paused learning session timer."""
    timestamp = ensure_utc(now) or utcnow()
    task.started_at = timestamp
    task.is_paused = False
    task.status = "In Progress"


def active_elapsed_seconds(task: Task, now: datetime | None = None) -> int | None:
    """Return total active seconds so far (excluding paused gaps), or None if no timer started."""
    accumulated = int(task.accumulated_seconds or 0)
    started = ensure_utc(task.started_at)
    if started is None and not task.is_paused:
        return None
    if started is None:
        return accumulated
    timestamp = ensure_utc(now) or utcnow()
    return accumulated + max(0, int((timestamp - started).total_seconds()))


def complete_or_reopen_task(
    task: Task, now: datetime | None = None
) -> tuple[str, TaskCompletionLog | None]:
    """Toggle task Completed/Pending, excluding paused time and preserving history."""
    timestamp = ensure_utc(now) or utcnow()

    if task.status != "Completed":
        started = ensure_utc(task.started_at)
        accumulated = int(task.accumulated_seconds or 0)
        duration_seconds: int | None = None

        if started is not None:
            active_chunk = max(0, int((timestamp - started).total_seconds()))
            duration_seconds = max(1, accumulated + active_chunk)
        elif task.is_paused and accumulated > 0:
            duration_seconds = accumulated

        task.status = "Completed"
        task.completed_at = timestamp
        task.duration_seconds = duration_seconds
        task.started_at = None
        task.accumulated_seconds = 0
        task.is_paused = False

        if task.topic is not None:
            task.topic.last_revised_at = timestamp

        log_entry = TaskCompletionLog(
            user_id=task.skill.owner_id,
            skill_id=task.skill_id,
            task_id=task.id,
            task_title=task.title,
            skill_name=task.skill.name,
            topic_name=task.topic.name if task.topic else None,
            started_at=started,
            completed_at=timestamp,
            duration_seconds=duration_seconds,
            is_reopened=False,
        )
        db.session.add(log_entry)
        return "completed", log_entry

    latest_log = (
        TaskCompletionLog.query.filter_by(task_id=task.id, is_reopened=False)
        .order_by(TaskCompletionLog.completed_at.desc(), TaskCompletionLog.id.desc())
        .first()
    )
    if latest_log is not None:
        latest_log.is_reopened = True

    task.status = "Pending"
    task.started_at = None
    task.accumulated_seconds = 0
    task.is_paused = False
    task.completed_at = None
    task.duration_seconds = None
    return "reopened", latest_log


def compute_learning_streak(completed_dates: set[date], ref_today: date) -> int:
    """Count consecutive days of verified learning completions up to today/yesterday."""
    if ref_today in completed_dates:
        cursor = ref_today
    elif (ref_today - timedelta(days=1)) in completed_dates:
        cursor = ref_today - timedelta(days=1)
    else:
        return 0

    streak = 0
    while cursor in completed_dates:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def evaluate_achievements(user: User, stats: dict[str, Any]) -> list[UserAchievement]:
    """Award only genuinely verified milestones; never award unverified badges."""
    existing = {a.code for a in UserAchievement.query.filter_by(user_id=user.id).all()}
    checks = {
        "FIRST_TOPIC": stats["topics_completed"] >= 1 or stats["total_sessions"] >= 1,
        "FIRST_SKILL": stats["completed_skills"] >= 1,
        "SESSIONS_10": stats["total_sessions"] >= 10,
        "STREAK_7": stats["learning_streak"] >= 7,
        "WEEKLY_GOAL": (
            stats["weekly_total_completed"] >= max(1, int(user.daily_goal_tasks or 2) * 5)
            or stats["weekly_minutes"] >= max(30, int(user.daily_goal_minutes or 60) * 5)
        ),
        "FIRST_QUIZ": stats["quiz_attempts_count"] >= 1,
    }

    newly_unlocked: list[UserAchievement] = []
    for code, title, desc in ACHIEVEMENT_CATALOG:
        if code not in existing and checks.get(code, False):
            ach = UserAchievement(
                user_id=user.id,
                code=code,
                title=title,
                description=desc,
            )
            db.session.add(ach)
            newly_unlocked.append(ach)

    if newly_unlocked:
        db.session.commit()

    return (
        UserAchievement.query.filter_by(user_id=user.id)
        .order_by(UserAchievement.unlocked_at.desc())
        .all()
    )


def build_dashboard_metrics(user_id: int, today: date | None = None) -> dict[str, Any]:
    """Compute real-time study dashboard metrics, streak, goals, weekly report, and charts."""
    ref_today = today or datetime.now(timezone.utc).date()
    user = db.session.get(User, user_id)

    skills = Skill.query.filter_by(owner_id=user_id).order_by(Skill.created_at.desc()).all()
    topics = Topic.query.join(Skill).filter(Skill.owner_id == user_id).all()
    topics_count = len(topics)
    topics_completed = sum(1 for tp in topics if tp.status == "Completed")
    completed_skills = sum(1 for s in skills if s.status == "Completed")

    tasks = (
        Task.query.join(Skill)
        .filter(Skill.owner_id == user_id)
        .order_by(Task.due_date.is_(None), Task.due_date.asc(), Task.created_at.desc())
        .all()
    )

    total_tasks = len(tasks)
    completed_tasks = sum(1 for t in tasks if t.status == "Completed")
    pending_list = [t for t in tasks if t.status != "Completed"]
    pending_tasks = len(pending_list)
    overdue_tasks = sum(1 for t in pending_list if t.due_date and t.due_date < ref_today)
    completion_pct = round((completed_tasks / total_tasks) * 100) if total_tasks > 0 else 0

    logs = (
        TaskCompletionLog.query.filter_by(user_id=user_id)
        .order_by(TaskCompletionLog.completed_at.desc(), TaskCompletionLog.id.desc())
        .all()
    )

    total_tracked_seconds = sum(
        int(log.duration_seconds) for log in logs if log.duration_seconds is not None
    )
    total_learning_hours = round(total_tracked_seconds / 3600, 1)

    day_map: dict[date, dict[str, int]] = {}
    for offset in range(6, -1, -1):
        day = ref_today - timedelta(days=offset)
        day_map[day] = {"completed": 0, "seconds": 0}

    completed_dates: set[date] = set()
    completed_today = 0
    tracked_seconds_today = 0
    for log in logs:
        completed_utc = ensure_utc(log.completed_at)
        if completed_utc is None:
            continue
        log_day = completed_utc.date()
        completed_dates.add(log_day)
        if log_day == ref_today:
            completed_today += 1
            if log.duration_seconds is not None:
                tracked_seconds_today += int(log.duration_seconds)
        if log_day in day_map:
            day_map[log_day]["completed"] += 1
            if log.duration_seconds is not None:
                day_map[log_day]["seconds"] += int(log.duration_seconds)

    learning_streak = compute_learning_streak(completed_dates, ref_today)

    goal_tasks = max(1, int(user.daily_goal_tasks if user else 2))
    goal_minutes = max(5, int(user.daily_goal_minutes if user else 60))
    tracked_minutes_today = round(tracked_seconds_today / 60)

    due_today_or_overdue = sum(
        1 for t in pending_list if t.due_date is not None and t.due_date <= ref_today
    )
    daily_task_goal_pct = min(100, round((completed_today / goal_tasks) * 100))
    daily_time_goal_pct = min(100, round((tracked_minutes_today / goal_minutes) * 100))

    max_weekly_completed = max((bucket["completed"] for bucket in day_map.values()), default=0)
    weekly_activity: list[dict[str, Any]] = []
    for day, bucket in day_map.items():
        bar_pct = (
            round((bucket["completed"] / max_weekly_completed) * 100)
            if max_weekly_completed > 0 and bucket["completed"] > 0
            else 0
        )
        weekly_activity.append(
            {
                "date_iso": day.isoformat(),
                "label": day.strftime("%a"),
                "date_short": day.strftime("%d %b"),
                "completed_count": bucket["completed"],
                "duration_label": (
                    format_duration(bucket["seconds"]) if bucket["seconds"] > 0 else "0m"
                ),
                "bar_pct": bar_pct,
                "is_today": day == ref_today,
            }
        )

    weekly_total_completed = sum(bucket["completed"] for bucket in day_map.values())
    weekly_seconds = sum(bucket["seconds"] for bucket in day_map.values())
    weekly_minutes = round(weekly_seconds / 60)
    active_days_this_week = sum(1 for b in day_map.values() if b["completed"] > 0)
    weekly_consistency_pct = round((active_days_this_week / 7) * 100)

    quiz_attempts_count = QuizAttempt.query.filter_by(user_id=user_id).count()

    achievements: list[UserAchievement] = []
    if user is not None:
        achievements = evaluate_achievements(
            user,
            {
                "topics_completed": topics_completed,
                "total_sessions": len(logs),
                "completed_skills": completed_skills,
                "learning_streak": learning_streak,
                "weekly_total_completed": weekly_total_completed,
                "weekly_minutes": weekly_minutes,
                "quiz_attempts_count": quiz_attempts_count,
            },
        )

    weekly_improvement = (
        "Complete one timed Focus session daily to build consistency."
        if active_days_this_week < 3
        else (
            "Try a Knowledge Test on your completed topics to confirm mastery."
            if quiz_attempts_count == 0
            else "Great consistency this week — tackle your next unlocked Smart Learning Path topic."
        )
    )

    upcoming_deadlines = [t for t in pending_list if t.due_date is not None][:5]

    return {
        "skills": skills,
        "total_skills": len(skills),
        "completed_skills": completed_skills,
        "total_topics": topics_count,
        "topics_completed": topics_completed,
        "total_tasks": total_tasks,
        "completed_tasks": completed_tasks,
        "pending_tasks": pending_tasks,
        "overdue_tasks": overdue_tasks,
        "completion_pct": completion_pct,
        "total_learning_hours": total_learning_hours,
        "total_learning_label": (
            format_duration(total_tracked_seconds) if total_tracked_seconds > 0 else "0m"
        ),
        "learning_streak": learning_streak,
        "goal_tasks": goal_tasks,
        "goal_minutes": goal_minutes,
        "completed_today": completed_today,
        "tracked_minutes_today": tracked_minutes_today,
        "daily_pct": daily_task_goal_pct,
        "daily_time_goal_pct": daily_time_goal_pct,
        "due_today_or_overdue": due_today_or_overdue,
        "tracked_today_label": (
            format_duration(tracked_seconds_today) if tracked_seconds_today > 0 else "Unavailable"
        ),
        "weekly_activity": weekly_activity,
        "weekly_total_completed": weekly_total_completed,
        "weekly_study_label": (
            format_duration(weekly_seconds) if weekly_seconds > 0 else "Unavailable"
        ),
        "weekly_consistency_pct": weekly_consistency_pct,
        "active_days_this_week": active_days_this_week,
        "weekly_improvement": weekly_improvement,
        "recent_completed": logs[:5],
        "upcoming_tasks": pending_list[:6],
        "upcoming_deadlines": upcoming_deadlines,
        "achievements": achievements,
        "achievement_catalog": ACHIEVEMENT_CATALOG,
    }
