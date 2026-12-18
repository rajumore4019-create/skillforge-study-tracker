import os
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from config import normalize_database_url

load_dotenv()

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = "login"
login_manager.login_message_category = "warning"
csrf = CSRFProtect()
migrate = Migrate()


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object("config.Config")

    # Resolve runtime environment variables cleanly even if set after module import.
    app.config["SECRET_KEY"] = (os.getenv("SECRET_KEY") or "").strip() or app.config["SECRET_KEY"]
    app.config["SQLALCHEMY_DATABASE_URI"] = normalize_database_url(os.getenv("DATABASE_URL"))

    if test_config:
        app.config.update(test_config)

    if os.getenv("RENDER") and not (os.getenv("DATABASE_URL") or "").strip():
        app.logger.warning(
            "DATABASE_URL is empty or unset in Render; falling back to local SQLite."
        )

    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    migrate.init_app(app, db)

    from app.models import Skill, Task, Topic, User  # noqa: F401
    from app.routes import register_routes

    register_routes(app)

    return app
