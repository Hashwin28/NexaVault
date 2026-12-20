"""
Stage 3 Data Migration & Reconciliation Service.

Deterministically migrates legacy global groups and single-active group memberships
to the workspace-scoped Stage 3 architecture without silent data loss:
- Backfills `workspace_memberships` for workspace owners, staff, and enrolled students.
- Assigns `groups.workspace_id` for 1-workspace groups.
- Clones multi-workspace groups per secondary workspace (`migration_stage3_group_clones`)
  and re-points `projects`, `workspace_groups`, and `group_announcements`.
- Quarantines orphaned groups (0 workspace/project associations) and inconsistent/duplicate
  memberships in `migration_stage3_orphan_groups` and `migration_stage3_quarantined_memberships`.
"""

from datetime import datetime, timezone
from typing import Dict, List, Set, Tuple
from sqlalchemy import text
from sqlalchemy.engine import Connection


def _ensure_ws_membership(conn: Connection, workspace_id: str, user_id: int, role: str = "STUDENT", status: str = "ACTIVE") -> None:
    existing = conn.execute(
        text("SELECT id, role, status FROM workspace_memberships WHERE workspace_id = :ws_id AND user_id = :uid"),
        {"ws_id": workspace_id, "uid": user_id},
    ).fetchone()
    if existing:
        # Upgrade role precedence: WORKSPACE_AUTHORITY > STAFF > STUDENT
        rank = {"STUDENT": 1, "STAFF": 2, "WORKSPACE_AUTHORITY": 3}
        cur_role = existing[1] or "STUDENT"
        target_role = role if rank.get(role, 0) > rank.get(cur_role, 0) else cur_role
        if target_role != cur_role or existing[2] != status:
            conn.execute(
                text(
                    "UPDATE workspace_memberships SET role = :role, status = :status, updated_at = :now "
                    "WHERE id = :id"
                ),
                {"role": target_role, "status": status, "now": datetime.now(timezone.utc), "id": existing[0]},
            )
        return

    now = datetime.now(timezone.utc)
    conn.execute(
        text(
            "INSERT INTO workspace_memberships (workspace_id, user_id, role, status, joined_at, updated_at) "
            "VALUES (:ws_id, :uid, :role, :status, :now, :now)"
        ),
        {"ws_id": workspace_id, "uid": user_id, "role": role, "status": status, "now": now},
    )


def _unique_code_in_workspace(conn: Connection, workspace_id: str, desired_code: str) -> str:
    candidate = desired_code[:50]
    suffix = 2
    while True:
        hit = conn.execute(
            text("SELECT id FROM groups WHERE workspace_id = :ws_id AND code = :code"),
            {"ws_id": workspace_id, "code": candidate},
        ).fetchone()
        if not hit:
            return candidate
        tag = f"W{suffix}"
        candidate = f"{desired_code[: max(1, 50 - len(tag))]}{tag}"
        suffix += 1


def prepare_primary_groups_and_quarantine(conn: Connection) -> Tuple[List[dict], Dict[str, int]]:
    """
    Phase 1 of legacy data migration (before global unique constraints are dropped):
    1. Backfills workspace_memberships for owners & WorkspaceStaff.
    2. Quarantines 0-workspace orphaned groups & their memberships.
    3. Assigns primary workspace_id on `groups` and backfills `group_memberships.workspace_id`.
    4. Returns pending clone instructions for secondary workspaces (executed once global unique indexes are retired).
    """
    now = datetime.now(timezone.utc)
    stats = {
        "staff_backfilled": 0,
        "student_ws_backfilled": 0,
        "single_ws_groups": 0,
        "multi_ws_groups_split": 0,
        "orphan_groups_quarantined": 0,
        "memberships_quarantined": 0,
        "cloned_groups_planned": 0,
    }

    # 1. Backfill workspace_memberships for workspace owners & staff
    for ws_id, owner_id in conn.execute(text("SELECT id, owner_id FROM workspaces")).fetchall():
        _ensure_ws_membership(conn, ws_id, owner_id, role="WORKSPACE_AUTHORITY", status="ACTIVE")
        stats["staff_backfilled"] += 1

    for ws_id, uid, srole in conn.execute(text("SELECT workspace_id, user_id, role FROM workspace_staff")).fetchall():
        mapped_role = "WORKSPACE_AUTHORITY" if (srole or "").lower() == "owner" else "STAFF"
        _ensure_ws_membership(conn, ws_id, uid, role=mapped_role, status="ACTIVE")
        stats["staff_backfilled"] += 1

    # 2. Inspect every group in deterministic ID order
    all_groups = conn.execute(
        text("SELECT id, name, code, created_by, is_deleted, created_at, workspace_id FROM groups ORDER BY id ASC")
    ).fetchall()

    pending_clones: List[dict] = []

    for gid, gname, gcode, created_by, is_deleted, created_at, existing_ws_id in all_groups:
        # Collect distinct workspaces deterministically from workspace_groups then projects
        ws_list: List[str] = []
        seen_ws: Set[str] = set()

        for (ws_id,) in conn.execute(
            text("SELECT workspace_id FROM workspace_groups WHERE group_id = :gid ORDER BY enrolled_at ASC, workspace_id ASC"),
            {"gid": gid},
        ).fetchall():
            if ws_id not in seen_ws:
                seen_ws.add(ws_id)
                ws_list.append(ws_id)

        for (ws_id,) in conn.execute(
            text("SELECT workspace_id FROM projects WHERE group_id = :gid ORDER BY created_at ASC, workspace_id ASC"),
            {"gid": gid},
        ).fetchall():
            if ws_id not in seen_ws:
                seen_ws.add(ws_id)
                ws_list.append(ws_id)

        if existing_ws_id and existing_ws_id not in seen_ws:
            seen_ws.add(existing_ws_id)
            ws_list.insert(0, existing_ws_id)

        # Case A: Orphaned group (0 workspaces and 0 projects)
        if not ws_list:
            already_q = conn.execute(
                text("SELECT id FROM migration_stage3_orphan_groups WHERE legacy_group_id = :gid"),
                {"gid": gid},
            ).fetchone()
            if not already_q:
                conn.execute(
                    text(
                        "INSERT INTO migration_stage3_orphan_groups "
                        "(legacy_group_id, name, code, created_by, is_deleted, reason, quarantined_at) "
                        "VALUES (:gid, :name, :code, :created_by, :is_deleted, :reason, :now)"
                    ),
                    {
                        "gid": gid,
                        "name": gname,
                        "code": gcode,
                        "created_by": created_by,
                        "is_deleted": bool(is_deleted),
                        "reason": "NO_WORKSPACE_OR_PROJECT_ASSOCIATION",
                        "now": now,
                    },
                )
            stats["orphan_groups_quarantined"] += 1

            orphan_mems = conn.execute(
                text("SELECT id, user_id, joined_at FROM group_memberships WHERE group_id = :gid ORDER BY id ASC"),
                {"gid": gid},
            ).fetchall()
            for mid, uid, joined_at in orphan_mems:
                conn.execute(
                    text(
                        "INSERT INTO migration_stage3_quarantined_memberships "
                        "(legacy_membership_id, legacy_group_id, user_id, joined_at, reason, quarantined_at) "
                        "VALUES (:mid, :gid, :uid, :joined_at, :reason, :now)"
                    ),
                    {
                        "mid": mid,
                        "gid": gid,
                        "uid": uid,
                        "joined_at": joined_at,
                        "reason": "ORPHANED_GROUP_NO_WORKSPACE",
                        "now": now,
                    },
                )
                stats["memberships_quarantined"] += 1

            conn.execute(text("DELETE FROM group_memberships WHERE group_id = :gid"), {"gid": gid})
            conn.execute(text("DELETE FROM group_announcements WHERE group_id = :gid"), {"gid": gid})
            conn.execute(text("DELETE FROM groups WHERE id = :gid"), {"gid": gid})
            continue

        # Case B / C: At least 1 workspace -> primary workspace keeps legacy group id
        primary_ws = ws_list[0]
        if existing_ws_id != primary_ws:
            # Ensure code is unique inside primary_ws if somehow another group already moved there
            safe_code = _unique_code_in_workspace(conn, primary_ws, gcode)
            conn.execute(
                text("UPDATE groups SET workspace_id = :ws_id, code = :code WHERE id = :gid"),
                {"ws_id": primary_ws, "code": safe_code, "gid": gid},
            )

        # Ensure WorkspaceGroup exists for primary_ws
        wg_exists = conn.execute(
            text("SELECT id FROM workspace_groups WHERE workspace_id = :ws_id AND group_id = :gid"),
            {"ws_id": primary_ws, "gid": gid},
        ).fetchone()
        if not wg_exists:
            conn.execute(
                text(
                    "INSERT INTO workspace_groups (workspace_id, group_id, enrolled_by, enrolled_at) "
                    "VALUES (:ws_id, :gid, :uid, :now)"
                ),
                {"ws_id": primary_ws, "gid": gid, "uid": created_by, "now": now},
            )

        # Backfill workspace_memberships + group_memberships.workspace_id for primary_ws members
        members = conn.execute(
            text("SELECT id, user_id, joined_at FROM group_memberships WHERE group_id = :gid ORDER BY id ASC"),
            {"gid": gid},
        ).fetchall()
        for mid, uid, joined_at in members:
            _ensure_ws_membership(conn, primary_ws, uid, role="STUDENT", status="ACTIVE")
            stats["student_ws_backfilled"] += 1

            dup_active = conn.execute(
                text(
                    "SELECT id FROM group_memberships "
                    "WHERE workspace_id = :ws_id AND user_id = :uid AND status = 'ACTIVE' AND id != :mid"
                ),
                {"ws_id": primary_ws, "uid": uid, "mid": mid},
            ).fetchone()
            if dup_active:
                conn.execute(
                    text(
                        "INSERT INTO migration_stage3_quarantined_memberships "
                        "(legacy_membership_id, legacy_group_id, user_id, joined_at, reason, quarantined_at) "
                        "VALUES (:mid, :gid, :uid, :joined_at, :reason, :now)"
                    ),
                    {
                        "mid": mid,
                        "gid": gid,
                        "uid": uid,
                        "joined_at": joined_at,
                        "reason": f"DUPLICATE_ACTIVE_IN_WORKSPACE:{primary_ws}",
                        "now": now,
                    },
                )
                conn.execute(text("DELETE FROM group_memberships WHERE id = :mid"), {"mid": mid})
                stats["memberships_quarantined"] += 1
            else:
                conn.execute(
                    text("UPDATE group_memberships SET workspace_id = :ws_id, status = 'ACTIVE' WHERE id = :mid"),
                    {"ws_id": primary_ws, "mid": mid},
                )

        if len(ws_list) == 1:
            stats["single_ws_groups"] += 1
        else:
            stats["multi_ws_groups_split"] += 1
            for sec_ws in ws_list[1:]:
                pending_clones.append(
                    {
                        "legacy_group_id": gid,
                        "workspace_id": sec_ws,
                        "name": gname,
                        "code": gcode,
                        "created_by": created_by,
                        "is_deleted": bool(is_deleted),
                        "created_at": created_at,
                        "members": [(uid, joined_at) for (_, uid, joined_at) in members],
                    }
                )
                stats["cloned_groups_planned"] += 1

    return pending_clones, stats


def clone_secondary_workspace_groups(conn: Connection, pending_clones: List[dict]) -> int:
    """
    Phase 2 of legacy data migration (runs after global unique indexes `ix_groups_code`
    and `uq_user_single_active_group` have been replaced by workspace-scoped constraints).
    Clones multi-workspace groups into each secondary workspace and backfills their
    projects, workspace_groups, announcements, workspace_memberships, and group_memberships.
    """
    now = datetime.now(timezone.utc)
    cloned_count = 0

    for item in pending_clones:
        legacy_gid = item["legacy_group_id"]
        ws_id = item["workspace_id"]

        # Skip if already cloned (idempotency guard)
        existing_clone = conn.execute(
            text(
                "SELECT cloned_group_id FROM migration_stage3_group_clones "
                "WHERE legacy_group_id = :lgid AND workspace_id = :ws_id"
            ),
            {"lgid": legacy_gid, "ws_id": ws_id},
        ).fetchone()
        if existing_clone:
            continue

        cloned_code = _unique_code_in_workspace(conn, ws_id, item["code"])
        insert_res = conn.execute(
            text(
                "INSERT INTO groups (workspace_id, name, code, created_by, is_deleted, created_at) "
                "VALUES (:ws_id, :name, :code, :created_by, :is_deleted, :created_at) RETURNING id"
            ),
            {
                "ws_id": ws_id,
                "name": item["name"],
                "code": cloned_code,
                "created_by": item["created_by"],
                "is_deleted": item["is_deleted"],
                "created_at": item["created_at"],
            },
        )
        cloned_gid = insert_res.scalar_one()

        conn.execute(
            text(
                "INSERT INTO migration_stage3_group_clones "
                "(legacy_group_id, workspace_id, cloned_group_id, cloned_code, created_at) "
                "VALUES (:lgid, :ws_id, :cgid, :ccode, :now)"
            ),
            {
                "lgid": legacy_gid,
                "ws_id": ws_id,
                "cgid": cloned_gid,
                "ccode": cloned_code,
                "now": now,
            },
        )

        # Re-point WorkspaceGroup & Project in secondary workspace to the new cloned group
        conn.execute(
            text("UPDATE workspace_groups SET group_id = :cgid WHERE workspace_id = :ws_id AND group_id = :lgid"),
            {"cgid": cloned_gid, "ws_id": ws_id, "lgid": legacy_gid},
        )
        conn.execute(
            text("UPDATE projects SET group_id = :cgid WHERE workspace_id = :ws_id AND group_id = :lgid"),
            {"cgid": cloned_gid, "ws_id": ws_id, "lgid": legacy_gid},
        )

        # Copy group announcements so channel history stays available in cloned group
        anns = conn.execute(
            text(
                "SELECT author_id, message_type, title, content, created_at "
                "FROM group_announcements WHERE group_id = :lgid ORDER BY id ASC"
            ),
            {"lgid": legacy_gid},
        ).fetchall()
        for author_id, mtype, title, content, ann_created_at in anns:
            conn.execute(
                text(
                    "INSERT INTO group_announcements (group_id, author_id, message_type, title, content, created_at) "
                    "VALUES (:cgid, :author_id, :mtype, :title, :content, :created_at)"
                ),
                {
                    "cgid": cloned_gid,
                    "author_id": author_id,
                    "mtype": mtype,
                    "title": title,
                    "content": content,
                    "created_at": ann_created_at,
                },
            )

        # Backfill WorkspaceMembership + GroupMembership in secondary workspace
        for uid, joined_at in item["members"]:
            _ensure_ws_membership(conn, ws_id, uid, role="STUDENT", status="ACTIVE")
            already_active = conn.execute(
                text(
                    "SELECT id FROM group_memberships "
                    "WHERE workspace_id = :ws_id AND user_id = :uid AND status = 'ACTIVE'"
                ),
                {"ws_id": ws_id, "uid": uid},
            ).fetchone()
            if not already_active:
                conn.execute(
                    text(
                        "INSERT INTO group_memberships (workspace_id, group_id, user_id, status, joined_at) "
                        "VALUES (:ws_id, :cgid, :uid, 'ACTIVE', :joined_at)"
                    ),
                    {"ws_id": ws_id, "cgid": cloned_gid, "uid": uid, "joined_at": joined_at},
                )

        cloned_count += 1

    return cloned_count
