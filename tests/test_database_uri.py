"""Database URL resolution shared by the app and Alembic."""
from urllib.parse import quote

from database import DEFAULT_DATABASE_URI, resolve_database_uri


def test_database_url_has_priority(monkeypatch, tmp_path):
    monkeypatch.setenv('DATABASE_URL', 'postgresql://u:p@db.example/devconnect')
    monkeypatch.setenv('POSTGRES_PASSWORD', 'ignored')
    secret = tmp_path / 'db_password'
    secret.write_text('also-ignored', encoding='utf-8')
    monkeypatch.setenv('POSTGRES_PASSWORD_FILE', str(secret))

    assert resolve_database_uri() == 'postgresql://u:p@db.example/devconnect'


def test_password_file_is_read_and_escaped(monkeypatch, tmp_path):
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.delenv('POSTGRES_PASSWORD', raising=False)
    secret = tmp_path / 'db_password'
    secret.write_text('p@ss/word:1\n', encoding='utf-8')
    monkeypatch.setenv('POSTGRES_PASSWORD_FILE', str(secret))

    uri = resolve_database_uri()
    assert uri == (
        'postgresql+psycopg2://devconnect:'
        + quote('p@ss/word:1', safe='')
        + '@db:5432/devconnect'
    )


def test_postgres_password_env(monkeypatch):
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.delenv('POSTGRES_PASSWORD_FILE', raising=False)
    monkeypatch.setenv('POSTGRES_PASSWORD', 'secret')
    monkeypatch.setenv('POSTGRES_USER', 'app')
    monkeypatch.setenv('POSTGRES_HOST', 'postgres')
    monkeypatch.setenv('POSTGRES_PORT', '6543')
    monkeypatch.setenv('POSTGRES_DB', 'social')

    assert resolve_database_uri() == 'postgresql+psycopg2://app:secret@postgres:6543/social'


def test_default_when_nothing_is_set(monkeypatch):
    for name in ('DATABASE_URL', 'POSTGRES_PASSWORD', 'POSTGRES_PASSWORD_FILE'):
        monkeypatch.delenv(name, raising=False)

    assert resolve_database_uri() == DEFAULT_DATABASE_URI
    assert resolve_database_uri('sqlite:///custom.db') == 'sqlite:///custom.db'
