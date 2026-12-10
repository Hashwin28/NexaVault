"""add_group_announcements

Revision ID: o5p6q7r8s9t0
Revises: n4o5p6q7r8s9
Create Date: 2026-12-10 18:35:00.000000

Adds:
  - group_announcements table for per-group faculty announcements and student-faculty messaging
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "o5p6q7r8s9t0"
down_revision: Union[str, None] = "n4o5p6q7r8s9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "group_announcements",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.Column("message_type", sa.String(length=24), server_default="MESSAGE", nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["group_id"], ["groups.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_group_announcements_id", "group_announcements", ["id"], unique=False)
    op.create_index("ix_group_announcements_group_id", "group_announcements", ["group_id"], unique=False)
    op.create_index("ix_group_announcements_author_id", "group_announcements", ["author_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_group_announcements_author_id", table_name="group_announcements")
    op.drop_index("ix_group_announcements_group_id", table_name="group_announcements")
    op.drop_index("ix_group_announcements_id", table_name="group_announcements")
    op.drop_table("group_announcements")
