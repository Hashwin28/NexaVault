"""
Backend tests for Feature 5: Administrator Department Health Analytics.
Covers hand-verified seeded metrics, threshold boundaries (delayed evaluations & inactivity),
department scoping, strict read-only (GET-only) & authorization matrix, no student mark leaks,
and empty department / zero-denominator handling.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.api.v1.endpoints.admin import DELAYED_EVALUATION_DAYS, INACTIVITY_THRESHOLD_DAYS
from app.core.cache import cache
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.main import app
from app.models.group import Group, GroupMembership
from app.models.project import Project
from app.models.review import ResultEntry, Review, ReviewRound, Submission, SubmissionVersion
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
def seed_health_env():
    db = TestingSessionLocal()
    now = datetime.now(timezone.utc)

    admin_cs = User(email="admin_cs@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="CS Admin", role="administrator", department="CS")
    admin_ai = User(email="admin_ai@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="AI Admin", role="administrator", department="AI")
    admin_empty = User(email="admin_bio@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="BIO Admin", role="administrator", department="BIO")
    admin_null = User(email="admin_null@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Null Admin", role="administrator", department=None)
    staff_cs = User(email="staff_cs@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Prof. CS", role="staff", department="CS")
    stu_cs = User(email="stu_cs@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Alice CS", roll_number="23CS01", role="student", department="CS")
    stu_cs_2 = User(email="stu_cs2@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Charlie CS", roll_number="23CS02", role="student", department="CS")
    stu_cs_3 = User(email="stu_cs3@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Dana CS", roll_number="23CS03", role="student", department="CS")
    stu_ai = User(email="stu_ai@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Bob AI", roll_number="23AI01", role="student", department="AI")
    db.add_all([admin_cs, admin_ai, admin_empty, admin_null, staff_cs, stu_cs, stu_cs_2, stu_cs_3, stu_ai])
    db.flush()

    ws_cs_1 = Workspace(id="WS-CS-1", name="Distributed Systems", term="Fall 2026", department="CS", owner_id=staff_cs.id, is_open=True)
    ws_cs_2 = Workspace(id="WS-CS-2", name="Operating Systems", term="Fall 2026", department="CS", owner_id=staff_cs.id, is_open=True)
    ws_ai_1 = Workspace(id="WS-AI-1", name="Deep Learning", term="Fall 2026", department="AI", owner_id=staff_cs.id, is_open=True)
    db.add_all([ws_cs_1, ws_cs_2, ws_ai_1])
    db.flush()
    db.add(WorkspaceStaff(workspace_id=ws_cs_1.id, user_id=staff_cs.id, role="owner"))
    db.add(WorkspaceStaff(workspace_id=ws_cs_2.id, user_id=staff_cs.id, role="owner"))

    from app.models.workspace import WorkspaceMembership

    g1 = Group(workspace_id=ws_cs_1.id, name="Team Alpha", code="ALPHA1", created_by=stu_cs.id)
    g2 = Group(workspace_id=ws_cs_1.id, name="Team Beta", code="BETA01", created_by=stu_cs_2.id)
    g3 = Group(workspace_id=ws_cs_2.id, name="Team Gamma", code="GAMMA1", created_by=stu_cs_3.id)
    g_ai = Group(workspace_id=ws_ai_1.id, name="Team Neural", code="NEUR01", created_by=stu_ai.id)
    db.add_all([g1, g2, g3, g_ai])
    db.flush()
    db.add_all([
        WorkspaceMembership(workspace_id=ws_cs_1.id, user_id=stu_cs.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws_cs_1.id, user_id=stu_cs_2.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws_cs_2.id, user_id=stu_cs_3.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws_ai_1.id, user_id=stu_ai.id, role="STUDENT", status="ACTIVE"),
    ])
    db.flush()
    db.add_all([
        GroupMembership(workspace_id=ws_cs_1.id, group_id=g1.id, user_id=stu_cs.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws_cs_1.id, group_id=g2.id, user_id=stu_cs_2.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws_cs_2.id, group_id=g3.id, user_id=stu_cs_3.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws_ai_1.id, group_id=g_ai.id, user_id=stu_ai.id, status="ACTIVE"),
        WorkspaceGroup(workspace_id=ws_cs_1.id, group_id=g1.id, enrolled_by=stu_cs.id),
        WorkspaceGroup(workspace_id=ws_cs_1.id, group_id=g2.id, enrolled_by=stu_cs_2.id),
        WorkspaceGroup(workspace_id=ws_cs_2.id, group_id=g3.id, enrolled_by=stu_cs_3.id),
        WorkspaceGroup(workspace_id=ws_ai_1.id, group_id=g_ai.id, enrolled_by=stu_ai.id),
    ])

    p_alpha = Project(workspace_id=ws_cs_1.id, group_id=g1.id, name="Proj Alpha", created_by=stu_cs.id, created_at=now - timedelta(days=2))
    p_beta = Project(workspace_id=ws_cs_1.id, group_id=g2.id, name="Proj Beta", created_by=stu_cs.id, created_at=now - timedelta(days=10))
    p_gamma = Project(workspace_id=ws_cs_2.id, group_id=g3.id, name="Proj Gamma", created_by=stu_cs.id, created_at=now - timedelta(days=9))
    p_ai = Project(workspace_id=ws_ai_1.id, group_id=g_ai.id, name="Proj Neural", created_by=stu_ai.id, created_at=now - timedelta(days=12))
    db.add_all([p_alpha, p_beta, p_gamma, p_ai])
    db.flush()

    r1 = ReviewRound(workspace_id=ws_cs_1.id, title="R1", order_index=1, due_date=now - timedelta(days=2), max_score=100.0, weight=50.0, is_open=True)
    r2 = ReviewRound(workspace_id=ws_cs_1.id, title="R2", order_index=2, due_date=now + timedelta(days=5), max_score=100.0, weight=50.0, is_open=True)
    r3 = ReviewRound(workspace_id=ws_cs_2.id, title="R3", order_index=1, due_date=now + timedelta(days=3), max_score=100.0, weight=100.0, is_open=True)
    r_ai = ReviewRound(workspace_id=ws_ai_1.id, title="R-AI", order_index=1, due_date=now + timedelta(days=2), max_score=100.0, weight=100.0, is_open=True)
    db.add_all([r1, r2, r3, r_ai])
    db.flush()

    # Alpha R1: SUBMITTED 1 day ago (0-2 days bucket, not delayed)
    s_a1 = Submission(project_id=p_alpha.id, round_id=r1.id)
    # Alpha R2: APPROVED + published ResultEntry
    s_a2 = Submission(project_id=p_alpha.id, round_id=r2.id)
    # Beta R2: IN_REVIEW 5 days ago (3-7 days bucket, delayed >= 3) - Beta missed R1!
    s_b2 = Submission(project_id=p_beta.id, round_id=r2.id)
    # Gamma R3: SUBMITTED 9 days ago (8+ days bucket, delayed >= 3, inactive >= 7)
    s_g3 = Submission(project_id=p_gamma.id, round_id=r3.id)
    # AI R-AI: SUBMITTED 10 days ago (must not leak to CS)
    s_ai = Submission(project_id=p_ai.id, round_id=r_ai.id)
    db.add_all([s_a1, s_a2, s_b2, s_g3, s_ai])
    db.flush()

    v_a1 = SubmissionVersion(submission_id=s_a1.id, version_number=1, submitted_by=stu_cs.id, status="SUBMITTED", submitted_at=now - timedelta(days=1), created_at=now - timedelta(days=1))
    v_a2 = SubmissionVersion(submission_id=s_a2.id, version_number=1, submitted_by=stu_cs.id, status="APPROVED", submitted_at=now - timedelta(days=1), created_at=now - timedelta(days=1))
    v_b2 = SubmissionVersion(submission_id=s_b2.id, version_number=1, submitted_by=stu_cs.id, status="IN_REVIEW", claimed_by_id=staff_cs.id, submitted_at=now - timedelta(days=5), created_at=now - timedelta(days=5))
    v_g3 = SubmissionVersion(submission_id=s_g3.id, version_number=1, submitted_by=stu_cs.id, status="SUBMITTED", submitted_at=now - timedelta(days=9), created_at=now - timedelta(days=9))
    v_ai = SubmissionVersion(submission_id=s_ai.id, version_number=1, submitted_by=stu_ai.id, status="SUBMITTED", submitted_at=now - timedelta(days=10), created_at=now - timedelta(days=10))
    db.add_all([v_a1, v_a2, v_b2, v_g3, v_ai])
    db.flush()

    rev_a2 = Review(submission_version_id=v_a2.id, reviewer_id=staff_cs.id, status="COMPLETED", feedback="PRIVATE_SCORE_NOTE")
    db.add(rev_a2)
    db.flush()
    db.add(ResultEntry(workspace_id=ws_cs_1.id, review_id=rev_a2.id, student_id=stu_cs.id, round_id=r2.id, score=88.50, row_status="entered", feedback="PRIVATE_SCORE_NOTE", is_released=True, released_at=now))
    db.commit()

    return {
        "admin_cs": admin_cs,
        "admin_ai": admin_ai,
        "admin_empty": admin_empty,
        "admin_null": admin_null,
        "staff_cs": staff_cs,
        "stu_cs": stu_cs,
        "ws_cs_1": ws_cs_1.id,
        "ws_cs_2": ws_cs_2.id,
        "ws_ai_1": ws_ai_1.id,
    }


def test_department_health_hand_verified_metrics_and_no_mark_leaks(seed_health_env):
    res = client.get("/api/v1/admin/department-health", headers=_auth(seed_health_env["admin_cs"]))
    assert res.status_code == 200
    data = res.json()

    assert data["department"] == "CS"
    assert data["thresholds"] == {
        "delayed_evaluation_days": DELAYED_EVALUATION_DAYS,
        "inactivity_threshold_days": INACTIVITY_THRESHOLD_DAYS,
    }

    buckets = {b["label"]: b["count"] for b in data["review_queue_ageing"]["buckets"]}
    assert buckets == {"0-2 days": 1, "3-7 days": 1, "8+ days": 1}
    assert data["review_queue_ageing"]["total_pending"] == 3
    assert data["review_queue_ageing"]["delayed_evaluations_count"] == 2

    stats = data["submission_statistics"]
    assert stats["total_submissions"] == 4
    assert stats["pending_review"] == 2
    assert stats["in_review"] == 1
    assert stats["evaluated"] == 1
    assert stats["published"] == 1
    assert stats["publication_rate_pct"] == 100.0

    assert data["teams_at_risk"]["total_at_risk"] == 2
    risk_names = {item["project_name"] for item in data["teams_at_risk"]["items"]}
    assert risk_names == {"Proj Beta", "Proj Gamma"}

    progress_by_ws = {w["workspace_id"]: w for w in data["workspace_evaluation_progress"]}
    assert set(progress_by_ws.keys()) == {"WS-CS-1", "WS-CS-2"}
    assert progress_by_ws["WS-CS-1"]["expected_submissions"] == 4
    assert progress_by_ws["WS-CS-1"]["submitted_count"] == 3
    assert progress_by_ws["WS-CS-1"]["evaluated_count"] == 1
    assert progress_by_ws["WS-CS-1"]["completion_percentage"] == 25.0
    assert progress_by_ws["WS-CS-2"]["expected_submissions"] == 1
    assert progress_by_ws["WS-CS-2"]["completion_percentage"] == 0.0

    # Ensure AI dept data and individual student scores/feedback are never leaked
    raw_text = res.text
    assert "WS-AI-1" not in raw_text
    assert "Proj Neural" not in raw_text
    assert "88.5" not in raw_text
    assert "PRIVATE_SCORE_NOTE" not in raw_text


def test_department_health_threshold_boundaries():
    db = TestingSessionLocal()
    now = datetime.now(timezone.utc)
    admin = User(email="adm_b@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="B Admin", role="administrator", department="ECE")
    staff = User(email="stf_b@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="B Staff", role="staff", department="ECE")
    stu = User(email="stu_b@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="B Stu", roll_number="23EC01", role="student", department="ECE")
    db.add_all([admin, staff, stu])
    db.flush()

    ws = Workspace(id="WS-ECE-1", name="VLSI", term="Fall 2026", department="ECE", owner_id=staff.id, is_open=True)
    db.add(ws)
    db.flush()
    g1 = Group(workspace_id=ws.id, name="G-Inside", code="GIN1", created_by=stu.id)
    g2 = Group(workspace_id=ws.id, name="G-Outside", code="GOUT1", created_by=stu.id)
    db.add_all([g1, g2])
    db.flush()
    db.add_all([
        WorkspaceGroup(workspace_id=ws.id, group_id=g1.id, enrolled_by=stu.id),
        WorkspaceGroup(workspace_id=ws.id, group_id=g2.id, enrolled_by=stu.id),
    ])

    # Project 1: 6.9 days old (just inside INACTIVITY_THRESHOLD_DAYS=7 -> NOT at risk)
    # Submission 2.9 days old (just inside DELAYED_EVALUATION_DAYS=3 -> NOT delayed)
    p_inside = Project(workspace_id=ws.id, group_id=g1.id, name="P-Inside", created_by=stu.id, created_at=now - timedelta(days=6, hours=21))
    # Project 2: 7.1 days old (just outside INACTIVITY_THRESHOLD_DAYS=7 -> AT RISK)
    # Submission 3.1 days old? Wait: if submission is 3.1d old, last_activity is 3.1d, so use submission 7.1d old for p_outside!
    # Actually test delayed boundary separately with a recent project creation or two rounds:
    p_outside = Project(workspace_id=ws.id, group_id=g2.id, name="P-Outside", created_by=stu.id, created_at=now - timedelta(days=7, hours=3))
    r1 = ReviewRound(workspace_id=ws.id, title="R1", order_index=1, due_date=now + timedelta(days=5), max_score=100.0, weight=100.0, is_open=True)
    db.add_all([p_inside, p_outside, r1])
    db.flush()

    s_in = Submission(project_id=p_inside.id, round_id=r1.id)
    s_out = Submission(project_id=p_outside.id, round_id=r1.id)
    db.add_all([s_in, s_out])
    db.flush()

    # s_in submitted 2.9 days ago -> NOT delayed
    db.add(SubmissionVersion(submission_id=s_in.id, version_number=1, submitted_by=stu.id, status="SUBMITTED", submitted_at=now - timedelta(days=2, hours=21), created_at=now - timedelta(days=2, hours=21)))
    # s_out submitted 3.1 days ago -> delayed (>= 3 days), and let's check inactivity on a 3rd project with no submissions
    db.add(SubmissionVersion(submission_id=s_out.id, version_number=1, submitted_by=stu.id, status="SUBMITTED", submitted_at=now - timedelta(days=3, hours=3), created_at=now - timedelta(days=3, hours=3)))

    g3 = Group(workspace_id=ws.id, name="G-Inact", code="GINACT", created_by=stu.id)
    db.add(g3)
    db.flush()
    db.add(WorkspaceGroup(workspace_id=ws.id, group_id=g3.id, enrolled_by=stu.id))
    p_inact = Project(workspace_id=ws.id, group_id=g3.id, name="P-Inactive", created_by=stu.id, created_at=now - timedelta(days=7, hours=3))
    db.add(p_inact)
    db.commit()

    res = client.get("/api/v1/admin/department-health", headers=_auth(admin))
    assert res.status_code == 200
    data = res.json()
    # Exactly 1 delayed (s_out at 3.1d), s_in at 2.9d is NOT delayed
    assert data["review_queue_ageing"]["delayed_evaluations_count"] == 1
    # Exactly 1 at risk (p_inact at 7.1d); p_inside (2.9d sub) and p_outside (3.1d sub) are active
    assert [i["project_name"] for i in data["teams_at_risk"]["items"]] == ["P-Inactive"]


def test_department_health_auth_matrix_and_read_only(seed_health_env):
    # Cross-department workspace filter returns 404
    res_cross = client.get(
        f"/api/v1/admin/department-health?workspace_id={seed_health_env['ws_ai_1']}",
        headers=_auth(seed_health_env["admin_cs"]),
    )
    assert res_cross.status_code == 404

    # Same-department workspace filter scopes to that workspace
    res_scoped = client.get(
        f"/api/v1/admin/department-health?workspace_id={seed_health_env['ws_cs_2']}",
        headers=_auth(seed_health_env["admin_cs"]),
    )
    assert res_scoped.status_code == 200
    assert [w["workspace_id"] for w in res_scoped.json()["workspace_evaluation_progress"]] == ["WS-CS-2"]

    # Non-admin roles rejected
    assert client.get("/api/v1/admin/department-health", headers=_auth(seed_health_env["staff_cs"])).status_code == 403
    assert client.get("/api/v1/admin/department-health", headers=_auth(seed_health_env["stu_cs"])).status_code == 403
    assert client.get("/api/v1/admin/department-health").status_code == 401

    # Null-department admin fails closed with empty metrics
    res_null = client.get("/api/v1/admin/department-health", headers=_auth(seed_health_env["admin_null"]))
    assert res_null.status_code == 200
    assert res_null.json()["submission_statistics"]["total_submissions"] == 0
    assert res_null.json()["workspace_evaluation_progress"] == []

    # Strictly read-only: non-GET methods rejected with 405
    hdr = _auth(seed_health_env["admin_cs"])
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)("/api/v1/admin/department-health", headers=hdr).status_code == 405


def test_department_health_empty_department_and_zero_denominators(seed_health_env):
    # Empty department
    res_empty = client.get("/api/v1/admin/department-health", headers=_auth(seed_health_env["admin_empty"]))
    assert res_empty.status_code == 200
    d = res_empty.json()
    assert d["review_queue_ageing"]["total_pending"] == 0
    assert d["submission_statistics"]["publication_rate_pct"] == 0.0
    assert d["workspace_evaluation_progress"] == []
    assert d["teams_at_risk"]["total_at_risk"] == 0

    # Add a workspace with 1 project and 0 rounds -> expected_submissions == 0 -> 0.0%
    db = TestingSessionLocal()
    ws_zero = Workspace(id="WS-BIO-0", name="Zero Rounds", term="Fall 2026", department="BIO", owner_id=seed_health_env["staff_cs"].id, is_open=True)
    db.add(ws_zero)
    db.flush()
    g_bio = Group(workspace_id=ws_zero.id, name="Bio Team", code="BIO01", created_by=seed_health_env["stu_cs"].id)
    db.add(g_bio)
    db.flush()
    db.add(WorkspaceGroup(workspace_id=ws_zero.id, group_id=g_bio.id, enrolled_by=seed_health_env["stu_cs"].id))
    db.add(Project(workspace_id=ws_zero.id, group_id=g_bio.id, name="Bio Proj", created_by=seed_health_env["stu_cs"].id))
    db.commit()

    res_zero = client.get("/api/v1/admin/department-health", headers=_auth(seed_health_env["admin_empty"]))
    assert res_zero.status_code == 200
    ws_prog = res_zero.json()["workspace_evaluation_progress"]
    assert len(ws_prog) == 1
    assert ws_prog[0]["expected_submissions"] == 0
    assert ws_prog[0]["completion_percentage"] == 0.0
