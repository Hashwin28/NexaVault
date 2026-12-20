"""
Backend tests for Feature 1: Dashboard Deadline & Notice Visibility (Student + Staff).
Covers role/workspace scoping, authorization matrix, expired notice filtering,
pinned-first notice ordering, soonest-first deadline sorting, overdue flagging,
and input validation.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.core.cache import cache
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.main import app
from app.models.group import Group, GroupMembership
from app.models.project import Project
from app.models.review import ReviewRound, Submission, SubmissionVersion
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceGroup, WorkspaceNotice, WorkspaceStaff

DATABASE_URL = "sqlite:///:memory:"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, expire_on_commit=False, bind=engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(scope="function", autouse=True)
def setup_database():
    cache.clear()
    Base.metadata.create_all(bind=engine)
    app.dependency_overrides[get_db] = override_get_db
    yield
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)


client = TestClient(app)


def _auth_header(user: User) -> dict:
    token = create_access_token(subject=user.email)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def seed_data():
    db = TestingSessionLocal()
    now = datetime.now(timezone.utc)

    staff_a = User(email="staffa@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Staff A", role="staff", department="CS")
    staff_b = User(email="staffb@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Staff B", role="staff", department="AI")
    student_1 = User(email="s1@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Student One", role="student", department="CS")
    student_2 = User(email="s2@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Student Two", role="student", department="CS")
    student_other = User(email="s3@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Student Other", role="student", department="AI")
    admin = User(email="admin@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Dept Admin", role="administrator", department="CS")
    db.add_all([staff_a, staff_b, student_1, student_2, student_other, admin])
    db.flush()

    ws_a = Workspace(id="WS-ALPHA", name="Algorithms Studio", term="Fall 2026", department="CS", owner_id=staff_a.id, is_open=True, is_archived=False)
    ws_b = Workspace(id="WS-BETA", name="Systems Lab", term="Fall 2026", department="CS", owner_id=staff_a.id, is_open=True, is_archived=False)
    ws_other = Workspace(id="WS-OTHER", name="Other Dept Course", term="Fall 2026", department="AI", owner_id=staff_b.id, is_open=True, is_archived=False)
    ws_archived = Workspace(id="WS-ARCHIVED", name="Old Course", term="Spring 2025", department="CS", owner_id=staff_a.id, is_open=False, is_archived=True)
    db.add_all([ws_a, ws_b, ws_other, ws_archived])
    db.flush()

    db.add_all([
        WorkspaceStaff(workspace_id=ws_a.id, user_id=staff_a.id, role="owner"),
        WorkspaceStaff(workspace_id=ws_b.id, user_id=staff_a.id, role="owner"),
        WorkspaceStaff(workspace_id=ws_other.id, user_id=staff_b.id, role="owner"),
        WorkspaceStaff(workspace_id=ws_archived.id, user_id=staff_a.id, role="owner"),
    ])

    from app.models.workspace import WorkspaceMembership

    grp1 = Group(workspace_id=ws_a.id, name="Team Alpha", code="GRP-A1", created_by=student_1.id)
    grp1_b = Group(workspace_id=ws_b.id, name="Team Alpha B", code="GRP-B1", created_by=student_1.id)
    grp1_arch = Group(workspace_id=ws_archived.id, name="Team Alpha Arch", code="GRP-AR1", created_by=student_1.id)
    grp_other = Group(workspace_id=ws_other.id, name="Team Other", code="GRP-O1", created_by=student_other.id)
    db.add_all([grp1, grp1_b, grp1_arch, grp_other])
    db.flush()

    db.add_all([
        WorkspaceMembership(workspace_id=ws_a.id, user_id=student_1.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws_a.id, user_id=student_2.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws_b.id, user_id=student_1.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws_b.id, user_id=student_2.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws_archived.id, user_id=student_1.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws_archived.id, user_id=student_2.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws_other.id, user_id=student_other.id, role="STUDENT", status="ACTIVE"),
    ])
    db.flush()

    db.add_all([
        GroupMembership(workspace_id=ws_a.id, group_id=grp1.id, user_id=student_1.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws_a.id, group_id=grp1.id, user_id=student_2.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws_b.id, group_id=grp1_b.id, user_id=student_1.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws_b.id, group_id=grp1_b.id, user_id=student_2.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws_archived.id, group_id=grp1_arch.id, user_id=student_1.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws_archived.id, group_id=grp1_arch.id, user_id=student_2.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws_other.id, group_id=grp_other.id, user_id=student_other.id, status="ACTIVE"),
    ])

    db.add_all([
        WorkspaceGroup(workspace_id=ws_a.id, group_id=grp1.id, enrolled_by=student_1.id),
        WorkspaceGroup(workspace_id=ws_b.id, group_id=grp1_b.id, enrolled_by=student_1.id),
        WorkspaceGroup(workspace_id=ws_archived.id, group_id=grp1_arch.id, enrolled_by=student_1.id),
        WorkspaceGroup(workspace_id=ws_other.id, group_id=grp_other.id, enrolled_by=student_other.id),
    ])

    proj_a = Project(workspace_id=ws_a.id, group_id=grp1.id, name="Alpha Project", created_by=student_1.id)
    db.add(proj_a)
    db.flush()

    # Review rounds: 1 overdue open, 2 upcoming open, 1 closed, 1 other workspace, 1 archived workspace
    r_overdue = ReviewRound(workspace_id=ws_a.id, title="Overdue Milestone", order_index=1, due_date=now - timedelta(days=2), max_score=50, is_open=True)
    r_soon = ReviewRound(workspace_id=ws_b.id, title="Soonest Milestone", order_index=1, due_date=now + timedelta(days=1), max_score=100, is_open=True)
    r_later = ReviewRound(workspace_id=ws_a.id, title="Later Milestone", order_index=2, due_date=now + timedelta(days=7), max_score=100, is_open=True)
    r_closed = ReviewRound(workspace_id=ws_a.id, title="Closed Milestone", order_index=3, due_date=now + timedelta(days=3), max_score=100, is_open=False)
    r_other = ReviewRound(workspace_id=ws_other.id, title="Other Dept Round", order_index=1, due_date=now + timedelta(hours=12), max_score=100, is_open=True)
    r_arch = ReviewRound(workspace_id=ws_archived.id, title="Archived Round", order_index=1, due_date=now + timedelta(days=1), max_score=100, is_open=True)
    db.add_all([r_overdue, r_soon, r_later, r_closed, r_other, r_arch])
    db.flush()

    # Submission for r_overdue on proj_a
    sub = Submission(project_id=proj_a.id, round_id=r_overdue.id)
    db.add(sub)
    db.flush()
    db.add(SubmissionVersion(submission_id=sub.id, version_number=1, submitted_by=student_1.id, status="SUBMITTED", submitted_at=now))

    # Notices: active pinned, active unpinned (newer), expired, archived, other workspace
    n_unpinned_newer = WorkspaceNotice(
        workspace_id=ws_a.id, author_id=staff_a.id, title="Recent Unpinned", body="General update",
        is_pinned=False, is_archived=False, created_at=now - timedelta(minutes=5), expires_at=now + timedelta(hours=23)
    )
    n_pinned_older = WorkspaceNotice(
        workspace_id=ws_b.id, author_id=staff_a.id, title="Pinned Priority", body="Read carefully",
        is_pinned=True, is_archived=False, created_at=now - timedelta(hours=2), expires_at=now + timedelta(hours=20)
    )
    n_expired = WorkspaceNotice(
        workspace_id=ws_a.id, author_id=staff_a.id, title="Expired Notice", body="Old",
        is_pinned=True, is_archived=False, created_at=now - timedelta(hours=30), expires_at=now - timedelta(hours=6)
    )
    n_archived = WorkspaceNotice(
        workspace_id=ws_a.id, author_id=staff_a.id, title="Archived Notice", body="Archived",
        is_pinned=True, is_archived=True, created_at=now - timedelta(hours=1), expires_at=now + timedelta(hours=20)
    )
    n_other = WorkspaceNotice(
        workspace_id=ws_other.id, author_id=staff_b.id, title="Other Dept Notice", body="Secret",
        is_pinned=True, is_archived=False, created_at=now, expires_at=now + timedelta(hours=24)
    )
    db.add_all([n_unpinned_newer, n_pinned_older, n_expired, n_archived, n_other])
    db.commit()

    return {
        "staff_a": staff_a,
        "staff_b": staff_b,
        "student_1": student_1,
        "student_other": student_other,
        "admin": admin,
    }


def test_unauthenticated_and_admin_authorization(seed_data):
    assert client.get("/api/v1/workspaces/dashboard/deadlines").status_code == 401
    assert client.get("/api/v1/workspaces/dashboard/notices").status_code == 401

    admin_hdr = _auth_header(seed_data["admin"])
    assert client.get("/api/v1/workspaces/dashboard/deadlines", headers=admin_hdr).status_code == 403
    assert client.get("/api/v1/workspaces/dashboard/notices", headers=admin_hdr).status_code == 403


def test_student_deadlines_scoping_sorting_and_overdue(seed_data):
    hdr = _auth_header(seed_data["student_1"])
    resp = client.get("/api/v1/workspaces/dashboard/deadlines?limit=5", headers=hdr)
    assert resp.status_code == 200
    data = resp.json()

    assert data["total_count"] == 3
    titles = [item["round_title"] for item in data["items"]]
    assert titles == ["Overdue Milestone", "Soonest Milestone", "Later Milestone"]
    assert data["items"][0]["is_overdue"] is True
    assert data["items"][0]["submission_status"] == "SUBMITTED"
    assert data["items"][0]["project_id"] is not None
    assert data["items"][1]["is_overdue"] is False
    assert data["items"][1]["workspace_name"] == "Systems Lab"
    assert "Other Dept Round" not in titles
    assert "Closed Milestone" not in titles
    assert "Archived Round" not in titles

    # Limit cap respected while total_count reports full count
    limited = client.get("/api/v1/workspaces/dashboard/deadlines?limit=2", headers=hdr)
    assert limited.status_code == 200
    assert len(limited.json()["items"]) == 2
    assert limited.json()["total_count"] == 3


def test_student_notices_scoping_pinned_first_and_expiry(seed_data):
    hdr = _auth_header(seed_data["student_1"])
    resp = client.get("/api/v1/workspaces/dashboard/notices?limit=5", headers=hdr)
    assert resp.status_code == 200
    data = resp.json()

    assert data["total_count"] == 2
    titles = [item["title"] for item in data["items"]]
    assert titles == ["Pinned Priority", "Recent Unpinned"]
    assert data["items"][0]["is_pinned"] is True
    assert data["items"][0]["workspace_name"] == "Systems Lab"
    assert data["items"][0]["expires_at"] is not None
    assert "Expired Notice" not in titles
    assert "Archived Notice" not in titles
    assert "Other Dept Notice" not in titles


def test_staff_scoping_and_isolation(seed_data):
    hdr_a = _auth_header(seed_data["staff_a"])
    hdr_b = _auth_header(seed_data["staff_b"])

    deadlines_a = client.get("/api/v1/workspaces/dashboard/deadlines", headers=hdr_a).json()
    assert [i["round_title"] for i in deadlines_a["items"]] == [
        "Overdue Milestone",
        "Soonest Milestone",
        "Later Milestone",
    ]

    deadlines_b = client.get("/api/v1/workspaces/dashboard/deadlines", headers=hdr_b).json()
    assert [i["round_title"] for i in deadlines_b["items"]] == ["Other Dept Round"]

    notices_b = client.get("/api/v1/workspaces/dashboard/notices", headers=hdr_b).json()
    assert [i["title"] for i in notices_b["items"]] == ["Other Dept Notice"]


def test_invalid_limit_rejected(seed_data):
    hdr = _auth_header(seed_data["student_1"])
    assert client.get("/api/v1/workspaces/dashboard/deadlines?limit=0", headers=hdr).status_code == 422
    assert client.get("/api/v1/workspaces/dashboard/notices?limit=100", headers=hdr).status_code == 422
