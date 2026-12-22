"""
Cross-Portal End-to-End Integration Test (Features 1-6).
Verifies the full academic lifecycle across Student, Staff, and Administrator portals
in an isolated SQLite database with mocked GitHub API responses.
"""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.core.cache import cache
from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.main import app
from app.models.group import Group, GroupMembership
from app.models.project import Project
from app.models.review import ReviewRound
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


def _auth(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(subject=user.email)}"}


def test_full_six_feature_cross_portal_e2e_flow(monkeypatch):
    db = TestingSessionLocal()
    now = datetime.now(timezone.utc)

    staff = User(email="e2e_staff@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Prof. E2E", role="staff", department="CS")
    student = User(email="e2e_stu@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Alice E2E", roll_number="23CS99", role="student", department="CS", github_username="alice-e2e")
    student2 = User(email="e2e_stu2@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Bob E2E", roll_number="23CS98", role="student", department="CS")
    admin = User(email="e2e_admin@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Admin E2E", role="administrator", department="CS")
    other_stu = User(email="e2e_other@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Other AI", roll_number="23AI99", role="student", department="AI")
    db.add_all([staff, student, student2, admin, other_stu])
    db.flush()

    ws = Workspace(id="WS-E2E", name="Capstone CS", term="Fall 2026", department="CS", owner_id=staff.id, is_open=True)
    db.add(ws)
    db.flush()
    db.add(WorkspaceStaff(workspace_id=ws.id, user_id=staff.id, role="owner"))

    from app.models.workspace import WorkspaceMembership

    group = Group(workspace_id=ws.id, name="Team E2E", code="E2E001", created_by=student.id)
    db.add(group)
    db.flush()
    db.add_all([
        WorkspaceMembership(workspace_id=ws.id, user_id=student.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws.id, user_id=student2.id, role="STUDENT", status="ACTIVE"),
    ])
    db.flush()
    db.add_all([
        GroupMembership(workspace_id=ws.id, group_id=group.id, user_id=student.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws.id, group_id=group.id, user_id=student2.id, status="ACTIVE"),
    ])
    db.add(WorkspaceGroup(workspace_id=ws.id, group_id=group.id, enrolled_by=student.id))

    project = Project(workspace_id=ws.id, group_id=group.id, name="NexaVault E2E", created_by=student.id)
    r1 = ReviewRound(workspace_id=ws.id, title="Round 1", description="Design rubric", order_index=1, due_date=now + timedelta(days=3), max_score=50.0, weight=40.0, is_open=True)
    r2 = ReviewRound(workspace_id=ws.id, title="Round 2", description="Final rubric", order_index=2, due_date=now + timedelta(days=10), max_score=100.0, weight=60.0, is_open=True)
    notice = WorkspaceNotice(workspace_id=ws.id, title="E2E Pinned Notice", body="Submit before Friday", is_pinned=True, expires_at=now + timedelta(days=2), author_id=staff.id)
    db.add_all([project, r1, r2, notice])
    db.commit()

    # Feature 1: Student & Staff dashboard deadlines & notices
    for hdr in (_auth(student), _auth(staff)):
        d_res = client.get("/api/v1/workspaces/dashboard/deadlines", headers=hdr)
        n_res = client.get("/api/v1/workspaces/dashboard/notices", headers=hdr)
        assert d_res.status_code == 200 and len(d_res.json()["items"]) == 2
        assert n_res.status_code == 200 and n_res.json()["items"][0]["title"] == "E2E Pinned Notice"

    # Feature 2: Feedback thread exchange + milestone status change
    upd = client.post(f"/api/v1/projects/{project.id}/updates", headers=_auth(student), json={"content": "Initial draft ready for feedback"})
    assert upd.status_code == 201
    rep = client.post(f"/api/v1/projects/{project.id}/updates/{upd.json()['id']}/comments", headers=_auth(staff), json={"content": "Please add benchmarks"})
    assert rep.status_code == 201
    st_ch = client.patch(f"/api/v1/projects/{project.id}/milestone-status", headers=_auth(student), json={"milestone_status": "READY_FOR_REVIEW"})
    assert st_ch.status_code == 200
    thr = client.get(f"/api/v1/projects/{project.id}/thread", headers=_auth(staff))
    assert thr.status_code == 200 and thr.json()["milestone_status"] == "READY_FOR_REVIEW"

    # Feature 3: Submit -> Request Revision -> Resubmit with changelog & checklist -> Compare -> Evaluate
    s1 = client.post(f"/api/v1/projects/{project.id}/rounds/{r1.id}/submissions", headers=_auth(student), json={"notes": "v1 notes", "link": "https://example.com/v1", "is_draft": False})
    assert s1.status_code in (200, 201), s1.text
    v1_id = s1.json()["latest_version"]["id"]
    assert client.post(f"/api/v1/reviews/{v1_id}/claim", headers=_auth(staff)).status_code == 200
    assert client.post(f"/api/v1/reviews/{v1_id}/evaluate", headers=_auth(staff), json={"verdict": "REVISION_REQUESTED", "feedback": "Fix architecture diagram"}).status_code == 200

    s2 = client.post(
        f"/api/v1/projects/{project.id}/rounds/{r1.id}/submissions",
        headers=_auth(student),
        json={
            "notes": "v2 updated notes",
            "link": "https://example.com/v2",
            "changelog": "Updated architecture diagram",
            "readiness_checklist": {"addressed_feedback": True, "links_accessible": True, "commit_up_to_date": True, "changes_summarized": True},
            "is_draft": False,
        },
    )
    assert s2.status_code in (200, 201), s2.text
    v2_id = s2.json()["latest_version"]["id"]
    sub_id = s2.json()["id"]

    cmp_res = client.get(f"/api/v1/submissions/{sub_id}/compare", headers=_auth(staff))
    assert cmp_res.status_code == 200 and cmp_res.json()["target_version"]["version_number"] == 2

    assert client.post(f"/api/v1/reviews/{v2_id}/claim", headers=_auth(staff)).status_code == 200
    assert client.post(
        f"/api/v1/reviews/{v2_id}/evaluate",
        headers=_auth(staff),
        json={
            "verdict": "APPROVED",
            "feedback": "R1 Approved",
            "student_scores": [
                {"user_id": student.id, "score": 40.0},
                {"user_id": student2.id, "score": 38.0},
            ],
        },
    ).status_code == 200

    # R2 evaluated but NOT published (must never leak to student)
    s_r2 = client.post(f"/api/v1/projects/{project.id}/rounds/{r2.id}/submissions", headers=_auth(student), json={"notes": "r2", "is_draft": False})
    v_r2_id = s_r2.json()["latest_version"]["id"]
    assert client.post(f"/api/v1/reviews/{v_r2_id}/claim", headers=_auth(staff)).status_code == 200
    assert client.post(
        f"/api/v1/reviews/{v_r2_id}/evaluate",
        headers=_auth(staff),
        json={
            "verdict": "APPROVED",
            "feedback": "UNPUBLISHED_E2E_SECRET",
            "student_scores": [
                {"user_id": student.id, "score": 88.88},
                {"user_id": student2.id, "score": 77.77},
            ],
        },
    ).status_code == 200

    # Feature 4: Submit -> Approve -> Publish R1 only (confirm=true)
    assert client.post(f"/api/v1/results/workspace/{ws.id}/rounds/{r1.id}/submit-review", headers=_auth(staff)).status_code == 200
    assert client.post(f"/api/v1/results/workspace/{ws.id}/rounds/{r1.id}/approve", headers=_auth(staff)).status_code == 200
    assert client.post(f"/api/v1/results/workspace/{ws.id}/rounds/{r1.id}/publish", json={"confirm": True}, headers=_auth(staff)).status_code == 200
    stu_res = client.get("/api/v1/results/me", headers=_auth(student))
    assert stu_res.status_code == 200
    assert "88.88" not in stu_res.text and "UNPUBLISHED_E2E_SECRET" not in stu_res.text
    ws_group = stu_res.json()["workspaces"][0]
    assert ws_group["weighted_earned"] == 32.0  # (40/50)*40
    assert ws_group["has_pending_rounds"] is True

    # Feature 5: Administrator reviews department health (read-only, no student marks)
    adm_res = client.get("/api/v1/admin/department-health", headers=_auth(admin))
    assert adm_res.status_code == 200
    assert adm_res.json()["submission_statistics"]["published"] == 1
    assert "88.88" not in adm_res.text and "UNPUBLISHED_E2E_SECRET" not in adm_res.text

    # Feature 6: Staff connects & views GitHub contribution analytics (mocked API)
    monkeypatch.setattr(settings, "GITHUB_API_TOKEN", "ghp_e2e_secret")

    class _MockClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def close(self):
            pass

        def get(self, url, headers=None, params=None):
            req = httpx.Request("GET", url, params=params)
            if url.endswith("/repos/nexa/e2e-repo"):
                return httpx.Response(200, request=req, json={"id": 1, "full_name": "nexa/e2e-repo", "default_branch": "main", "private": False})
            return httpx.Response(
                200,
                request=req,
                json=[
                    {"sha": "c1", "commit": {"message": "init", "author": {"name": "Alice", "email": "a@e2e.edu", "date": "2026-10-01T10:00:00Z"}}, "author": {"id": 10, "login": "alice-e2e"}},
                    {"sha": "b1", "commit": {"message": "bot", "author": {"name": "dependabot[bot]", "email": "bot@users.noreply.github.com", "date": "2026-10-01T11:00:00Z"}}, "author": {"id": 99, "login": "dependabot[bot]", "type": "Bot"}},
                ],
            )

    monkeypatch.setattr("app.services.github_analytics_service.httpx.Client", _MockClient)
    gh_link = client.put(f"/api/v1/projects/{project.id}/github/repository", headers=_auth(staff), json={"repo_url": "https://github.com/nexa/e2e-repo"})
    assert gh_link.status_code == 200
    assert gh_link.json()["total_commits"] == 1
    assert "ghp_e2e_secret" not in gh_link.text

    # Cross-department / wrong-role rejection check
    assert client.get(f"/api/v1/projects/{project.id}/github/analytics", headers=_auth(other_stu)).status_code == 403
    assert client.get("/api/v1/admin/department-health", headers=_auth(staff)).status_code == 403
