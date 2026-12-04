"""add_transactional_outbox_tables

Revision ID: i9j0k1l2m3n4
Revises: h8i9j0k1l2m3
Create Date: 2026-11-21 14:00:00.000000

Adds:
  - outbox_events: PostgreSQL-backed transactional outbox table for at-least-once domain event dispatch.
  - idempotent_consumer_log: consumer deduplication tracking table.
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'i9j0k1l2m3n4'
down_revision: Union[str, None] = 'h8i9j0k1l2m3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Create outbox_events table
    op.create_table(
        'outbox_events',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('aggregate_type', sa.String(100), nullable=False),
        sa.Column('aggregate_id', sa.String(100), nullable=False),
        sa.Column('event_type', sa.String(100), nullable=False),
        sa.Column('event_version', sa.Integer(), server_default='1', nullable=False),
        sa.Column(
            'payload',
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'),
            nullable=False
        ),
        sa.Column('status', sa.String(20), server_default='PENDING', nullable=False),
        sa.Column('attempt_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_error', sa.Text(), nullable=True),
    )
    op.create_index('ix_outbox_events_aggregate_type', 'outbox_events', ['aggregate_type'])
    op.create_index('ix_outbox_events_aggregate_id', 'outbox_events', ['aggregate_id'])
    op.create_index('ix_outbox_events_event_type', 'outbox_events', ['event_type'])
    op.create_index('ix_outbox_events_status', 'outbox_events', ['status'])
    op.create_index('ix_outbox_events_next_retry_at', 'outbox_events', ['next_retry_at'])
    op.create_index('ix_outbox_events_created_at', 'outbox_events', ['created_at'])

    # 2. Create idempotent_consumer_log table
    op.create_table(
        'idempotent_consumer_log',
        sa.Column('id', sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column('consumer_name', sa.String(100), nullable=False),
        sa.Column('event_id', sa.String(36), nullable=False),
        sa.Column('processed_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('consumer_name', 'event_id', name='uq_consumer_event')
    )
    op.create_index('ix_idempotent_consumer_log_consumer_name', 'idempotent_consumer_log', ['consumer_name'])
    op.create_index('ix_idempotent_consumer_log_event_id', 'idempotent_consumer_log', ['event_id'])


def downgrade() -> None:
    op.drop_table('idempotent_consumer_log')
    op.drop_table('outbox_events')
