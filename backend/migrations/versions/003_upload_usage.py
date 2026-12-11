"""Add upload_usage table for per-user daily upload quota.

Revision ID: 003_upload_usage
Revises: 002_news_events
Create Date: 2026-12-01

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '003_upload_usage'
down_revision: Union[str, None] = '002_news_events'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'upload_usage',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('day', sa.Date(), nullable=False),
        sa.Column('bytes_used', sa.BigInteger(), nullable=False, server_default='0'),
        sa.UniqueConstraint('user_id', 'day', name='uq_upload_usage_user_day'),
    )
    op.create_index('ix_upload_usage_user_id', 'upload_usage', ['user_id'])
    op.create_index('ix_upload_usage_day', 'upload_usage', ['day'])


def downgrade() -> None:
    op.drop_index('ix_upload_usage_day', table_name='upload_usage')
    op.drop_index('ix_upload_usage_user_id', table_name='upload_usage')
    op.drop_table('upload_usage')
