"""stage4_evidence_driven_indexes

Revision ID: t0u1v2w3x4y5
Revises: s9t0u1v2w3x4
Create Date: 2026-12-21

Adds the 9 composite/keyset indexes proven beneficial by EXPLAIN (ANALYZE, BUFFERS)
on the realistically seeded `nexavault_stage4_bench` PostgreSQL 18 database.

Two additional candidate indexes tested on the benchmark DB were EXCLUDED because
PostgreSQL's planner did not choose them over existing indexes:
- review_rounds (workspace_id, is_open, due_date) -> uq_review_round_workspace_id preferred
- result_entries (student_id, is_released, is_withheld, round_id) -> ix_result_entries_student_id preferred

On PostgreSQL, all indexes are built via `CREATE INDEX CONCURRENTLY IF NOT EXISTS`
inside Alembic's `autocommit_block()` (outside the migration transaction) to avoid
holding write-blocking locks on hot tables.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "t0u1v2w3x4y5"
down_revision: Union[str, Sequence[str], None] = "s9t0u1v2w3x4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (index_name, table_name, postgres_columns_ddl, sqlite_columns_list)
INDEX_SPECS = [
    (
        "ix_audit_logs_created_id_desc",
        "audit_logs",
        "created_at DESC, id DESC",
        [sa.text("created_at DESC"), sa.text("id DESC")],
    ),
    (
        "ix_audit_logs_ws_created_id_desc",
        "audit_logs",
        "workspace_id, created_at DESC, id DESC",
        ["workspace_id", sa.text("created_at DESC"), sa.text("id DESC")],
    ),
    (
        "ix_github_commits_link_committed_desc",
        "github_commits",
        "github_link_id, committed_at DESC",
        ["github_link_id", sa.text("committed_at DESC")],
    ),
    (
        "ix_mark_history_ws_round_created_id_desc",
        "mark_change_history",
        "workspace_id, round_id, created_at DESC, id DESC",
        ["workspace_id", "round_id", sa.text("created_at DESC"), sa.text("id DESC")],
    ),
    (
        "ix_round_lifecycle_ws_round_id_desc",
        "round_lifecycle_events",
        "workspace_id, round_id, id DESC",
        ["workspace_id", "round_id", sa.text("id DESC")],
    ),
    (
        "ix_submission_versions_status_submitted_id",
        "submission_versions",
        "status, submitted_at DESC, id DESC",
        ["status", sa.text("submitted_at DESC"), sa.text("id DESC")],
    ),
    (
        "ix_workspace_memberships_ws_status_user",
        "workspace_memberships",
        "workspace_id, status, user_id",
        ["workspace_id", "status", "user_id"],
    ),
    (
        "ix_workspace_notices_ws_active_feed",
        "workspace_notices",
        "workspace_id, is_archived, is_pinned DESC, created_at DESC, id DESC",
        ["workspace_id", "is_archived", sa.text("is_pinned DESC"), sa.text("created_at DESC"), sa.text("id DESC")],
    ),
    (
        "ix_result_entries_ws_round_status",
        "result_entries",
        "workspace_id, round_id, row_status",
        ["workspace_id", "round_id", "row_status"],
    ),
]


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            for idx_name, tbl_name, cols_ddl, _sqlite_cols in INDEX_SPECS:
                op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {idx_name} ON {tbl_name} ({cols_ddl})")
    else:
        for idx_name, tbl_name, _cols_ddl, sqlite_cols in INDEX_SPECS:
            op.create_index(idx_name, tbl_name, sqlite_cols, unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            for idx_name, _tbl_name, _cols_ddl, _sqlite_cols in reversed(INDEX_SPECS):
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {idx_name}")
    else:
        for idx_name, tbl_name, _cols_ddl, _sqlite_cols in reversed(INDEX_SPECS):
            op.drop_index(idx_name, table_name=tbl_name)
