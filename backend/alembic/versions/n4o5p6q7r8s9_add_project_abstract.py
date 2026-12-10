"""add_project_abstract

Revision ID: n4o5p6q7r8s9
Revises: m3n4o5p6q7r8
Create Date: 2026-12-10 18:16:00.000000

Adds:
  - projects.abstract (nullable Text for 300-500 word project abstract)
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "n4o5p6q7r8s9"
down_revision: Union[str, None] = "m3n4o5p6q7r8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("abstract", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "abstract")
