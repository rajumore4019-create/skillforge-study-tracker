from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

from sqlalchemy.engine.url import make_url

BASE_DIR = Path(__file__).resolve().parent

DATABASE_ENV_KEYS: tuple[str, ...] = (
    "DATABASE_URL",
    "INTERNAL_DATABASE_URL",
    "POSTGRES_URL",
    "POSTGRESQL_URL",
    "DATABASE_URI",
)


def default_sqlite_url() -> str:
    """Return the local SQLite database URI fallback."""
    return f"sqlite:///{BASE_DIR / 'instance' / 'skillforge.db'}"


def get_raw_database_url_from_env() -> str:
    """Return the first non-empty database URL from standard deployment environment variables."""
    for key in DATABASE_ENV_KEYS:
        val = (os.getenv(key) or "").strip()
        if val:
            return val
    return ""


def normalize_database_url(raw_url: str | None) -> str:
    """Normalize DATABASE_URL for SQLAlchemy and psycopg 3.

    Handles empty/whitespace strings, surrounding quotes, accidental `psql ` prefixes,
    and `postgres://`, `postgresql://`, or `postgresql+psycopg2://` schemes.
    """
    cleaned = (raw_url or "").strip()

    if cleaned.lower().startswith("psql "):
        cleaned = cleaned[5:].strip()

    while len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
        cleaned = cleaned[1:-1].strip()

    if not cleaned:
        return default_sqlite_url()

    for legacy_prefix in ("postgres://", "postgresql://", "postgresql+psycopg2://"):
        if cleaned.startswith(legacy_prefix):
            return "postgresql+psycopg://" + cleaned[len(legacy_prefix) :]

    return cleaned


def validate_database_url(uri: str) -> str:
    """Validate SQLAlchemy URI syntax without exposing credentials or secrets."""
    try:
        make_url(uri)
    except Exception as exc:
        raise ValueError(
            "Invalid DATABASE_URL format. Check that it uses postgresql://... without extra spaces or quotes."
        ) from exc
    return uri


class Config:
    SECRET_KEY = (os.getenv("SECRET_KEY") or "").strip() or "dev-only-change-this-secret"
    DEBUG = os.getenv("FLASK_DEBUG", "0") == "1"
    SQLALCHEMY_DATABASE_URI = normalize_database_url(get_raw_database_url_from_env())
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "0") == "1"
    PERMANENT_SESSION_LIFETIME = timedelta(days=14)
    REMEMBER_COOKIE_DURATION = timedelta(days=14)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    WTF_CSRF_TIME_LIMIT = 3600
