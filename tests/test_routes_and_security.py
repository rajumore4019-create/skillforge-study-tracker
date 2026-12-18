import re
from datetime import date, timedelta

from app import create_app, db
from app.models import Skill, Task, Topic, User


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

    assert client.get("/").status_code == 302
    assert "/login" in client.get("/").headers["Location"]
    for protected in ("/dashboard", "/skills", "/tasks", "/skills/1/topics"):
        res = client.get(protected)
        assert res.status_code == 302
        assert "/login" in res.headers["Location"]

    not_found = client.get("/does-not-exist")
    assert not_found.status_code == 404


def test_csrf_protected_register_login_and_logout(tmp_path):
    app = _make_app(tmp_path, csrf_enabled=True)
    client = app.test_client()

    # Missing CSRF token must be rejected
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

    # Valid CSRF token succeeds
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
    assert b"Good to see you, Alice." in res.data

    # Log out with CSRF
    logout_csrf = _extract_csrf(res.data)
    logged_out = client.post("/logout", data={"csrf_token": logout_csrf}, follow_redirects=True)
    assert b"Welcome back." in logged_out.data

    # Log back in with CSRF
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
    assert b"Good to see you, Alice." in logged_in.data


def test_auth_validation_rejects_duplicate_email_and_bad_credentials(tmp_path):
    app = _make_app(tmp_path)
    client = app.test_client()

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


def test_full_skills_topics_tasks_dashboard_and_topic_detach(tmp_path):
    app = _make_app(tmp_path)
    client = app.test_client()
    _register(client, "Priya", "priya@example.com")

    # Create skill
    client.post(
        "/skills",
        data={"name": "PostgreSQL", "category": "Database", "status": "Learning", "description": "SQL"},
        follow_redirects=True,
    )
    with app.app_context():
        skill = Skill.query.filter_by(name="PostgreSQL").first()
        assert skill is not None
        skill_id = skill.id

    # Create topic
    client.post(
        f"/skills/{skill_id}/topics",
        data={"name": "Indexing", "status": "Learning", "notes": "B-tree vs GIN"},
        follow_redirects=True,
    )
    with app.app_context():
        topic = Topic.query.filter_by(skill_id=skill_id, name="Indexing").first()
        assert topic is not None
        topic_id = topic.id

    # Add overdue task + completed task
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    client.post(
        f"/tasks?skill_id={skill_id}",
        data={
            "skill_id": str(skill_id),
            "topic_id": str(topic_id),
            "title": "Read EXPLAIN ANALYZE docs",
            "due_date": yesterday,
            "priority": "High",
        },
        follow_redirects=True,
    )

    with app.app_context():
        task = Task.query.filter_by(skill_id=skill_id).first()
        assert task is not None
        assert task.topic_id == topic_id
        task_id = task.id

    dash = client.get("/dashboard")
    assert dash.status_code == 200
    assert b"PostgreSQL" in dash.data

    # Complete and reopen task
    client.post(f"/tasks/{task_id}/complete", follow_redirects=True)
    with app.app_context():
        assert db.session.get(Task, task_id).status == "Completed"
    client.post(f"/tasks/{task_id}/complete", follow_redirects=True)
    with app.app_context():
        assert db.session.get(Task, task_id).status == "In Progress"

    # Deleting topic keeps task with topic_id=None
    client.post(f"/topics/{topic_id}/delete", follow_redirects=True)
    with app.app_context():
        assert db.session.get(Topic, topic_id) is None
        kept_task = db.session.get(Task, task_id)
        assert kept_task is not None
        assert kept_task.topic_id is None

    # Delete task then delete skill
    client.post(f"/tasks/{task_id}/delete", follow_redirects=True)
    with app.app_context():
        assert db.session.get(Task, task_id) is None

    client.post(f"/skills/{skill_id}/delete", follow_redirects=True)
    with app.app_context():
        assert db.session.get(Skill, skill_id) is None


def test_per_user_data_isolation_blocks_cross_user_access(tmp_path):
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
        data={"skill_id": str(skill_a_id), "topic_id": "0", "title": "Secret Task", "priority": "High"},
        follow_redirects=True,
    )
    with app.app_context():
        task_a_id = Task.query.filter_by(skill_id=skill_a_id).first().id

    _register(client_b, "User B", "b@example.com")
    assert client_b.get(f"/skills/{skill_a_id}/topics").status_code == 404
    assert client_b.post(f"/skills/{skill_a_id}/delete").status_code == 404
    assert client_b.post(f"/topics/{topic_a_id}/delete").status_code == 404
    assert client_b.post(f"/tasks/{task_a_id}/complete").status_code == 404
    assert client_b.post(f"/tasks/{task_a_id}/delete").status_code == 404

    with app.app_context():
        assert db.session.get(Skill, skill_a_id) is not None
        assert db.session.get(Topic, topic_a_id) is not None
        assert db.session.get(Task, task_a_id) is not None
