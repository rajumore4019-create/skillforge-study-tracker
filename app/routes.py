from urllib.parse import urlparse

from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import inspect, text

from app import db
from app.forms import LoginForm, RegisterForm, SkillForm, TaskForm, TopicForm
from app.models import (
    Skill,
    Task,
    TaskCompletionLog,
    Topic,
    User,
    ensure_utc,
    format_duration,
    utcnow,
)
from app.services import build_dashboard_metrics, complete_or_reopen_task


def _safe_redirect_target(fallback_endpoint: str, **values) -> str:
    """Return a safe relative redirect target to prevent open-redirect vulnerabilities."""
    target = (request.form.get("next") or request.referrer or "").strip()
    if target:
        parsed = urlparse(target)
        if not parsed.netloc and target.startswith("/") and not target.startswith("//"):
            return target
        if parsed.netloc == request.host and parsed.path.startswith("/"):
            return f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path
    return url_for(fallback_endpoint, **values)


def register_routes(app):
    @app.context_processor
    def inject_helpers():
        return {"format_duration": format_duration, "ensure_utc": ensure_utc}

    @app.route("/health")
    def health():
        try:
            db.session.execute(text("SELECT 1"))
            inspector = inspect(db.engine)
            if not inspector.has_table("user") or not inspector.has_table("task_completion_log"):
                return jsonify({"status": "error", "database": "unmigrated"}), 503
            return jsonify({"status": "ok", "database": "connected"}), 200
        except Exception:
            app.logger.exception("Health check database probe failed")
            return jsonify({"status": "error", "database": "unavailable"}), 503

    @app.route("/")
    def index():
        return redirect(url_for("dashboard") if current_user.is_authenticated else url_for("login"))

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        form = RegisterForm()
        if form.validate_on_submit():
            email = form.email.data.strip().lower()
            if User.query.filter_by(email=email).first():
                flash("An account with that email already exists.", "danger")
            else:
                user = User(name=form.name.data.strip(), email=email)
                user.set_password(form.password.data)
                db.session.add(user)
                db.session.commit()
                login_user(user)
                flash("Welcome to SkillForge. Your workspace is ready.", "success")
                return redirect(url_for("dashboard"))
        return render_template("register.html", form=form)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        form = LoginForm()
        if form.validate_on_submit():
            user = User.query.filter_by(email=form.email.data.strip().lower()).first()
            if user and user.check_password(form.password.data):
                login_user(user)
                return redirect(url_for("dashboard"))
            flash("Email or password is incorrect.", "danger")
        return render_template("login.html", form=form)

    @app.route("/logout", methods=["POST"])
    @login_required
    def logout():
        logout_user()
        flash("You have been logged out.", "info")
        return redirect(url_for("login"))

    @app.route("/dashboard")
    @login_required
    def dashboard():
        metrics = build_dashboard_metrics(current_user.id)
        return render_template("dashboard.html", **metrics)

    @app.route("/skills", methods=["GET", "POST"])
    @login_required
    def skills():
        form = SkillForm()
        if form.validate_on_submit():
            skill = Skill(
                owner_id=current_user.id,
                name=form.name.data.strip(),
                category=(form.category.data or "").strip() or "General",
                status=form.status.data,
                description=(form.description.data or "").strip(),
            )
            db.session.add(skill)
            db.session.commit()
            flash(f"Skill '{skill.name}' created.", "success")
            return redirect(url_for("skills"))
        items = Skill.query.filter_by(owner_id=current_user.id).order_by(Skill.name.asc()).all()
        return render_template("skills.html", form=form, items=items)

    @app.route("/skills/<int:skill_id>/edit", methods=["GET", "POST"])
    @login_required
    def edit_skill(skill_id: int):
        skill = Skill.query.filter_by(id=skill_id, owner_id=current_user.id).first_or_404()
        form = SkillForm(obj=skill)
        if form.validate_on_submit():
            skill.name = form.name.data.strip()
            skill.category = (form.category.data or "").strip() or "General"
            skill.status = form.status.data
            skill.description = (form.description.data or "").strip()
            db.session.commit()
            flash(f"Skill '{skill.name}' updated.", "success")
            return redirect(url_for("skills"))
        return render_template("edit_skill.html", form=form, skill=skill)

    @app.route("/skills/<int:skill_id>/delete", methods=["POST"])
    @login_required
    def delete_skill(skill_id: int):
        skill = Skill.query.filter_by(id=skill_id, owner_id=current_user.id).first_or_404()
        db.session.delete(skill)
        db.session.commit()
        flash("Skill and its related topics/tasks were deleted.", "info")
        return redirect(url_for("skills"))

    @app.route("/skills/<int:skill_id>/topics", methods=["GET", "POST"])
    @login_required
    def topics(skill_id: int):
        skill = Skill.query.filter_by(id=skill_id, owner_id=current_user.id).first_or_404()
        form = TopicForm()
        if form.validate_on_submit():
            topic = Topic(
                skill_id=skill.id,
                name=form.name.data.strip(),
                status=form.status.data,
                notes=(form.notes.data or "").strip(),
            )
            db.session.add(topic)
            db.session.commit()
            flash(f"Topic '{topic.name}' added.", "success")
            return redirect(url_for("topics", skill_id=skill.id))
        items = Topic.query.filter_by(skill_id=skill.id).order_by(Topic.created_at.desc()).all()
        return render_template("topics.html", skill=skill, form=form, items=items)

    @app.route("/topics/<int:topic_id>/edit", methods=["GET", "POST"])
    @login_required
    def edit_topic(topic_id: int):
        topic = (
            Topic.query.join(Skill)
            .filter(Topic.id == topic_id, Skill.owner_id == current_user.id)
            .first_or_404()
        )
        form = TopicForm(obj=topic)
        if form.validate_on_submit():
            topic.name = form.name.data.strip()
            topic.status = form.status.data
            topic.notes = (form.notes.data or "").strip()
            db.session.commit()
            flash(f"Topic '{topic.name}' updated.", "success")
            return redirect(url_for("topics", skill_id=topic.skill_id))
        return render_template("edit_topic.html", form=form, topic=topic)

    @app.route("/topics/<int:topic_id>/delete", methods=["POST"])
    @login_required
    def delete_topic(topic_id: int):
        topic = (
            Topic.query.join(Skill)
            .filter(Topic.id == topic_id, Skill.owner_id == current_user.id)
            .first_or_404()
        )
        skill_id = topic.skill_id
        for task in topic.tasks:
            task.topic_id = None
        db.session.delete(topic)
        db.session.commit()
        flash("Topic deleted. Related tasks were kept.", "info")
        return redirect(url_for("topics", skill_id=skill_id))

    @app.route("/tasks", methods=["GET", "POST"])
    @login_required
    def tasks():
        form = TaskForm()
        user_skills = Skill.query.filter_by(owner_id=current_user.id).order_by(Skill.name.asc()).all()
        selected_skill_id = request.args.get("skill_id", type=int) or (
            user_skills[0].id if user_skills else None
        )
        status_filter = request.args.get("status", "all").lower()
        if status_filter not in ("all", "pending", "completed"):
            status_filter = "all"

        selected_skill = next((s for s in user_skills if s.id == selected_skill_id), None)
        if selected_skill:
            form.topic_id.choices = [(0, "No topic")] + [
                (t.id, t.name) for t in selected_skill.topics
            ]
        else:
            form.topic_id.choices = [(0, "No topic")]

        if form.validate_on_submit():
            skill_id = request.form.get("skill_id", type=int)
            skill = Skill.query.filter_by(id=skill_id, owner_id=current_user.id).first()
            if not skill:
                flash("Create or select a skill before adding a task.", "warning")
            else:
                topic_id = form.topic_id.data or None
                if topic_id and not Topic.query.filter_by(id=topic_id, skill_id=skill.id).first():
                    abort(400)
                task = Task(
                    skill_id=skill.id,
                    topic_id=topic_id,
                    title=form.title.data.strip(),
                    due_date=form.due_date.data,
                    priority=form.priority.data,
                    status="Pending",
                )
                db.session.add(task)
                db.session.commit()
                flash(f"Task '{task.title}' added.", "success")
                return redirect(url_for("tasks", skill_id=skill.id, status=status_filter))

        query = Task.query.join(Skill).filter(Skill.owner_id == current_user.id)
        if selected_skill:
            query = query.filter(Task.skill_id == selected_skill.id)
        if status_filter == "completed":
            query = query.filter(Task.status == "Completed")
        elif status_filter == "pending":
            query = query.filter(Task.status != "Completed")

        task_items = query.order_by(
            Task.status == "Completed",
            Task.due_date.is_(None),
            Task.due_date.asc(),
            Task.created_at.desc(),
        ).all()
        return render_template(
            "tasks.html",
            form=form,
            skills=user_skills,
            selected_skill=selected_skill,
            status_filter=status_filter,
            items=task_items,
        )

    @app.route("/tasks/<int:task_id>/edit", methods=["GET", "POST"])
    @login_required
    def edit_task(task_id: int):
        task = (
            Task.query.join(Skill)
            .filter(Task.id == task_id, Skill.owner_id == current_user.id)
            .first_or_404()
        )
        form = TaskForm(obj=task)
        form.topic_id.choices = [(0, "No topic")] + [(t.id, t.name) for t in task.skill.topics]
        if request.method == "GET":
            form.topic_id.data = task.topic_id or 0

        if form.validate_on_submit():
            topic_id = form.topic_id.data or None
            if topic_id and not Topic.query.filter_by(id=topic_id, skill_id=task.skill_id).first():
                abort(400)
            task.title = form.title.data.strip()
            task.topic_id = topic_id
            task.due_date = form.due_date.data
            task.priority = form.priority.data
            db.session.commit()
            flash(f"Task '{task.title}' updated.", "success")
            return redirect(url_for("tasks", skill_id=task.skill_id))
        return render_template("edit_task.html", form=form, task=task)

    @app.route("/tasks/<int:task_id>/start", methods=["POST"])
    @login_required
    def start_task(task_id: int):
        task = (
            Task.query.join(Skill)
            .filter(Task.id == task_id, Skill.owner_id == current_user.id)
            .first_or_404()
        )
        if task.status == "Completed":
            flash("Reopen the task before starting a new learning timer.", "warning")
        elif task.started_at is None:
            task.started_at = utcnow()
            task.status = "In Progress"
            db.session.commit()
            flash(f"Learning timer started for '{task.title}'.", "info")
        else:
            flash(f"Timer is already running for '{task.title}'.", "info")
        return redirect(_safe_redirect_target("tasks", skill_id=task.skill_id))

    @app.route("/tasks/<int:task_id>/complete", methods=["POST"])
    @login_required
    def complete_task(task_id: int):
        task = (
            Task.query.join(Skill)
            .filter(Task.id == task_id, Skill.owner_id == current_user.id)
            .first_or_404()
        )
        action, log_entry = complete_or_reopen_task(task)
        db.session.commit()

        if action == "completed" and log_entry is not None:
            completed_utc = ensure_utc(log_entry.completed_at)
            date_str = completed_utc.strftime("%d %B %Y") if completed_utc else ""
            time_str = completed_utc.strftime("%H:%M UTC") if completed_utc else ""
            dur_str = format_duration(log_entry.duration_seconds)
            flash(
                f"Completed '{task.title}' on {date_str} at {time_str} (Time spent: {dur_str}).",
                "success",
            )
        else:
            flash(f"Reopened '{task.title}' to Pending. Completion history preserved.", "info")
        return redirect(_safe_redirect_target("tasks", skill_id=task.skill_id))

    @app.route("/tasks/<int:task_id>/delete", methods=["POST"])
    @login_required
    def delete_task(task_id: int):
        task = (
            Task.query.join(Skill)
            .filter(Task.id == task_id, Skill.owner_id == current_user.id)
            .first_or_404()
        )
        skill_id = task.skill_id
        db.session.delete(task)
        db.session.commit()
        flash("Task deleted.", "info")
        return redirect(_safe_redirect_target("tasks", skill_id=skill_id))

    @app.route("/history")
    @login_required
    def history():
        skill_filter_id = request.args.get("skill_id", type=int)
        user_skills = Skill.query.filter_by(owner_id=current_user.id).order_by(Skill.name.asc()).all()

        query = TaskCompletionLog.query.filter_by(user_id=current_user.id)
        if skill_filter_id:
            query = query.filter_by(skill_id=skill_filter_id)

        logs = query.order_by(
            TaskCompletionLog.completed_at.desc(), TaskCompletionLog.id.desc()
        ).all()
        tracked_seconds = sum(int(log.duration_seconds) for log in logs if log.duration_seconds is not None)
        timed_sessions = sum(1 for log in logs if log.duration_seconds is not None)

        return render_template(
            "history.html",
            logs=logs,
            skills=user_skills,
            selected_skill_id=skill_filter_id,
            total_sessions=len(logs),
            timed_sessions=timed_sessions,
            total_tracked_label=format_duration(tracked_seconds) if tracked_seconds > 0 else "Unavailable",
        )

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("404.html"), 404
