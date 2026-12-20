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


def _seed_group_workspace(SessionLocal):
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
        s1 = User(
            full_name="Student One",
            email=f"s1_{uid}@test.edu",
            hashed_password=hash_password("Pass1234!"),
            role="student",
            is_active=True,
        )
        s2 = User(
            full_name="Student Two",
            email=f"s2_{uid}@test.edu",
            hashed_password=hash_password("Pass1234!"),
            role="student",
            is_active=True,
        )
        db.add_all([faculty, s1, s2])
        db.flush()

        ws = Workspace(id=f"WS_{uid}", name="Capstone", term="Fall 2026", owner_id=faculty.id)
        db.add(ws)
        db.flush()
        db.add(WorkspaceStaff(workspace_id=ws.id, user_id=faculty.id))

        from app.models.workspace import WorkspaceMembership

        grp = Group(workspace_id=ws.id, name=f"Team {uid}", code=f"TM{uid}", created_by=s1.id)
        db.add(grp)
        db.flush()
        db.add_all([
            WorkspaceMembership(workspace_id=ws.id, user_id=s1.id, role="STUDENT", status="ACTIVE"),
            WorkspaceMembership(workspace_id=ws.id, user_id=s2.id, role="STUDENT", status="ACTIVE"),
        ])
        db.flush()
        db.add_all([
            GroupMembership(workspace_id=ws.id, group_id=grp.id, user_id=s1.id, status="ACTIVE"),
            GroupMembership(workspace_id=ws.id, group_id=grp.id, user_id=s2.id, status="ACTIVE"),
            WorkspaceGroup(workspace_id=ws.id, group_id=grp.id, enrolled_by=s1.id),
        ])
        db.commit()
        return {
            "faculty_email": faculty.email,
            "student_email": s1.email,
            "workspace_id": ws.id,
        }
    finally:
        db.close()


def test_project_abstract_word_count_and_faculty_overview(isolated_client):
    client, SessionLocal = isolated_client
    env = _seed_group_workspace(SessionLocal)
    s_headers = _auth_headers(env["student_email"])
    f_headers = _auth_headers(env["faculty_email"])

    # Too short (299 words)
    short_abstract = " ".join(["research"] * 299)
    res_short = client.post(
        "/api/v1/projects/",
        json={
            "workspace_id": env["workspace_id"],
            "name": "Short Abstract Project",
            "abstract": short_abstract,
        },
        headers=s_headers,
    )
    assert res_short.status_code == 422

    # Too long (501 words)
    long_abstract = " ".join(["research"] * 501)
    res_long = client.post(
        "/api/v1/projects/",
        json={
            "workspace_id": env["workspace_id"],
            "name": "Long Abstract Project",
            "abstract": long_abstract,
        },
        headers=s_headers,
    )
    assert res_long.status_code == 422

    # Valid (350 words)
    valid_abstract = " ".join(["research"] * 350)
    res_ok = client.post(
        "/api/v1/projects/",
        json={
            "workspace_id": env["workspace_id"],
            "name": "Valid Abstract Project",
            "description": "Short summary",
            "abstract": valid_abstract,
        },
        headers=s_headers,
    )
    assert res_ok.status_code == 201, res_ok.text
    proj_id = res_ok.json()["id"]
    assert res_ok.json()["abstract"] == valid_abstract

    # Faculty oversight overview returns abstract
    res_oversight = client.get(f"/api/v1/projects/{proj_id}/oversight", headers=f_headers)
    assert res_oversight.status_code == 200
    assert res_oversight.json()["project"]["abstract"] == valid_abstract
