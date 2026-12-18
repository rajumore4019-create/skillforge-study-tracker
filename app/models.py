from __future__ import annotations

from datetime import datetime, timezone
from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app import db, login_manager

TOPIC_LEVELS = (
    ("Beginner", "Beginner"),
    ("Intermediate", "Intermediate"),
    ("Advanced", "Advanced"),
    ("Practical Project", "Practical Project"),
    ("Assessment", "Assessment"),
)


def utcnow() -> datetime:
    """Return a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalize naive or aware datetimes to UTC for safe SQLite/PostgreSQL arithmetic."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_duration(seconds: int | None) -> str:
    """Format tracked learning seconds into a human-readable string, or 'Unavailable'."""
    if seconds is None:
        return "Unavailable"
    total_seconds = max(0, int(seconds))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours > 0:
        return f"{hours}h {minutes}m"
    if minutes > 0:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    daily_goal_minutes = db.Column(db.Integer, default=60, server_default="60", nullable=False)
    daily_goal_tasks = db.Column(db.Integer, default=2, server_default="2", nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    skills = db.relationship("Skill", backref="owner", cascade="all, delete-orphan", lazy=True)
    completion_logs = db.relationship(
        "TaskCompletionLog",
        backref="user",
        cascade="all, delete-orphan",
        lazy=True,
    )
    quiz_attempts = db.relationship(
        "QuizAttempt",
        backref="user",
        cascade="all, delete-orphan",
        lazy=True,
    )
    mentor_messages = db.relationship(
        "MentorMessage",
        backref="user",
        cascade="all, delete-orphan",
        lazy=True,
    )
    achievements = db.relationship(
        "UserAchievement",
        backref="user",
        cascade="all, delete-orphan",
        lazy=True,
    )

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)


@login_manager.user_loader
def load_user(user_id: str) -> User | None:
    try:
        return db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None


class Skill(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name = db.Column(db.String(100), nullable=False)
    category = db.Column(db.String(60), default="General")
    status = db.Column(db.String(30), default="Learning", nullable=False)
    description = db.Column(db.Text, default="")
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    topics = db.relationship("Topic", backref="skill", cascade="all, delete-orphan", lazy=True)
    tasks = db.relationship("Task", backref="skill", cascade="all, delete-orphan", lazy=True)


class Topic(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    skill_id = db.Column(
        db.Integer, db.ForeignKey("skill.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name = db.Column(db.String(120), nullable=False)
    level = db.Column(db.String(24), default="Beginner", server_default="Beginner", nullable=False)
    order_index = db.Column(db.Integer, default=0, server_default="0", nullable=False)
    status = db.Column(db.String(30), default="Not Started", nullable=False)
    notes = db.Column(db.Text, default="")
    last_revised_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    tasks = db.relationship("Task", backref="topic", lazy=True)


class Task(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    skill_id = db.Column(
        db.Integer, db.ForeignKey("skill.id", ondelete="CASCADE"), nullable=False, index=True
    )
    topic_id = db.Column(
        db.Integer, db.ForeignKey("topic.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title = db.Column(db.String(160), nullable=False)
    due_date = db.Column(db.Date, nullable=True)
    priority = db.Column(db.String(20), default="Medium", nullable=False)
    status = db.Column(db.String(30), default="Pending", nullable=False)
    started_at = db.Column(db.DateTime(timezone=True), nullable=True)
    accumulated_seconds = db.Column(db.Integer, default=0, server_default="0", nullable=False)
    is_paused = db.Column(db.Boolean, default=False, server_default=db.false(), nullable=False)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    duration_seconds = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    completion_logs = db.relationship("TaskCompletionLog", backref="task", lazy=True)


class TaskCompletionLog(db.Model):
    """Immutable audit log of task completions and tracked durations."""

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    skill_id = db.Column(
        db.Integer, db.ForeignKey("skill.id", ondelete="SET NULL"), nullable=True, index=True
    )
    task_id = db.Column(
        db.Integer, db.ForeignKey("task.id", ondelete="SET NULL"), nullable=True, index=True
    )
    task_title = db.Column(db.String(160), nullable=False)
    skill_name = db.Column(db.String(100), nullable=False)
    topic_name = db.Column(db.String(120), nullable=True)
    started_at = db.Column(db.DateTime(timezone=True), nullable=True)
    completed_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    duration_seconds = db.Column(db.Integer, nullable=True)
    is_reopened = db.Column(db.Boolean, default=False, nullable=False)


class QuizAttempt(db.Model):
    """Knowledge test attempt storing score, answers, explanations, and revision flag."""

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    skill_id = db.Column(
        db.Integer, db.ForeignKey("skill.id", ondelete="SET NULL"), nullable=True, index=True
    )
    topic_id = db.Column(
        db.Integer, db.ForeignKey("topic.id", ondelete="SET NULL"), nullable=True, index=True
    )
    skill_name = db.Column(db.String(100), nullable=False)
    topic_name = db.Column(db.String(120), nullable=False)
    score = db.Column(db.Integer, nullable=False)
    total_questions = db.Column(db.Integer, nullable=False)
    needs_revision = db.Column(db.Boolean, default=False, nullable=False)
    details_json = db.Column(db.Text, default="[]", nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class MentorMessage(db.Model):
    """Persistent conversation history with AI Learning Mentor + confirmed actions."""

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role = db.Column(db.String(20), nullable=False)  # 'user' or 'assistant'
    content = db.Column(db.Text, nullable=False)
    source = db.Column(db.String(24), default="database", nullable=False)
    suggested_action_json = db.Column(db.Text, nullable=True)
    action_confirmed = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class UserAchievement(db.Model):
    """Verified learning milestone achievements earned from real activity."""

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code = db.Column(db.String(40), nullable=False)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.String(200), nullable=False)
    unlocked_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    __table_args__ = (db.UniqueConstraint("user_id", "code", name="uq_user_achievement_code"),)
