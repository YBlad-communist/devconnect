import os
import sys
from logging.config import fileConfig

from sqlalchemy import create_engine
from sqlalchemy import pool

from alembic import context

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from database import db, resolve_database_uri
from backend.app.module import (
    User, Post, Like, Comment, Follow, Message, Notification,
    Chat, PinnedMessage, Reaction, Hashtag, Technology, Role,
    Idea, Channel, ChannelPost, ChannelPostLike, ChannelPostComment, ChannelInvite,
    NewsEvent
)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = db.metadata


def _database_url() -> str:
    """Migrations must target the same DB as the app (DATABASE_URL/secrets)."""
    return resolve_database_uri(config.get_main_option("sqlalchemy.url"))


def run_migrations_offline() -> None:
    url = _database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(_database_url(), poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
