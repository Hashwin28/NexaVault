"""stage4_data_integrity_foundation

Revision ID: s9t0u1v2w3x4
Revises: r8s9t0u1v2w3
Create Date: 2026-12-21 23:40:00.000000

Implements Stage 4 (ADR-004):
1. Adds `workspaces.require_separate_approver` (default FALSE).
2. Adds `review_rounds.last_edited_by_id` and `review_rounds.version`.
3. Adds soft-deactivation columns on `assessment_components` and soft-clear + `version` on `component_scores`.
4. Adds `workspace_id`, `row_status`, `absent_reason`, `is_flagged`/`flagged_reason`,
   `is_withheld`/`withheld_reason`, `version`, and `updated_at` on `result_entries`.
5. Creates `migration_stage4_quarantine`, `result_publication_snapshots`, `mark_change_history`,
   `round_lifecycle_events`, and `idempotency_keys`.
6. Runs deterministic, idempotent, non-destructive backfill & quarantine via `stage4_migration_service`.
7. Establishes CHECK constraints, UNIQUE constraints, composite workspace-scoped FKs (NOT VALID then
   VALIDATE when violation-free), and ON DELETE RESTRICT on critical academic history tables.
8. Installs PostgreSQL defense-in-depth triggers:
   - `review_rounds.result_status` state machine & direct-write guard
   - `result_entries` & `component_scores` exact upper-bounds, cross-round consistency & no-hard-delete
   - Append-only UPDATE/DELETE/TRUNCATE guards on audit_logs, mark_change_history,
     round_lifecycle_events, result_publication_snapshots, and result_corrections.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

from app.services.stage4_migration_service import run_stage4_backfill_and_quarantine

revision: str = "s9t0u1v2w3x4"
down_revision: Union[str, None] = "r8s9t0u1v2w3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


APPEND_ONLY_TABLES = (
    "audit_logs",
    "mark_change_history",
    "round_lifecycle_events",
    "result_publication_snapshots",
    "result_corrections",
)


def _table_exists(conn, name: str) -> bool:
    return name in sa.inspect(conn).get_table_names()


def _col_names(conn, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(conn).get_columns(table)}


def _has_constraint(conn, table: str, name: str) -> bool:
    if conn.dialect.name == "postgresql":
        row = conn.execute(
            text(
                "SELECT 1 FROM pg_constraint c "
                "JOIN pg_class t ON t.oid = c.conrelid "
                "WHERE t.relname = :t AND c.conname = :n"
            ),
            {"t": table, "n": name},
        ).fetchone()
        return row is not None
    insp = sa.inspect(conn)
    uniques = {u["name"] for u in insp.get_unique_constraints(table)}
    checks = {c["name"] for c in insp.get_check_constraints(table)}
    fks = {f["name"] for f in insp.get_foreign_keys(table)}
    return name in (uniques | checks | fks)


def _pg_add_check_not_valid_then_validate(conn, table: str, name: str, expr: str) -> None:
    if _has_constraint(conn, table, name):
        return
    if conn.dialect.name == "postgresql":
        conn.execute(text(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expr}) NOT VALID"))
        conn.execute(text(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}"))
    else:
        op.create_check_constraint(name, table, expr)


def _pg_add_fk_safe(
    conn,
    table: str,
    name: str,
    local_cols: list[str],
    ref_table: str,
    ref_cols: list[str],
    ondelete: str,
    validate_if_clean_sql: str | None = None,
) -> None:
    if _has_constraint(conn, table, name):
        return
    if conn.dialect.name == "postgresql":
        lcols = ", ".join(local_cols)
        rcols = ", ".join(ref_cols)
        conn.execute(
            text(
                f"ALTER TABLE {table} ADD CONSTRAINT {name} "
                f"FOREIGN KEY ({lcols}) REFERENCES {ref_table} ({rcols}) "
                f"ON DELETE {ondelete} NOT VALID"
            )
        )
        should_validate = True
        if validate_if_clean_sql:
            viol = conn.execute(text(validate_if_clean_sql)).scalar()
            should_validate = (viol == 0)
        if should_validate:
            conn.execute(text(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}"))
    else:
        op.create_foreign_key(name, table, ref_table, local_cols, ref_cols, ondelete=ondelete)


def _pg_replace_fk_ondelete(conn, table: str, fk_name: str, local_col: str, ref_table: str, ref_col: str, ondelete: str) -> None:
    if conn.dialect.name != "postgresql":
        return
    if _has_constraint(conn, table, fk_name):
        conn.execute(text(f"ALTER TABLE {table} DROP CONSTRAINT {fk_name}"))
    conn.execute(
        text(
            f"ALTER TABLE {table} ADD CONSTRAINT {fk_name} "
            f"FOREIGN KEY ({local_col}) REFERENCES {ref_table} ({ref_col}) "
            f"ON DELETE {ondelete} NOT VALID"
        )
    )
    conn.execute(text(f"ALTER TABLE {table} VALIDATE CONSTRAINT {fk_name}"))


def upgrade() -> None:
    conn = op.get_bind()
    is_pg = conn.dialect.name == "postgresql"

    # 1. Additive schema columns on existing tables
    ws_cols = _col_names(conn, "workspaces")
    if "require_separate_approver" not in ws_cols:
        op.add_column(
            "workspaces",
            sa.Column("require_separate_approver", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        )

    rr_cols = _col_names(conn, "review_rounds")
    if "last_edited_by_id" not in rr_cols:
        op.add_column("review_rounds", sa.Column("last_edited_by_id", sa.Integer(), nullable=True))
        op.create_index("ix_review_rounds_last_edited_by_id", "review_rounds", ["last_edited_by_id"])
        op.create_foreign_key(
            "fk_review_rounds_last_edited_by_id_users",
            "review_rounds",
            "users",
            ["last_edited_by_id"],
            ["id"],
            ondelete="SET NULL",
        )
    if "version" not in rr_cols:
        op.add_column(
            "review_rounds",
            sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        )

    ac_cols = _col_names(conn, "assessment_components")
    if "is_active" not in ac_cols:
        op.add_column(
            "assessment_components",
            sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        )
    if "deactivated_at" not in ac_cols:
        op.add_column("assessment_components", sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True))

    re_cols = _col_names(conn, "result_entries")
    if "workspace_id" not in re_cols:
        op.add_column("result_entries", sa.Column("workspace_id", sa.String(length=100), nullable=True))
    if "row_status" not in re_cols:
        op.add_column(
            "result_entries",
            sa.Column("row_status", sa.String(length=20), server_default="not_started", nullable=False),
        )
    if "absent_reason" not in re_cols:
        op.add_column("result_entries", sa.Column("absent_reason", sa.Text(), nullable=True))
    if "is_flagged" not in re_cols:
        op.add_column(
            "result_entries",
            sa.Column("is_flagged", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        )
    if "flagged_reason" not in re_cols:
        op.add_column("result_entries", sa.Column("flagged_reason", sa.Text(), nullable=True))
    if "is_withheld" not in re_cols:
        op.add_column(
            "result_entries",
            sa.Column("is_withheld", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        )
    if "withheld_reason" not in re_cols:
        op.add_column("result_entries", sa.Column("withheld_reason", sa.Text(), nullable=True))
    if "version" not in re_cols:
        op.add_column("result_entries", sa.Column("version", sa.Integer(), server_default="1", nullable=False))
    if "updated_at" not in re_cols:
        op.add_column(
            "result_entries",
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
    if is_pg:
        conn.execute(text("ALTER TABLE result_entries ALTER COLUMN score DROP NOT NULL"))

    cs_cols = _col_names(conn, "component_scores")
    if is_pg:
        conn.execute(text("ALTER TABLE component_scores ALTER COLUMN score DROP NOT NULL"))
    if "is_cleared" not in cs_cols:
        op.add_column(
            "component_scores",
            sa.Column("is_cleared", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        )
    if "cleared_at" not in cs_cols:
        op.add_column("component_scores", sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True))
    if "cleared_by_id" not in cs_cols:
        op.add_column(
            "component_scores",
            sa.Column("cleared_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        )
    if "clear_reason" not in cs_cols:
        op.add_column("component_scores", sa.Column("clear_reason", sa.Text(), nullable=True))
    if "version" not in cs_cols:
        op.add_column("component_scores", sa.Column("version", sa.Integer(), server_default="1", nullable=False))

    # 2. Ensure parent UNIQUE keys exist for composite FKs
    if not _has_constraint(conn, "review_rounds", "uq_review_round_workspace_id"):
        op.create_unique_constraint("uq_review_round_workspace_id", "review_rounds", ["workspace_id", "id"])
    if not _has_constraint(conn, "assessment_components", "uq_assessment_component_round_id"):
        op.create_unique_constraint("uq_assessment_component_round_id", "assessment_components", ["round_id", "id"])

    # 3. Create new Stage 4 tables
    json_type = sa.dialects.postgresql.JSONB() if is_pg else sa.JSON()
    bigint_type = sa.BigInteger() if is_pg else sa.Integer()

    if not _table_exists(conn, "migration_stage4_quarantine"):
        op.create_table(
            "migration_stage4_quarantine",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("entity_type", sa.String(length=64), nullable=False),
            sa.Column("entity_id", sa.String(length=100), nullable=False),
            sa.Column("workspace_id", sa.String(length=100), nullable=True),
            sa.Column("round_id", sa.Integer(), nullable=True),
            sa.Column("category", sa.String(length=80), nullable=False),
            sa.Column("details", json_type, nullable=False),
            sa.Column("quarantined_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("entity_type", "entity_id", "category", name="uq_stage4_quarantine_entry"),
        )

    if not _table_exists(conn, "result_publication_snapshots"):
        op.create_table(
            "result_publication_snapshots",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("workspace_id", sa.String(length=100), sa.ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("round_id", sa.Integer(), sa.ForeignKey("review_rounds.id", ondelete="RESTRICT"), nullable=False, unique=True),
            sa.Column("published_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("published_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("idempotency_key", sa.String(length=128), nullable=True),
            sa.Column("entry_count", sa.Integer(), nullable=False),
            sa.Column("snapshot_payload", json_type, nullable=False),
            sa.Column("content_hash", sa.String(length=64), nullable=False),
            sa.ForeignKeyConstraint(
                ["workspace_id", "round_id"],
                ["review_rounds.workspace_id", "review_rounds.id"],
                ondelete="RESTRICT",
                name="fk_pub_snapshot_workspace_round",
            ),
            sa.CheckConstraint("entry_count >= 0", name="chk_pub_snapshot_entry_count_non_negative"),
        )
        op.create_index("ix_result_publication_snapshots_workspace_id", "result_publication_snapshots", ["workspace_id"])
        op.create_index("ix_result_publication_snapshots_round_id", "result_publication_snapshots", ["round_id"])
        op.create_index(
            "uq_pub_snapshot_ws_idempotency_key",
            "result_publication_snapshots",
            ["workspace_id", "idempotency_key"],
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            sqlite_where=text("idempotency_key IS NOT NULL"),
        )

    if not _table_exists(conn, "mark_change_history"):
        op.create_table(
            "mark_change_history",
            sa.Column("id", bigint_type, primary_key=True, autoincrement=True),
            sa.Column("workspace_id", sa.String(length=100), sa.ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("round_id", sa.Integer(), sa.ForeignKey("review_rounds.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("result_entry_id", sa.Integer(), sa.ForeignKey("result_entries.id", ondelete="RESTRICT"), nullable=True),
            sa.Column("component_id", sa.Integer(), sa.ForeignKey("assessment_components.id", ondelete="RESTRICT"), nullable=True),
            sa.Column("student_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("source", sa.String(length=32), nullable=False),
            sa.Column("action", sa.String(length=32), nullable=False),
            sa.Column("old_value", sa.Numeric(8, 2), nullable=True),
            sa.Column("new_value", sa.Numeric(8, 2), nullable=True),
            sa.Column("old_row_status", sa.String(length=20), nullable=True),
            sa.Column("new_row_status", sa.String(length=20), nullable=True),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("request_id", sa.String(length=100), nullable=True),
            sa.Column("metadata_json", json_type, nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(
                ["workspace_id", "round_id"],
                ["review_rounds.workspace_id", "review_rounds.id"],
                ondelete="RESTRICT",
                name="fk_mark_history_workspace_round",
            ),
            sa.CheckConstraint(
                "source IN ('manual', 'import', 'correction', 'review_eval', 'clear', 'flag', 'withhold', 'absence', 'migration')",
                name="chk_mark_history_source_valid",
            ),
            sa.CheckConstraint(
                "action IN ('SET', 'UPDATE', 'CLEAR', 'CORRECT', 'MARK_ABSENT', 'FLAG', 'UNFLAG', 'WITHHOLD', 'UNWITHHOLD', 'BASELINE')",
                name="chk_mark_history_action_valid",
            ),
        )
        op.create_index("ix_mark_change_history_workspace_id", "mark_change_history", ["workspace_id"])
        op.create_index("ix_mark_change_history_round_id", "mark_change_history", ["round_id"])
        op.create_index("ix_mark_change_history_result_entry_id", "mark_change_history", ["result_entry_id"])
        op.create_index("ix_mark_change_history_student_id", "mark_change_history", ["student_id"])
        op.create_index("ix_mark_change_history_created_at", "mark_change_history", ["created_at"])

    if not _table_exists(conn, "round_lifecycle_events"):
        op.create_table(
            "round_lifecycle_events",
            sa.Column("id", bigint_type, primary_key=True, autoincrement=True),
            sa.Column("workspace_id", sa.String(length=100), sa.ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("round_id", sa.Integer(), sa.ForeignKey("review_rounds.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("from_status", sa.String(length=30), nullable=False),
            sa.Column("to_status", sa.String(length=30), nullable=False),
            sa.Column("action", sa.String(length=40), nullable=False),
            sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("comment", sa.Text(), nullable=True),
            sa.Column("request_id", sa.String(length=100), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.ForeignKeyConstraint(
                ["workspace_id", "round_id"],
                ["review_rounds.workspace_id", "review_rounds.id"],
                ondelete="RESTRICT",
                name="fk_round_lifecycle_workspace_round",
            ),
            sa.CheckConstraint(
                "from_status IN ('DRAFT', 'UNDER_REVIEW', 'APPROVED', 'PUBLISHED', 'CORRECTED')",
                name="chk_round_lifecycle_from_valid",
            ),
            sa.CheckConstraint(
                "to_status IN ('DRAFT', 'UNDER_REVIEW', 'APPROVED', 'PUBLISHED', 'CORRECTED')",
                name="chk_round_lifecycle_to_valid",
            ),
        )
        op.create_index("ix_round_lifecycle_events_round_id", "round_lifecycle_events", ["round_id"])
        op.create_index("ix_round_lifecycle_events_workspace_id", "round_lifecycle_events", ["workspace_id"])

    if not _table_exists(conn, "idempotency_keys"):
        op.create_table(
            "idempotency_keys",
            sa.Column("id", bigint_type, primary_key=True, autoincrement=True),
            sa.Column("scope", sa.String(length=64), nullable=False),
            sa.Column("workspace_id", sa.String(length=100), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("idempotency_key", sa.String(length=128), nullable=False),
            sa.Column("request_hash", sa.String(length=64), nullable=False),
            sa.Column("status_code", sa.Integer(), nullable=False),
            sa.Column("response_payload", json_type, nullable=False),
            sa.Column("actor_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("scope", "workspace_id", "idempotency_key", name="uq_idempotency_scope_ws_key"),
        )
        op.create_index("ix_idempotency_keys_workspace_id", "idempotency_keys", ["workspace_id"])

    # 4. Run deterministic backfill & quarantine BEFORE locking down constraints/triggers
    run_stage4_backfill_and_quarantine(conn)

    # 5. Tighten NOT NULL + indexes on result_entries
    op.alter_column("result_entries", "workspace_id", existing_type=sa.String(length=100), nullable=False)
    existing_re_idx = {idx["name"] for idx in sa.inspect(conn).get_indexes("result_entries")}
    if "ix_result_entries_workspace_id" not in existing_re_idx:
        op.create_index("ix_result_entries_workspace_id", "result_entries", ["workspace_id"])
    if "ix_result_entries_row_status" not in existing_re_idx:
        op.create_index("ix_result_entries_row_status", "result_entries", ["row_status"])

    # 6. UNIQUE constraint (round_id, student_id) if no duplicates exist
    dup_cnt = conn.execute(
        text("SELECT COUNT(*) FROM (SELECT round_id, student_id FROM result_entries GROUP BY round_id, student_id HAVING COUNT(*) > 1) t")
    ).scalar()
    if dup_cnt == 0 and not _has_constraint(conn, "result_entries", "uq_result_entry_round_student"):
        op.create_unique_constraint("uq_result_entry_round_student", "result_entries", ["round_id", "student_id"])

    # 7. CHECK constraints (NOT VALID -> VALIDATE on PostgreSQL)
    _pg_add_check_not_valid_then_validate(conn, "audit_logs", "chk_audit_logs_status_valid", "status IN ('SUCCESS', 'FAILURE')")
    _pg_add_check_not_valid_then_validate(
        conn, "workspace_memberships", "chk_wm_role_valid", "role IN ('STUDENT', 'STAFF', 'WORKSPACE_AUTHORITY')"
    )
    _pg_add_check_not_valid_then_validate(
        conn, "workspace_memberships", "chk_wm_status_valid", "status IN ('INVITED', 'ACTIVE', 'SUSPENDED', 'REMOVED', 'LEFT')"
    )
    _pg_add_check_not_valid_then_validate(
        conn, "group_memberships", "chk_gm_status_valid", "status IN ('ACTIVE', 'INACTIVE', 'REMOVED')"
    )
    _pg_add_check_not_valid_then_validate(
        conn, "review_rounds", "chk_review_round_weight_range", "weight IS NULL OR (weight >= 0 AND weight <= 100)"
    )
    _pg_add_check_not_valid_then_validate(
        conn,
        "review_rounds",
        "chk_review_round_result_status_valid",
        "result_status IN ('DRAFT', 'UNDER_REVIEW', 'APPROVED', 'PUBLISHED', 'CORRECTED')",
    )
    _pg_add_check_not_valid_then_validate(conn, "review_rounds", "chk_review_round_version_positive", "version >= 1")
    _pg_add_check_not_valid_then_validate(conn, "assessment_components", "chk_component_order_positive", "order_index >= 1")
    _pg_add_check_not_valid_then_validate(
        conn,
        "assessment_components",
        "chk_component_assessment_type_valid",
        "assessment_type IN ('INDIVIDUAL', 'GROUP_SHARED')",
    )
    _pg_add_check_not_valid_then_validate(conn, "submission_versions", "chk_submission_version_positive", "version_number >= 1")
    _pg_add_check_not_valid_then_validate(
        conn,
        "submission_versions",
        "chk_submission_version_status_valid",
        "status IN ('DRAFT', 'SUBMITTED', 'IN_REVIEW', 'APPROVED', 'REVISION_REQUESTED', 'WITHDRAWN')",
    )
    _pg_add_check_not_valid_then_validate(
        conn,
        "reviews",
        "chk_review_status_valid",
        "status IN ('NEW_SUBMISSION', 'IN_REVIEW', 'COMPLETED', 'APPROVED', 'REVISION_REQUESTED')",
    )

    # Replace legacy released-requires-score check to allow absent students with non-empty absent_reason
    if is_pg:
        if _has_constraint(conn, "result_entries", "chk_result_entries_released_requires_score"):
            conn.execute(text("ALTER TABLE result_entries DROP CONSTRAINT chk_result_entries_released_requires_score"))
        _pg_add_check_not_valid_then_validate(
            conn,
            "result_entries",
            "chk_result_entries_released_requires_score",
            "(released_at IS NULL) OR (score IS NOT NULL) OR (row_status = 'absent')",
        )
        if _has_constraint(conn, "result_entries", "chk_result_score_non_negative"):
            conn.execute(text("ALTER TABLE result_entries DROP CONSTRAINT chk_result_score_non_negative"))
        _pg_add_check_not_valid_then_validate(
            conn, "result_entries", "chk_result_score_non_negative", "score IS NULL OR score >= 0"
        )
        if _has_constraint(conn, "component_scores", "chk_component_score_non_negative"):
            conn.execute(text("ALTER TABLE component_scores DROP CONSTRAINT chk_component_score_non_negative"))

    _pg_add_check_not_valid_then_validate(
        conn, "result_entries", "chk_result_entry_row_status_valid", "row_status IN ('not_started', 'missing', 'entered', 'absent')"
    )
    _pg_add_check_not_valid_then_validate(
        conn, "result_entries", "chk_result_entry_entered_requires_score", "(row_status != 'entered') OR (score IS NOT NULL)"
    )
    _pg_add_check_not_valid_then_validate(
        conn,
        "result_entries",
        "chk_result_entry_absent_requires_reason",
        "(row_status != 'absent') OR (absent_reason IS NOT NULL AND length(trim(absent_reason)) > 0)",
    )
    _pg_add_check_not_valid_then_validate(
        conn,
        "result_entries",
        "chk_result_entry_flag_requires_reason",
        "(NOT is_flagged) OR (flagged_reason IS NOT NULL AND length(trim(flagged_reason)) > 0)",
    )
    _pg_add_check_not_valid_then_validate(
        conn,
        "result_entries",
        "chk_result_entry_withhold_requires_reason",
        "(NOT is_withheld) OR (withheld_reason IS NOT NULL AND length(trim(withheld_reason)) > 0)",
    )
    _pg_add_check_not_valid_then_validate(conn, "result_entries", "chk_result_entry_version_positive", "version >= 1")
    _pg_add_check_not_valid_then_validate(
        conn,
        "component_scores",
        "chk_component_score_state_and_non_negative",
        "(is_cleared = TRUE AND score IS NULL AND cleared_at IS NOT NULL) OR (is_cleared = FALSE AND score IS NOT NULL AND score >= 0)",
    )
    _pg_add_check_not_valid_then_validate(conn, "component_scores", "chk_component_score_version_positive", "version >= 1")
    _pg_add_check_not_valid_then_validate(
        conn, "result_corrections", "chk_result_correction_scores_non_negative", "old_score >= 0 AND new_score >= 0"
    )
    _pg_add_check_not_valid_then_validate(
        conn, "result_corrections", "chk_result_correction_reason_required", "length(trim(reason)) > 0"
    )

    # 8. Composite workspace-scoped FKs & ON DELETE RESTRICT on academic history
    _pg_add_fk_safe(
        conn,
        "result_entries",
        "fk_result_entries_workspace_round",
        ["workspace_id", "round_id"],
        "review_rounds",
        ["workspace_id", "id"],
        ondelete="RESTRICT",
    )
    _pg_add_fk_safe(
        conn,
        "result_entries",
        "fk_result_entries_workspace_membership",
        ["workspace_id", "student_id"],
        "workspace_memberships",
        ["workspace_id", "user_id"],
        ondelete="RESTRICT",
        validate_if_clean_sql=(
            "SELECT COUNT(*) FROM result_entries re "
            "LEFT JOIN workspace_memberships wm "
            "ON wm.workspace_id = re.workspace_id AND wm.user_id = re.student_id "
            "WHERE wm.id IS NULL"
        ),
    )

    _pg_replace_fk_ondelete(conn, "result_entries", "result_entries_review_id_fkey", "review_id", "reviews", "id", "RESTRICT")
    _pg_replace_fk_ondelete(conn, "result_entries", "result_entries_round_id_fkey", "round_id", "review_rounds", "id", "RESTRICT")
    _pg_replace_fk_ondelete(conn, "result_entries", "result_entries_student_id_fkey", "student_id", "users", "id", "RESTRICT")
    _pg_replace_fk_ondelete(
        conn, "result_corrections", "result_corrections_result_entry_id_fkey", "result_entry_id", "result_entries", "id", "RESTRICT"
    )
    _pg_replace_fk_ondelete(
        conn, "result_corrections", "result_corrections_corrected_by_id_fkey", "corrected_by_id", "users", "id", "RESTRICT"
    )
    _pg_replace_fk_ondelete(
        conn, "component_scores", "component_scores_result_entry_id_fkey", "result_entry_id", "result_entries", "id", "RESTRICT"
    )
    _pg_replace_fk_ondelete(
        conn, "component_scores", "component_scores_component_id_fkey", "component_id", "assessment_components", "id", "RESTRICT"
    )
    _pg_replace_fk_ondelete(
        conn, "assessment_components", "assessment_components_round_id_fkey", "round_id", "review_rounds", "id", "RESTRICT"
    )

    # 9. PostgreSQL defense-in-depth triggers (state machine, bounds, no hard delete, append-only)
    if is_pg:
        # 9a. Append-only protection function + triggers (UPDATE, DELETE, TRUNCATE)
        conn.execute(
            text(
                """
                CREATE OR REPLACE FUNCTION fn_nexavault_reject_append_only_mutation()
                RETURNS trigger AS $$
                BEGIN
                    RAISE EXCEPTION 'Immutability Violation: table % is append-only (% blocked)', TG_TABLE_NAME, TG_OP
                        USING ERRCODE = 'integrity_constraint_violation';
                END;
                $$ LANGUAGE plpgsql;
                """
            )
        )
        for tbl in APPEND_ONLY_TABLES:
            conn.execute(text(f"DROP TRIGGER IF EXISTS trg_{tbl}_no_update_delete ON {tbl}"))
            conn.execute(
                text(
                    f"CREATE TRIGGER trg_{tbl}_no_update_delete "
                    f"BEFORE UPDATE OR DELETE ON {tbl} "
                    f"FOR EACH ROW EXECUTE FUNCTION fn_nexavault_reject_append_only_mutation()"
                )
            )
            conn.execute(text(f"DROP TRIGGER IF EXISTS trg_{tbl}_no_truncate ON {tbl}"))
            conn.execute(
                text(
                    f"CREATE TRIGGER trg_{tbl}_no_truncate "
                    f"BEFORE TRUNCATE ON {tbl} "
                    f"FOR EACH STATEMENT EXECUTE FUNCTION fn_nexavault_reject_append_only_mutation()"
                )
            )

        # 9b. ReviewRound state machine guard
        conn.execute(
            text(
                """
                CREATE OR REPLACE FUNCTION fn_nexavault_guard_review_round_status()
                RETURNS trigger AS $$
                DECLARE
                    v_allow text;
                BEGIN
                    IF OLD.result_status IS DISTINCT FROM NEW.result_status THEN
                        v_allow := COALESCE(current_setting('nexavault.allow_round_transition', true), 'off');
                        IF v_allow <> 'on' THEN
                            RAISE EXCEPTION 'Direct update of review_rounds.result_status from % to % is forbidden; use domain transition service',
                                OLD.result_status, NEW.result_status
                                USING ERRCODE = 'integrity_constraint_violation';
                        END IF;
                        IF NOT (
                            (OLD.result_status = 'DRAFT' AND NEW.result_status = 'UNDER_REVIEW')
                            OR (OLD.result_status = 'UNDER_REVIEW' AND NEW.result_status IN ('DRAFT', 'APPROVED'))
                            OR (OLD.result_status = 'APPROVED' AND NEW.result_status IN ('DRAFT', 'PUBLISHED'))
                            OR (OLD.result_status = 'PUBLISHED' AND NEW.result_status = 'CORRECTED')
                            OR (OLD.result_status = 'CORRECTED' AND NEW.result_status = 'CORRECTED')
                        ) THEN
                            RAISE EXCEPTION 'Invalid round status transition from % to %',
                                OLD.result_status, NEW.result_status
                                USING ERRCODE = 'check_violation';
                        END IF;
                    END IF;
                    RETURN NEW;
                END;
                $$ LANGUAGE plpgsql;
                """
            )
        )
        conn.execute(text("DROP TRIGGER IF EXISTS trg_guard_review_round_status ON review_rounds"))
        conn.execute(
            text(
                "CREATE TRIGGER trg_guard_review_round_status "
                "BEFORE UPDATE ON review_rounds "
                "FOR EACH ROW EXECUTE FUNCTION fn_nexavault_guard_review_round_status()"
            )
        )

        # 9c. ResultEntry bounds & cross-round consistency guard
        conn.execute(
            text(
                """
                CREATE OR REPLACE FUNCTION fn_nexavault_check_result_entry_integrity()
                RETURNS trigger AS $$
                DECLARE
                    v_max numeric;
                    v_round_ws varchar(100);
                    v_sub_round integer;
                BEGIN
                    SELECT max_score, workspace_id INTO v_max, v_round_ws
                    FROM review_rounds WHERE id = NEW.round_id;
                    IF v_round_ws IS NULL THEN
                        RAISE EXCEPTION 'Invalid round_id % on result_entries', NEW.round_id;
                    END IF;
                    IF NEW.workspace_id IS DISTINCT FROM v_round_ws THEN
                        RAISE EXCEPTION 'Cross-workspace violation: result_entries.workspace_id (%) != review_rounds.workspace_id (%)',
                            NEW.workspace_id, v_round_ws
                            USING ERRCODE = 'foreign_key_violation';
                    END IF;
                    IF NEW.score IS NOT NULL AND NEW.score > v_max THEN
                        RAISE EXCEPTION 'Score % exceeds round max_score %', NEW.score, v_max
                            USING ERRCODE = 'check_violation';
                    END IF;
                    SELECT s.round_id INTO v_sub_round
                    FROM reviews r
                    JOIN submission_versions sv ON sv.id = r.submission_version_id
                    JOIN submissions s ON s.id = sv.submission_id
                    WHERE r.id = NEW.review_id;
                    IF v_sub_round IS NOT NULL AND v_sub_round <> NEW.round_id THEN
                        RAISE EXCEPTION 'Cross-round violation: review submission round (%) != result_entries.round_id (%)',
                            v_sub_round, NEW.round_id
                            USING ERRCODE = 'check_violation';
                    END IF;
                    RETURN NEW;
                END;
                $$ LANGUAGE plpgsql;
                """
            )
        )
        conn.execute(text("DROP TRIGGER IF EXISTS trg_check_result_entry_integrity ON result_entries"))
        conn.execute(
            text(
                "CREATE TRIGGER trg_check_result_entry_integrity "
                "BEFORE INSERT OR UPDATE ON result_entries "
                "FOR EACH ROW EXECUTE FUNCTION fn_nexavault_check_result_entry_integrity()"
            )
        )

        # 9d. ComponentScore bounds, cross-round consistency & no hard delete
        conn.execute(
            text(
                """
                CREATE OR REPLACE FUNCTION fn_nexavault_check_component_score_integrity()
                RETURNS trigger AS $$
                DECLARE
                    v_max numeric;
                    v_comp_round integer;
                    v_entry_round integer;
                BEGIN
                    IF TG_OP = 'DELETE' THEN
                        RAISE EXCEPTION 'Hard DELETE on component_scores is forbidden; use soft-clear (is_cleared = TRUE)'
                            USING ERRCODE = 'integrity_constraint_violation';
                    END IF;
                    SELECT max_score, round_id INTO v_max, v_comp_round
                    FROM assessment_components WHERE id = NEW.component_id;
                    SELECT round_id INTO v_entry_round
                    FROM result_entries WHERE id = NEW.result_entry_id;
                    IF v_comp_round IS DISTINCT FROM v_entry_round THEN
                        RAISE EXCEPTION 'Cross-round violation: component round (%) != result_entry round (%)',
                            v_comp_round, v_entry_round
                            USING ERRCODE = 'check_violation';
                    END IF;
                    IF NEW.score IS NOT NULL AND NEW.score > v_max THEN
                        RAISE EXCEPTION 'Component score % exceeds component max_score %', NEW.score, v_max
                            USING ERRCODE = 'check_violation';
                    END IF;
                    RETURN NEW;
                END;
                $$ LANGUAGE plpgsql;
                """
            )
        )
        conn.execute(text("DROP TRIGGER IF EXISTS trg_check_component_score_integrity ON component_scores"))
        conn.execute(
            text(
                "CREATE TRIGGER trg_check_component_score_integrity "
                "BEFORE INSERT OR UPDATE OR DELETE ON component_scores "
                "FOR EACH ROW EXECUTE FUNCTION fn_nexavault_check_component_score_integrity()"
            )
        )


def downgrade() -> None:
    conn = op.get_bind()
    is_pg = conn.dialect.name == "postgresql"

    # 1. Drop triggers and functions first
    if is_pg:
        conn.execute(text("DROP TRIGGER IF EXISTS trg_check_component_score_integrity ON component_scores"))
        conn.execute(text("DROP FUNCTION IF EXISTS fn_nexavault_check_component_score_integrity()"))
        conn.execute(text("DROP TRIGGER IF EXISTS trg_check_result_entry_integrity ON result_entries"))
        conn.execute(text("DROP FUNCTION IF EXISTS fn_nexavault_check_result_entry_integrity()"))
        conn.execute(text("DROP TRIGGER IF EXISTS trg_guard_review_round_status ON review_rounds"))
        conn.execute(text("DROP FUNCTION IF EXISTS fn_nexavault_guard_review_round_status()"))
        for tbl in APPEND_ONLY_TABLES:
            if _table_exists(conn, tbl):
                conn.execute(text(f"DROP TRIGGER IF EXISTS trg_{tbl}_no_update_delete ON {tbl}"))
                conn.execute(text(f"DROP TRIGGER IF EXISTS trg_{tbl}_no_truncate ON {tbl}"))
        conn.execute(text("DROP FUNCTION IF EXISTS fn_nexavault_reject_append_only_mutation()"))

        # Restore prior ON DELETE CASCADE FKs
        _pg_replace_fk_ondelete(conn, "assessment_components", "assessment_components_round_id_fkey", "round_id", "review_rounds", "id", "CASCADE")
        _pg_replace_fk_ondelete(conn, "component_scores", "component_scores_component_id_fkey", "component_id", "assessment_components", "id", "CASCADE")
        _pg_replace_fk_ondelete(conn, "component_scores", "component_scores_result_entry_id_fkey", "result_entry_id", "result_entries", "id", "CASCADE")
        _pg_replace_fk_ondelete(conn, "result_corrections", "result_corrections_result_entry_id_fkey", "result_entry_id", "result_entries", "id", "CASCADE")
        _pg_replace_fk_ondelete(conn, "result_corrections", "result_corrections_corrected_by_id_fkey", "corrected_by_id", "users", "id", "NO ACTION")
        _pg_replace_fk_ondelete(conn, "result_entries", "result_entries_student_id_fkey", "student_id", "users", "id", "CASCADE")
        _pg_replace_fk_ondelete(conn, "result_entries", "result_entries_round_id_fkey", "round_id", "review_rounds", "id", "CASCADE")
        _pg_replace_fk_ondelete(conn, "result_entries", "result_entries_review_id_fkey", "review_id", "reviews", "id", "CASCADE")

    # 2. Drop new tables FIRST (before dropping parent UNIQUE constraints they reference)
    for tbl in (
        "idempotency_keys",
        "round_lifecycle_events",
        "mark_change_history",
        "result_publication_snapshots",
        "migration_stage4_quarantine",
    ):
        if _table_exists(conn, tbl):
            op.drop_table(tbl)

    # 3. Drop new constraints
    for table, cname in (
        ("result_entries", "fk_result_entries_workspace_membership"),
        ("result_entries", "fk_result_entries_workspace_round"),
        ("result_entries", "uq_result_entry_round_student"),
        ("result_entries", "chk_result_entry_version_positive"),
        ("result_entries", "chk_result_entry_withhold_requires_reason"),
        ("result_entries", "chk_result_entry_flag_requires_reason"),
        ("result_entries", "chk_result_entry_absent_requires_reason"),
        ("result_entries", "chk_result_entry_entered_requires_score"),
        ("result_entries", "chk_result_entry_row_status_valid"),
        ("result_corrections", "chk_result_correction_reason_required"),
        ("result_corrections", "chk_result_correction_scores_non_negative"),
        ("component_scores", "chk_component_score_version_positive"),
        ("component_scores", "chk_component_score_state_and_non_negative"),
        ("reviews", "chk_review_status_valid"),
        ("submission_versions", "chk_submission_version_status_valid"),
        ("submission_versions", "chk_submission_version_positive"),
        ("assessment_components", "chk_component_assessment_type_valid"),
        ("assessment_components", "chk_component_order_positive"),
        ("assessment_components", "uq_assessment_component_round_id"),
        ("review_rounds", "chk_review_round_version_positive"),
        ("review_rounds", "chk_review_round_result_status_valid"),
        ("review_rounds", "chk_review_round_weight_range"),
        ("review_rounds", "uq_review_round_workspace_id"),
        ("group_memberships", "chk_gm_status_valid"),
        ("workspace_memberships", "chk_wm_status_valid"),
        ("workspace_memberships", "chk_wm_role_valid"),
        ("audit_logs", "chk_audit_logs_status_valid"),
    ):
        if _has_constraint(conn, table, cname):
            if is_pg:
                conn.execute(text(f"ALTER TABLE {table} DROP CONSTRAINT {cname}"))
            else:
                op.drop_constraint(cname, table)

    if is_pg:
        if _has_constraint(conn, "result_entries", "chk_result_entries_released_requires_score"):
            conn.execute(text("ALTER TABLE result_entries DROP CONSTRAINT chk_result_entries_released_requires_score"))
        conn.execute(
            text("ALTER TABLE result_entries ADD CONSTRAINT chk_result_entries_released_requires_score CHECK (released_at IS NULL OR score IS NOT NULL) NOT VALID")
        )
        if _has_constraint(conn, "result_entries", "chk_result_score_non_negative"):
            conn.execute(text("ALTER TABLE result_entries DROP CONSTRAINT chk_result_score_non_negative"))
        conn.execute(text("ALTER TABLE result_entries ADD CONSTRAINT chk_result_score_non_negative CHECK (score >= 0) NOT VALID"))
        if not _has_constraint(conn, "component_scores", "chk_component_score_non_negative"):
            conn.execute(text("ALTER TABLE component_scores ADD CONSTRAINT chk_component_score_non_negative CHECK (score >= 0) NOT VALID"))

    # 4. Drop additive columns
    for tbl, col in (
        ("component_scores", "version"),
        ("component_scores", "clear_reason"),
        ("component_scores", "cleared_by_id"),
        ("component_scores", "cleared_at"),
        ("component_scores", "is_cleared"),
        ("result_entries", "updated_at"),
        ("result_entries", "version"),
        ("result_entries", "withheld_reason"),
        ("result_entries", "is_withheld"),
        ("result_entries", "flagged_reason"),
        ("result_entries", "is_flagged"),
        ("result_entries", "absent_reason"),
        ("result_entries", "row_status"),
        ("result_entries", "workspace_id"),
        ("assessment_components", "deactivated_at"),
        ("assessment_components", "is_active"),
        ("review_rounds", "version"),
        ("review_rounds", "last_edited_by_id"),
        ("workspaces", "require_separate_approver"),
    ):
        if col in _col_names(conn, tbl):
            if tbl == "result_entries" and col in ("workspace_id", "row_status"):
                idx_name = f"ix_result_entries_{col}"
                if idx_name in {i["name"] for i in sa.inspect(conn).get_indexes(tbl)}:
                    op.drop_index(idx_name, table_name=tbl)
            if tbl == "review_rounds" and col == "last_edited_by_id":
                if _has_constraint(conn, tbl, "fk_review_rounds_last_edited_by_id_users"):
                    op.drop_constraint("fk_review_rounds_last_edited_by_id_users", tbl, type_="foreignkey")
                if "ix_review_rounds_last_edited_by_id" in {i["name"] for i in sa.inspect(conn).get_indexes(tbl)}:
                    op.drop_index("ix_review_rounds_last_edited_by_id", table_name=tbl)
            op.drop_column(tbl, col)
