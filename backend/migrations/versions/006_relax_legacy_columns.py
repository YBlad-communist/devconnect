"""relax legacy NOT NULL columns that the models no longer use

``001_initial`` created a few columns that were later removed from the models.
They are still present in existing databases and some are ``NOT NULL`` without
a server default, so inserts made by the current code fail on PostgreSQL (and
on SQLite) even though the application model never sets them.

This migration keeps the data but drops only the ``NOT NULL`` requirement, so
old and new code can write to the same table.  Nothing is dropped and no type
is changed.

Revision ID: 006_relax_legacy_columns
Revises: 005_schema_sync
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa


revision: str = '006_relax_legacy_columns'
down_revision: Union[str, None] = '005_schema_sync'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OFFLINE = context.is_offline_mode()

# Columns removed from ``module.py`` that are NOT NULL and have no default in
# the ``001_initial`` schema.
LEGACY_NOT_NULL_COLUMNS = (
    ('channel_invites', 'invitee_id', sa.Integer()),
    ('messages', 'receiver_id', sa.Integer()),
    ('reactions', 'emoji', sa.String(length=10)),
)


def _column(table: str, name: str):
    bind = op.get_bind()
    if table not in sa.inspect(bind).get_table_names():
        return None
    for column in sa.inspect(bind).get_columns(table):
        if column['name'] == name:
            return column
    return None


def upgrade() -> None:
    for table, column, existing_type in LEGACY_NOT_NULL_COLUMNS:
        if _OFFLINE:
            op.alter_column(table, column, existing_type=existing_type, nullable=True)
            continue
        info = _column(table, column)
        if info is None or info['nullable']:
            continue
        if op.get_bind().dialect.name == 'sqlite':
            # SQLite cannot ALTER COLUMN; batch mode rebuilds the table.
            with op.batch_alter_table(table) as batch:
                batch.alter_column(column, existing_type=info['type'], nullable=True)
        else:
            op.alter_column(table, column, existing_type=info['type'], nullable=True)


def downgrade() -> None:
    # Restoring NOT NULL could fail on rows written while the column was
    # optional.  The columns are unused by the application; leave them.
    pass
