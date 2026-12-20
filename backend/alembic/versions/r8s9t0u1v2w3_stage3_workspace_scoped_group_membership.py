"""stage3_workspace_scoped_group_membership

Revision ID: r8s9t0u1v2w3
Revises: q7r8s9t0u1v2
Create Date: 2026-12-20 23:25:00.000000

Implements Stage 3 (ADR-003):
1. Creates `workspace_memberships` with unique `(workspace_id, user_id)` and explicit lifecycle state.
2. Quarantines orphaned groups & inconsistent memberships without silent deletion.
3. Scopes `groups` to `workspace_id` (`NOT NULL`), replaces global unique `code` with `(workspace_id, code)`,
   and clones legacy multi-workspace groups cleanly per workspace.
4. Scopes `group_memberships` to `workspace_id` with composite foreign keys `(workspace_id, group_id)` -> `groups`
   and `(workspace_id, user_id)` -> `workspace_memberships`, plus partial unique index
   `(workspace_id, user_id) WHERE status = 'ACTIVE'`.
5. Retires global `uq_user_single_active_group` only after replacement workspace-scoped constraints are established.
"""

from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy import text

from app.services.stage3_migration_service import (
    clone_secondary_workspace_groups,
    prepare_primary_groups_and_quarantine,
)


revision: str = "r8s9t0u1v2w3"
down_revision: Union[str, None] = "q7r8s9t0u1v2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)

    # 1. Create workspace_memberships table
    if "workspace_memberships" not in inspector.get_table_names():
        op.create_table(
            "workspace_memberships",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("workspace_id", sa.String(length=100), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("role", sa.String(length=50), server_default="STUDENT", nullable=False),
            sa.Column("status", sa.String(length=32), server_default="ACTIVE", nullable=False),
            sa.Column("joined_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("workspace_id", "user_id", name="uq_workspace_membership_user"),
        )
        op.create_index("ix_workspace_memberships_workspace_id", "workspace_memberships", ["workspace_id"])
        op.create_index("ix_workspace_memberships_user_id", "workspace_memberships", ["user_id"])
        op.create_index("ix_workspace_memberships_user_status", "workspace_memberships", ["user_id", "status"])

    # 2. Create Stage 3 migration audit / quarantine tables (for zero silent loss & clean rollback)
    if "migration_stage3_orphan_groups" not in inspector.get_table_names():
        op.create_table(
            "migration_stage3_orphan_groups",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("legacy_group_id", sa.Integer(), nullable=False, unique=True),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("code", sa.String(length=50), nullable=False),
            sa.Column("created_by", sa.Integer(), nullable=False),
            sa.Column("is_deleted", sa.Boolean(), nullable=False),
            sa.Column("reason", sa.String(length=120), nullable=False),
            sa.Column("quarantined_at", sa.DateTime(timezone=True), nullable=False),
        )
    if "migration_stage3_quarantined_memberships" not in inspector.get_table_names():
        op.create_table(
            "migration_stage3_quarantined_memberships",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("legacy_membership_id", sa.Integer(), nullable=False),
            sa.Column("legacy_group_id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("reason", sa.String(length=160), nullable=False),
            sa.Column("quarantined_at", sa.DateTime(timezone=True), nullable=False),
        )
    if "migration_stage3_group_clones" not in inspector.get_table_names():
        op.create_table(
            "migration_stage3_group_clones",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("legacy_group_id", sa.Integer(), nullable=False),
            sa.Column("workspace_id", sa.String(length=100), nullable=False),
            sa.Column("cloned_group_id", sa.Integer(), nullable=False, unique=True),
            sa.Column("cloned_code", sa.String(length=50), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )

    # 3. Add nullable workspace_id / status / left_at columns first
    group_cols = {c["name"] for c in inspector.get_columns("groups")}
    if "workspace_id" not in group_cols:
        op.add_column(
            "groups",
            sa.Column("workspace_id", sa.String(length=100), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True),
        )

    gm_cols = {c["name"] for c in inspector.get_columns("group_memberships")}
    if "workspace_id" not in gm_cols:
        op.add_column("group_memberships", sa.Column("workspace_id", sa.String(length=100), nullable=True))
    if "status" not in gm_cols:
        op.add_column(
            "group_memberships",
            sa.Column("status", sa.String(length=32), server_default="ACTIVE", nullable=False),
        )
    if "left_at" not in gm_cols:
        op.add_column("group_memberships", sa.Column("left_at", sa.DateTime(timezone=True), nullable=True))

    # 4. Backfill workspace_memberships, primary groups.workspace_id, and quarantine orphans
    pending_clones, _stats = prepare_primary_groups_and_quarantine(conn)

    # 5. Enforce workspace-scoped constraints on `groups` before cloning secondary workspaces
    op.alter_column("groups", "workspace_id", existing_type=sa.String(length=100), nullable=False)
    op.create_index("ix_groups_workspace_id", "groups", ["workspace_id"])
    op.create_unique_constraint("uq_group_workspace_code", "groups", ["workspace_id", "code"])
    op.create_unique_constraint("uq_group_workspace_id", "groups", ["workspace_id", "id"])

    # Replace global unique `ix_groups_code` with non-unique index only after uq_group_workspace_code exists
    existing_group_idx = {idx["name"]: idx for idx in sa.inspect(conn).get_indexes("groups")}
    if "ix_groups_code" in existing_group_idx and existing_group_idx["ix_groups_code"].get("unique"):
        op.drop_index("ix_groups_code", table_name="groups")
        op.create_index("ix_groups_code", "groups", ["code"], unique=False)

    # 6. Enforce workspace-scoped constraints & composite FKs on `group_memberships`
    #    BEFORE retiring global `uq_user_single_active_group`.
    op.alter_column("group_memberships", "workspace_id", existing_type=sa.String(length=100), nullable=False)
    op.create_index("ix_group_memberships_workspace_id", "group_memberships", ["workspace_id"])
    op.create_index("ix_group_memberships_status", "group_memberships", ["status"])
    op.create_index("ix_group_memberships_group_status", "group_memberships", ["group_id", "status"])
    op.create_foreign_key(
        "fk_gm_workspace_group",
        "group_memberships",
        "groups",
        ["workspace_id", "group_id"],
        ["workspace_id", "id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_gm_workspace_membership",
        "group_memberships",
        "workspace_memberships",
        ["workspace_id", "user_id"],
        ["workspace_id", "user_id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "uq_gm_active_user_per_workspace",
        "group_memberships",
        ["workspace_id", "user_id"],
        unique=True,
        postgresql_where=text("status = 'ACTIVE'"),
        sqlite_where=text("status = 'ACTIVE'"),
    )

    # 7. Retire old global `uq_user_single_active_group` constraint & unique `ix_group_memberships_user_id`
    #    ONLY NOW that replacement workspace-scoped constraints are established.
    gm_uniques = {uc["name"] for uc in sa.inspect(conn).get_unique_constraints("group_memberships")}
    if "uq_user_single_active_group" in gm_uniques:
        op.drop_constraint("uq_user_single_active_group", "group_memberships", type_="unique")

    gm_indexes = {idx["name"]: idx for idx in sa.inspect(conn).get_indexes("group_memberships")}
    if "ix_group_memberships_user_id" in gm_indexes and gm_indexes["ix_group_memberships_user_id"].get("unique"):
        op.drop_index("ix_group_memberships_user_id", table_name="group_memberships")
        op.create_index("ix_group_memberships_user_id", "group_memberships", ["user_id"], unique=False)

    # 8. Now clone legacy multi-workspace groups & memberships into secondary workspaces
    clone_secondary_workspace_groups(conn, pending_clones)


def downgrade() -> None:
    conn = op.get_bind()

    # 1. Consolidate cloned secondary groups back to their legacy group_id where created during Stage 3 upgrade
    clones = conn.execute(
        text("SELECT legacy_group_id, workspace_id, cloned_group_id FROM migration_stage3_group_clones ORDER BY id DESC")
    ).fetchall()
    for legacy_gid, ws_id, cloned_gid in clones:
        conn.execute(
            text("UPDATE projects SET group_id = :lgid WHERE workspace_id = :ws_id AND group_id = :cgid"),
            {"lgid": legacy_gid, "ws_id": ws_id, "cgid": cloned_gid},
        )
        conn.execute(
            text("UPDATE workspace_groups SET group_id = :lgid WHERE workspace_id = :ws_id AND group_id = :cgid"),
            {"lgid": legacy_gid, "ws_id": ws_id, "cgid": cloned_gid},
        )
        conn.execute(text("DELETE FROM group_memberships WHERE group_id = :cgid"), {"cgid": cloned_gid})
        conn.execute(text("DELETE FROM group_announcements WHERE group_id = :cgid"), {"cgid": cloned_gid})
        conn.execute(text("DELETE FROM groups WHERE id = :cgid"), {"cgid": cloned_gid})

    # 2. Snapshot quarantined records before dropping audit tables, and deduplicate user_id for global constraint
    orphans = conn.execute(
        text("SELECT legacy_group_id, name, code, created_by, is_deleted, quarantined_at FROM migration_stage3_orphan_groups")
    ).fetchall()
    quarantined_mems = conn.execute(
        text("SELECT legacy_membership_id, legacy_group_id, user_id, joined_at FROM migration_stage3_quarantined_memberships")
    ).fetchall()

    dup_users = conn.execute(
        text("SELECT user_id, MIN(id) AS keep_id FROM group_memberships GROUP BY user_id HAVING COUNT(*) > 1")
    ).fetchall()
    for uid, keep_id in dup_users:
        conn.execute(
            text("DELETE FROM group_memberships WHERE user_id = :uid AND id != :keep_id"),
            {"uid": uid, "keep_id": keep_id},
        )

    # 3. Drop Stage 3 constraints & indexes on group_memberships
    op.drop_index("uq_gm_active_user_per_workspace", table_name="group_memberships")
    op.drop_constraint("fk_gm_workspace_membership", "group_memberships", type_="foreignkey")
    op.drop_constraint("fk_gm_workspace_group", "group_memberships", type_="foreignkey")
    op.drop_index("ix_group_memberships_group_status", table_name="group_memberships")
    op.drop_index("ix_group_memberships_status", table_name="group_memberships")
    op.drop_index("ix_group_memberships_workspace_id", table_name="group_memberships")

    # Restore old global unique constraint & unique index on group_memberships.user_id
    op.drop_index("ix_group_memberships_user_id", table_name="group_memberships")
    op.create_index("ix_group_memberships_user_id", "group_memberships", ["user_id"], unique=True)
    op.create_unique_constraint("uq_user_single_active_group", "group_memberships", ["user_id"])

    op.drop_column("group_memberships", "left_at")
    op.drop_column("group_memberships", "status")
    op.drop_column("group_memberships", "workspace_id")

    # 4. Drop Stage 3 constraints & column on groups
    op.drop_index("ix_groups_code", table_name="groups")
    op.create_index("ix_groups_code", "groups", ["code"], unique=True)
    op.drop_constraint("uq_group_workspace_id", "groups", type_="unique")
    op.drop_constraint("uq_group_workspace_code", "groups", type_="unique")
    op.drop_index("ix_groups_workspace_id", table_name="groups")
    op.drop_column("groups", "workspace_id")

    # 5. Restore quarantined orphan groups and non-conflicting legacy memberships now that global schema is back
    for lgid, name, code, created_by, is_deleted, qat in orphans:
        exists = conn.execute(text("SELECT id FROM groups WHERE id = :id"), {"id": lgid}).fetchone()
        code_taken = conn.execute(text("SELECT id FROM groups WHERE code = :code"), {"code": code}).fetchone()
        if not exists and not code_taken:
            conn.execute(
                text(
                    "INSERT INTO groups (id, name, code, created_by, is_deleted, created_at) "
                    "VALUES (:id, :name, :code, :created_by, :is_deleted, :qat)"
                ),
                {"id": lgid, "name": name, "code": code, "created_by": created_by, "is_deleted": is_deleted, "qat": qat},
            )
    for _lmid, lgid, uid, joined_at in quarantined_mems:
        grp_exists = conn.execute(text("SELECT id FROM groups WHERE id = :id"), {"id": lgid}).fetchone()
        mem_exists = conn.execute(text("SELECT id FROM group_memberships WHERE user_id = :uid"), {"uid": uid}).fetchone()
        if grp_exists and not mem_exists:
            conn.execute(
                text("INSERT INTO group_memberships (group_id, user_id, joined_at) VALUES (:gid, :uid, :jat)"),
                {"gid": lgid, "uid": uid, "jat": joined_at},
            )

    # 6. Drop Stage 3 migration audit tables & workspace_memberships
    op.drop_table("migration_stage3_group_clones")
    op.drop_table("migration_stage3_quarantined_memberships")
    op.drop_table("migration_stage3_orphan_groups")

    op.drop_index("ix_workspace_memberships_user_status", table_name="workspace_memberships")
    op.drop_index("ix_workspace_memberships_user_id", table_name="workspace_memberships")
    op.drop_index("ix_workspace_memberships_workspace_id", table_name="workspace_memberships")
    op.drop_table("workspace_memberships")
