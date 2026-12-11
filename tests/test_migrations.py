"""Alembic chain must produce exactly the schema declared by the models.

This is the guard against migration/model drift: the old chain missed whole
tables (login codes, warnings, E2EE) and columns, which only shows up on a
fresh PostgreSQL database.
"""
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

import database
import backend.app.module  # noqa: F401  (registers all models on database.db.metadata)


ROOT = Path(__file__).resolve().parents[1]


def _upgrade_to_head(db_path: Path, monkeypatch):
    monkeypatch.setenv('DATABASE_URL', 'sqlite:///' + db_path.as_posix())
    cfg = Config(str(ROOT / 'alembic.ini'))
    cfg.set_main_option('script_location', str(ROOT / 'backend' / 'migrations'))
    command.upgrade(cfg, 'head')


def _missing(db_path: Path):
    inspector = inspect(create_engine('sqlite:///' + db_path.as_posix()))
    existing = set(inspector.get_table_names())
    missing_tables = sorted(set(database.db.metadata.tables) - existing)
    missing_columns = []
    for table_name, table in database.db.metadata.tables.items():
        if table_name not in existing:
            continue
        have = {col['name'] for col in inspector.get_columns(table_name)}
        for column in sorted({c.name for c in table.columns} - have):
            missing_columns.append(f'{table_name}.{column}')
    return missing_tables, missing_columns


def _blocking_legacy_columns(db_path: Path):
    """Legacy columns still in the DB must never be NOT NULL without a default.

    The models do not know about them, so an INSERT would omit them and fail.
    """
    inspector = inspect(create_engine('sqlite:///' + db_path.as_posix()))
    existing = set(inspector.get_table_names())
    blocking = []
    for table_name, table in database.db.metadata.tables.items():
        if table_name not in existing:
            continue
        model_columns = {c.name for c in table.columns}
        for column in inspector.get_columns(table_name):
            if column['name'] in model_columns:
                continue
            if not column['nullable'] and column['default'] is None:
                blocking.append(f'{table_name}.{column["name"]}')
    return sorted(blocking)


def test_alembic_head_matches_models(tmp_path, monkeypatch):
    db_path = tmp_path / 'migrated.db'
    _upgrade_to_head(db_path, monkeypatch)

    missing_tables, missing_columns = _missing(db_path)
    assert missing_tables == []
    assert missing_columns == []
    assert _blocking_legacy_columns(db_path) == []


def test_migrations_are_idempotent(tmp_path, monkeypatch):
    """Upgrading twice must not fail (safe for repeated deploys)."""
    db_path = tmp_path / 'migrated_twice.db'
    _upgrade_to_head(db_path, monkeypatch)
    _upgrade_to_head(db_path, monkeypatch)

    missing_tables, missing_columns = _missing(db_path)
    assert missing_tables == []
    assert missing_columns == []
    assert _blocking_legacy_columns(db_path) == []


def test_offline_postgres_sql_is_generated(monkeypatch, capsys):
    """``alembic upgrade head --sql`` must not need a live database."""
    monkeypatch.setenv('DATABASE_URL', 'postgresql://devconnect:test@127.0.0.1:5432/devconnect')
    cfg = Config(str(ROOT / 'alembic.ini'))
    cfg.set_main_option('script_location', str(ROOT / 'backend' / 'migrations'))
    command.upgrade(cfg, 'head', sql=True)

    out = capsys.readouterr().out
    assert 'CREATE TABLE email_login_codes' in out
    assert 'ALTER TABLE messages ADD COLUMN chat_id INTEGER' in out
    assert 'ADD COLUMN is_active BOOLEAN' in out
    assert 'ALTER TABLE reactions ALTER COLUMN emoji DROP NOT NULL' in out


def test_offline_uses_password_secret_without_database_url(monkeypatch, capsys):
    """Docker `migrate` gets only POSTGRES_PASSWORD_FILE; it must target Postgres."""
    monkeypatch.delenv('DATABASE_URL', raising=False)
    monkeypatch.setenv('POSTGRES_PASSWORD', 'secret')
    cfg = Config(str(ROOT / 'alembic.ini'))
    cfg.set_main_option('script_location', str(ROOT / 'backend' / 'migrations'))
    command.upgrade(cfg, 'head', sql=True)

    out = capsys.readouterr().out
    assert 'SERIAL' in out
    assert 'TIMESTAMP WITHOUT TIME ZONE' in out
