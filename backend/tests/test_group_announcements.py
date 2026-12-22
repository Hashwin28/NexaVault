import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.db.base import Base
from app.api.deps import get_db
from app.core.security import hash_password, create_access_token
from app.core.cache import cache
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceStaff, WorkspaceGroup
from app.models.group import Group, GroupMembership


@pytest.fixture
def isolated_client():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    cache.clear()
    with TestClient(app) as c:
        yield c, TestingSessionLocal
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)


def _auth_headers(email: str) -> dict:
    return {"Authorization": f"Bearer {create_access_token(subject=email)}"}


def _seed_groups(SessionLocal):
    db = SessionLocal()
    try:
        uid = uuid.uuid4().hex[:6].upper()
        faculty = User(
            full_name="Dr. Faculty",
            email=f"fac_{uid}@test.edu",
            hashed_password=hash_password("Pass1234!"),
            role="staff",
            is_active=True,
        )
        other_faculty = User(
            full_name="Dr. Outsider",
            email=f"other_fac_{uid}@test.edu",
            hashed_password=hash_password("Pass1234!"),
            role="staff",
            is_active=True,
        )
        member_student = User(
            full_name="Group Member",
            email=f"member_{uid}@test.edu",
            hashed_password=hash_password("Pass1234!"),
            role="student",
            is_active=True,
        )
        outsider_student = User(
            full_name="Other Student",
            email=f"outsider_{uid}@test.edu",
            hashed_password=hash_password("Pass1234!"),
            role="student",
            is_active=True,
        )
        db.add_all([faculty, other_faculty, member_student, outsider_student])
        db.flush()

        ws = Workspace(id=f"WS_{uid}", name="Capstone", term="Fall 2026", owner_id=faculty.id)
        db.add(ws)
        db.flush()
        db.add(WorkspaceStaff(workspace_id=ws.id, user_id=faculty.id))

        from app.models.workspace import WorkspaceMembership

        g1 = Group(workspace_id=ws.id, name=f"Alpha {uid}", code=f"A{uid}", created_by=member_student.id)
        g2 = Group(workspace_id=ws.id, name=f"Beta {uid}", code=f"B{uid}", created_by=outsider_student.id)
        db.add_all([g1, g2])
        db.flush()

        db.add_all([
            WorkspaceMembership(workspace_id=ws.id, user_id=member_student.id, role="STUDENT", status="ACTIVE"),
            WorkspaceMembership(workspace_id=ws.id, user_id=outsider_student.id, role="STUDENT", status="ACTIVE"),
        ])
        db.flush()

        db.add_all([
            GroupMembership(workspace_id=ws.id, group_id=g1.id, user_id=member_student.id, status="ACTIVE"),
            GroupMembership(workspace_id=ws.id, group_id=g2.id, user_id=outsider_student.id, status="ACTIVE"),
            WorkspaceGroup(workspace_id=ws.id, group_id=g1.id, enrolled_by=member_student.id),
            WorkspaceGroup(workspace_id=ws.id, group_id=g2.id, enrolled_by=outsider_student.id),
        ])
        db.commit()
        return {
            "faculty_email": faculty.email,
            "other_faculty_email": other_faculty.email,
            "member_email": member_student.email,
            "outsider_email": outsider_student.email,
            "g1_id": g1.id,
            "g2_id": g2.id,
        }
    finally:
        db.close()


def test_group_specific_announcement_and_student_reply(isolated_client):
    client, SessionLocal = isolated_client
    env = _seed_groups(SessionLocal)
    f_headers = _auth_headers(env["faculty_email"])
    m_headers = _auth_headers(env["member_email"])

    # Faculty sends announcement to Group 1 only
    res_ann = client.post(
        f"/api/v1/groups/{env['g1_id']}/announcements",
        json={
            "message_type": "ANNOUNCEMENT",
            "title": "Midterm Demo Prep",
            "content": "Please prepare your architecture slides for Friday.",
        },
        headers=f_headers,
    )
    assert res_ann.status_code == 201, res_ann.text
    assert res_ann.json()["message_type"] == "ANNOUNCEMENT"
    assert res_ann.json()["title"] == "Midterm Demo Prep"

    # Member of Group 1 sees it and replies to faculty
    res_list = client.get(f"/api/v1/groups/{env['g1_id']}/announcements", headers=m_headers)
    assert res_list.status_code == 200
    assert len(res_list.json()["items"]) == 1

    res_reply = client.post(
        f"/api/v1/groups/{env['g1_id']}/announcements",
        json={"message_type": "MESSAGE", "content": "Got it, Dr. Faculty! Should we include benchmarks?"},
        headers=m_headers,
    )
    assert res_reply.status_code == 201, res_reply.text
    assert res_reply.json()["message_type"] == "MESSAGE"

    # Group 2 should have 0 announcements (not broadcast to all groups)
    res_g2 = client.get(f"/api/v1/groups/{env['g2_id']}/announcements", headers=f_headers)
    assert res_g2.status_code == 200
    assert res_g2.json()["items"] == []


def test_group_announcement_access_controls(isolated_client):
    client, SessionLocal = isolated_client
    env = _seed_groups(SessionLocal)

    # Student in Group 1 cannot post an ANNOUNCEMENT
    res_student_ann = client.post(
        f"/api/v1/groups/{env['g1_id']}/announcements",
        json={"message_type": "ANNOUNCEMENT", "content": "Unauthorized announcement"},
        headers=_auth_headers(env["member_email"]),
    )
    assert res_student_ann.status_code == 403

    # Student in Group 2 cannot read or post in Group 1
    res_outsider_get = client.get(
        f"/api/v1/groups/{env['g1_id']}/announcements",
        headers=_auth_headers(env["outsider_email"]),
    )
    assert res_outsider_get.status_code == 403

    res_outsider_post = client.post(
        f"/api/v1/groups/{env['g1_id']}/announcements",
        json={"message_type": "MESSAGE", "content": "Sneaking in"},
        headers=_auth_headers(env["outsider_email"]),
    )
    assert res_outsider_post.status_code == 403

    # Unassigned faculty cannot read or post in Group 1
    res_other_fac = client.get(
        f"/api/v1/groups/{env['g1_id']}/announcements",
        headers=_auth_headers(env["other_faculty_email"]),
    )
    assert res_other_fac.status_code == 403
