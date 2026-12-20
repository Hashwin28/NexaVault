"""add_refresh_token_rotation_and_revocation

Revision ID: q7r8s9t0u1v2
Revises: p6q7r8s9t0u1
Create Date: 2026-12-20 20:03:00.000000

Adds:
  - users.token_version for immediate access-token session invalidation
  - refresh_tokens.family_id, replaced_by_hash, and revoked_at for refresh-token rotation and replay detection
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "q7r8s9t0u1v2"
down_revision: Union[str, None] = "p6q7r8s9t0u1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("token_version", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "refresh_tokens",
        sa.Column("family_id", sa.String(length=64), server_default="legacy", nullable=False),
    )
    op.add_column(
        "refresh_tokens",
        sa.Column("replaced_by_hash", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "refresh_tokens",
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_refresh_tokens_family_id", "refresh_tokens", ["family_id"])


def downgrade() -> None:
    op.drop_index("ix_refresh_tokens_family_id", table_name="refresh_tokens")
    op.drop_column("refresh_tokens", "revoked_at")
    op.drop_column("refresh_tokens", "replaced_by_hash")
    op.drop_column("refresh_tokens", "family_id")
    op.drop_column("users", "token_version")
