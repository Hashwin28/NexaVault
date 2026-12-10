"""add_project_research_flag

Revision ID: m3n4o5p6q7r8
Revises: l2m3n4o5p6q7
Create Date: 2026-12-10 18:00:00.000000

Adds:
  - projects.research_flag (nullable String(32), indexed: CONFERENCE_PAPER, JOURNAL_PAPER, PATENT)
  - projects.research_flagged_at (nullable DateTime(timezone=True))
  - projects.research_flagged_by (nullable Integer FK to users.id)
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "m3n4o5p6q7r8"
down_revision: Union[str, None] = "l2m3n4o5p6q7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("research_flag", sa.String(length=32), nullable=True))
    op.add_column("projects", sa.Column("research_flagged_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "projects",
        sa.Column(
            "research_flagged_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_projects_research_flag", "projects", ["research_flag"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_projects_research_flag", table_name="projects")
    op.drop_column("projects", "research_flagged_by")
    op.drop_column("projects", "research_flagged_at")
    op.drop_column("projects", "research_flag")
