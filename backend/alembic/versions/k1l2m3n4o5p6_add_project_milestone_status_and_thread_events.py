"""add_project_milestone_status_and_thread_events

Revision ID: k1l2m3n4o5p6
Revises: j0k1l2m3n4o5
Create Date: 2026-12-08 22:10:00.000000

Adds:
  - projects.milestone_status (BLOCKED | IN_PROGRESS | READY_FOR_REVIEW, default IN_PROGRESS)
  - project_updates.entry_type, status_from, status_to for milestone status change events in thread history
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "k1l2m3n4o5p6"
down_revision: Union[str, None] = "j0k1l2m3n4o5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("milestone_status", sa.String(32), server_default="IN_PROGRESS", nullable=False),
    )
    op.add_column(
        "project_updates",
        sa.Column("entry_type", sa.String(32), server_default="UPDATE", nullable=False),
    )
    op.add_column(
        "project_updates",
        sa.Column("status_from", sa.String(32), nullable=True),
    )
    op.add_column(
        "project_updates",
        sa.Column("status_to", sa.String(32), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("project_updates", "status_to")
    op.drop_column("project_updates", "status_from")
    op.drop_column("project_updates", "entry_type")
    op.drop_column("projects", "milestone_status")
