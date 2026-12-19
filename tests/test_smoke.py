from app import create_app, db
from config import normalize_database_url


def test_app_starts_and_register_page_loads(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "WTF_CSRF_ENABLED": False,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
        }
    )

    with app.app_context():
        db.create_all()

    client = app.test_client()

    response = client.get("/register")

    assert response.status_code == 200
    assert b"Create your account" in response.data


def test_health_endpoint_returns_200(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'health.db'}",
        }
    )
    with app.app_context():
        db.create_all()

    client = app.test_client()

    response = client.get("/health")
    assert response.status_code == 200
    data = response.get_json()
    assert data["status"] == "ok"
    assert data["database"] == "connected"
    assert data["engine"] == "sqlite"
    assert "env_var_present" in data


def test_auto_migration_on_boot_enables_register_without_manual_steps(tmp_path, monkeypatch):
    db_file = tmp_path / "auto_boot.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")

    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False

    client = app.test_client()
    assert client.get("/health").status_code == 200

    res = client.post(
        "/register",
        data={
            "name": "Boot User",
            "email": "boot@example.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Dashboard" in res.data


def test_normalize_database_url_handles_postgres_and_malformed_values():
    assert normalize_database_url(None).startswith("sqlite:///")
    assert normalize_database_url("").startswith("sqlite:///")
    assert normalize_database_url("   ").startswith("sqlite:///")

    expected = "postgresql+psycopg://user:pass@dpg-host:5432/skillforge"
    assert normalize_database_url("postgres://user:pass@dpg-host:5432/skillforge") == expected
    assert normalize_database_url("postgresql://user:pass@dpg-host:5432/skillforge") == expected
    assert (
        normalize_database_url("postgresql+psycopg2://user:pass@dpg-host:5432/skillforge")
        == expected
    )
    assert normalize_database_url('  "postgresql://user:pass@dpg-host:5432/skillforge"  ') == expected
    assert normalize_database_url("psql 'postgres://user:pass@dpg-host:5432/skillforge'") == expected


def test_create_app_initializes_postgresql_psycopg3_from_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", ' "postgres://user:pass@localhost:5432/skillforge_db" ')
    monkeypatch.setenv("SECRET_KEY", "prod-test-secret")

    app = create_app({"TESTING": True})
    assert (
        app.config["SQLALCHEMY_DATABASE_URI"]
        == "postgresql+psycopg://user:pass@localhost:5432/skillforge_db"
    )
    assert app.config["SECRET_KEY"] == "prod-test-secret"


def test_core_auth_and_study_crud_flow(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "WTF_CSRF_ENABLED": False,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'crud.db'}",
        }
    )

    with app.app_context():
        db.create_all()

    client = app.test_client()

    res = client.post(
        "/register",
        data={
            "name": "Alex",
            "email": "alex@example.com",
            "password": "Password123!",
            "confirm_password": "Password123!",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Dashboard" in res.data

    res = client.post(
        "/skills",
        data={
            "name": "Flask",
            "category": "Backend",
            "status": "Learning",
            "description": "Web apps",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Flask" in res.data

    res = client.post(
        "/tasks",
        data={
            "skill_id": "1",
            "topic_id": "0",
            "title": "Deploy to Render",
            "priority": "High",
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Deploy to Render" in res.data

    res = client.post("/logout", follow_redirects=True)
    assert res.status_code == 200
    assert b"Log in to SkillForge" in res.data
