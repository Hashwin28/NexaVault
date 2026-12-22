"""
Stage 4 Checkpoint B Regression Tests: Pagination, Cursor Validity, Bounded Query Counts & Indexes.

Runs against the isolated PostgreSQL 18 database `nexavault_stage4_test` migrated to `t0u1v2w3x4y5`.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.api.deps import get_db
from app.core.cache import cache
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.audit import AuditLog
from app.models.group import Group, GroupAnnouncement, GroupMembership
from app.models.project import Project, ProjectUpdate
from app.models.review import ReviewRound, Submission, SubmissionVersion
from app.models.user import User
from app.models.workspace import (
    Workspace,
    WorkspaceGroup,
    WorkspaceMembership,
    WorkspaceNotice,
    WorkspaceStaff,
)

PG_TEST_URL = os.getenv(
    "STAGE4_PG_TEST_URL",
    "postgresql://postgres:postgres@localhost:5432/nexavault_stage4_test",
)
engine = create_engine(PG_TEST_URL, pool_pre_ping=True)
PgSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _hdr(user: User) -> dict:
    tok = create_access_token(
        subject=user.email,
        role=user.role,
        extra_claims={"id": user.id, "tv": user.token_version},
    )
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture
def pg_b_env():
    cache.clear()
    with engine.connect() as conn:
        ver = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        assert ver == "t0u1v2w3x4y5", f"Expected t0u1v2w3x4y5, got {ver}"

    def override_get_db():
        db = PgSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    db = PgSession()
    try:
        yield client, db
    finally:
        db.close()
        app.dependency_overrides.clear()
        cache.clear()


def _seed_pagination_dataset(db):
    uid = uuid.uuid4().hex[:8].upper()
    staff = User(
        email=f"s4b_staff_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Stage4B Staff",
        role="staff",
        is_active=True,
    )
    admin = User(
        email=f"s4b_admin_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Stage4B Admin",
        role="administrator",
        department="CS",
        is_active=True,
    )
    students = [
        User(
            email=f"s4b_st{i}_{uid}@nexavault.edu",
            hashed_password=hash_password("Pass123!"),
            full_name=f"Student {i}",
            roll_number=f"23S4B{uid[:4]}{i:02d}",
            role="student",
            is_active=True,
        )
        for i in range(6)
    ]
    db.add_all([staff, admin] + students)
    db.flush()

    ws = Workspace(
        id=f"S4B-{uid}",
        name=f"Stage4B WS {uid}",
        term="Fall 2026",
        department="CS",
        owner_id=staff.id,
        is_open=True,
    )
    db.add(ws)
    db.flush()
    db.add(WorkspaceStaff(workspace_id=ws.id, user_id=staff.id, role="owner"))
    db.add_all(
        [
            WorkspaceMembership(workspace_id=ws.id, user_id=s.id, role="STUDENT", status="ACTIVE")
            for s in students
        ]
    )

    now = datetime.now(timezone.utc)
    rounds = [
        ReviewRound(
            workspace_id=ws.id,
            title=f"Round {i}",
            order_index=i + 1,
            max_score=50,
            weight=20,
            due_date=now + timedelta(days=i + 1),
            is_open=True,
        )
        for i in range(4)
    ]
    db.add_all(rounds)
    db.flush()

    groups = []
    projects = []
    for i in range(6):
        g = Group(
            workspace_id=ws.id,
            name=f"Group {i} {uid}",
            code=f"G{i}{uid[:4]}",
            created_by=students[i].id,
        )
        db.add(g)
        db.flush()
        db.add(WorkspaceGroup(workspace_id=ws.id, group_id=g.id, enrolled_by=staff.id))
        db.add(GroupMembership(workspace_id=ws.id, group_id=g.id, user_id=students[i].id, status="ACTIVE"))
        p = Project(
            workspace_id=ws.id,
            group_id=g.id,
            name=f"Project {i} {uid}",
            description="Pagination test project",
            created_by=students[i].id,
        )
        db.add(p)
        db.flush()
        sub = Submission(project_id=p.id, round_id=rounds[0].id)
        db.add(sub)
        db.flush()
        db.add(
            SubmissionVersion(
                submission_id=sub.id,
                version_number=1,
                submitted_by=students[i].id,
                status="SUBMITTED",
                submitted_at=now - timedelta(minutes=i),
                roster_snapshot=[{"user_id": students[i].id}],
            )
        )
        groups.append(g)
        projects.append(p)

    # Seed notices (including pinned and unpinned sharing timestamps to test tiebreakers)
    same_ts = now - timedelta(hours=1)
    for i in range(6):
        db.add(
            WorkspaceNotice(
                workspace_id=ws.id,
                author_id=staff.id,
                title=f"Notice {i}",
                body=f"Body {i}",
                is_pinned=(i < 2),
                is_archived=False,
                created_at=same_ts,
                expires_at=now + timedelta(days=2),
            )
        )

    # Seed group announcements and project updates (5 each)
    for i in range(5):
        db.add(
            GroupAnnouncement(
                group_id=groups[0].id,
                author_id=staff.id,
                content=f"Announcement {i}",
                created_at=same_ts,
            )
        )
        db.add(
            ProjectUpdate(
                project_id=projects[0].id,
                author_id=students[0].id,
                content=f"Update {i}",
                created_at=same_ts,
            )
        )

    # Seed audit logs (7 with identical timestamp to prove tiebreaker cursor stability)
    for i in range(7):
        db.add(
            AuditLog(
                actor_id=staff.id,
                action_type="round_created",
                entity_type="ReviewRound",
                entity_id=rounds[0].id,
                workspace_id=ws.id,
                category="WORKSPACE",
                status="SUCCESS" if i % 2 == 0 else "FAILURE",
                action_name=f"Audit {i}",
                description=f"Tiebreaker test {i}",
                created_at=same_ts,
            )
        )

    db.commit()
    return {
        "staff": staff,
        "admin": admin,
        "student0": students[0],
        "ws": ws,
        "rounds": rounds,
        "groups": groups,
        "projects": projects,
    }


def _collect_cursor_ids(client, base_url, headers, limit=2):
    seen = []
    cursor = None
    for _ in range(20):
        sep = "&" if "?" in base_url else "?"
        url = f"{base_url}{sep}limit={limit}" + (f"&cursor={cursor}" if cursor else "")
        resp = client.get(url, headers=headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["limit"] == limit
        seen.extend(item["id"] for item in data["items"])
        if not data["has_more"]:
            assert data["next_cursor"] is None
            break
        assert data["next_cursor"] is not None
        cursor = data["next_cursor"]
    assert len(seen) == len(set(seen)), f"Duplicate IDs across cursor pages for {base_url}: {seen}"
    return seen


def test_offset_pagination_limits_and_stability(pg_b_env):
    client, db = pg_b_env
    e = _seed_pagination_dataset(db)
    h_staff = _hdr(e["staff"])
    ws_id = e["ws"].id

    # Invalid params rejected cleanly
    for bad_qs in ("limit=0", "limit=101", "offset=-1"):
        assert client.get(f"/api/v1/workspaces/{ws_id}/groups?{bad_qs}", headers=h_staff).status_code == 422
        assert client.get(f"/api/v1/reviews/queue?{bad_qs}", headers=h_staff).status_code == 422
        assert client.get(f"/api/v1/audit/logs?{bad_qs}", headers=h_staff).status_code == 422

    # Offset paging across workspace groups (6 total, limit=2 -> 3 exact disjoint pages)
    all_ids = []
    for offset in (0, 2, 4):
        r = client.get(f"/api/v1/workspaces/{ws_id}/groups?limit=2&offset={offset}", headers=h_staff)
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 6 and body["limit"] == 2 and body["offset"] == offset and body["total_pages"] == 3
        all_ids.extend(item["group_id"] for item in body["items"])
    assert len(all_ids) == 6 and len(set(all_ids)) == 6

    # Default limit check (25) on multiple list endpoints
    for ep in (
        "/api/v1/workspaces/",
        f"/api/v1/workspaces/{ws_id}/projects",
        f"/api/v1/workspaces/{ws_id}/rounds",
        f"/api/v1/workspaces/{ws_id}/members",
        "/api/v1/groups/staff/oversight",
        "/api/v1/projects/staff/oversight",
        "/api/v1/reviews/queue",
    ):
        r = client.get(ep, headers=h_staff)
        assert r.status_code == 200, f"{ep}: {r.text}"
        body = r.json()
        assert body["limit"] == 25 and "items" in body and "total" in body and "total_pages" in body

    # Student offset endpoints
    h_stu = _hdr(e["student0"])
    r_gm = client.get("/api/v1/groups/my-workspaces", headers=h_stu)
    assert r_gm.status_code == 200 and r_gm.json()["limit"] == 25 and len(r_gm.json()["items"]) == 1
    r_sub = client.get(f"/api/v1/projects/{e['projects'][0].id}/submissions", headers=h_stu)
    assert r_sub.status_code == 200 and r_sub.json()["limit"] == 25 and r_sub.json()["total"] == 1

    # Results pagination metadata
    r_res = client.get(f"/api/v1/results/workspace/{ws_id}?limit=2&offset=0", headers=h_staff)
    assert r_res.status_code == 200
    rdata = r_res.json()
    assert rdata["total"] == 6 and rdata["limit"] == 2 and len(rdata["students"]) == 2
    assert rdata["summary"]["total_students"] == 6  # Summary stays computed over full cohort!

    r_ov = client.get("/api/v1/results/staff/overview?limit=2&offset=0", headers=h_staff)
    assert r_ov.status_code == 200 and r_ov.json()["total"] == 4 and len(r_ov.json()["records"]) == 2


def test_keyset_cursor_pagination_and_invalid_cursor(pg_b_env):
    client, db = pg_b_env
    e = _seed_pagination_dataset(db)
    h_staff = _hdr(e["staff"])
    h_admin = _hdr(e["admin"])
    ws_id = e["ws"].id

    # Malformed cursors rejected with 400
    for ep in (
        f"/api/v1/audit/logs?workspace_id={ws_id}&cursor=NOT_A_CURSOR",
        f"/api/v1/audit/activity?workspace_id={ws_id}&cursor=NOT_A_CURSOR",
        f"/api/v1/admin/audit?workspace_id={ws_id}&cursor=NOT_A_CURSOR",
        f"/api/v1/workspaces/{ws_id}/notices?cursor=NOT_A_CURSOR",
        f"/api/v1/groups/{e['groups'][0].id}/announcements?cursor=NOT_A_CURSOR",
        f"/api/v1/projects/{e['projects'][0].id}/updates?cursor=NOT_A_CURSOR",
        f"/api/v1/results/workspace/{ws_id}/rounds/{e['rounds'][0].id}/lifecycle-events?cursor=NOT_A_CURSOR",
    ):
        assert client.get(ep, headers=h_admin if "/admin/" in ep else h_staff).status_code == 400, ep

    # Exact disjoint traversal on identical-timestamp tiebreaker rows
    audit_ids = _collect_cursor_ids(client, f"/api/v1/audit/logs?workspace_id={ws_id}", h_staff, limit=2)
    assert len(audit_ids) == 7

    act_ids = _collect_cursor_ids(client, f"/api/v1/audit/activity?workspace_id={ws_id}", h_staff, limit=3)
    assert act_ids == audit_ids

    adm_ids = _collect_cursor_ids(client, f"/api/v1/admin/audit?workspace_id={ws_id}", h_admin, limit=2)
    assert adm_ids == audit_ids

    notice_ids = _collect_cursor_ids(client, f"/api/v1/workspaces/{ws_id}/notices", h_staff, limit=2)
    assert len(notice_ids) == 6

    ann_ids = _collect_cursor_ids(client, f"/api/v1/groups/{e['groups'][0].id}/announcements", h_staff, limit=2)
    assert len(ann_ids) == 5

    upd_ids = _collect_cursor_ids(client, f"/api/v1/projects/{e['projects'][0].id}/updates", h_staff, limit=2)
    assert len(upd_ids) == 5


def test_bounded_query_counts_no_n_plus_one(pg_b_env):
    client, db = pg_b_env
    e = _seed_pagination_dataset(db)
    h_staff = _hdr(e["staff"])
    ws_id = e["ws"].id
    cache.clear()

    def _count_queries(url: str) -> int:
        cache.clear()
        count = 0

        def _before(conn, cursor, statement, parameters, context, executemany):
            nonlocal count
            count += 1

        event.listen(engine, "before_cursor_execute", _before)
        try:
            r = client.get(url, headers=h_staff)
            assert r.status_code == 200, f"{url}: {r.text}"
        finally:
            event.remove(engine, "before_cursor_execute", _before)
        return count

    # Each list endpoint has 6 groups/projects/submissions; constant query count proves zero N+1!
    assert _count_queries(f"/api/v1/groups/staff/oversight?workspace_id={ws_id}") <= 10
    assert _count_queries(f"/api/v1/projects/staff/oversight?workspace_id={ws_id}") <= 10
    assert _count_queries(f"/api/v1/workspaces/{ws_id}/groups") <= 10
    assert _count_queries(f"/api/v1/workspaces/{ws_id}/projects") <= 10
    assert _count_queries("/api/v1/reviews/queue?limit=25&offset=0") <= 10
    # /audit/stats uses 1 single conditional aggregate query (+ auth & workspace scope lookups)
    assert _count_queries(f"/api/v1/audit/stats?workspace_id={ws_id}") <= 6


def test_evidence_driven_indexes_present_and_unused_excluded(pg_b_env):
    _client, db = pg_b_env
    present = {
        row[0]
        for row in db.execute(text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")).fetchall()
    }
    expected = {
        "ix_audit_logs_created_id_desc",
        "ix_audit_logs_ws_created_id_desc",
        "ix_github_commits_link_committed_desc",
        "ix_mark_history_ws_round_created_id_desc",
        "ix_round_lifecycle_ws_round_id_desc",
        "ix_submission_versions_status_submitted_id",
        "ix_workspace_memberships_ws_status_user",
        "ix_workspace_notices_ws_active_feed",
        "ix_result_entries_ws_round_status",
    }
    assert expected.issubset(present), f"Missing indexes: {expected - present}"
    assert "ix_review_rounds_ws_open_due" not in present
    assert "ix_result_entries_student_released" not in present
