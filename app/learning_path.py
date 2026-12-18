from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app import db
from app.models import QuizAttempt, Skill, Task, Topic, ensure_utc

LEVEL_ORDER: tuple[str, ...] = (
    "Beginner",
    "Intermediate",
    "Advanced",
    "Practical Project",
    "Assessment",
)

STARTER_CURRICULA: dict[str, list[tuple[str, str, str]]] = {
    "python": [
        ("Variables & Data Types", "Beginner", "Integers, strings, booleans, and type conversion"),
        ("Conditions & Control Flow", "Beginner", "if/elif/else branching and boolean logic"),
        ("Loops & Iteration", "Beginner", "for loops, while loops, break, and continue"),
        ("Functions & Scope", "Intermediate", "Parameters, return values, and docstrings"),
        ("Lists, Tuples & Dictionaries", "Intermediate", "Core collections and comprehensions"),
        ("Object-Oriented Programming", "Advanced", "Classes, inheritance, and encapsulation"),
        ("Error Handling & File I/O", "Advanced", "try/except blocks and context managers"),
        ("CLI Task Automation Mini Project", "Practical Project", "Build a tested CLI utility"),
        ("Python Core Assessment", "Assessment", "Verify fundamentals through a topic quiz"),
    ],
    "sql": [
        ("SELECT, WHERE & Sorting", "Beginner", "Filtering and ordering table records"),
        ("Aggregate Functions & GROUP BY", "Beginner", "COUNT, SUM, AVG, and HAVING"),
        ("INNER & LEFT JOINs", "Intermediate", "Combining normalized relational tables"),
        ("Constraints, Indexes & Keys", "Advanced", "Primary keys, foreign keys, B-tree indexes"),
        ("Database Reporting Schema Project", "Practical Project", "Design and query multi-table data"),
        ("SQL Fundamentals Assessment", "Assessment", "Test query accuracy and joins"),
    ],
    "flask": [
        ("Routing & Jinja Templates", "Beginner", "Blueprints, templates, and URL building"),
        ("Forms & CSRF Validation", "Beginner", "Flask-WTF validation and flash messages"),
        ("SQLAlchemy ORM & Migrations", "Intermediate", "Models, relationships, and Alembic"),
        ("Authentication & Session Security", "Advanced", "Flask-Login, hashing, and ownership checks"),
        ("Production Web App Deployment", "Practical Project", "Gunicorn, PostgreSQL, and health probes"),
        ("Flask Architecture Assessment", "Assessment", "Verify security and request lifecycle"),
    ],
}


def _sorted_topics_for_skill(skill: Skill) -> list[Topic]:
    level_rank = {lvl: idx for idx, lvl in enumerate(LEVEL_ORDER)}
    return sorted(
        skill.topics,
        key=lambda t: (level_rank.get(t.level, 99), t.order_index, t.id),
    )


def get_skill_learning_path(
    skill: Skill,
    weak_topic_ids: set[int] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build level-grouped progression with prerequisite locking and next-topic recommendation."""
    ref_now = ensure_utc(now) or datetime.now(timezone.utc)
    revision_cutoff = ref_now - timedelta(days=3)
    weak_ids = weak_topic_ids or set()

    ordered = _sorted_topics_for_skill(skill)
    grouped: dict[str, list[Topic]] = {lvl: [] for lvl in LEVEL_ORDER}
    for topic in ordered:
        bucket = topic.level if topic.level in grouped else "Beginner"
        grouped[bucket].append(topic)

    prerequisites_met = True
    next_topic: Topic | None = None
    levels_payload: list[dict[str, Any]] = []

    for lvl in LEVEL_ORDER:
        topics_in_level = grouped[lvl]
        level_unlocked = prerequisites_met
        entries: list[dict[str, Any]] = []

        for topic in topics_in_level:
            is_completed = topic.status == "Completed"
            is_next = False
            if level_unlocked and not is_completed and next_topic is None:
                is_next = True
                next_topic = topic

            ref_revised = ensure_utc(topic.last_revised_at) or ensure_utc(topic.created_at)
            needs_revision = (topic.id in weak_ids) or (
                is_completed and ref_revised is not None and ref_revised <= revision_cutoff
            )

            entries.append(
                {
                    "topic": topic,
                    "is_completed": is_completed,
                    "is_unlocked": level_unlocked,
                    "is_next": is_next,
                    "needs_revision": needs_revision,
                }
            )

        if topics_in_level:
            prerequisites_met = level_unlocked and all(
                t.status == "Completed" for t in topics_in_level
            )

        completed_in_lvl = sum(1 for t in topics_in_level if t.status == "Completed")
        levels_payload.append(
            {
                "name": lvl,
                "topics": entries,
                "total": len(topics_in_level),
                "completed": completed_in_lvl,
                "unlocked": level_unlocked,
            }
        )

    total_topics = len(ordered)
    completed_topics = sum(1 for t in ordered if t.status == "Completed")
    progress_pct = round((completed_topics / total_topics) * 100) if total_topics > 0 else 0

    return {
        "skill": skill,
        "levels": levels_payload,
        "next_topic": next_topic,
        "total_topics": total_topics,
        "completed_topics": completed_topics,
        "progress_pct": progress_pct,
    }


def seed_starter_path_for_skill(skill: Skill) -> int:
    """Populate a structured Beginner -> Assessment learning path if topics do not yet exist."""
    lower_name = skill.name.lower()
    template_key = next((k for k in STARTER_CURRICULA if k in lower_name), None)
    if template_key is not None:
        items = STARTER_CURRICULA[template_key]
    else:
        items = [
            (f"{skill.name} Core Concepts", "Beginner", "Understand key terminology and setup"),
            (f"{skill.name} Essential Patterns", "Beginner", "Solve guided foundational exercises"),
            (f"{skill.name} Applied Workflows", "Intermediate", "Combine multiple core techniques"),
            (f"{skill.name} Deep Dive & Optimization", "Advanced", "Handle edge cases and scaling"),
            (f"{skill.name} Practical Mini Project", "Practical Project", "Build an end-to-end sample"),
            (f"{skill.name} Knowledge Check", "Assessment", "Validate retention with a quiz"),
        ]

    existing_names = {t.name.lower() for t in skill.topics}
    created = 0
    for idx, (name, level, notes) in enumerate(items, start=1):
        if name.lower() in existing_names:
            continue
        db.session.add(
            Topic(
                skill_id=skill.id,
                name=name,
                level=level,
                order_index=idx,
                status="Not Started",
                notes=notes,
            )
        )
        created += 1
    return created


def get_smart_recommendations(
    user_id: int,
    available_minutes: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute prerequisite-aware next topics, revision reminders, and focus recommendations."""
    ref_now = ensure_utc(now) or datetime.now(timezone.utc)
    today = ref_now.date()

    weak_attempts = (
        QuizAttempt.query.filter_by(user_id=user_id, needs_revision=True)
        .order_by(QuizAttempt.created_at.desc())
        .all()
    )
    weak_topic_ids = {a.topic_id for a in weak_attempts if a.topic_id is not None}

    skills = Skill.query.filter_by(owner_id=user_id).order_by(Skill.created_at.asc()).all()
    paths = [get_skill_learning_path(s, weak_topic_ids=weak_topic_ids, now=ref_now) for s in skills]

    next_topics: list[dict[str, Any]] = []
    revision_topics: list[dict[str, Any]] = []
    for path in paths:
        if path["next_topic"] is not None:
            next_topics.append(
                {
                    "skill": path["skill"],
                    "topic": path["next_topic"],
                    "progress_pct": path["progress_pct"],
                }
            )
        for lvl in path["levels"]:
            for entry in lvl["topics"]:
                if entry["needs_revision"]:
                    revision_topics.append(
                        {
                            "skill": path["skill"],
                            "topic": entry["topic"],
                            "reason": (
                                "Low quiz score (<70%)"
                                if entry["topic"].id in weak_topic_ids
                                else "Completed 3+ days ago · due for spaced repetition"
                            ),
                        }
                    )

    pending_tasks = (
        Task.query.join(Skill)
        .filter(Skill.owner_id == user_id, Task.status != "Completed")
        .order_by(Task.due_date.is_(None), Task.due_date.asc(), Task.created_at.asc())
        .all()
    )

    priority_rank = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
    ranked_tasks = sorted(
        pending_tasks,
        key=lambda t: (
            0 if (t.due_date and t.due_date <= today) else 1,
            priority_rank.get(t.priority, 4),
            t.due_date or today.replace(year=2099),
            t.id,
        ),
    )
    recommended_task = ranked_tasks[0] if ranked_tasks else None

    if revision_topics:
        primary_headline = (
            f"Revise '{revision_topics[0]['topic'].name}' ({revision_topics[0]['skill'].name})"
        )
        primary_reason = revision_topics[0]["reason"]
    elif recommended_task is not None:
        primary_headline = f"Complete task: {recommended_task.title}"
        if recommended_task.due_date and recommended_task.due_date < today:
            primary_reason = f"Overdue task in {recommended_task.skill.name} ({recommended_task.priority} priority)"
        else:
            primary_reason = f"Top priority in {recommended_task.skill.name}"
    elif next_topics:
        nxt = next_topics[0]
        primary_headline = f"Start next unlocked topic: {nxt['topic'].name}"
        primary_reason = f"{nxt['topic'].level} step in {nxt['skill'].name} (prerequisites complete)"
    else:
        primary_headline = "Add a skill or generate a Smart Learning Path"
        primary_reason = "Create topics to unlock personalized study recommendations"

    if available_minutes is not None and available_minutes > 0:
        if available_minutes <= 20:
            time_advice = f"With {available_minutes}m available, run a focused micro-session or quick Knowledge Test."
        else:
            time_advice = f"With {available_minutes}m available, start Focus Mode on one task and review notes."
    else:
        time_advice = None

    return {
        "paths": paths,
        "next_topics": next_topics,
        "revision_topics": revision_topics[:6],
        "recommended_task": recommended_task,
        "primary_headline": primary_headline,
        "primary_reason": primary_reason,
        "time_advice": time_advice,
        "weak_attempts": weak_attempts[:5],
    }
