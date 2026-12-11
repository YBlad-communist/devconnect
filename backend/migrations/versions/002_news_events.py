"""Add news_events table for platform news feed (FEATURE_NEWS).

Revision ID: 002_news_events
Revises: 001_initial
Create Date: 2026-11-11

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '002_news_events'
down_revision: Union[str, None] = '001_initial'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'news_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('event_type', sa.String(40), nullable=False),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('body', sa.Text(), nullable=True),
        sa.Column('link', sa.String(500), nullable=True),
        sa.Column('idea_id', sa.Integer(), nullable=True),
        sa.Column('actor_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['idea_id'], ['ideas.id']),
        sa.ForeignKeyConstraint(['actor_id'], ['users.id']),
    )
    op.create_index('ix_news_events_event_type', 'news_events', ['event_type'])
    op.create_index('ix_news_events_idea_id', 'news_events', ['idea_id'])
    op.create_index('ix_news_events_created_at', 'news_events', ['created_at'])


def downgrade() -> None:
    op.drop_index('ix_news_events_created_at', table_name='news_events')
    op.drop_index('ix_news_events_idea_id', table_name='news_events')
    op.drop_index('ix_news_events_event_type', table_name='news_events')
    op.drop_table('news_events')
