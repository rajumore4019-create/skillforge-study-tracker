from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from app import db
from app.models import (
    Skill,
    Task,
    TaskCompletionLog,
    Topic,
    ensure_utc,
    format_duration,
    utcnow,
)


def complete_or_reopen_task(task: Task, now: datetime | None = None) -> tuple[str, TaskCompletionLog | None]:
    """Toggle a task between Completed and Pending while preserving completion history."""
    timestamp = ensure_utc(now) or utcnow()

    if task.status != "Completed":
        started = ensure_utc(task.started_at)
        duration_seconds: int | None = None
        if started is not None:
            duration_seconds = max(1, int((timestamp - started).total_seconds()))

        task.status = "Completed"
        task.completed_at = timestamp
        task.duration_seconds = duration_seconds
        task.started_at = None

        log_entry = TaskCompletionLog(
            user_id=task.skill.owner_id,
            skill_id=task.skill_id,
            task_id=task.id,
            task_title=task.title,
            skill_name=task.skill.name,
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
    task.completed_at = None
    task.duration_seconds = None
    return "reopened", latest_log


def build_dashboard_metrics(user_id: int, today: date | None = None) -> dict[str, Any]:
    """Compute real-time study dashboard metrics and charts from database records."""
    ref_today = today or datetime.now(timezone.utc).date()

    skills = (
        Skill.query.filter_by(owner_id=user_id)
        .order_by(Skill.created_at.desc())
        .all()
    )
    topics_count = Topic.query.join(Skill).filter(Skill.owner_id == user_id).count()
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

    completed_today = 0
    tracked_seconds_today = 0
    for log in logs:
        completed_utc = ensure_utc(log.completed_at)
        if completed_utc is None:
            continue
        log_day = completed_utc.date()
        if log_day == ref_today:
            completed_today += 1
            if log.duration_seconds is not None:
                tracked_seconds_today += int(log.duration_seconds)
        if log_day in day_map:
            day_map[log_day]["completed"] += 1
            if log.duration_seconds is not None:
                day_map[log_day]["seconds"] += int(log.duration_seconds)

    due_today_or_overdue = sum(
        1 for t in pending_list if t.due_date is not None and t.due_date <= ref_today
    )
    daily_denominator = completed_today + due_today_or_overdue
    if daily_denominator > 0:
        daily_pct = round((completed_today / daily_denominator) * 100)
    else:
        daily_pct = 0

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

    return {
        "skills": skills,
        "total_skills": len(skills),
        "total_topics": topics_count,
        "total_tasks": total_tasks,
        "completed_tasks": completed_tasks,
        "pending_tasks": pending_tasks,
        "overdue_tasks": overdue_tasks,
        "completion_pct": completion_pct,
        "total_learning_hours": total_learning_hours,
        "total_learning_label": (
            format_duration(total_tracked_seconds) if total_tracked_seconds > 0 else "0m"
        ),
        "completed_today": completed_today,
        "due_today_or_overdue": due_today_or_overdue,
        "daily_pct": daily_pct,
        "tracked_today_label": (
            format_duration(tracked_seconds_today) if tracked_seconds_today > 0 else "Unavailable"
        ),
        "weekly_activity": weekly_activity,
        "weekly_total_completed": sum(bucket["completed"] for bucket in day_map.values()),
        "recent_completed": logs[:5],
        "upcoming_tasks": pending_list[:6],
    }
