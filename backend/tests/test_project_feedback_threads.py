"""
Backend tests for Feature 2: Mentor–Student Project Feedback Threads.
Covers chronological thread history, staff/student replies, milestone status
changes as thread events, pagination ("load earlier"), input validation,
XSS-safe storage, and strict authorization matrix.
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
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceGroup, WorkspaceStaff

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


def _auth(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(subject=user.email)}"}


@pytest.fixture
def seed_thread_env():
    db = TestingSessionLocal()
    staff_assigned = User(email="staff1@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Mentor One", role="staff", department="CS")
    staff_other = User(email="staff2@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Other Staff", role="staff", department="AI")
    student_team1 = User(email="stu1@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Alice Team1", role="student", department="CS")
    student_team2 = User(email="stu2@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Bob Team2", role="student", department="CS")
    student_outsider = User(email="stu3@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Charlie Outsider", role="student", department="CS")
    admin_cs = User(email="admin@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Dept Admin", role="administrator", department="CS")
    db.add_all([staff_assigned, staff_other, student_team1, student_team2, student_outsider, admin_cs])
    db.flush()

    ws_cs = Workspace(id="WS-CS-1", name="Capstone Studio", term="Fall 2026", department="CS", owner_id=staff_assigned.id, is_open=True)
    db.add(ws_cs)
    db.flush()
    db.add(WorkspaceStaff(workspace_id=ws_cs.id, user_id=staff_assigned.id, role="owner"))

    from app.models.workspace import WorkspaceMembership

    g1 = Group(workspace_id=ws_cs.id, name="Team One", code="T1-CODE", created_by=student_team1.id)
    g2 = Group(workspace_id=ws_cs.id, name="Team Two", code="T2-CODE", created_by=student_team2.id)
    db.add_all([g1, g2])
    db.flush()

    db.add_all([
        WorkspaceMembership(workspace_id=ws_cs.id, user_id=student_team1.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws_cs.id, user_id=student_team2.id, role="STUDENT", status="ACTIVE"),
    ])
    db.flush()

    db.add_all([
        GroupMembership(workspace_id=ws_cs.id, group_id=g1.id, user_id=student_team1.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws_cs.id, group_id=g2.id, user_id=student_team2.id, status="ACTIVE"),
    ])
    db.add_all([
        WorkspaceGroup(workspace_id=ws_cs.id, group_id=g1.id, enrolled_by=student_team1.id),
        WorkspaceGroup(workspace_id=ws_cs.id, group_id=g2.id, enrolled_by=student_team2.id),
    ])

    proj1 = Project(workspace_id=ws_cs.id, group_id=g1.id, name="Feedback Engine", created_by=student_team1.id)
    db.add(proj1)
    db.commit()

    return {
        "project_id": proj1.id,
        "staff_assigned": staff_assigned,
        "staff_other": staff_other,
        "student_team1": student_team1,
        "student_team2": student_team2,
        "student_outsider": student_outsider,
        "admin_cs": admin_cs,
    }


def test_full_feedback_thread_and_milestone_status_workflow(seed_thread_env):
    pid = seed_thread_env["project_id"]
    stu_hdr = _auth(seed_thread_env["student_team1"])
    staff_hdr = _auth(seed_thread_env["staff_assigned"])

    # 1. Student posts initial update
    r1 = client.post(
        f"/api/v1/projects/{pid}/updates",
        headers=stu_hdr,
        json={"content": "  Implemented API endpoints  ", "link": "https://github.com/org/repo"},
    )
    assert r1.status_code == 201
    u1 = r1.json()
    assert u1["content"] == "Implemented API endpoints"
    assert u1["author_role"] == "student"

    # 2. Staff replies to update
    c1 = client.post(
        f"/api/v1/projects/{pid}/updates/{u1['id']}/comments",
        headers=staff_hdr,
        json={"content": "Looks solid, please add pagination tests."},
    )
    assert c1.status_code == 201
    assert c1.json()["author_role"] == "staff"

    # 3. Student sets status to BLOCKED, then Staff moves to READY_FOR_REVIEW
    s1 = client.patch(
        f"/api/v1/projects/{pid}/milestone-status",
        headers=stu_hdr,
        json={"milestone_status": "BLOCKED", "note": "Waiting on dataset"},
    )
    assert s1.status_code == 200
    assert s1.json()["milestone_status"] == "BLOCKED"
    assert s1.json()["event"]["entry_type"] == "STATUS_CHANGE"

    s2 = client.patch(
        f"/api/v1/projects/{pid}/milestone-status",
        headers=staff_hdr,
        json={"milestone_status": "READY_FOR_REVIEW"},
    )
    assert s2.status_code == 200
    assert s2.json()["milestone_status"] == "READY_FOR_REVIEW"

    # 4. Read thread chronologically & verify persistence
    thread_resp = client.get(f"/api/v1/projects/{pid}/thread", headers=stu_hdr)
    assert thread_resp.status_code == 200
    data = thread_resp.json()
    assert data["milestone_status"] == "READY_FOR_REVIEW"
    assert data["total"] == 3
    assert [item["entry_type"] for item in data["items"]] == ["UPDATE", "STATUS_CHANGE", "STATUS_CHANGE"]
    assert data["items"][0]["comments"][0]["content"] == "Looks solid, please add pagination tests."
    assert data["items"][1]["status_to"] == "BLOCKED"
    assert data["items"][2]["status_to"] == "READY_FOR_REVIEW"


def test_authorization_matrix_for_threads_and_status(seed_thread_env):
    pid = seed_thread_env["project_id"]
    stu_hdr = _auth(seed_thread_env["student_team1"])
    upd = client.post(f"/api/v1/projects/{pid}/updates", headers=stu_hdr, json={"content": "Hello"}).json()
    uid = upd["id"]

    # Unauthenticated
    assert client.get(f"/api/v1/projects/{pid}/thread").status_code == 401
    assert client.post(f"/api/v1/projects/{pid}/updates", json={"content": "x"}).status_code == 401
    assert client.patch(f"/api/v1/projects/{pid}/milestone-status", json={"milestone_status": "BLOCKED"}).status_code == 401

    # Unauthorized roles/users: other team, outsider student, other dept staff, same dept admin
    for bad_user_key in ["student_team2", "student_outsider", "staff_other", "admin_cs"]:
        bad_hdr = _auth(seed_thread_env[bad_user_key])
        assert client.get(f"/api/v1/projects/{pid}/thread", headers=bad_hdr).status_code == 403
        assert client.post(f"/api/v1/projects/{pid}/updates", headers=bad_hdr, json={"content": "Intrude"}).status_code == 403
        assert client.post(f"/api/v1/projects/{pid}/updates/{uid}/comments", headers=bad_hdr, json={"content": "Reply"}).status_code == 403
        assert client.patch(f"/api/v1/projects/{pid}/milestone-status", headers=bad_hdr, json={"milestone_status": "BLOCKED"}).status_code == 403


def test_input_validation_and_pagination_load_earlier(seed_thread_env):
    pid = seed_thread_env["project_id"]
    stu_hdr = _auth(seed_thread_env["student_team1"])

    # Empty, whitespace-only, oversized, invalid URL, invalid status
    assert client.post(f"/api/v1/projects/{pid}/updates", headers=stu_hdr, json={"content": "   "}).status_code == 422
    assert client.post(f"/api/v1/projects/{pid}/updates", headers=stu_hdr, json={"content": "a" * 2001}).status_code == 422
    assert client.post(f"/api/v1/projects/{pid}/updates", headers=stu_hdr, json={"content": "ok", "link": "javascript:alert(1)"}).status_code == 422
    assert client.patch(f"/api/v1/projects/{pid}/milestone-status", headers=stu_hdr, json={"milestone_status": "INVALID"}).status_code == 422

    # Create 5 updates for pagination check
    for i in range(1, 6):
        res = client.post(f"/api/v1/projects/{pid}/updates", headers=stu_hdr, json={"content": f"Msg {i}"})
        assert res.status_code == 201

    p1 = client.get(f"/api/v1/projects/{pid}/thread?limit=2&offset=0", headers=stu_hdr).json()
    assert [x["content"] for x in p1["items"]] == ["Msg 4", "Msg 5"]
    assert p1["has_more"] is True
    assert p1["total"] == 5

    p2 = client.get(f"/api/v1/projects/{pid}/thread?limit=2&offset=2", headers=stu_hdr).json()
    assert [x["content"] for x in p2["items"]] == ["Msg 2", "Msg 3"]
    assert p2["has_more"] is True

    p3 = client.get(f"/api/v1/projects/{pid}/thread?limit=2&offset=4", headers=stu_hdr).json()
    assert [x["content"] for x in p3["items"]] == ["Msg 1"]
    assert p3["has_more"] is False
