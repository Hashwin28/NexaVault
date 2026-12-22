"""
Stage 3 Regression & Integration Suite — Workspace-Scoped Group Membership Architecture.

Verifies:
1. Same student belonging to different groups across different workspaces simultaneously.
2. Same group code reused across workspaces, rejected within the same workspace.
3. Partial unique constraint preventing duplicate ACTIVE memberships per (workspace_id, user_id)
   while preserving INACTIVE/REMOVED membership history.
4. Composite foreign keys rejecting cross-workspace GroupMembership and missing WorkspaceMembership.
5. Independent WorkspaceMembership lifecycle (enroll before group, leave/remove cascade, suspension block).
6. Student multi-workspace group-wise Results view and per-workspace result detail attribution.
7. Legacy migration service: deterministic multi-workspace group cloning & orphan quarantine.
"""

from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from app.main import app
from app.db.base import Base
from app.api.deps import get_db
from app.core.cache import cache
from app.core.security import create_access_token, hash_password
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceStaff, WorkspaceGroup, WorkspaceMembership
from app.models.group import Group, GroupMembership
from app.models.project import Project
from app.models.review import ReviewRound, Submission, SubmissionVersion, Review, ResultEntry
from app.services.stage3_migration_service import (
    prepare_primary_groups_and_quarantine,
    clone_secondary_workspace_groups,
)


SQLALCHEMY_TEST_URL = "sqlite:///:memory:"
engine = create_engine(
    SQLALCHEMY_TEST_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@event.listens_for(engine, "connect")
def _enable_sqlite_fks(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture
def isolated_env():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    cache.clear()

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    db = TestingSessionLocal()
    try:
        yield client, db
    finally:
        db.close()
        app.dependency_overrides.clear()
        cache.clear()


def _mk_user(db, email: str, role: str = "student", full_name: str = "User", roll: str = None) -> User:
    u = User(
        email=email,
        hashed_password=hash_password("Pass1234!"),
        full_name=full_name,
        role=role,
        roll_number=roll,
        is_active=True,
    )
    db.add(u)
    db.flush()
    return u


def _hdr(user: User) -> dict:
    tok = create_access_token(
        subject=user.email,
        role=user.role,
        extra_claims={"id": user.id, "tv": user.token_version},
    )
    return {"Authorization": f"Bearer {tok}"}


def test_same_student_different_groups_across_workspaces(isolated_env):
    client, db = isolated_env
    staff = _mk_user(db, "staff_s3@nexavault.edu", role="staff", full_name="Prof Stage3")
    s1 = _mk_user(db, "s1_s3@nexavault.edu", role="student", full_name="Aarav S1", roll="23CS001")
    s2 = _mk_user(db, "s2_s3@nexavault.edu", role="student", full_name="Diya S2", roll="23CS002")
    s3 = _mk_user(db, "s3_s3@nexavault.edu", role="student", full_name="Rohan S3", roll="23CS003")

    ws1 = Workspace(id="WS3-SYS", name="Distributed Systems", term="Fall 2026", owner_id=staff.id, is_open=True)
    ws2 = Workspace(id="WS3-ML", name="Machine Learning", term="Fall 2026", owner_id=staff.id, is_open=True)
    db.add_all([ws1, ws2])
    db.flush()
    db.add_all([
        WorkspaceStaff(workspace_id=ws1.id, user_id=staff.id, role="owner"),
        WorkspaceStaff(workspace_id=ws2.id, user_id=staff.id, role="owner"),
    ])
    db.commit()

    # S1 creates Group Alpha in WS1 with code TEAM01
    r_g1 = client.post(
        "/api/v1/groups/",
        json={"workspace_id": ws1.id, "name": "Team Alpha", "code": "TEAM01"},
        headers=_hdr(s1),
    )
    assert r_g1.status_code == 201, r_g1.text
    g1_id = r_g1.json()["id"]
    assert r_g1.json()["workspace_id"] == ws1.id

    # S2 joins Team Alpha in WS1
    assert client.post(
        "/api/v1/groups/join",
        json={"code": "TEAM01", "workspace_id": ws1.id},
        headers=_hdr(s2),
    ).status_code == 200

    # Simultaneously, S1 creates Group Beta in WS2 reusing code TEAM01 (scoped unique per workspace!)
    r_g2 = client.post(
        "/api/v1/groups/",
        json={"workspace_id": ws2.id, "name": "Team Beta", "code": "TEAM01"},
        headers=_hdr(s1),
    )
    assert r_g2.status_code == 201, r_g2.text
    g2_id = r_g2.json()["id"]
    assert g2_id != g1_id
    assert r_g2.json()["workspace_id"] == ws2.id

    # Ambiguous join without workspace_id fails cleanly with 400
    ambig = client.post("/api/v1/groups/join", json={"code": "TEAM01"}, headers=_hdr(s3))
    assert ambig.status_code == 400

    # Explicit workspace_id disambiguates join into WS2 Group Beta
    r_join2 = client.post(
        "/api/v1/groups/join",
        json={"code": "TEAM01", "workspace_id": ws2.id},
        headers=_hdr(s3),
    )
    assert r_join2.status_code == 200
    assert r_join2.json()["id"] == g2_id

    # S1 sees both active groups across workspaces
    r_my_ws_groups = client.get("/api/v1/groups/my-workspaces", headers=_hdr(s1))
    assert r_my_ws_groups.status_code == 200
    assert {g["id"] for g in r_my_ws_groups.json()["items"]} == {g1_id, g2_id}

    # S1 switches workspace filter on /groups/me
    assert client.get(f"/api/v1/groups/me?workspace_id={ws1.id}", headers=_hdr(s1)).json()["id"] == g1_id
    assert client.get(f"/api/v1/groups/me?workspace_id={ws2.id}", headers=_hdr(s1)).json()["id"] == g2_id

    # S1 creates independent projects in WS1 (for Group Alpha) and WS2 (for Group Beta)
    abstract = " ".join(["research"] * 320)
    p1 = client.post(
        "/api/v1/projects/",
        json={"workspace_id": ws1.id, "name": "Sys Project", "abstract": abstract},
        headers=_hdr(s1),
    )
    p2 = client.post(
        "/api/v1/projects/",
        json={"workspace_id": ws2.id, "name": "ML Project", "abstract": abstract},
        headers=_hdr(s1),
    )
    assert p1.status_code == 201, p1.text
    assert p2.status_code == 201, p2.text
    p1_id, p2_id = p1.json()["id"], p2.json()["id"]

    # Cross-workspace isolation: S2 (in WS1 Group Alpha only) cannot access WS2 ML Project;
    # S3 (in WS2 Group Beta only) cannot access WS1 Sys Project
    assert client.get(f"/api/v1/projects/{p1_id}", headers=_hdr(s2)).status_code == 200
    assert client.get(f"/api/v1/projects/{p2_id}", headers=_hdr(s2)).status_code == 404
    assert client.get(f"/api/v1/projects/{p2_id}", headers=_hdr(s3)).status_code == 200
    assert client.get(f"/api/v1/projects/{p1_id}", headers=_hdr(s3)).status_code == 404

    # /workspaces/ reflects per-workspace group metadata accurately for S1
    ws_list = client.get("/api/v1/workspaces/", headers=_hdr(s1))
    assert ws_list.status_code == 200
    by_id = {w["id"]: w for w in ws_list.json()["items"]}
    assert by_id[ws1.id]["group_id"] == g1_id
    assert by_id[ws1.id]["group_name"] == "Team Alpha"
    assert by_id[ws2.id]["group_id"] == g2_id
    assert by_id[ws2.id]["group_name"] == "Team Beta"


def test_duplicate_active_membership_and_code_in_same_workspace_rejected(isolated_env):
    client, db = isolated_env
    staff = _mk_user(db, "staff_dup@nexavault.edu", role="staff")
    s1 = _mk_user(db, "s1_dup@nexavault.edu", role="student")
    s2 = _mk_user(db, "s2_dup@nexavault.edu", role="student")
    ws = Workspace(id="WS3-DUP", name="Dup Guard", term="Fall 2026", owner_id=staff.id, is_open=True)
    db.add(ws)
    db.commit()

    # S1 creates Group 1
    r1 = client.post(
        "/api/v1/groups/",
        json={"workspace_id": ws.id, "name": "G1", "code": "CODE99"},
        headers=_hdr(s1),
    )
    assert r1.status_code == 201
    g1_id = r1.json()["id"]

    # Duplicate code inside SAME workspace rejected
    r_dup_code = client.post(
        "/api/v1/groups/",
        json={"workspace_id": ws.id, "name": "G2", "code": "CODE99"},
        headers=_hdr(s2),
    )
    assert r_dup_code.status_code == 400

    # S2 creates Group 2 successfully with different code
    r2 = client.post(
        "/api/v1/groups/",
        json={"workspace_id": ws.id, "name": "G2", "code": "CODE88"},
        headers=_hdr(s2),
    )
    assert r2.status_code == 201
    g2_id = r2.json()["id"]

    # S1 cannot join Group 2 while still active in Group 1 in the same workspace
    assert client.post(
        "/api/v1/groups/join",
        json={"code": "CODE88", "workspace_id": ws.id},
        headers=_hdr(s1),
    ).status_code == 400

    # Direct DB partial unique constraint rejects duplicate ACTIVE GroupMembership in same workspace
    with pytest.raises(IntegrityError):
        db.add(GroupMembership(workspace_id=ws.id, group_id=g2_id, user_id=s1.id, status="ACTIVE"))
        db.commit()
    db.rollback()

    # Leaving Group 1 transitions row to INACTIVE (retained for history) and lets S1 join Group 2
    r_leave = client.post(f"/api/v1/groups/{g1_id}/leave", headers=_hdr(s1))
    assert r_leave.status_code == 200

    hist_row = (
        db.query(GroupMembership)
        .filter(GroupMembership.workspace_id == ws.id, GroupMembership.group_id == g1_id, GroupMembership.user_id == s1.id)
        .first()
    )
    assert hist_row is not None
    assert hist_row.status == "INACTIVE"
    assert hist_row.left_at is not None

    assert client.post(
        "/api/v1/groups/join",
        json={"code": "CODE88", "workspace_id": ws.id},
        headers=_hdr(s1),
    ).status_code == 200


def test_cross_workspace_foreign_key_rejection(isolated_env):
    client, db = isolated_env
    staff = _mk_user(db, "staff_fk@nexavault.edu", role="staff")
    s1 = _mk_user(db, "s1_fk@nexavault.edu", role="student")
    ws1 = Workspace(id="WS3-FK1", name="WS FK 1", term="Fall 2026", owner_id=staff.id, is_open=True)
    ws2 = Workspace(id="WS3-FK2", name="WS FK 2", term="Fall 2026", owner_id=staff.id, is_open=True)
    db.add_all([ws1, ws2])
    db.flush()
    grp1 = Group(workspace_id=ws1.id, name="FK Team", code="FKTM01", created_by=s1.id)
    db.add(grp1)
    db.flush()
    db.add(WorkspaceMembership(workspace_id=ws1.id, user_id=s1.id, role="STUDENT", status="ACTIVE"))
    db.add(WorkspaceMembership(workspace_id=ws2.id, user_id=s1.id, role="STUDENT", status="ACTIVE"))
    db.commit()

    # Cross-workspace FK fk_gm_workspace_group rejects assigning ws2 membership to group owned by ws1
    with pytest.raises(IntegrityError):
        db.add(GroupMembership(workspace_id=ws2.id, group_id=grp1.id, user_id=s1.id, status="ACTIVE"))
        db.commit()
    db.rollback()

    # Missing WorkspaceMembership rejected by fk_gm_workspace_membership
    s2 = _mk_user(db, "s2_fk_nowm@nexavault.edu", role="student")
    db.commit()
    with pytest.raises(IntegrityError):
        db.add(GroupMembership(workspace_id=ws1.id, group_id=grp1.id, user_id=s2.id, status="ACTIVE"))
        db.commit()
    db.rollback()

    # Endpoint /groups/{id}/enroll rejects different workspace_id
    db.add(WorkspaceMembership(workspace_id=ws1.id, user_id=s2.id, role="STUDENT", status="ACTIVE"))
    db.flush()
    db.add(GroupMembership(workspace_id=ws1.id, group_id=grp1.id, user_id=s1.id, status="ACTIVE"))
    db.add(GroupMembership(workspace_id=ws1.id, group_id=grp1.id, user_id=s2.id, status="ACTIVE"))
    db.commit()

    cross_enroll = client.post(
        f"/api/v1/groups/{grp1.id}/enroll",
        json={"workspace_id": ws2.id},
        headers=_hdr(s1),
    )
    assert cross_enroll.status_code == 400


def test_workspace_membership_before_group_and_revocation_cascade(isolated_env):
    client, db = isolated_env
    staff = _mk_user(db, "staff_lc@nexavault.edu", role="staff")
    s1 = _mk_user(db, "s1_lc@nexavault.edu", role="student")
    s2 = _mk_user(db, "s2_lc@nexavault.edu", role="student")
    s_no_ws = _mk_user(db, "s_no@nexavault.edu", role="student")

    ws = Workspace(id="WS3-LC", name="Lifecycle Studio", term="Fall 2026", owner_id=staff.id, is_open=True)
    db.add(ws)
    db.flush()
    db.add(WorkspaceStaff(workspace_id=ws.id, user_id=staff.id, role="owner"))
    grp1 = Group(workspace_id=ws.id, name="LC One", code="LCONE1", created_by=s1.id)
    grp2 = Group(workspace_id=ws.id, name="LC Two", code="LCTWO2", created_by=s2.id)
    db.add_all([grp1, grp2])
    db.flush()
    db.add(WorkspaceMembership(workspace_id=ws.id, user_id=s2.id, role="STUDENT", status="ACTIVE"))
    db.flush()
    db.add_all([
        GroupMembership(workspace_id=ws.id, group_id=grp2.id, user_id=s2.id, status="ACTIVE"),
        WorkspaceGroup(workspace_id=ws.id, group_id=grp1.id, enrolled_by=staff.id),
        WorkspaceGroup(workspace_id=ws.id, group_id=grp2.id, enrolled_by=staff.id),
    ])
    db.commit()

    # 1. Student s1 enrolls into workspace BEFORE having any group
    r_enr = client.post(f"/api/v1/workspaces/{ws.id}/enroll", headers=_hdr(s1))
    assert r_enr.status_code == 200, r_enr.text
    assert r_enr.json()["group_id"] is None
    assert r_enr.json()["membership_status"] == "ACTIVE"

    # Student without group can view workspace, cannot create a project yet
    abstract = " ".join(["lifecycle"] * 310)
    r_proj_fail = client.post(
        "/api/v1/projects/",
        json={"workspace_id": ws.id, "name": "No Group Proj", "abstract": abstract},
        headers=_hdr(s1),
    )
    assert r_proj_fail.status_code == 400
    assert "active group" in r_proj_fail.json()["detail"].lower()

    # 2. Staff assigns non-workspace-member s_no_ws -> rejected 400
    r_assign_fail = client.post(
        f"/api/v1/workspaces/{ws.id}/groups/{grp1.id}/assign",
        json={"user_id": s_no_ws.id},
        headers=_hdr(staff),
    )
    assert r_assign_fail.status_code == 400

    # Staff assigns workspace member s1 to grp1, then reassigns to grp2
    assert client.post(
        f"/api/v1/workspaces/{ws.id}/groups/{grp1.id}/assign",
        json={"user_id": s1.id},
        headers=_hdr(staff),
    ).status_code == 200
    assert client.post(
        f"/api/v1/workspaces/{ws.id}/groups/{grp2.id}/assign",
        json={"user_id": s1.id},
        headers=_hdr(staff),
    ).status_code == 200

    # Verify grp1 membership became INACTIVE while grp2 became ACTIVE
    old_gm = db.query(GroupMembership).filter_by(workspace_id=ws.id, group_id=grp1.id, user_id=s1.id).first()
    new_gm = db.query(GroupMembership).filter_by(workspace_id=ws.id, group_id=grp2.id, user_id=s1.id).first()
    assert old_gm.status == "INACTIVE" and old_gm.left_at is not None
    assert new_gm.status == "ACTIVE"

    # Create project under grp2 (now 2 active members: s1 & s2)
    r_proj_ok = client.post(
        "/api/v1/projects/",
        json={"workspace_id": ws.id, "name": "LC Project", "abstract": abstract},
        headers=_hdr(s1),
    )
    assert r_proj_ok.status_code == 201
    proj_id = r_proj_ok.json()["id"]

    # 3. Staff revokes s1's workspace membership -> atomically marks grp2 GroupMembership REMOVED & revokes access
    r_del = client.delete(f"/api/v1/workspaces/{ws.id}/members/{s1.id}", headers=_hdr(staff))
    assert r_del.status_code == 200

    db.expire_all()
    wm_s1 = db.query(WorkspaceMembership).filter_by(workspace_id=ws.id, user_id=s1.id).first()
    gm_s1 = db.query(GroupMembership).filter_by(workspace_id=ws.id, group_id=grp2.id, user_id=s1.id).first()
    assert wm_s1.status == "REMOVED" and wm_s1.revoked_at is not None
    assert gm_s1.status == "REMOVED" and gm_s1.left_at is not None

    # Historical project remains intact for s2, inaccessible for removed s1
    assert client.get(f"/api/v1/projects/{proj_id}", headers=_hdr(s1)).status_code == 404
    assert client.get(f"/api/v1/projects/{proj_id}", headers=_hdr(s2)).status_code == 200

    # Removed user cannot self-re-enroll
    assert client.post(f"/api/v1/workspaces/{ws.id}/enroll", headers=_hdr(s1)).status_code == 403


def test_student_group_results_across_multiple_workspaces(isolated_env):
    client, db = isolated_env
    staff = _mk_user(db, "staff_res3@nexavault.edu", role="staff", full_name="Prof Results")
    s1 = _mk_user(db, "s1_res3@nexavault.edu", role="student", full_name="Aarav", roll="23CS001")
    s2 = _mk_user(db, "s2_res3@nexavault.edu", role="student", full_name="Diya", roll="23CS002")
    s3 = _mk_user(db, "s3_res3@nexavault.edu", role="student", full_name="Kabir", roll="23CS003")

    ws1 = Workspace(id="WS3-RES1", name="Distributed Systems", term="Fall 2026", owner_id=staff.id)
    ws2 = Workspace(id="WS3-RES2", name="ML Studio", term="Fall 2026", owner_id=staff.id)
    db.add_all([ws1, ws2])
    db.flush()
    db.add_all([
        WorkspaceStaff(workspace_id=ws1.id, user_id=staff.id, role="owner"),
        WorkspaceStaff(workspace_id=ws2.id, user_id=staff.id, role="owner"),
    ])

    g_a = Group(workspace_id=ws1.id, name="Team Kestrel", code="KEST01", created_by=s1.id)
    g_b = Group(workspace_id=ws2.id, name="Team Tensor", code="TENS02", created_by=s1.id)
    db.add_all([g_a, g_b])
    db.flush()

    db.add_all([
        WorkspaceMembership(workspace_id=ws1.id, user_id=s1.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws1.id, user_id=s2.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws2.id, user_id=s1.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws2.id, user_id=s3.id, role="STUDENT", status="ACTIVE"),
    ])
    db.flush()
    db.add_all([
        GroupMembership(workspace_id=ws1.id, group_id=g_a.id, user_id=s1.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws1.id, group_id=g_a.id, user_id=s2.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws2.id, group_id=g_b.id, user_id=s1.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws2.id, group_id=g_b.id, user_id=s3.id, status="ACTIVE"),
        WorkspaceGroup(workspace_id=ws1.id, group_id=g_a.id, enrolled_by=staff.id),
        WorkspaceGroup(workspace_id=ws2.id, group_id=g_b.id, enrolled_by=staff.id),
    ])

    p1 = Project(workspace_id=ws1.id, group_id=g_a.id, name="Raft Lab", created_by=s1.id)
    p2 = Project(workspace_id=ws2.id, group_id=g_b.id, name="Vision Lab", created_by=s1.id)
    rnd1 = ReviewRound(workspace_id=ws1.id, title="R1", order_index=1, due_date=datetime.now(timezone.utc) + timedelta(days=5), max_score=50.0, result_status="PUBLISHED")
    rnd2 = ReviewRound(workspace_id=ws2.id, title="M1", order_index=1, due_date=datetime.now(timezone.utc) + timedelta(days=5), max_score=50.0, result_status="PUBLISHED")
    db.add_all([p1, p2, rnd1, rnd2])
    db.flush()

    now = datetime.now(timezone.utc)
    sub1 = Submission(project_id=p1.id, round_id=rnd1.id)
    sub2 = Submission(project_id=p2.id, round_id=rnd2.id)
    db.add_all([sub1, sub2])
    db.flush()
    sv1 = SubmissionVersion(submission_id=sub1.id, version_number=1, submitted_by=s1.id, status="APPROVED")
    sv2 = SubmissionVersion(submission_id=sub2.id, version_number=1, submitted_by=s1.id, status="APPROVED")
    db.add_all([sv1, sv2])
    db.flush()
    rev1 = Review(submission_version_id=sv1.id, reviewer_id=staff.id, status="APPROVED")
    rev2 = Review(submission_version_id=sv2.id, reviewer_id=staff.id, status="APPROVED")
    db.add_all([rev1, rev2])
    db.flush()

    re_ws1_s1 = ResultEntry(workspace_id=ws1.id, review_id=rev1.id, round_id=rnd1.id, student_id=s1.id, score=45.0, row_status="entered", is_released=True, released_at=now)
    re_ws1_s2 = ResultEntry(workspace_id=ws1.id, review_id=rev1.id, round_id=rnd1.id, student_id=s2.id, score=43.0, row_status="entered", is_released=True, released_at=now)
    re_ws2_s1 = ResultEntry(workspace_id=ws2.id, review_id=rev2.id, round_id=rnd2.id, student_id=s1.id, score=48.0, row_status="entered", is_released=True, released_at=now)
    re_ws2_s3 = ResultEntry(workspace_id=ws2.id, review_id=rev2.id, round_id=rnd2.id, student_id=s3.id, score=44.0, row_status="entered", is_released=True, released_at=now)
    db.add_all([re_ws1_s1, re_ws1_s2, re_ws2_s1, re_ws2_s3])
    db.commit()

    # Student 1 views group-wise results -> sees BOTH WS1 (Team Kestrel) and WS2 (Team Tensor)
    res = client.get("/api/v1/results/me/group-results", headers=_hdr(s1))
    assert res.status_code == 200, res.text
    ws_map = {w["workspace_id"]: w for w in res.json()["workspaces"]}
    assert set(ws_map.keys()) == {ws1.id, ws2.id}
    assert ws_map[ws1.id]["rounds"][0]["group_id"] == g_a.id
    assert {m["student_id"] for m in ws_map[ws1.id]["rounds"][0]["members"]} == {s1.id, s2.id}
    assert ws_map[ws2.id]["rounds"][0]["group_id"] == g_b.id
    assert {m["student_id"] for m in ws_map[ws2.id]["rounds"][0]["members"]} == {s1.id, s3.id}

    # Result detail attribution uses each entry's workspace-specific group!
    det1 = client.get(f"/api/v1/results/me/entry/{re_ws1_s1.id}", headers=_hdr(s1))
    det2 = client.get(f"/api/v1/results/me/entry/{re_ws2_s1.id}", headers=_hdr(s1))
    assert det1.status_code == 200 and det1.json()["group_id"] == g_a.id and det1.json()["group_name"] == "Team Kestrel"
    assert det2.status_code == 200 and det2.json()["group_id"] == g_b.id and det2.json()["group_name"] == "Team Tensor"


def test_legacy_migration_service_cloning_and_quarantine():
    """Tests deterministic cloning of multi-workspace groups & orphan quarantine on legacy tables."""
    mig_engine = create_engine("sqlite:///:memory:")
    ddl_statements = [
        "CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT)",
        "CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT, owner_id INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE workspace_staff (workspace_id TEXT NOT NULL, user_id INTEGER NOT NULL, role TEXT NOT NULL)",
        """CREATE TABLE groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id TEXT,
            name TEXT NOT NULL,
            code TEXT NOT NULL,
            created_by INTEGER NOT NULL,
            is_deleted BOOLEAN NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL
        )""",
        """CREATE TABLE workspace_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id TEXT NOT NULL,
            group_id INTEGER NOT NULL,
            enrolled_by INTEGER NOT NULL,
            enrolled_at DATETIME NOT NULL
        )""",
        """CREATE TABLE group_memberships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id TEXT,
            group_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            joined_at DATETIME NOT NULL,
            left_at DATETIME
        )""",
        """CREATE TABLE projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id TEXT NOT NULL,
            group_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            created_at DATETIME NOT NULL DEFAULT '2026-10-01 00:00:00'
        )""",
        """CREATE TABLE group_announcements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            author_id INTEGER NOT NULL,
            message_type TEXT NOT NULL DEFAULT 'ANNOUNCEMENT',
            title TEXT,
            content TEXT NOT NULL,
            created_at DATETIME NOT NULL
        )""",
        """CREATE TABLE workspace_memberships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL DEFAULT 'STUDENT',
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            joined_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL,
            revoked_at DATETIME,
            UNIQUE(workspace_id, user_id)
        )""",
        """CREATE TABLE migration_stage3_orphan_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            legacy_group_id INTEGER NOT NULL UNIQUE,
            name TEXT NOT NULL,
            code TEXT NOT NULL,
            created_by INTEGER NOT NULL,
            is_deleted BOOLEAN NOT NULL,
            reason TEXT NOT NULL,
            quarantined_at DATETIME NOT NULL
        )""",
        """CREATE TABLE migration_stage3_quarantined_memberships (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            legacy_membership_id INTEGER NOT NULL,
            legacy_group_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            joined_at DATETIME NOT NULL,
            reason TEXT NOT NULL,
            quarantined_at DATETIME NOT NULL
        )""",
        """CREATE TABLE migration_stage3_group_clones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            legacy_group_id INTEGER NOT NULL,
            workspace_id TEXT NOT NULL,
            cloned_group_id INTEGER NOT NULL,
            cloned_code TEXT NOT NULL,
            created_at DATETIME NOT NULL,
            UNIQUE(legacy_group_id, workspace_id)
        )""",
    ]
    with mig_engine.begin() as conn:
        for stmt in ddl_statements:
            conn.execute(text(stmt))
        now = "2026-10-01 00:00:00"
        conn.execute(text("INSERT INTO users VALUES (1, 's1@edu'), (2, 's2@edu'), (3, 'orphan@edu')"))
        conn.execute(text("INSERT INTO workspaces VALUES ('WS1', 'First', 1), ('WS2', 'Second', 1)"))
        # Group 1: single ws (WS1); Group 2: shared across WS1 & WS2; Group 3: orphan (no workspace)
        conn.execute(text(f"""
            INSERT INTO groups (id, name, code, created_by, is_deleted, created_at) VALUES
                (10, 'SoloWS', 'SOLO10', 1, 0, '{now}'),
                (20, 'SharedTeam', 'SHR20', 1, 0, '{now}'),
                (30, 'OrphanTeam', 'ORP30', 3, 0, '{now}')
        """))
        conn.execute(text("""
            INSERT INTO workspace_groups (workspace_id, group_id, enrolled_by, enrolled_at) VALUES
                ('WS1', 10, 1, '2026-10-01 00:00:00'),
                ('WS1', 20, 1, '2026-10-01 00:00:00'),
                ('WS2', 20, 1, '2026-10-02 00:00:00')
        """))
        conn.execute(text(f"""
            INSERT INTO group_memberships (group_id, user_id, status, joined_at) VALUES
                (10, 2, 'ACTIVE', '{now}'),
                (20, 1, 'ACTIVE', '{now}'),
                (30, 3, 'ACTIVE', '{now}')
        """))
        conn.execute(text("""
            INSERT INTO projects (id, workspace_id, group_id, name) VALUES
                (101, 'WS1', 20, 'WS1 Shared Proj'),
                (102, 'WS2', 20, 'WS2 Shared Proj')
        """))

        pending_clones, stats = prepare_primary_groups_and_quarantine(conn)
        assert stats["orphan_groups_quarantined"] == 1
        assert stats["memberships_quarantined"] == 1
        assert stats["multi_ws_groups_split"] == 1
        assert len(pending_clones) == 1

        cloned_count = clone_secondary_workspace_groups(conn, pending_clones)
        assert cloned_count == 1
        clone_id = conn.execute(
            text("SELECT cloned_group_id FROM migration_stage3_group_clones WHERE legacy_group_id = 20 AND workspace_id = 'WS2'")
        ).scalar_one()

        # Primary group 20 stays in WS1 with Project 101; Clone stays in WS2 with Project 102
        p101_gid = conn.execute(text("SELECT group_id FROM projects WHERE id = 101")).scalar()
        p102_gid = conn.execute(text("SELECT group_id FROM projects WHERE id = 102")).scalar()
        assert p101_gid == 20
        assert p102_gid == clone_id

        # User 1 holds active group memberships & workspace memberships in BOTH WS1 and WS2!
        u1_gms = conn.execute(text("SELECT workspace_id, group_id FROM group_memberships WHERE user_id = 1 AND status = 'ACTIVE'")).fetchall()
        assert set(u1_gms) == {("WS1", 20), ("WS2", clone_id)}
        u1_wms = conn.execute(text("SELECT workspace_id, status FROM workspace_memberships WHERE user_id = 1")).fetchall()
        assert set(u1_wms) == {("WS1", "ACTIVE"), ("WS2", "ACTIVE")}
