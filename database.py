"""Single source of truth for the database URL.

Used by both the Flask app and Alembic so migrations always target the same
database as the application, including when the password comes from a Docker
secret (``POSTGRES_PASSWORD_FILE``).
"""
import os
from urllib.parse import quote

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

DEFAULT_DATABASE_URI = 'sqlite:///social_media.db'


def _read_password() -> str:
    password = os.environ.get('POSTGRES_PASSWORD', '')
    if password:
        return password
    password_file = os.environ.get('POSTGRES_PASSWORD_FILE')
    if not password_file:
        return ''
    try:
        with open(password_file, encoding='utf-8') as fh:
            return fh.read().strip()
    except OSError:
        return ''


def resolve_database_uri(default: str = DEFAULT_DATABASE_URI) -> str:
    """Resolve the DB URL from the environment.

    Priority: ``DATABASE_URL`` -> ``POSTGRES_PASSWORD[_FILE]`` -> ``default``.
    Credentials are percent-encoded so passwords with ``@``/``:``/``/`` work.
    """
    uri = (os.environ.get('DATABASE_URL') or '').strip()
    if uri:
        return uri
    password = _read_password()
    if password:
        user = quote(os.environ.get('POSTGRES_USER', 'devconnect'), safe='')
        host = os.environ.get('POSTGRES_HOST', 'db')
        port = os.environ.get('POSTGRES_PORT', '5432')
        name = quote(os.environ.get('POSTGRES_DB', 'devconnect'), safe='')
        return (
            f'postgresql+psycopg2://{user}:{quote(password, safe="")}'
            f'@{host}:{port}/{name}'
        )
    return default
