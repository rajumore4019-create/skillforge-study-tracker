from datetime import date
from flask import render_template, redirect, url_for, flash, request, abort, jsonify
from flask_login import current_user, login_user, logout_user, login_required
from sqlalchemy import inspect, text
from app import db
from app.models import User, Skill, Topic, Task
from app.forms import RegisterForm, LoginForm, SkillForm, TopicForm, TaskForm


def register_routes(app):
    @app.route("/health")
    def health():
        try:
            db.session.execute(text("SELECT 1"))
            if not inspect(db.engine).has_table("user"):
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
                flash("Welcome to SkillForge. Your account is ready.", "success")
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
        skills = Skill.query.filter_by(owner_id=current_user.id).order_by(Skill.created_at.desc()).all()
        skill_ids = [s.id for s in skills]
        topics_count = Topic.query.join(Skill).filter(Skill.owner_id == current_user.id).count()
        tasks = Task.query.join(Skill).filter(Skill.owner_id == current_user.id).all()
        completed = sum(1 for task in tasks if task.status == "Completed")
        pending = len(tasks) - completed
        overdue = sum(1 for task in tasks if task.due_date and task.due_date < date.today() and task.status != "Completed")
        return render_template("dashboard.html", skills=skills, topics_count=topics_count, tasks_count=len(tasks), completed=completed, pending=pending, overdue=overdue)

    @app.route("/skills", methods=["GET", "POST"])
    @login_required
    def skills():
        form = SkillForm()
        if form.validate_on_submit():
            skill = Skill(owner_id=current_user.id, name=form.name.data.strip(), category=form.category.data.strip() or "General", status=form.status.data, description=form.description.data or "")
            db.session.add(skill)
            db.session.commit()
            flash("Skill created.", "success")
            return redirect(url_for("skills"))
        items = Skill.query.filter_by(owner_id=current_user.id).order_by(Skill.name.asc()).all()
        return render_template("skills.html", form=form, items=items)

    @app.route("/skills/<int:skill_id>/delete", methods=["POST"])
    @login_required
    def delete_skill(skill_id):
        skill = Skill.query.filter_by(id=skill_id, owner_id=current_user.id).first_or_404()
        db.session.delete(skill)
        db.session.commit()
        flash("Skill and its related topics/tasks were deleted.", "info")
        return redirect(url_for("skills"))

    @app.route("/skills/<int:skill_id>/topics", methods=["GET", "POST"])
    @login_required
    def topics(skill_id):
        skill = Skill.query.filter_by(id=skill_id, owner_id=current_user.id).first_or_404()
        form = TopicForm()
        if form.validate_on_submit():
            topic = Topic(skill_id=skill.id, name=form.name.data.strip(), status=form.status.data, notes=form.notes.data or "")
            db.session.add(topic)
            db.session.commit()
            flash("Topic added.", "success")
            return redirect(url_for("topics", skill_id=skill.id))
        return render_template("topics.html", skill=skill, form=form, items=Topic.query.filter_by(skill_id=skill.id).order_by(Topic.created_at.desc()).all())

    @app.route("/topics/<int:topic_id>/delete", methods=["POST"])
    @login_required
    def delete_topic(topic_id):
        topic = Topic.query.join(Skill).filter(Topic.id == topic_id, Skill.owner_id == current_user.id).first_or_404()
        skill_id = topic.skill_id
        # Keep tasks and detach them from the topic.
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
        selected_skill_id = request.args.get("skill_id", type=int) or (user_skills[0].id if user_skills else None)
        selected_skill = next((s for s in user_skills if s.id == selected_skill_id), None)
        if selected_skill:
            topic_choices = [(0, "No topic")] + [(t.id, t.name) for t in selected_skill.topics]
            form.topic_id.choices = topic_choices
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
                task = Task(skill_id=skill.id, topic_id=topic_id, title=form.title.data.strip(), due_date=form.due_date.data, priority=form.priority.data)
                db.session.add(task)
                db.session.commit()
                flash("Task added.", "success")
                return redirect(url_for("tasks", skill_id=skill.id))
        query = Task.query.join(Skill).filter(Skill.owner_id == current_user.id)
        if selected_skill:
            query = query.filter(Task.skill_id == selected_skill.id)
        task_items = query.order_by(Task.due_date.is_(None), Task.due_date.asc(), Task.created_at.desc()).all()
        return render_template("tasks.html", form=form, skills=user_skills, selected_skill=selected_skill, items=task_items)

    @app.route("/tasks/<int:task_id>/complete", methods=["POST"])
    @login_required
    def complete_task(task_id):
        task = Task.query.join(Skill).filter(Task.id == task_id, Skill.owner_id == current_user.id).first_or_404()
        task.status = "Completed" if task.status != "Completed" else "In Progress"
        db.session.commit()
        flash("Task status updated.", "success")
        return redirect(request.referrer or url_for("tasks"))

    @app.route("/tasks/<int:task_id>/delete", methods=["POST"])
    @login_required
    def delete_task(task_id):
        task = Task.query.join(Skill).filter(Task.id == task_id, Skill.owner_id == current_user.id).first_or_404()
        db.session.delete(task)
        db.session.commit()
        flash("Task deleted.", "info")
        return redirect(request.referrer or url_for("tasks"))

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("404.html"), 404
