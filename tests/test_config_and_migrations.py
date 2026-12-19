import sqlite3

import pytest
from sqlalchemy import inspect

from app import create_app, db
from app.models import User
from config import normalize_database_url, validate_database_url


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


def test_validate_database_url_rejects_malformed_without_leaking_password():
    with pytest.raises(ValueError) as exc_info:
        validate_database_url("not-a-valid-uri:supersecretpass")
    assert "supersecretpass" not in str(exc_info.value)
    assert "Invalid DATABASE_URL format" in str(exc_info.value)


def test_ensure_schema_upgrades_empty_alembic_version_without_data_loss(tmp_path, monkeypatch):
    db_file = tmp_path / "empty_alembic.db"
    uri = f"sqlite:///{db_file}"

    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE user (
            id INTEGER PRIMARY KEY,
            name VARCHAR(80) NOT NULL,
            email VARCHAR(120) NOT NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            created_at DATETIME NOT NULL
        );
        INSERT INTO user (id, name, email, password_hash, created_at)
        VALUES (1, 'Legacy Row', 'row@example.com', 'hash', '2026-12-01 00:00:00');
        CREATE TABLE skill (
            id INTEGER PRIMARY KEY,
            owner_id INTEGER NOT NULL,
            name VARCHAR(100) NOT NULL,
            category VARCHAR(60),
            status VARCHAR(30) NOT NULL,
            description TEXT,
            created_at DATETIME NOT NULL
        );
        CREATE TABLE topic (
            id INTEGER PRIMARY KEY,
            skill_id INTEGER NOT NULL,
            name VARCHAR(120) NOT NULL,
            status VARCHAR(30) NOT NULL,
            notes TEXT,
            created_at DATETIME NOT NULL
        );
        CREATE TABLE task (
            id INTEGER PRIMARY KEY,
            skill_id INTEGER NOT NULL,
            topic_id INTEGER,
            title VARCHAR(160) NOT NULL,
            due_date DATE,
            priority VARCHAR(20) NOT NULL,
            status VARCHAR(30) NOT NULL,
            created_at DATETIME NOT NULL
        );
        CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL);
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATABASE_URL", uri)
    boot_app = create_app()
    with boot_app.app_context():
        inspector = inspect(db.engine)
        assert inspector.has_table("quiz_attempt")
        assert inspector.has_table("task_completion_log")
        preserved = db.session.get(User, 1)
        assert preserved is not None
        assert preserved.email == "row@example.com"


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
