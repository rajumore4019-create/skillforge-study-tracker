import re
from datetime import date, datetime, timedelta, timezone

from app import create_app, db
from app.models import Skill, Task, TaskCompletionLog, Topic, User, format_duration
from app.services import build_dashboard_metrics, complete_or_reopen_task


def _make_app(tmp_path, csrf_enabled: bool = False):
    app = create_app(
        {
            "TESTING": True,
            "WTF_CSRF_ENABLED": csrf_enabled,
            "SECRET_KEY": "test-secret-key",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'routes.db'}",
        }
    )
    with app.app_context():
        db.create_all()
    return app


def _extract_csrf(html: bytes) -> str:
    match = re.search(rb'name="csrf_token"[^>]*value="([^"]+)"', html)
    assert match is not None, "Expected csrf_token hidden field in HTML"
    return match.group(1).decode("utf-8")


def _register(client, name: str, email: str, password: str = "StrongPass123!"):
    return client.post(
        "/register",
        data={
            "name": name,
            "email": email,
            "password": password,
            "confirm_password": password,
        },
        follow_redirects=True,
    )


def test_unauthenticated_redirects_and_404_page(tmp_path):
    app = _make_app(tmp_path)
    client = app.test_client()

    root = client.get("/")
    assert root.status_code == 302
    assert "/login" in root.headers["Location"]

    for protected in ("/dashboard", "/skills", "/tasks", "/history", "/skills/1/topics"):
        res = client.get(protected)
        assert res.status_code == 302
        assert "/login" in res.headers["Location"]

    not_found = client.get("/does-not-exist")
    assert not_found.status_code == 404
    assert b"404" in not_found.data


def test_csrf_protected_register_login_and_logout(tmp_path):
    app = _make_app(tmp_path, csrf_enabled=True)
    client = app.test_client()

    no_csrf = client.post(
        "/register",
        data={
            "name": "Alice",
            "email": "alice@example.com",
            "password": "StrongPass123!",
            "confirm_password": "StrongPass123!",
        },
    )
    assert no_csrf.status_code == 400

    reg_page = client.get("/register")
    csrf = _extract_csrf(reg_page.data)
    res = client.post(
        "/register",
        data={
            "csrf_token": csrf,
            "name": "Alice",
            "email": "alice@example.com",
            "password": "StrongPass123!",
            "confirm_password": "StrongPass123!",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Welcome back, Alice" in res.data

    logout_csrf = _extract_csrf(res.data)
    logged_out = client.post("/logout", data={"csrf_token": logout_csrf}, follow_redirects=True)
    assert b"Log in to SkillForge" in logged_out.data

    login_csrf = _extract_csrf(logged_out.data)
    logged_in = client.post(
        "/login",
        data={
            "csrf_token": login_csrf,
            "email": "alice@example.com",
            "password": "StrongPass123!",
        },
        follow_redirects=True,
    )
    assert logged_in.status_code == 200
    assert b"Welcome back, Alice" in logged_in.data


def test_auth_validation_rejects_short_mismatch_duplicate_and_bad_login(tmp_path):
    app = _make_app(tmp_path)
    client = app.test_client()

    short_pw = _register(client, "Alice", "alice@example.com", password="123")
    assert b"Use at least 8 characters." in short_pw.data

    mismatch = client.post(
        "/register",
        data={
            "name": "Alice",
            "email": "alice@example.com",
            "password": "StrongPass123!",
            "confirm_password": "DifferentPass123!",
        },
        follow_redirects=True,
    )
    assert b"Passwords do not match." in mismatch.data

    _register(client, "Alice", "alice@example.com")
    client.post("/logout")

    dup = _register(client, "Alice 2", "ALICE@example.com")
    assert b"An account with that email already exists." in dup.data

    bad_login = client.post(
        "/login",
        data={"email": "alice@example.com", "password": "WrongPassword!"},
        follow_redirects=True,
    )
    assert b"Email or password is incorrect." in bad_login.data


def test_edit_skill_topic_and_task_crud_and_topic_detach(tmp_path):
    app = _make_app(tmp_path)
    client = app.test_client()
    _register(client, "Priya", "priya@example.com")

    client.post(
        "/skills",
        data={
            "name": "PostgreSQL",
            "category": "Database",
            "status": "Learning",
            "description": "SQL",
        },
        follow_redirects=True,
    )
    with app.app_context():
        skill = Skill.query.filter_by(name="PostgreSQL").first()
        assert skill is not None
        skill_id = skill.id

    # Edit skill
    edit_skill_res = client.post(
        f"/skills/{skill_id}/edit",
        data={
            "name": "PostgreSQL 16",
            "category": "Backend DB",
            "status": "Practicing",
            "description": "Indexes & tuning",
        },
        follow_redirects=True,
    )
    assert edit_skill_res.status_code == 200
    assert b"PostgreSQL 16" in edit_skill_res.data

    # Create & edit topic
    client.post(
        f"/skills/{skill_id}/topics",
        data={"name": "Indexing", "status": "Learning", "notes": "B-tree"},
        follow_redirects=True,
    )
    with app.app_context():
        topic_id = Topic.query.filter_by(skill_id=skill_id, name="Indexing").first().id

    edit_topic_res = client.post(
        f"/topics/{topic_id}/edit",
        data={"name": "B-Tree Indexing", "status": "Practicing", "notes": "GIN & B-tree"},
        follow_redirects=True,
    )
    assert edit_topic_res.status_code == 200
    assert b"B-Tree Indexing" in edit_topic_res.data

    # Create & edit task
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    client.post(
        f"/tasks?skill_id={skill_id}",
        data={
            "skill_id": str(skill_id),
            "topic_id": str(topic_id),
            "title": "Read EXPLAIN docs",
            "due_date": yesterday,
            "priority": "High",
        },
        follow_redirects=True,
    )
    with app.app_context():
        task_id = Task.query.filter_by(skill_id=skill_id).first().id

    edit_task_res = client.post(
        f"/tasks/{task_id}/edit",
        data={
            "title": "Read EXPLAIN ANALYZE docs",
            "topic_id": str(topic_id),
            "due_date": yesterday,
            "priority": "Critical",
        },
        follow_redirects=True,
    )
    assert edit_task_res.status_code == 200
    assert b"Read EXPLAIN ANALYZE docs" in edit_task_res.data

    # Delete topic keeps task intact with topic_id=None
    client.post(f"/topics/{topic_id}/delete", follow_redirects=True)
    with app.app_context():
        assert db.session.get(Topic, topic_id) is None
        kept = db.session.get(Task, task_id)
        assert kept is not None
        assert kept.topic_id is None

    # Delete task then delete skill
    client.post(f"/tasks/{task_id}/delete", follow_redirects=True)
    with app.app_context():
        assert db.session.get(Task, task_id) is None

    client.post(f"/skills/{skill_id}/delete", follow_redirects=True)
    with app.app_context():
        assert db.session.get(Skill, skill_id) is None


def test_task_completion_timestamps_timer_duration_reopen_and_dashboard_math(tmp_path):
    app = _make_app(tmp_path)
    client = app.test_client()
    _register(client, "Rohan", "rohan@example.com")

    client.post(
        "/skills",
        data={"name": "Python", "category": "Programming", "status": "Learning"},
        follow_redirects=True,
    )
    with app.app_context():
        user = User.query.filter_by(email="rohan@example.com").first()
        skill = Skill.query.filter_by(owner_id=user.id).first()
        skill_id = skill.id
        user_id = user.id

    # Task 1: completed without timer -> duration_seconds MUST stay None ("Unavailable")
    client.post(
        f"/tasks?skill_id={skill_id}",
        data={
            "skill_id": str(skill_id),
            "topic_id": "0",
            "title": "Learn Python Loops",
            "priority": "High",
        },
        follow_redirects=True,
    )
    # Task 2: completed with timer -> records exact elapsed duration
    client.post(
        f"/tasks?skill_id={skill_id}",
        data={
            "skill_id": str(skill_id),
            "topic_id": "0",
            "title": "Practice List Comprehensions",
            "priority": "Medium",
        },
        follow_redirects=True,
    )
    # Task 3: stays pending + overdue
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    client.post(
        f"/tasks?skill_id={skill_id}",
        data={
            "skill_id": str(skill_id),
            "topic_id": "0",
            "title": "Build CLI Parser",
            "due_date": yesterday,
            "priority": "Low",
        },
        follow_redirects=True,
    )

    with app.app_context():
        t1 = Task.query.filter_by(title="Learn Python Loops").first()
        t2 = Task.query.filter_by(title="Practice List Comprehensions").first()
        t1_id, t2_id = t1.id, t2.id

    # Complete Task 1 directly without starting timer
    res1 = client.post(f"/tasks/{t1_id}/complete", follow_redirects=True)
    assert res1.status_code == 200
    assert b"Time spent: Unavailable" in res1.data

    with app.app_context():
        t1_db = db.session.get(Task, t1_id)
        assert t1_db.status == "Completed"
        assert t1_db.completed_at is not None
        assert t1_db.duration_seconds is None

        # Start Task 2 timer 45 minutes in the past to deterministically verify duration math
        t2_db = db.session.get(Task, t2_id)
        t2_db.started_at = datetime.now(timezone.utc) - timedelta(minutes=45)
        db.session.commit()

        fixed_now = datetime.now(timezone.utc)
        action, log2 = complete_or_reopen_task(t2_db, now=fixed_now)
        db.session.commit()
        assert action == "completed"
        assert log2 is not None
        assert 2695 <= log2.duration_seconds <= 2705
        assert format_duration(log2.duration_seconds).startswith("45m")

        metrics = build_dashboard_metrics(user_id, today=fixed_now.date())
        assert metrics["total_skills"] == 1
        assert metrics["completed_tasks"] == 2
        assert metrics["pending_tasks"] == 1
        assert metrics["overdue_tasks"] == 1
        assert metrics["completion_pct"] == 67
        assert metrics["total_learning_hours"] == 0.8
        assert metrics["completed_today"] == 2
        assert metrics["weekly_total_completed"] == 2
        assert len(metrics["weekly_activity"]) == 7

    # Reopen Task 1 via checkbox/button -> status becomes Pending, history log preserved!
    reopen_res = client.post(f"/tasks/{t1_id}/complete", follow_redirects=True)
    assert b"Completion history preserved." in reopen_res.data

    with app.app_context():
        t1_reopened = db.session.get(Task, t1_id)
        assert t1_reopened.status == "Pending"
        assert t1_reopened.completed_at is None
        logs = TaskCompletionLog.query.filter_by(task_id=t1_id).all()
        assert len(logs) == 1
        assert logs[0].is_reopened is True

    # Learning History page renders both timed duration and Unavailable + Reopened badge
    hist_res = client.get("/history")
    assert hist_res.status_code == 200
    assert b"Learn Python Loops" in hist_res.data
    assert b"Practice List Comprehensions" in hist_res.data
    assert b"Unavailable" in hist_res.data
    assert b"Reopened Later" in hist_res.data

    # Start timer route works cleanly via HTTP POST
    start_res = client.post(f"/tasks/{t1_id}/start", follow_redirects=True)
    assert start_res.status_code == 200
    assert b"Learning timer started" in start_res.data


def test_per_user_data_isolation_and_open_redirect_protection(tmp_path):
    app = _make_app(tmp_path)
    client_a = app.test_client()
    client_b = app.test_client()

    _register(client_a, "User A", "a@example.com")
    client_a.post(
        "/skills",
        data={"name": "Private Skill", "category": "Backend", "status": "Learning"},
        follow_redirects=True,
    )
    with app.app_context():
        skill_a = Skill.query.join(User).filter(User.email == "a@example.com").first()
        skill_a_id = skill_a.id
    client_a.post(
        f"/skills/{skill_a_id}/topics",
        data={"name": "Private Topic", "status": "Learning"},
        follow_redirects=True,
    )
    with app.app_context():
        topic_a_id = Topic.query.filter_by(skill_id=skill_a_id).first().id
    client_a.post(
        f"/tasks?skill_id={skill_a_id}",
        data={
            "skill_id": str(skill_a_id),
            "topic_id": "0",
            "title": "Secret Task",
            "priority": "High",
        },
        follow_redirects=True,
    )
    with app.app_context():
        task_a_id = Task.query.filter_by(skill_id=skill_a_id).first().id

    # Open redirect attempt in `next` must fall back to internal route
    safe_red = client_a.post(
        f"/tasks/{task_a_id}/start",
        data={"next": "https://evil.example.com/phish"},
        follow_redirects=False,
    )
    assert safe_red.status_code == 302
    assert "evil.example.com" not in safe_red.headers["Location"]

    # User B cannot view, edit, start, complete, or delete any of User A's records
    _register(client_b, "User B", "b@example.com")
    assert client_b.get(f"/skills/{skill_a_id}/edit").status_code == 404
    assert client_b.post(f"/skills/{skill_a_id}/delete").status_code == 404
    assert client_b.get(f"/skills/{skill_a_id}/topics").status_code == 404
    assert client_b.get(f"/topics/{topic_a_id}/edit").status_code == 404
    assert client_b.post(f"/topics/{topic_a_id}/delete").status_code == 404
    assert client_b.get(f"/tasks/{task_a_id}/edit").status_code == 404
    assert client_b.post(f"/tasks/{task_a_id}/start").status_code == 404
    assert client_b.post(f"/tasks/{task_a_id}/complete").status_code == 404
    assert client_b.post(f"/tasks/{task_a_id}/delete").status_code == 404

    with app.app_context():
        assert db.session.get(Skill, skill_a_id) is not None
        assert db.session.get(Topic, topic_a_id) is not None
        assert db.session.get(Task, task_a_id) is not None


def test_dashboard_and_responsive_navigation_markup(tmp_path):
    app = _make_app(tmp_path)
    client = app.test_client()
    _register(client, "Maya", "maya@example.com")

    dash = client.get("/dashboard")
    assert dash.status_code == 200
    html = dash.data.decode("utf-8")

    # Mobile drawer, viewport meta, all 10 dashboard elements, zero placeholder '#' hrefs
    assert 'name="viewport"' in html
    assert 'id="navOpen"' in html
    assert 'id="sidebar"' in html
    assert 'href="#"' not in html
    for label in (
        "Total Learning Hours",
        "Total Skills",
        "Total Topics",
        "Completed Tasks",
        "Pending Tasks",
        "Overall Completion",
        "Daily Learning Progress",
        "Weekly Learning Activity",
        "Upcoming Learning Tasks",
        "Recent Completed Tasks",
    ):
        assert label in html
