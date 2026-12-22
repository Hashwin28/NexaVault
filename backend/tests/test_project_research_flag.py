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
from app.models.project import Project


@pytest.fixture
def isolated_client():
    """Creates an isolated in-memory SQLite database and TestClient for research flag tests."""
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
    token = create_access_token(subject=email)
    return {"Authorization": f"Bearer {token}"}


def _seed_projects(SessionLocal):
    db = SessionLocal()
    try:
        uid = uuid.uuid4().hex[:6].upper()
        faculty = User(
            full_name="Dr. Faculty",
            email=f"faculty_{uid}@test.edu",
            hashed_password=hash_password("Pass1234!"),
            role="staff",
            is_active=True,
        )
        other_faculty = User(
            full_name="Dr. Other",
            email=f"other_{uid}@test.edu",
            hashed_password=hash_password("Pass1234!"),
            role="staff",
            is_active=True,
        )
        student = User(
            full_name="Student One",
            email=f"student_{uid}@test.edu",
            hashed_password=hash_password("Pass1234!"),
            role="student",
            is_active=True,
        )
        db.add_all([faculty, other_faculty, student])
        db.flush()

        ws = Workspace(
            id=f"WS_{uid}",
            name="Research Capstone",
            term="Fall 2026",
            owner_id=faculty.id,
        )
        db.add(ws)
        db.flush()

        db.add(WorkspaceStaff(workspace_id=ws.id, user_id=faculty.id))

        from app.models.workspace import WorkspaceMembership

        g1 = Group(workspace_id=ws.id, name=f"Group A {uid}", code=f"GA{uid}", created_by=student.id)
        g2 = Group(workspace_id=ws.id, name=f"Group B {uid}", code=f"GB{uid}", created_by=student.id)
        g3 = Group(workspace_id=ws.id, name=f"Group C {uid}", code=f"GC{uid}", created_by=student.id)
        db.add_all([g1, g2, g3])
        db.flush()

        db.add(WorkspaceMembership(workspace_id=ws.id, user_id=student.id, role="STUDENT", status="ACTIVE"))
        db.flush()

        db.add(GroupMembership(workspace_id=ws.id, group_id=g1.id, user_id=student.id, status="ACTIVE"))
        db.add_all([
            WorkspaceGroup(workspace_id=ws.id, group_id=g1.id, enrolled_by=student.id),
            WorkspaceGroup(workspace_id=ws.id, group_id=g2.id, enrolled_by=student.id),
            WorkspaceGroup(workspace_id=ws.id, group_id=g3.id, enrolled_by=student.id),
        ])

        p1 = Project(workspace_id=ws.id, group_id=g1.id, name="ML Compiler", created_by=student.id)
        p2 = Project(workspace_id=ws.id, group_id=g2.id, name="Quantum Router", created_by=student.id)
        p3 = Project(workspace_id=ws.id, group_id=g3.id, name="Bio Sensor", created_by=student.id)
        db.add_all([p1, p2, p3])
        db.commit()

        return {
            "faculty_email": faculty.email,
            "other_faculty_email": other_faculty.email,
            "student_email": student.email,
            "workspace_id": ws.id,
            "p1_id": p1.id,
            "p2_id": p2.id,
            "p3_id": p3.id,
        }
    finally:
        db.close()


def test_faculty_can_flag_and_clear_research_flag(isolated_client):
    client, SessionLocal = isolated_client
    env = _seed_projects(SessionLocal)
    headers = _auth_headers(env["faculty_email"])

    # Initially null (also warms cache for project detail)
    res_init = client.get(f"/api/v1/projects/{env['p1_id']}", headers=headers)
    assert res_init.status_code == 200
    assert res_init.json()["research_flag"] is None

    # Flag as CONFERENCE_PAPER (lowercase input should normalize)
    res_conf = client.patch(
        f"/api/v1/projects/{env['p1_id']}/research-flag",
        json={"research_flag": "conference_paper"},
        headers=headers,
    )
    assert res_conf.status_code == 200
    body = res_conf.json()
    assert body["research_flag"] == "CONFERENCE_PAPER"
    assert body["research_flagged_by_name"] == "Dr. Faculty"
    assert body["research_flagged_at"] is not None

    # Cache should be invalidated and detail endpoint should reflect the new flag
    res_after = client.get(f"/api/v1/projects/{env['p1_id']}", headers=headers)
    assert res_after.status_code == 200
    assert res_after.json()["research_flag"] == "CONFERENCE_PAPER"

    # Change to JOURNAL_PAPER and PATENT
    res_jour = client.patch(
        f"/api/v1/projects/{env['p1_id']}/research-flag",
        json={"research_flag": "JOURNAL_PAPER"},
        headers=headers,
    )
    assert res_jour.status_code == 200
    assert res_jour.json()["research_flag"] == "JOURNAL_PAPER"

    res_pat = client.patch(
        f"/api/v1/projects/{env['p1_id']}/research-flag",
        json={"research_flag": "PATENT"},
        headers=headers,
    )
    assert res_pat.status_code == 200
    assert res_pat.json()["research_flag"] == "PATENT"

    # Clear flag
    res_clear = client.patch(
        f"/api/v1/projects/{env['p1_id']}/research-flag",
        json={"research_flag": None},
        headers=headers,
    )
    assert res_clear.status_code == 200
    assert res_clear.json()["research_flag"] is None
    assert res_clear.json()["research_flagged_at"] is None
    assert res_clear.json()["research_flagged_by_name"] is None


def test_research_flag_permissions_and_validation(isolated_client):
    client, SessionLocal = isolated_client
    env = _seed_projects(SessionLocal)

    # Student cannot flag
    res_student = client.patch(
        f"/api/v1/projects/{env['p1_id']}/research-flag",
        json={"research_flag": "PATENT"},
        headers=_auth_headers(env["student_email"]),
    )
    assert res_student.status_code == 403

    # Unassigned faculty cannot flag
    res_other = client.patch(
        f"/api/v1/projects/{env['p1_id']}/research-flag",
        json={"research_flag": "PATENT"},
        headers=_auth_headers(env["other_faculty_email"]),
    )
    assert res_other.status_code == 403

    # Invalid flag value rejected with 422
    res_invalid = client.patch(
        f"/api/v1/projects/{env['p1_id']}/research-flag",
        json={"research_flag": "BOOK_CHAPTER"},
        headers=_auth_headers(env["faculty_email"]),
    )
    assert res_invalid.status_code == 422


def test_staff_oversight_filters_by_research_flag(isolated_client):
    client, SessionLocal = isolated_client
    env = _seed_projects(SessionLocal)
    headers = _auth_headers(env["faculty_email"])

    assert client.patch(
        f"/api/v1/projects/{env['p1_id']}/research-flag",
        json={"research_flag": "CONFERENCE_PAPER"},
        headers=headers,
    ).status_code == 200

    assert client.patch(
        f"/api/v1/projects/{env['p2_id']}/research-flag",
        json={"research_flag": "PATENT"},
        headers=headers,
    ).status_code == 200
    # p3 remains unflagged

    res_all = client.get("/api/v1/projects/staff/oversight", headers=headers)
    assert res_all.status_code == 200
    assert len(res_all.json()["items"]) == 3

    res_conf = client.get(
        "/api/v1/projects/staff/oversight?research_flag=CONFERENCE_PAPER",
        headers=headers,
    )
    assert res_conf.status_code == 200
    assert [p["project_id"] for p in res_conf.json()["items"]] == [env["p1_id"]]

    res_any = client.get(
        "/api/v1/projects/staff/oversight?research_flag=ANY_RESEARCH",
        headers=headers,
    )
    assert res_any.status_code == 200
    assert {p["project_id"] for p in res_any.json()["items"]} == {env["p1_id"], env["p2_id"]}

    res_unflagged = client.get(
        "/api/v1/projects/staff/oversight?research_flag=UNFLAGGED",
        headers=headers,
    )
    assert res_unflagged.status_code == 200
    assert [p["project_id"] for p in res_unflagged.json()["items"]] == [env["p3_id"]]

    res_bad = client.get(
        "/api/v1/projects/staff/oversight?research_flag=INVALID",
        headers=headers,
    )
    assert res_bad.status_code == 422
