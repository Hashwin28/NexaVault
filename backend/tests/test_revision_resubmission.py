"""
Backend tests for Feature 3: Revision Comparison & Resubmission Workflow.
Covers full submit -> revision requested -> checklist/changelog validation ->
resubmit -> compare -> re-evaluate lifecycle, version preservation,
first-submission/multiple-revision/unchanged/missing edge cases,
and strict authorization matrix.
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
from app.models.review import ReviewRound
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
def seed_revision_env():
    db = TestingSessionLocal()
    now = datetime.now(timezone.utc)

    staff_ws = User(email="staff1@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Reviewer One", role="staff", department="CS")
    staff_other = User(email="staff2@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Other Staff", role="staff", department="AI")
    stu1_a = User(email="s1a@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Alice", role="student", department="CS")
    stu1_b = User(email="s1b@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Aaron", role="student", department="CS")
    stu2 = User(email="s2@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Bob Team2", role="student", department="CS")
    admin_cs = User(email="admin@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Dept Admin", role="administrator", department="CS")
    db.add_all([staff_ws, staff_other, stu1_a, stu1_b, stu2, admin_cs])
    db.flush()

    ws = Workspace(id="WS-REV", name="Revision Lab", term="Fall 2026", department="CS", owner_id=staff_ws.id, is_open=True)
    db.add(ws)
    db.flush()
    db.add(WorkspaceStaff(workspace_id=ws.id, user_id=staff_ws.id, role="owner"))

    from app.models.workspace import WorkspaceMembership

    g1 = Group(workspace_id=ws.id, name="Team Alpha", code="ALPHA1", created_by=stu1_a.id)
    g2 = Group(workspace_id=ws.id, name="Team Beta", code="BETA1", created_by=stu2.id)
    db.add_all([g1, g2])
    db.flush()

    db.add_all([
        WorkspaceMembership(workspace_id=ws.id, user_id=stu1_a.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws.id, user_id=stu1_b.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws.id, user_id=stu2.id, role="STUDENT", status="ACTIVE"),
    ])
    db.flush()

    db.add_all([
        GroupMembership(workspace_id=ws.id, group_id=g1.id, user_id=stu1_a.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws.id, group_id=g1.id, user_id=stu1_b.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws.id, group_id=g2.id, user_id=stu2.id, status="ACTIVE"),
    ])
    db.add_all([
        WorkspaceGroup(workspace_id=ws.id, group_id=g1.id, enrolled_by=stu1_a.id),
        WorkspaceGroup(workspace_id=ws.id, group_id=g2.id, enrolled_by=stu2.id),
    ])

    proj = Project(workspace_id=ws.id, group_id=g1.id, name="Revision Engine", created_by=stu1_a.id)
    rnd = ReviewRound(workspace_id=ws.id, title="Round 1", order_index=1, due_date=now + timedelta(days=5), max_score=100, is_open=True)
    db.add_all([proj, rnd])
    db.commit()

    return {
        "project_id": proj.id,
        "round_id": rnd.id,
        "staff_ws": staff_ws,
        "staff_other": staff_other,
        "stu1_a": stu1_a,
        "stu1_b": stu1_b,
        "stu2": stu2,
        "admin_cs": admin_cs,
    }


def test_full_revision_resubmission_and_comparison_lifecycle(seed_revision_env):
    pid = seed_revision_env["project_id"]
    rid = seed_revision_env["round_id"]
    stu_hdr = _auth(seed_revision_env["stu1_a"])
    staff_hdr = _auth(seed_revision_env["staff_ws"])

    # 1. Initial submission (v1)
    s1 = client.post(
        f"/api/v1/projects/{pid}/rounds/{rid}/submissions",
        headers=stu_hdr,
        json={
            "notes": "Initial draft implementation",
            "link": "https://example.com/v1",
            "github_commit_sha": "111aaaa",
            "is_draft": False,
        },
    )
    assert s1.status_code == 201
    sub_id = s1.json()["id"]
    v1_id = s1.json()["latest_version"]["id"]

    # First submission comparison -> has_previous=False
    cmp_first = client.get(f"/api/v1/submissions/{sub_id}/compare", headers=staff_hdr)
    assert cmp_first.status_code == 200
    assert cmp_first.json()["has_previous"] is False
    assert cmp_first.json()["status_trail"] == ["Submitted (v1)"]

    # 2. Staff claims & requests revision
    assert client.post(f"/api/v1/reviews/{v1_id}/claim", headers=staff_hdr).status_code == 200
    rev1 = client.post(
        f"/api/v1/reviews/{v1_id}/evaluate",
        headers=staff_hdr,
        json={"verdict": "REVISION_REQUESTED", "feedback": "Please add unit tests and update README."},
    )
    assert rev1.status_code == 200

    # 3. Student resubmission blocked when checklist incomplete or changelog missing
    bad_no_checklist = client.post(
        f"/api/v1/projects/{pid}/rounds/{rid}/submissions",
        headers=stu_hdr,
        json={"notes": "Updated", "changelog": "Added tests", "is_draft": False},
    )
    assert bad_no_checklist.status_code == 400
    assert "checklist" in bad_no_checklist.json()["detail"].lower()

    bad_partial_checklist = client.post(
        f"/api/v1/projects/{pid}/rounds/{rid}/submissions",
        headers=stu_hdr,
        json={
            "notes": "Updated",
            "changelog": "Added tests",
            "readiness_checklist": {
                "addressed_feedback": True,
                "links_accessible": True,
                "commit_up_to_date": False,
                "changes_summarized": True,
            },
            "is_draft": False,
        },
    )
    assert bad_partial_checklist.status_code == 400

    bad_no_changelog = client.post(
        f"/api/v1/projects/{pid}/rounds/{rid}/submissions",
        headers=stu_hdr,
        json={
            "notes": "Updated",
            "readiness_checklist": {
                "addressed_feedback": True,
                "links_accessible": True,
                "commit_up_to_date": True,
                "changes_summarized": True,
            },
            "is_draft": False,
        },
    )
    assert bad_no_changelog.status_code == 400
    assert "changelog" in bad_no_changelog.json()["detail"].lower()

    # Oversized changelog and invalid URL rejected
    assert client.post(
        f"/api/v1/projects/{pid}/rounds/{rid}/submissions",
        headers=stu_hdr,
        json={"notes": "x", "changelog": "c" * 1501, "is_draft": False},
    ).status_code == 422
    assert client.post(
        f"/api/v1/projects/{pid}/rounds/{rid}/submissions",
        headers=stu_hdr,
        json={"notes": "x", "link": "javascript:alert(1)", "is_draft": False},
    ).status_code == 422

    # 4. Valid resubmission (v2) keeping link unchanged, updating notes & commit, adding changelog
    full_checklist = {
        "addressed_feedback": True,
        "links_accessible": True,
        "commit_up_to_date": True,
        "changes_summarized": True,
    }
    s2 = client.post(
        f"/api/v1/projects/{pid}/rounds/{rid}/submissions",
        headers=stu_hdr,
        json={
            "notes": "Updated implementation with full pytest suite",
            "link": "https://example.com/v1",
            "github_commit_sha": "222bbbb",
            "changelog": "Added 12 unit tests and updated README setup steps.",
            "readiness_checklist": full_checklist,
            "is_draft": False,
        },
    )
    assert s2.status_code == 201
    s2_data = s2.json()
    assert len(s2_data["versions"]) == 2  # v1 preserved, never overwritten
    assert s2_data["versions"][0]["version_number"] == 1
    assert s2_data["versions"][1]["version_number"] == 2
    v2_id = s2_data["latest_version"]["id"]

    # 5. Staff compares v1 vs v2
    cmp_v2 = client.get(f"/api/v1/submissions/{sub_id}/compare", headers=staff_hdr)
    assert cmp_v2.status_code == 200
    cmp_data = cmp_v2.json()
    assert cmp_data["has_previous"] is True
    assert cmp_data["base_version"]["version_number"] == 1
    assert cmp_data["target_version"]["version_number"] == 2
    diffs_by_field = {d["field"]: d for d in cmp_data["diffs"]}
    assert diffs_by_field["notes"]["changed"] is True
    assert diffs_by_field["link"]["changed"] is False
    assert diffs_by_field["github_commit_sha"]["changed"] is True
    assert diffs_by_field["changelog"]["changed"] is True
    assert cmp_data["status_trail"] == [
        "Submitted (v1)",
        "Revision Requested",
        "Resubmitted (v2)",
    ]

    # 6. Staff re-evaluates v2 as APPROVED (unpublished marks)
    assert client.post(f"/api/v1/reviews/{v2_id}/claim", headers=staff_hdr).status_code == 200
    rev2 = client.post(
        f"/api/v1/reviews/{v2_id}/evaluate",
        headers=staff_hdr,
        json={
            "verdict": "APPROVED",
            "feedback": "Great improvements!",
            "student_scores": [
                {"user_id": seed_revision_env["stu1_a"].id, "score": 87.5},
                {"user_id": seed_revision_env["stu1_b"].id, "score": 83.5},
            ],
        },
    )
    assert rev2.status_code == 200

    # Student compare still shows status trail & feedback without leaking unpublished scores
    cmp_stu = client.get(f"/api/v1/submissions/{sub_id}/compare", headers=stu_hdr)
    assert cmp_stu.status_code == 200
    raw_text = cmp_stu.text
    assert "87.5" not in raw_text
    assert "83.5" not in raw_text
    assert "score" not in cmp_stu.json()["target_version"]
    assert "Re-evaluated (Approved)" in cmp_stu.json()["status_trail"]


def test_comparison_authorization_matrix(seed_revision_env):
    pid = seed_revision_env["project_id"]
    rid = seed_revision_env["round_id"]
    stu_hdr = _auth(seed_revision_env["stu1_a"])
    sub_id = client.post(
        f"/api/v1/projects/{pid}/rounds/{rid}/submissions",
        headers=stu_hdr,
        json={"notes": "v1", "is_draft": False},
    ).json()["id"]

    assert client.get(f"/api/v1/submissions/{sub_id}/compare").status_code == 401
    for bad_key in ["stu2", "staff_other", "admin_cs"]:
        assert client.get(
            f"/api/v1/submissions/{sub_id}/compare",
            headers=_auth(seed_revision_env[bad_key]),
        ).status_code == 403
