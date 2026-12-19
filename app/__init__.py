import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask
from flask_login import LoginManager
from flask_migrate import Migrate, stamp, upgrade
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import inspect, text
from werkzeug.middleware.proxy_fix import ProxyFix

from config import get_raw_database_url_from_env, normalize_database_url, validate_database_url

load_dotenv()

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
_POSTGRES_MIGRATION_LOCK_ID = 94827163

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = "login"
login_manager.login_message_category = "warning"
csrf = CSRFProtect()
migrate = Migrate()


def ensure_database_schema(app: Flask) -> None:
    """Safely apply pending Alembic migrations (or stamp existing tables) on startup.

    Uses a PostgreSQL advisory lock so concurrent Gunicorn workers do not race.
    """
    if not MIGRATIONS_DIR.exists():
        return

    with app.app_context():
        is_postgres = db.engine.dialect.name == "postgresql"
        lock_conn = db.engine.connect() if is_postgres else None
        try:
            if lock_conn is not None:
                lock_conn.execute(text(f"SELECT pg_advisory_lock({_POSTGRES_MIGRATION_LOCK_ID})"))
                lock_conn.commit()

            inspector = inspect(db.engine)
            has_user_table = inspector.has_table("user")
            has_alembic_table = inspector.has_table("alembic_version")
            migrations_dir = str(MIGRATIONS_DIR)

            alembic_rows: list[str] = []
            if has_alembic_table:
                with db.engine.connect() as ver_conn:
                    alembic_rows = [
                        row[0] for row in ver_conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
                    ]

            if has_user_table and (not has_alembic_table or not alembic_rows):
                if inspector.has_table("quiz_attempt"):
                    stamp(directory=migrations_dir, revision="2c61f887f1a6")
                elif inspector.has_table("task_completion_log"):
                    stamp(directory=migrations_dir, revision="90e9f5774d58")
                else:
                    stamp(directory=migrations_dir, revision="c19e0cf758a8")

            upgrade(directory=migrations_dir)
        finally:
            if lock_conn is not None:
                try:
                    lock_conn.execute(
                        text(f"SELECT pg_advisory_unlock({_POSTGRES_MIGRATION_LOCK_ID})")
                    )
                    lock_conn.commit()
                finally:
                    lock_conn.close()


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object("config.Config")

    # Resolve runtime environment variables cleanly even if set after module import.
    raw_db_url = get_raw_database_url_from_env()
    normalized_uri = normalize_database_url(raw_db_url)
    app.config["SECRET_KEY"] = (os.getenv("SECRET_KEY") or "").strip() or app.config["SECRET_KEY"]
    app.config["SQLALCHEMY_DATABASE_URI"] = validate_database_url(normalized_uri)

    if test_config:
        app.config.update(test_config)

    if os.getenv("RENDER") and not raw_db_url:
        app.logger.warning(
            "DATABASE_URL is empty or unset in Render; falling back to local SQLite."
        )

    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    migrate.init_app(app, db)

    from app.models import (  # noqa: F401
        MentorMessage,
        QuizAttempt,
        Skill,
        Task,
        TaskCompletionLog,
        Topic,
        User,
        UserAchievement,
    )
    from app.routes import register_routes

    register_routes(app)

    is_flask_db_cli = len(sys.argv) > 1 and "db" in sys.argv
    if not app.testing and not is_flask_db_cli:
        ensure_database_schema(app)

    return app
