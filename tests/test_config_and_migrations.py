import sqlite3

from sqlalchemy import inspect

from app import create_app, db
from app.models import User
from config import normalize_database_url


def test_normalize_database_url_variants():
    assert normalize_database_url(None).startswith("sqlite:///")
    assert normalize_database_url("").startswith("sqlite:///")
    assert normalize_database_url("   ").startswith("sqlite:///")

    expected = "postgresql+psycopg://user:secret@dpg-123.oregon-postgres.render.com:5432/skillforge?sslmode=require"
    assert (
        normalize_database_url(
            "postgres://user:secret@dpg-123.oregon-postgres.render.com:5432/skillforge?sslmode=require"
        )
        == expected
    )
    assert (
        normalize_database_url(
            "postgresql://user:secret@dpg-123.oregon-postgres.render.com:5432/skillforge?sslmode=require"
        )
        == expected
    )
    assert (
        normalize_database_url(
            "postgresql+psycopg2://user:secret@dpg-123.oregon-postgres.render.com:5432/skillforge?sslmode=require"
        )
        == expected
    )
    assert normalize_database_url(f'  "{expected}"  ') == expected
    assert normalize_database_url(f"psql '{expected}'") == expected


def test_alternative_postgres_env_vars_are_detected(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("POSTGRES_URL", "postgres://u:p@db.internal:5432/skillforge")
    app = create_app({"TESTING": True})
    assert (
        app.config["SQLALCHEMY_DATABASE_URI"]
        == "postgresql+psycopg://u:p@db.internal:5432/skillforge"
    )


def test_health_reports_503_when_database_not_migrated(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'empty.db'}",
        }
    )
    client = app.test_client()

    response = client.get("/health")
    assert response.status_code == 503
    assert response.get_json() == {"status": "error", "database": "unmigrated"}


def test_ensure_schema_stamps_existing_tables_without_data_loss(tmp_path, monkeypatch):
    db_file = tmp_path / "legacy.db"
    uri = f"sqlite:///{db_file}"

    # Simulate legacy schema created via db.create_all() without alembic_version
    seed_app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": uri})
    with seed_app.app_context():
        db.create_all()
        user = User(name="Legacy User", email="legacy@example.com")
        user.set_password("LegacyPass123!")
        db.session.add(user)
        db.session.commit()

    monkeypatch.setenv("DATABASE_URL", uri)
    boot_app = create_app()
    with boot_app.app_context():
        inspector = inspect(db.engine)
        assert inspector.has_table("alembic_version")
        preserved = User.query.filter_by(email="legacy@example.com").first()
        assert preserved is not None
        assert preserved.name == "Legacy User"

    conn = sqlite3.connect(db_file)
    version = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    conn.close()
    assert version is not None
