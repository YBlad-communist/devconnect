"""sync schema with current models (postgres-safe, additive only)

Adds every table/column that exists in ``backend/app/module.py`` but was
missing from the older Alembic chain.  Only additive operations are used:
nothing is dropped and no type is narrowed, so existing databases survive.

Revision ID: 005_schema_sync
Revises: 004_reports
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa


revision: str = '005_schema_sync'
down_revision: Union[str, None] = '004_reports'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# In offline (``alembic upgrade --sql``) mode there is no database to inspect;
# the script is generated for a database that is already at 004_reports.
_OFFLINE = context.is_offline_mode()


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(name: str) -> bool:
    if _OFFLINE:
        return False
    return name in _inspector().get_table_names()


def _has_column(table: str, column: str) -> bool:
    if not _has_table(table):
        return False
    return column in {c['name'] for c in _inspector().get_columns(table)}


def _has_index(table: str, name: str) -> bool:
    if not _has_table(table):
        return False
    return name in {i['name'] for i in _inspector().get_indexes(table)}


def _add(table: str, column: sa.Column) -> None:
    if _has_column(table, column.name):
        return
    op.add_column(table, column)


def _create_table(name: str, *columns, **kw) -> None:
    if _has_table(name):
        return
    op.create_table(name, *columns, **kw)


def _index(name: str, table: str, columns, unique: bool = False) -> None:
    if _has_index(table, name):
        return
    op.create_index(name, table, columns, unique=unique)


def upgrade() -> None:
    # --- tables that were added to the models after 001_initial ---
    _create_table(
        'email_login_codes',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('code_hash', sa.String(length=128), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=True),
        sa.Column('is_used', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    _index('ix_email_login_codes_user_id', 'email_login_codes', ['user_id'])

    _create_table(
        'prekeys',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('key_id', sa.Integer(), nullable=False),
        sa.Column('public_key', sa.Text(), nullable=False),
        sa.Column('is_used', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    _index('ix_prekeys_user_id', 'prekeys', ['user_id'])

    _create_table(
        'warnings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('actor_id', sa.Integer(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['actor_id'], ['users.id']),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    _index('ix_warnings_user_id', 'warnings', ['user_id'])

    _create_table(
        'encrypted_messages',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('chat_id', sa.Integer(), nullable=False),
        sa.Column('sender_id', sa.Integer(), nullable=False),
        sa.Column('ciphertext', sa.Text(), nullable=False),
        sa.Column('ephemeral_key', sa.Text(), nullable=False),
        sa.Column('salt', sa.String(length=64), nullable=False),
        sa.Column('nonce', sa.String(length=64), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('read_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['chat_id'], ['chats.id']),
        sa.ForeignKeyConstraint(['sender_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    _index('idx_enc_msg_chat_created', 'encrypted_messages', ['chat_id', 'created_at'])
    _index('ix_encrypted_messages_chat_id', 'encrypted_messages', ['chat_id'])
    _index('ix_encrypted_messages_sender_id', 'encrypted_messages', ['sender_id'])

    _create_table(
        'signal_sessions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('chat_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('their_identity_key', sa.Text(), nullable=False),
        sa.Column('our_ephemeral_key', sa.Text(), nullable=False),
        sa.Column('session_data', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['chat_id'], ['chats.id']),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('chat_id', 'user_id', name='unique_signal_session'),
    )

    # --- columns that were added to existing tables ---
    # SQLite cannot add a NOT NULL column without a default, so new columns are
    # created nullable at the DB level; the models keep the strict validation.
    _add('channel_invites', sa.Column('invitee_user_id', sa.Integer(), nullable=True))
    _add('channel_invites', sa.Column('invitee_email', sa.String(length=120), nullable=True))
    _add('channel_invites', sa.Column('token', sa.String(length=64), nullable=True))
    _add('channel_invites', sa.Column('expires_at', sa.DateTime(), nullable=True))
    _add('channel_invites', sa.Column('used_at', sa.DateTime(), nullable=True))
    _index('ix_channel_invites_token', 'channel_invites', ['token'], unique=True)

    _add('channel_posts', sa.Column('media_name', sa.String(length=255), nullable=True))
    _add('channel_posts', sa.Column('media_size', sa.BigInteger(), nullable=True))
    _add('channel_posts', sa.Column('likes_count', sa.Integer(), nullable=True))
    _add('channel_posts', sa.Column('comments_count', sa.Integer(), nullable=True))

    _add('channels', sa.Column('type', sa.String(length=20), nullable=True))
    _add('channels', sa.Column('post_permission', sa.String(length=20), nullable=True))
    _add('channels', sa.Column('cover_url', sa.String(length=500), nullable=True))
    _add('channels', sa.Column('is_verified', sa.Boolean(), nullable=True))

    _add('chats', sa.Column('updated_at', sa.DateTime(), nullable=True))
    _add('chats', sa.Column('avatar', sa.String(length=500), nullable=True))
    _add('chats', sa.Column('admin_id', sa.Integer(), nullable=True))
    _add('chats', sa.Column('description', sa.Text(), nullable=True))
    _add('chats', sa.Column('idea_id', sa.Integer(), nullable=True))
    _add('chats', sa.Column('is_e2ee', sa.Boolean(), nullable=True))

    _add('hashtags', sa.Column('created_at', sa.DateTime(), nullable=True))

    _add('ideas', sa.Column('problem', sa.Text(), nullable=True))
    _add('ideas', sa.Column('solution', sa.Text(), nullable=True))
    _add('ideas', sa.Column('is_active', sa.Boolean(), nullable=True))
    _add('ideas', sa.Column('status', sa.String(length=20), nullable=True))

    _add('messages', sa.Column('media_url', sa.String(length=500), nullable=True))
    _add('messages', sa.Column('media_type', sa.String(length=20), nullable=True))
    _add('messages', sa.Column('media_name', sa.String(length=255), nullable=True))
    _add('messages', sa.Column('media_size', sa.BigInteger(), nullable=True))
    _add('messages', sa.Column('read_at', sa.DateTime(), nullable=True))
    _add('messages', sa.Column('chat_id', sa.Integer(), nullable=True))
    _add('messages', sa.Column('reply_to_id', sa.Integer(), nullable=True))
    _add('messages', sa.Column('is_edited', sa.Boolean(), nullable=True))
    _add('messages', sa.Column('edited_at', sa.DateTime(), nullable=True))
    _add('messages', sa.Column('is_voice', sa.Boolean(), nullable=True))
    _index('idx_messages_chat_id_created', 'messages', ['chat_id', 'created_at'])
    _index('idx_messages_sender_id', 'messages', ['sender_id'])

    _add('notifications', sa.Column('content', sa.String(length=500), nullable=True))
    _add('notifications', sa.Column('link', sa.String(length=500), nullable=True))
    _add('notifications', sa.Column('read', sa.Boolean(), nullable=True))

    _add('posts', sa.Column('media_name', sa.String(length=255), nullable=True))
    _add('posts', sa.Column('media_size', sa.BigInteger(), nullable=True))

    _add('reactions', sa.Column('reaction', sa.String(length=10), nullable=True))

    _add('technologies', sa.Column('created_at', sa.DateTime(), nullable=True))

    _add('users', sa.Column('identity_public_key', sa.Text(), nullable=True))
    _add('users', sa.Column('encrypted_backup_key', sa.Text(), nullable=True))
    _add('users', sa.Column('session_version', sa.Integer(), nullable=True))


def downgrade() -> None:
    # Additive migration: downgrades intentionally do nothing.  The extra
    # columns/tables are harmless for older code and dropping them could lose
    # data that older code never wrote.
    pass
