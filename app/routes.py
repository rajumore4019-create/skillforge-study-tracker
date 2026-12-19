import json
import os
from datetime import date, datetime, time, timezone
from urllib.parse import urlparse

from flask import abort, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import inspect, text

from config import get_raw_database_url_from_env
from app import db
from app.forms import (
    ChangePasswordForm,
    DailyGoalForm,
    LoginForm,
    RegisterForm,
    SkillForm,
    TaskForm,
    TopicForm,
)
from app.learning_path import (
    get_skill_learning_path,
    get_smart_recommendations,
    seed_starter_path_for_skill,
)
from app.mentor import (
    execute_confirmed_mentor_action,
    generate_mentor_reply,
    is_ai_configured,
)
from app.models import (
    MentorMessage,
    QuizAttempt,
    Skill,
    Task,
    TaskCompletionLog,
    Topic,
    User,
    ensure_utc,
    format_duration,
    utcnow,
)
from app.quizzes import generate_quiz_questions, grade_quiz_submission
from app.services import (
    active_elapsed_seconds,
    build_dashboard_metrics,
    complete_or_reopen_task,
    pause_task_session,
    resume_task_session,
    start_task_session,
)


def _safe_redirect_target(fallback_endpoint: str, **values) -> str:
    """Return a safe relative redirect target to prevent open-redirect vulnerabilities."""
    target = (
        request.form.get("next") or request.args.get("next") or request.referrer or ""
    ).strip()
    if target:
        parsed = urlparse(target)
        if not parsed.netloc and target.startswith("/") and not target.startswith("//"):
            return target
        if parsed.netloc == request.host and parsed.path.startswith("/"):
            return f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path
    return url_for(fallback_endpoint, **values)


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


def _load_mentor_history(user_id: int, limit: int = 8) -> list[dict]:
    msgs = (
        MentorMessage.query.filter_by(user_id=user_id)
        .order_by(MentorMessage.id.desc())
        .limit(limit)
        .all()
    )
    msgs.reverse()
    parsed = []
    for msg in msgs:
        action = None
        if msg.suggested_action_json:
            try:
                action = json.loads(msg.suggested_action_json)
            except ValueError:
                action = None
        parsed.append({"msg": msg, "action": action})
    return parsed


def register_routes(app):
    @app.context_processor
    def inject_helpers():
        using_ephemeral_render_db = bool(
            os.getenv("RENDER") and db.engine.dialect.name != "postgresql"
        )
        mentor_history = []
        if current_user.is_authenticated:
            mentor_history = _load_mentor_history(current_user.id, limit=8)
        return {
            "format_duration": format_duration,
            "ensure_utc": ensure_utc,
            "active_elapsed_seconds": active_elapsed_seconds,
            "ai_configured": is_ai_configured(),
            "global_mentor_messages": mentor_history,
            "using_ephemeral_render_db": using_ephemeral_render_db,
        }

    @app.route("/health")
    def health():
        try:
            db.session.execute(text("SELECT 1"))
            inspector = inspect(db.engine)
            required_tables = (
                "user",
                "task_completion_log",
                "quiz_attempt",
                "mentor_message",
                "user_achievement",
            )
            if any(not inspector.has_table(tbl) for tbl in required_tables):
                return jsonify({"status": "error", "database": "unmigrated"}), 503
            dialect = db.engine.dialect.name
            env_present = bool(get_raw_database_url_from_env())
            is_ephemeral_render = bool(os.getenv("RENDER") and dialect != "postgresql")
            return (
                jsonify(
                    {
                        "status": "degraded" if is_ephemeral_render else "ok",
                        "database": "connected",
                        "engine": dialect,
                        "persistent": dialect == "postgresql",
                        "env_var_present": env_present,
                    }
                ),
                200,
            )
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
                flash("An account with that email already exists. Try logging in.", "danger")
            else:
                user = User(name=form.name.data.strip(), email=email)
                user.set_password(form.password.data)
                db.session.add(user)
                db.session.commit()
                session.permanent = True
                login_user(user, remember=True)
                flash("Welcome to SkillForge. Your workspace is ready.", "success")
                return redirect(url_for("dashboard"))
        return render_template("register.html", form=form)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        form = LoginForm()
        if form.validate_on_submit():
            email = form.email.data.strip().lower()
            user = User.query.filter_by(email=email).first()
            if user and user.check_password(form.password.data):
                session.permanent = True
                login_user(user, remember=True)
                target = _safe_redirect_target("dashboard")
                if target.startswith("/login"):
                    target = url_for("dashboard")
                return redirect(target)
            flash("Email or password is incorrect.", "danger")
        return render_template("login.html", form=form)

    @app.route("/logout", methods=["POST"])
    @login_required
    def logout():
        session.pop("active_quiz", None)
        logout_user()
        flash("You have been logged out.", "info")
        return redirect(url_for("login"))

    @app.route("/dashboard")
    @login_required
    def dashboard():
        metrics = build_dashboard_metrics(current_user.id)
        avail_mins = request.args.get("minutes", type=int)
        recs = get_smart_recommendations(current_user.id, available_minutes=avail_mins)
        goal_form = DailyGoalForm(obj=current_user)
        return render_template(
            "dashboard.html",
            **metrics,
            recommendations=recs,
            goal_form=goal_form,
            mentor_messages=_load_mentor_history(current_user.id, limit=8),
            available_minutes=avail_mins,
        )

    @app.route("/settings", methods=["GET", "POST"])
    @login_required
    def settings():
        goal_form = DailyGoalForm(obj=current_user)
        pw_form = ChangePasswordForm()
        if request.method == "POST":
            action = request.form.get("action")
            if action == "password" and pw_form.validate_on_submit():
                if not current_user.check_password(pw_form.current_password.data):
                    flash("Current password is incorrect.", "danger")
                else:
                    current_user.set_password(pw_form.new_password.data)
                    db.session.commit()
                    flash("Your password has been updated.", "success")
                    return redirect(url_for("settings"))
            elif action == "goals" and goal_form.validate_on_submit():
                current_user.daily_goal_minutes = goal_form.daily_goal_minutes.data
                current_user.daily_goal_tasks = goal_form.daily_goal_tasks.data
                db.session.commit()
                flash("Daily goals updated.", "success")
                return redirect(url_for("settings"))
        return render_template("settings.html", goal_form=goal_form, pw_form=pw_form)

    @app.route("/goals", methods=["POST"])
    @login_required
    def update_goals():
        form = DailyGoalForm()
        if form.validate_on_submit():
            current_user.daily_goal_minutes = form.daily_goal_minutes.data
            current_user.daily_goal_tasks = form.daily_goal_tasks.data
            db.session.commit()
            flash(
                f"Daily learning goal updated: {current_user.daily_goal_tasks} tasks & {current_user.daily_goal_minutes} minutes.",
                "success",
            )
        else:
            flash("Enter valid daily goals (5-720 minutes, 1-50 tasks).", "danger")
        return redirect(url_for("dashboard"))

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
        paths = {s.id: get_skill_learning_path(s) for s in items}
        return render_template("skills.html", form=form, items=items, paths=paths)

    @app.route("/skills/<int:skill_id>/starter-path", methods=["POST"])
    @login_required
    def starter_path(skill_id: int):
        skill = Skill.query.filter_by(id=skill_id, owner_id=current_user.id).first_or_404()
        created = seed_starter_path_for_skill(skill)
        db.session.commit()
        if created > 0:
            flash(
                f"Generated {created} Smart Learning Path topics for '{skill.name}'.",
                "success",
            )
        else:
            flash(f"'{skill.name}' already has the starter path topics.", "info")
        return redirect(url_for("topics", skill_id=skill.id))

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
                level=form.level.data,
                order_index=form.order_index.data or 0,
                status=form.status.data,
                notes=(form.notes.data or "").strip(),
                last_revised_at=utcnow() if form.status.data == "Completed" else None,
            )
            db.session.add(topic)
            db.session.commit()
            flash(f"Topic '{topic.name}' added to {topic.level} path.", "success")
            return redirect(url_for("topics", skill_id=skill.id))

        weak_ids = {
            a.topic_id
            for a in QuizAttempt.query.filter_by(user_id=current_user.id, needs_revision=True).all()
            if a.topic_id is not None
        }
        path_info = get_skill_learning_path(skill, weak_topic_ids=weak_ids)
        return render_template(
            "topics.html",
            skill=skill,
            form=form,
            path_info=path_info,
            items=skill.topics,
        )

    @app.route("/topics/<int:topic_id>/toggle", methods=["POST"])
    @login_required
    def toggle_topic(topic_id: int):
        topic = (
            Topic.query.join(Skill)
            .filter(Topic.id == topic_id, Skill.owner_id == current_user.id)
            .first_or_404()
        )
        if topic.status == "Completed":
            topic.status = "In Progress"
            flash(f"Topic '{topic.name}' moved back to In Progress.", "info")
        else:
            topic.status = "Completed"
            topic.last_revised_at = utcnow()
            flash(f"Completed topic '{topic.name}' in Smart Learning Path!", "success")
        db.session.commit()
        build_dashboard_metrics(current_user.id)
        return redirect(_safe_redirect_target("topics", skill_id=topic.skill_id))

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
            was_completed = topic.status == "Completed"
            topic.name = form.name.data.strip()
            topic.level = form.level.data
            topic.order_index = form.order_index.data or 0
            topic.status = form.status.data
            topic.notes = (form.notes.data or "").strip()
            if topic.status == "Completed" and not was_completed:
                topic.last_revised_at = utcnow()
            db.session.commit()
            flash(f"Topic '{topic.name}' updated.", "success")
            return redirect(url_for("topics", skill_id=topic.skill_id))
        return render_template("edit_topic.html", form=form, topic=topic)

    @app.route("/topics/<int:topic_id>/revise", methods=["POST"])
    @login_required
    def revise_topic(topic_id: int):
        topic = (
            Topic.query.join(Skill)
            .filter(Topic.id == topic_id, Skill.owner_id == current_user.id)
            .first_or_404()
        )
        topic.last_revised_at = utcnow()
        QuizAttempt.query.filter_by(user_id=current_user.id, topic_id=topic.id).update(
            {"needs_revision": False}
        )
        db.session.commit()
        flash(f"Marked '{topic.name}' as revised today.", "success")
        return redirect(_safe_redirect_target("topics", skill_id=topic.skill_id))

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
            flash("Reopen the task before starting a new learning session.", "warning")
        elif task.started_at is not None:
            flash(f"Session timer is already running for '{task.title}'.", "info")
        elif task.is_paused:
            resume_task_session(task)
            db.session.commit()
            flash(f"Resumed learning session for '{task.title}'.", "info")
        else:
            start_task_session(task)
            db.session.commit()
            flash(f"Learning session started for '{task.title}'.", "info")
        return redirect(_safe_redirect_target("tasks", skill_id=task.skill_id))

    @app.route("/tasks/<int:task_id>/pause", methods=["POST"])
    @login_required
    def pause_task(task_id: int):
        task = (
            Task.query.join(Skill)
            .filter(Task.id == task_id, Skill.owner_id == current_user.id)
            .first_or_404()
        )
        if task.started_at is None:
            flash("Timer is not currently running.", "warning")
        else:
            banked = pause_task_session(task)
            db.session.commit()
            flash(f"Paused '{task.title}' at {format_duration(banked)} active time.", "info")
        return redirect(_safe_redirect_target("tasks", skill_id=task.skill_id))

    @app.route("/tasks/<int:task_id>/resume", methods=["POST"])
    @login_required
    def resume_task(task_id: int):
        task = (
            Task.query.join(Skill)
            .filter(Task.id == task_id, Skill.owner_id == current_user.id)
            .first_or_404()
        )
        if task.status == "Completed":
            flash("Reopen the task first before resuming.", "warning")
        elif not task.is_paused:
            if task.started_at is None:
                start_task_session(task)
                db.session.commit()
        else:
            resume_task_session(task)
            db.session.commit()
            flash(f"Resumed learning session for '{task.title}'.", "info")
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
        build_dashboard_metrics(current_user.id)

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

    @app.route("/focus")
    @app.route("/focus/<int:task_id>")
    @login_required
    def focus_mode(task_id: int | None = None):
        pending_tasks = (
            Task.query.join(Skill)
            .filter(Skill.owner_id == current_user.id, Task.status != "Completed")
            .order_by(Task.started_at.is_(None), Task.is_paused.desc(), Task.id.asc())
            .all()
        )
        selected_task = None
        if task_id is not None:
            selected_task = (
                Task.query.join(Skill)
                .filter(Task.id == task_id, Skill.owner_id == current_user.id)
                .first_or_404()
            )
        elif pending_tasks:
            selected_task = pending_tasks[0]

        return render_template(
            "focus.html",
            task=selected_task,
            pending_tasks=pending_tasks,
            elapsed_seconds=active_elapsed_seconds(selected_task) if selected_task else None,
        )

    @app.route("/quizzes", methods=["GET", "POST"])
    @login_required
    def quizzes():
        user_skills = Skill.query.filter_by(owner_id=current_user.id).order_by(Skill.name.asc()).all()
        attempts = (
            QuizAttempt.query.filter_by(user_id=current_user.id)
            .order_by(QuizAttempt.created_at.desc())
            .limit(10)
            .all()
        )
        active_quiz = session.get("active_quiz")
        last_result = None

        if request.method == "POST":
            action = request.form.get("action", "generate")
            if action == "generate":
                skill_id = request.form.get("skill_id", type=int)
                topic_id = request.form.get("topic_id", type=int)
                topic = None

                if topic_id:
                    topic = (
                        Topic.query.join(Skill)
                        .filter(Topic.id == topic_id, Skill.owner_id == current_user.id)
                        .first()
                    )
                    if topic is None:
                        abort(400)
                    skill = topic.skill
                else:
                    skill = Skill.query.filter_by(id=skill_id, owner_id=current_user.id).first()

                if skill is None:
                    flash("Select a skill to start a Knowledge Test.", "warning")
                    return redirect(url_for("quizzes"))

                questions, source = generate_quiz_questions(skill, topic=topic, count=3)
                active_quiz = {
                    "skill_id": skill.id,
                    "skill_name": skill.name,
                    "topic_id": topic.id if topic else None,
                    "topic_name": topic.name if topic else f"{skill.name} Review",
                    "source": source,
                    "questions": questions,
                }
                session["active_quiz"] = active_quiz
                return redirect(url_for("quizzes"))

            if action == "submit":
                if not active_quiz:
                    flash("Generate a quiz first before submitting answers.", "warning")
                    return redirect(url_for("quizzes"))
                questions = active_quiz["questions"]
                graded = grade_quiz_submission(questions, request.form)

                topic_id = active_quiz.get("topic_id")
                if topic_id and not graded["needs_revision"]:
                    topic_obj = (
                        Topic.query.join(Skill)
                        .filter(Topic.id == topic_id, Skill.owner_id == current_user.id)
                        .first()
                    )
                    if topic_obj:
                        topic_obj.last_revised_at = utcnow()

                attempt = QuizAttempt(
                    user_id=current_user.id,
                    skill_id=active_quiz.get("skill_id"),
                    topic_id=topic_id,
                    skill_name=active_quiz["skill_name"],
                    topic_name=active_quiz["topic_name"],
                    score=graded["score"],
                    total_questions=graded["total"],
                    needs_revision=graded["needs_revision"],
                    details_json=json.dumps(graded["results"]),
                )
                db.session.add(attempt)
                db.session.commit()
                build_dashboard_metrics(current_user.id)
                session.pop("active_quiz", None)
                active_quiz = None
                last_result = {
                    "skill_name": attempt.skill_name,
                    "topic_name": attempt.topic_name,
                    **graded,
                }
                attempts = (
                    QuizAttempt.query.filter_by(user_id=current_user.id)
                    .order_by(QuizAttempt.created_at.desc())
                    .limit(10)
                    .all()
                )
                flash(
                    f"Quiz graded: {graded['score']}/{graded['total']} ({graded['percentage']}%).",
                    "success" if not graded["needs_revision"] else "warning",
                )

        return render_template(
            "quizzes.html",
            skills=user_skills,
            active_quiz=active_quiz,
            last_result=last_result,
            attempts=attempts,
        )

    @app.route("/mentor/ask", methods=["POST"])
    @login_required
    def mentor_ask():
        prompt = (request.form.get("prompt") or "").strip()
        wants_json = request.headers.get("X-Requested-With") == "fetch"
        if not prompt:
            if wants_json:
                return jsonify({"error": "Type a question or request first."}), 400
            flash("Type a question or request for your Learning Mentor.", "warning")
            return redirect(_safe_redirect_target("dashboard"))

        user_msg = MentorMessage(
            user_id=current_user.id,
            role="user",
            content=prompt,
            source="user",
        )
        db.session.add(user_msg)

        reply_text, source, suggested_action = generate_mentor_reply(current_user, prompt)
        assistant_msg = MentorMessage(
            user_id=current_user.id,
            role="assistant",
            content=reply_text,
            source=source,
            suggested_action_json=json.dumps(suggested_action) if suggested_action else None,
        )
        db.session.add(assistant_msg)
        db.session.commit()

        if wants_json:
            return (
                jsonify(
                    {
                        "message_id": assistant_msg.id,
                        "reply": reply_text,
                        "source": source,
                        "action": suggested_action,
                    }
                ),
                200,
            )

        target = _safe_redirect_target("dashboard")
        sep = "&" if "?" in target else "?"
        return redirect(f"{target}{sep}chat=open#mentor-panel")

    @app.route("/mentor/confirm/<int:message_id>", methods=["POST"])
    @login_required
    def mentor_confirm(message_id: int):
        msg = MentorMessage.query.filter_by(
            id=message_id, user_id=current_user.id
        ).first_or_404()
        ok, status_text = execute_confirmed_mentor_action(current_user, msg)
        flash(status_text, "success" if ok else "warning")
        return redirect(_safe_redirect_target("dashboard"))

    @app.route("/history")
    @login_required
    def history():
        skill_filter_id = request.args.get("skill_id", type=int)
        status_filter = request.args.get("status", "all").lower()
        date_from_str = (request.args.get("date_from") or "").strip()
        date_to_str = (request.args.get("date_to") or "").strip()
        date_from = _parse_iso_date(date_from_str)
        date_to = _parse_iso_date(date_to_str)

        user_skills = Skill.query.filter_by(owner_id=current_user.id).order_by(Skill.name.asc()).all()

        query = TaskCompletionLog.query.filter_by(user_id=current_user.id)
        if skill_filter_id:
            query = query.filter_by(skill_id=skill_filter_id)
        if status_filter == "completed":
            query = query.filter_by(is_reopened=False)
        elif status_filter == "reopened":
            query = query.filter_by(is_reopened=True)
        if date_from is not None:
            query = query.filter(
                TaskCompletionLog.completed_at
                >= datetime.combine(date_from, time.min, tzinfo=timezone.utc)
            )
        if date_to is not None:
            query = query.filter(
                TaskCompletionLog.completed_at
                <= datetime.combine(date_to, time.max, tzinfo=timezone.utc)
            )

        logs = query.order_by(
            TaskCompletionLog.completed_at.desc(), TaskCompletionLog.id.desc()
        ).all()
        tracked_seconds = sum(
            int(log.duration_seconds) for log in logs if log.duration_seconds is not None
        )
        timed_sessions = sum(1 for log in logs if log.duration_seconds is not None)

        quiz_by_skill: dict[int, QuizAttempt] = {}
        for qa in (
            QuizAttempt.query.filter_by(user_id=current_user.id)
            .order_by(QuizAttempt.created_at.desc())
            .all()
        ):
            if qa.skill_id and qa.skill_id not in quiz_by_skill:
                quiz_by_skill[qa.skill_id] = qa

        weekly = build_dashboard_metrics(current_user.id)

        return render_template(
            "history.html",
            logs=logs,
            skills=user_skills,
            selected_skill_id=skill_filter_id,
            status_filter=status_filter,
            date_from=date_from_str,
            date_to=date_to_str,
            total_sessions=len(logs),
            timed_sessions=timed_sessions,
            total_tracked_label=format_duration(tracked_seconds) if tracked_seconds > 0 else "Unavailable",
            quiz_by_skill=quiz_by_skill,
            weekly=weekly,
        )

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("404.html"), 404
