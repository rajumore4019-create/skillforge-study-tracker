from __future__ import annotations

import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

from app import db
from app.learning_path import get_smart_recommendations
from app.models import (
    QuizAttempt,
    Skill,
    Task,
    TaskCompletionLog,
    Topic,
    User,
    ensure_utc,
    format_duration,
)
from app.services import build_dashboard_metrics, complete_or_reopen_task


def is_ai_configured() -> bool:
    """Return True only if an external LLM API key is configured server-side."""
    return bool((os.getenv("OPENAI_API_KEY") or "").strip())


def build_student_context(user: User, now: datetime | None = None) -> dict[str, Any]:
    """Collect verified database facts about a student's actual learning history."""
    ref_now = ensure_utc(now) or datetime.now(timezone.utc)
    today = ref_now.date()
    yesterday = today - timedelta(days=1)

    metrics = build_dashboard_metrics(user.id, today=today)
    recs = get_smart_recommendations(user.id, now=ref_now)

    logs = (
        TaskCompletionLog.query.filter_by(user_id=user.id)
        .order_by(TaskCompletionLog.completed_at.desc(), TaskCompletionLog.id.desc())
        .all()
    )
    yesterday_logs = [
        log
        for log in logs
        if (dt := ensure_utc(log.completed_at)) is not None and dt.date() == yesterday
    ]
    last_completed_task_log = logs[0] if logs else None
    last_completed_topic = (
        Topic.query.join(Skill)
        .filter(Skill.owner_id == user.id, Topic.status == "Completed")
        .order_by(Topic.id.desc())
        .first()
    )
    in_progress_task = (
        Task.query.join(Skill)
        .filter(
            Skill.owner_id == user.id,
            Task.status != "Completed",
            (Task.started_at.isnot(None)) | (Task.is_paused.is_(True)) | (Task.status == "In Progress"),
        )
        .order_by(Task.id.desc())
        .first()
    )

    weak_quizzes = (
        QuizAttempt.query.filter_by(user_id=user.id, needs_revision=True)
        .order_by(QuizAttempt.created_at.desc())
        .limit(5)
        .all()
    )

    return {
        "today": today,
        "yesterday": yesterday,
        "metrics": metrics,
        "recs": recs,
        "yesterday_logs": yesterday_logs,
        "last_completed_task_log": last_completed_task_log,
        "last_completed_topic": last_completed_topic,
        "in_progress_task": in_progress_task,
        "weak_quizzes": weak_quizzes,
    }


def _try_external_ai(
    prompt: str, context: dict[str, Any]
) -> tuple[str | None, str | None]:
    """Call OpenAI safely with DB-grounded context; return (reply, error_reason)."""
    api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        return None, "unconfigured"

    m = context["metrics"]
    recs = context["recs"]
    compact_ctx = {
        "total_hours": m["total_learning_hours"],
        "completion_pct": m["completion_pct"],
        "streak_days": m["learning_streak"],
        "completed_today": m["completed_today"],
        "pending_tasks": [t.title for t in m["upcoming_tasks"]],
        "yesterday_completed": [l.task_title for l in context["yesterday_logs"]],
        "last_completed": (
            context["last_completed_task_log"].task_title
            if context["last_completed_task_log"]
            else None
        ),
        "next_recommended_topic": (
            f"{recs['next_topics'][0]['topic'].name} ({recs['next_topics'][0]['skill'].name})"
            if recs["next_topics"]
            else None
        ),
        "weak_topics": [q.topic_name for q in context["weak_quizzes"]],
    }

    payload = json.dumps(
        {
            "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are SkillForge AI Learning Mentor. Answer concisely using ONLY the "
                        f"verified database facts below (never invent progress): {json.dumps(compact_ctx)}"
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.4,
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        content = body["choices"][0]["message"]["content"].strip()
        return content, None
    except Exception as exc:
        return None, type(exc).__name__


def _explain_topic_locally(lower_prompt: str) -> str | None:
    explanations = {
        "loop": (
            "**Loops** repeat a block of code cleanly:\n"
            "- Use `for` when iterating over a known sequence (like a list or `range()`).\n"
            "- Use `while` when repeating until a condition turns false.\n"
            "- Practice tip: try printing squares of numbers 1..10, then filter even numbers."
        ),
        "function": (
            "**Functions** package reusable logic:\n"
            "- Define inputs (parameters) and return outputs cleanly with `return`.\n"
            "- Keep each function focused on one responsibility.\n"
            "- Practice question: write a function `hours_from_seconds(sec)` returning rounded hours."
        ),
        "variable": (
            "**Variables & Data Types** store labeled values (`int`, `float`, `str`, `bool`).\n"
            "- Use descriptive `snake_case` names and check types with `type(value)`."
        ),
        "sql": (
            "**SQL Fundamentals**:\n"
            "- `SELECT` picks columns, `WHERE` filters rows, `JOIN` connects tables on keys, "
            "and `GROUP BY` summarizes totals."
        ),
        "oop": (
            "**Object-Oriented Programming (OOP)** models entities with classes:\n"
            "- Attributes hold data (`self.name`), methods define behavior, and inheritance shares structure."
        ),
    }
    for kw, reply in explanations.items():
        if kw in lower_prompt and any(
            w in lower_prompt for w in ("explain", "what is", "help", "practice", "question", "hint")
        ):
            return reply
    return None


def generate_mentor_reply(
    user: User, prompt: str, now: datetime | None = None
) -> tuple[str, str, dict[str, Any] | None]:
    """Generate a factual DB-grounded reply and optional confirmed action payload."""
    clean_prompt = prompt.strip()
    lower = clean_prompt.lower()
    ctx = build_student_context(user, now=now)
    m = ctx["metrics"]
    recs = ctx["recs"]

    # 1. Task creation via conversation ("create task <title>" or "add task <title>")
    create_match = re.match(r"^(?:create|add)\s+(?:a\s+)?task[:\s]+(.+)$", clean_prompt, re.IGNORECASE)
    if create_match:
        task_title = create_match.group(1).strip()[:160]
        target_skill = Skill.query.filter_by(owner_id=user.id).order_by(Skill.id.asc()).first()
        if target_skill is None:
            return (
                "You don't have any skills yet. Create a skill on the Skills page first, then tell me to add a task.",
                "database",
                None,
            )
        task = Task(
            skill_id=target_skill.id,
            title=task_title,
            priority="Medium",
            status="Pending",
        )
        db.session.add(task)
        db.session.commit()
        return (
            f"Created new pending task **'{task.title}'** under **{target_skill.name}**.",
            "database",
            None,
        )

    # 2. Task update request MUST require explicit user confirmation button
    update_match = re.search(
        r"(?:mark|complete|finish|reopen|update)\s+(?:task\s+)?['\"]?([^'\"]+)['\"]?",
        clean_prompt,
        re.IGNORECASE,
    )
    if update_match and any(
        verb in lower for verb in ("mark", "complete task", "finish task", "reopen", "update task")
    ):
        needle = re.sub(r"\s+as\s+(completed|done|pending)$", "", update_match.group(1), flags=re.I).strip().lower()
        candidate = (
            Task.query.join(Skill)
            .filter(Skill.owner_id == user.id)
            .order_by(Task.id.desc())
            .all()
        )
        matched_task = next((t for t in candidate if needle and needle in t.title.lower()), None)
        if matched_task is not None:
            action_verb = "reopen" if matched_task.status == "Completed" else "complete"
            action_payload = {
                "type": "toggle_task",
                "task_id": matched_task.id,
                "task_title": matched_task.title,
                "target_status": "Pending" if action_verb == "reopen" else "Completed",
            }
            return (
                f"Found task **'{matched_task.title}'** (currently **{matched_task.status}**). "
                f"Click **Confirm Update** below if you want me to change its status to **{action_payload['target_status']}**.",
                "database",
                action_payload,
            )

    # 3. Try external AI when configured (falls back cleanly if offline/failed)
    ai_reply, ai_err = _try_external_ai(clean_prompt, ctx)
    if ai_reply is not None:
        return ai_reply, "ai", None

    prefix = ""
    if ai_err and ai_err != "unconfigured":
        prefix = f"(External AI API unavailable [{ai_err}]; answering from your live database records.)\n\n"

    # 4. Intent-matched real database mentor responses
    if "yesterday" in lower:
        y_logs = ctx["yesterday_logs"]
        if not y_logs:
            return (
                f"{prefix}You have **0 completed tasks** recorded for yesterday ({ctx['yesterday'].strftime('%d %b %Y')}). "
                f"Want to start one of your {m['pending_tasks']} pending tasks today?",
                "database",
                None,
            )
        lines = [
            f"- **{entry.task_title}** ({entry.skill_name}) · Duration: {format_duration(entry.duration_seconds)}"
            for entry in y_logs
        ]
        return (
            f"{prefix}Yesterday ({ctx['yesterday'].strftime('%d %b %Y')}), you completed {len(y_logs)} item(s):\n"
            + "\n".join(lines),
            "database",
            None,
        )

    if "last completed" in lower or "where did i stop" in lower or "stopped" in lower:
        parts = []
        if ctx["in_progress_task"] is not None:
            t = ctx["in_progress_task"]
            parts.append(
                f"You currently have an active/in-progress task: **'{t.title}'** ({t.skill.name})."
            )
        if ctx["last_completed_task_log"] is not None:
            lg = ctx["last_completed_task_log"]
            dt = ensure_utc(lg.completed_at)
            when = dt.strftime("%d %b %Y at %H:%M UTC") if dt else "unknown time"
            parts.append(
                f"Your last completed item was **'{lg.task_title}'** ({lg.skill_name}) on {when} "
                f"(duration: {format_duration(lg.duration_seconds)})."
            )
        elif ctx["last_completed_topic"] is not None:
            tp = ctx["last_completed_topic"]
            parts.append(f"Your last completed topic was **'{tp.name}'** ({tp.skill.name}).")
        if not parts:
            parts.append("You haven't completed or started any tasks yet.")
        return prefix + " ".join(parts), "database", None

    if "weak" in lower or "improve" in lower or "struggl" in lower:
        issues: list[str] = []
        if ctx["weak_quizzes"]:
            for q in ctx["weak_quizzes"]:
                issues.append(f"- Quiz revision needed on **{q.topic_name}** ({q.score}/{q.total_questions})")
        if m["overdue_tasks"] > 0:
            issues.append(f"- **{m['overdue_tasks']} overdue task(s)** waiting on your action plan")
        if recs["revision_topics"]:
            for r in recs["revision_topics"][:3]:
                issues.append(f"- **{r['topic'].name}** ({r['skill'].name}): {r['reason']}")
        if not issues:
            return (
                f"{prefix}No weak quiz scores or overdue tasks detected right now! Keep testing topics with the Knowledge Test to spot gaps early.",
                "database",
                None,
            )
        return prefix + "Based on your real records, focus on these areas:\n" + "\n".join(issues), "database", None

    if "week" in lower and ("plan" in lower or "schedule" in lower):
        plan_lines = []
        if recs["revision_topics"]:
            plan_lines.append(f"- **Mon–Tue (Revision):** {recs['revision_topics'][0]['topic'].name}")
        if recs["next_topics"]:
            for idx, item in enumerate(recs["next_topics"][:3], start=1):
                plan_lines.append(
                    f"- **Mid-week Focus #{idx}:** {item['topic'].name} ({item['skill'].name} · {item['topic'].level})"
                )
        if m["upcoming_tasks"]:
            plan_lines.append(
                f"- **Task Priority:** Finish '{m['upcoming_tasks'][0].title}' ({m['upcoming_tasks'][0].skill.name})"
            )
        plan_lines.append(
            f"- **Weekend Check:** Take a Knowledge Test on completed topics (Goal: {user.daily_goal_minutes}m / {user.daily_goal_tasks} tasks per day)."
        )
        return prefix + "Here is your database-grounded weekly study plan:\n" + "\n".join(plan_lines), "database", None

    if "today" in lower or "next" in lower or "recommend" in lower or "what should i learn" in lower:
        next_topic_str = (
            f"Next unlocked Smart Learning Path topic: **{recs['next_topics'][0]['topic'].name}** ({recs['next_topics'][0]['skill'].name})."
            if recs["next_topics"]
            else "No locked/unlocked path topics yet — add topics under a skill."
        )
        return (
            f"{prefix}**Recommended Focus:** {recs['primary_headline']}\n"
            f"Reason: {recs['primary_reason']}.\n"
            f"{next_topic_str}",
            "database",
            None,
        )

    if "progress" in lower or "how much" in lower or "stats" in lower or "streak" in lower:
        return (
            f"{prefix}Your live stats: **{m['completion_pct']}%** overall completion "
            f"({m['completed_tasks']}/{m['total_tasks']} tasks), **{m['total_learning_hours']}h** tracked learning time, "
            f"**{m['learning_streak']}-day** learning streak, and **{m['completed_today']}** tasks completed today.",
            "database",
            None,
        )

    topic_help = _explain_topic_locally(lower)
    if topic_help:
        return prefix + topic_help, "database", None

    return (
        f"{prefix}I checked your study workspace ({m['total_skills']} skills, {m['completed_tasks']}/{m['total_tasks']} tasks completed, "
        f"{m['learning_streak']}-day streak).\n"
        "Ask me things like:\n"
        "- *What did I learn yesterday?*\n"
        "- *What is my next topic?*\n"
        "- *What are my weak areas?*\n"
        "- *Create my learning plan for this week*\n"
        "- *Create task Practice Python Functions*",
        "database",
        None,
    )


def execute_confirmed_mentor_action(user: User, msg: MentorMessage) -> tuple[bool, str]:
    """Execute a pending mentor task update strictly after explicit user confirmation."""
    if not msg.suggested_action_json or msg.action_confirmed:
        return False, "Action was already confirmed or is no longer available."

    payload = json.loads(msg.suggested_action_json)
    if payload.get("type") == "toggle_task":
        task = (
            Task.query.join(Skill)
            .filter(Task.id == payload.get("task_id"), Skill.owner_id == user.id)
            .first()
        )
        if task is None:
            return False, "That task no longer exists."
        action, _ = complete_or_reopen_task(task)
        msg.action_confirmed = True
        db.session.commit()
        return True, f"Confirmed: task '{task.title}' is now {action}."

    return False, "Unsupported action type."
