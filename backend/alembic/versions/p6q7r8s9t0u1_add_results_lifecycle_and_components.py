"""add_results_lifecycle_and_components

Revision ID: p6q7r8s9t0u1
Revises: o5p6q7r8s9t0
Create Date: 2026-12-20 19:17:00.000000

Adds:
  - Result lifecycle columns on review_rounds (result_status, submitted_for_review_at, approved_at, approved_by_id, review_notes, updated_at)
  - assessment_components table (Individual vs Group-Shared assessment components)
  - component_scores table (per-student component scores)
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "p6q7r8s9t0u1"
down_revision: Union[str, None] = "o5p6q7r8s9t0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "review_rounds",
        sa.Column("result_status", sa.String(length=30), server_default="DRAFT", nullable=False),
    )
    op.add_column(
        "review_rounds",
        sa.Column("submitted_for_review_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "review_rounds",
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "review_rounds",
        sa.Column("approved_by_id", sa.Integer(), nullable=True),
    )
    op.add_column(
        "review_rounds",
        sa.Column("review_notes", sa.Text(), nullable=True),
    )
    op.add_column(
        "review_rounds",
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_review_rounds_result_status", "review_rounds", ["result_status"])
    op.create_index("ix_review_rounds_approved_by_id", "review_rounds", ["approved_by_id"])
    op.create_foreign_key(
        "fk_review_rounds_approved_by_id_users",
        "review_rounds",
        "users",
        ["approved_by_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "assessment_components",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("max_score", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("assessment_type", sa.String(length=30), server_default="INDIVIDUAL", nullable=False),
        sa.Column("order_index", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("max_score > 0", name="chk_component_max_score_positive"),
        sa.ForeignKeyConstraint(["round_id"], ["review_rounds.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_assessment_components_round_id", "assessment_components", ["round_id"])

    op.create_table(
        "component_scores",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("result_entry_id", sa.Integer(), nullable=False),
        sa.Column("component_id", sa.Integer(), nullable=False),
        sa.Column("score", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("score >= 0", name="chk_component_score_non_negative"),
        sa.ForeignKeyConstraint(["component_id"], ["assessment_components.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["result_entry_id"], ["result_entries.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("result_entry_id", "component_id", name="uq_result_entry_component"),
    )
    op.create_index("ix_component_scores_result_entry_id", "component_scores", ["result_entry_id"])
    op.create_index("ix_component_scores_component_id", "component_scores", ["component_id"])


def downgrade() -> None:
    op.drop_index("ix_component_scores_component_id", table_name="component_scores")
    op.drop_index("ix_component_scores_result_entry_id", table_name="component_scores")
    op.drop_table("component_scores")

    op.drop_index("ix_assessment_components_round_id", table_name="assessment_components")
    op.drop_table("assessment_components")

    op.drop_constraint("fk_review_rounds_approved_by_id_users", "review_rounds", type_="foreignkey")
    op.drop_index("ix_review_rounds_approved_by_id", table_name="review_rounds")
    op.drop_index("ix_review_rounds_result_status", table_name="review_rounds")
    op.drop_column("review_rounds", "updated_at")
    op.drop_column("review_rounds", "review_notes")
    op.drop_column("review_rounds", "approved_by_id")
    op.drop_column("review_rounds", "approved_at")
    op.drop_column("review_rounds", "submitted_for_review_at")
    op.drop_column("review_rounds", "result_status")
