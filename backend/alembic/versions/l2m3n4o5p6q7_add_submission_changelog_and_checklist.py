"""add_submission_changelog_and_checklist

Revision ID: l2m3n4o5p6q7
Revises: k1l2m3n4o5p6
Create Date: 2026-12-08 22:22:00.000000

Adds:
  - submission_versions.changelog (student summary of changes on resubmission)
  - submission_versions.readiness_checklist (JSON checklist confirmation flags)
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "l2m3n4o5p6q7"
down_revision: Union[str, None] = "k1l2m3n4o5p6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("submission_versions", sa.Column("changelog", sa.Text(), nullable=True))
    op.add_column("submission_versions", sa.Column("readiness_checklist", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("submission_versions", "readiness_checklist")
    op.drop_column("submission_versions", "changelog")
