"""
Backend tests for Feature 4: Workspace-Specific Results with Weighted Scoring.
Covers weighted contribution math, weights != 100 warning, zero max_score guard,
unevaluated rounds, result history, strict student privacy (raw API leak checks),
and full authorization matrix.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.domain.results_state_machine import compute_weighted_contribution_decimal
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
def seed_results_env():
    db = TestingSessionLocal()
    now = datetime.now(timezone.utc)

    staff_ws = User(email="staff_res@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Prof. Euler", role="staff", department="CS")
    staff_other = User(email="staff_other@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Other Staff", role="staff", department="AI")
    stu_a = User(email="stua@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Alice", roll_number="23CS01", role="student", department="CS")
    stu_b = User(email="stub@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Bob", roll_number="23CS02", role="student", department="CS")
    stu_other = User(email="stuo@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Charlie", roll_number="23AI01", role="student", department="AI")
    admin = User(email="admin@nexavault.edu", hashed_password=hash_password("Pass1234!"), full_name="Dept Admin", role="administrator", department="CS")
    db.add_all([staff_ws, staff_other, stu_a, stu_b, stu_other, admin])
    db.flush()

    ws = Workspace(id="WS-RES-1", name="Distributed Systems", term="Fall 2026", department="CS", owner_id=staff_ws.id, is_open=True)
    ws_warn = Workspace(id="WS-RES-WARN", name="Mismatch Weights", term="Fall 2026", department="CS", owner_id=staff_ws.id, is_open=True)
    db.add_all([ws, ws_warn])
    db.flush()
    db.add_all([
        WorkspaceStaff(workspace_id=ws.id, user_id=staff_ws.id, role="owner"),
        WorkspaceStaff(workspace_id=ws_warn.id, user_id=staff_ws.id, role="owner"),
    ])

    from app.models.workspace import WorkspaceMembership

    g1 = Group(workspace_id=ws.id, name="Team Prime", code="PRIME1", created_by=stu_a.id)
    db.add(g1)
    db.flush()
    db.add_all([
        WorkspaceMembership(workspace_id=ws.id, user_id=stu_a.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws.id, user_id=stu_b.id, role="STUDENT", status="ACTIVE"),
    ])
    db.flush()
    db.add_all([
        GroupMembership(workspace_id=ws.id, group_id=g1.id, user_id=stu_a.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws.id, group_id=g1.id, user_id=stu_b.id, status="ACTIVE"),
    ])
    db.add(WorkspaceGroup(workspace_id=ws.id, group_id=g1.id, enrolled_by=stu_a.id))

    proj = Project(workspace_id=ws.id, group_id=g1.id, name="Raft Cluster", created_by=stu_a.id)
    r1 = ReviewRound(
        workspace_id=ws.id, title="Design Proposal", description="Architecture & invariants",
        order_index=1, due_date=now + timedelta(days=5), max_score=50.0, weight=40.0, is_open=True
    )
    r2 = ReviewRound(
        workspace_id=ws.id, title="Final Implementation", description="Code, tests, benchmarks",
        order_index=2, due_date=now + timedelta(days=10), max_score=100.0, weight=60.0, is_open=True
    )
    r_warn_1 = ReviewRound(workspace_id=ws_warn.id, title="Only Round", order_index=1, due_date=now + timedelta(days=5), max_score=100.0, weight=35.0, is_open=True)
    db.add_all([proj, r1, r2, r_warn_1])
    db.commit()

    return {
        "ws_id": ws.id,
        "ws_warn_id": ws_warn.id,
        "project_id": proj.id,
        "r1_id": r1.id,
        "r2_id": r2.id,
        "staff_ws": staff_ws,
        "staff_other": staff_other,
        "stu_a": stu_a,
        "stu_b": stu_b,
        "stu_other": stu_other,
        "admin": admin,
    }


def test_weighted_contribution_zero_max_guard():
    assert compute_weighted_contribution_decimal(Decimal("10.0"), Decimal("0.0"), Decimal("50.0")) == Decimal("0.00")
    assert compute_weighted_contribution_decimal(None, Decimal("100.0"), Decimal("50.0")) == Decimal("0.00")
    assert compute_weighted_contribution_decimal(Decimal("40.0"), Decimal("50.0"), Decimal("40.0")) == Decimal("32.00")


def test_weighted_scoring_partial_publication_privacy_and_history(seed_results_env):
    ws_id = seed_results_env["ws_id"]
    pid = seed_results_env["project_id"]
    r1_id = seed_results_env["r1_id"]
    r2_id = seed_results_env["r2_id"]
    stu_a_hdr = _auth(seed_results_env["stu_a"])
    stu_other_hdr = _auth(seed_results_env["stu_other"])
    staff_hdr = _auth(seed_results_env["staff_ws"])

    # Submit & evaluate R1 and R2
    sub1 = client.post(f"/api/v1/projects/{pid}/rounds/{r1_id}/submissions", headers=stu_a_hdr, json={"notes": "r1", "is_draft": False}).json()
    v1_id = sub1["latest_version"]["id"]
    assert client.post(f"/api/v1/reviews/{v1_id}/claim", headers=staff_hdr).status_code == 200
    assert client.post(
        f"/api/v1/reviews/{v1_id}/evaluate",
        headers=staff_hdr,
        json={
            "verdict": "APPROVED",
            "feedback": "Clean architecture",
            "student_scores": [
                {"user_id": seed_results_env["stu_a"].id, "score": 40.0},
                {"user_id": seed_results_env["stu_b"].id, "score": 35.0},
            ],
        },
    ).status_code == 200

    sub2 = client.post(f"/api/v1/projects/{pid}/rounds/{r2_id}/submissions", headers=stu_a_hdr, json={"notes": "r2", "is_draft": False}).json()
    v2_id = sub2["latest_version"]["id"]
    assert client.post(f"/api/v1/reviews/{v2_id}/claim", headers=staff_hdr).status_code == 200
    assert client.post(
        f"/api/v1/reviews/{v2_id}/evaluate",
        headers=staff_hdr,
        json={
            "verdict": "APPROVED",
            "feedback": "SECRET_UNPUBLISHED_FEEDBACK",
            "student_scores": [
                {"user_id": seed_results_env["stu_a"].id, "score": 77.77},
                {"user_id": seed_results_env["stu_b"].id, "score": 66.66},
            ],
        },
    ).status_code == 200

    # Publish ONLY Round 1 (Submit -> Approve -> Publish with confirm=true)
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{r1_id}/submit-review", headers=staff_hdr).status_code == 200
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{r1_id}/approve", headers=staff_hdr).status_code == 200
    pub1 = client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{r1_id}/publish", json={"confirm": True}, headers=staff_hdr)
    assert pub1.status_code == 200

    # RAW API LEAK CHECK: Student sees R1 weighted score ONLY; R2 is strictly neutral
    me_resp = client.get("/api/v1/results/me", headers=stu_a_hdr)
    assert me_resp.status_code == 200
    raw_json = me_resp.text
    assert "77.77" not in raw_json
    assert "66.66" not in raw_json
    assert "SECRET_UNPUBLISHED_FEEDBACK" not in raw_json

    ws_data = me_resp.json()["workspaces"][0]
    assert ws_data["weighted_earned"] == 32.0  # (40/50)*40
    assert ws_data["weighted_published_max"] == 40.0
    assert ws_data["weighted_total_configured"] == 100.0
    assert ws_data["percentage"] == 80.0
    assert ws_data["has_pending_rounds"] is True
    assert ws_data["total_label"] == "Partial Total (Published Rounds Only)"
    assert len(ws_data["rounds"]) == 2
    assert ws_data["rounds"][0]["publication_status"] == "PUBLISHED"
    assert ws_data["rounds"][0]["criteria"] == "Architecture & invariants"
    assert ws_data["rounds"][1]["publication_status"] == "NOT_YET_PUBLISHED"
    assert ws_data["rounds"][1]["score"] is None
    assert ws_data["rounds"][1]["feedback"] is None
    assert ws_data["rounds"][1]["history"] == []

    # Other student sees nothing from WS-RES-1
    other_resp = client.get("/api/v1/results/me", headers=stu_other_hdr).json()
    assert other_resp["workspaces"] == []

    # Staff sees all rounds (R1 published, R2 draft) + weighted total
    staff_ledger = client.get(f"/api/v1/results/workspace/{ws_id}", headers=staff_hdr).json()
    assert staff_ledger["weight_warning"] is None
    assert staff_ledger["total_weight_configured"] == 100.0
    stu_a_row = next(s for s in staff_ledger["students"] if s["student_id"] == seed_results_env["stu_a"].id)
    # 32.0 + (77.77/100)*60 = 32.0 + 46.66 = 78.66
    assert stu_a_row["weighted_total"] == pytest.approx(78.66, abs=0.01)

    # Publish R2 & correct R1 score -> verify history & final weighted total
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{r2_id}/submit-review", headers=staff_hdr).status_code == 200
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{r2_id}/approve", headers=staff_hdr).status_code == 200
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{r2_id}/publish", json={"confirm": True}, headers=staff_hdr).status_code == 200
    r1_entry_id = stu_a_row["rounds"][str(r1_id)]["result_entry_id"]
    corr = client.patch(
        f"/api/v1/results/{r1_entry_id}/correct",
        headers=staff_hdr,
        json={"new_score": 45.0, "reason": "Regraded invariant proof"},
    )
    assert corr.status_code == 200

    me_final = client.get("/api/v1/results/me", headers=stu_a_hdr).json()["workspaces"][0]
    assert me_final["has_pending_rounds"] is False
    assert me_final["total_label"] == "Final Weighted Total"
    # (45/50)*40 = 36.0 + 46.66 = 82.66
    assert me_final["weighted_earned"] == pytest.approx(82.66, abs=0.01)
    assert [h["event_type"] for h in me_final["rounds"][0]["history"]] == ["PUBLISHED", "CORRECTED"]


def test_weights_not_summing_to_100_warning_and_rbac(seed_results_env):
    ws_warn_id = seed_results_env["ws_warn_id"]
    ws_id = seed_results_env["ws_id"]
    staff_hdr = _auth(seed_results_env["staff_ws"])

    warn_ledger = client.get(f"/api/v1/results/workspace/{ws_warn_id}", headers=staff_hdr)
    assert warn_ledger.status_code == 200
    assert "35.0%" in warn_ledger.json()["weight_warning"]

    # Authorization matrix
    assert client.get("/api/v1/results/me").status_code == 401
    assert client.get(f"/api/v1/results/workspace/{ws_id}").status_code == 401
    assert client.get(f"/api/v1/results/workspace/{ws_id}", headers=_auth(seed_results_env["stu_a"])).status_code == 403
    assert client.get(f"/api/v1/results/workspace/{ws_id}", headers=_auth(seed_results_env["admin"])).status_code == 403
    assert client.get("/api/v1/results/me", headers=_auth(seed_results_env["admin"])).status_code == 403
    assert client.get(f"/api/v1/results/workspace/{ws_id}", headers=_auth(seed_results_env["staff_other"])).status_code == 404
