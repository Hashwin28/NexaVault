import uuid
import pytest
from datetime import datetime, timezone, timedelta
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.db.session import SessionLocal
from app.core.security import hash_password, create_access_token
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceStaff, WorkspaceGroup
from app.models.group import Group, GroupMembership
from app.models.project import Project
from app.models.review import ReviewRound
from app.core.cache import cache

client = TestClient(app)


@pytest.fixture
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def auth_headers(email: str) -> dict:
    return {"Authorization": f"Bearer {create_access_token(subject=email)}"}


@pytest.fixture
def results_env(db_session: Session):
    cache.clear()
    uid = uuid.uuid4().hex[:8].upper()

    staff = User(
        email=f"staff_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name=f"Prof. Vance {uid}",
        role="staff",
        is_active=True,
    )
    other_staff = User(
        email=f"other_staff_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name=f"Prof. Other {uid}",
        role="staff",
        is_active=True,
    )
    # Create students in intentionally non-sorted roll number order to test DB ordering
    s_g1_b = User(
        email=f"s1b_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Ananya Rao",
        roll_number=f"23CS014-{uid}",
        role="student",
        is_active=True,
    )
    s_g1_a = User(
        email=f"s1a_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Aarav Menon",
        roll_number=f"23CS001-{uid}",
        role="student",
        is_active=True,
    )
    s_g2_b = User(
        email=f"s2b_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Arjun Das",
        roll_number=f"23CS018-{uid}",
        role="student",
        is_active=True,
    )
    s_g2_a = User(
        email=f"s2a_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Diya Nair",
        roll_number=f"23CS003-{uid}",
        role="student",
        is_active=True,
    )
    db_session.add_all([staff, other_staff, s_g1_b, s_g1_a, s_g2_b, s_g2_a])
    db_session.flush()

    ws = Workspace(
        id=f"CS301-{uid}",
        name="Distributed Systems Studio",
        term="Fall 2026",
        owner_id=staff.id,
        is_open=True,
    )
    db_session.add(ws)
    db_session.flush()
    db_session.add(WorkspaceStaff(workspace_id=ws.id, user_id=staff.id, role="owner"))

    from app.models.workspace import WorkspaceMembership

    g1 = Group(workspace_id=ws.id, name="Team Kestrel", code=f"GRP1-{uid}", created_by=s_g1_a.id)
    g2 = Group(workspace_id=ws.id, name="Team Quorum", code=f"GRP2-{uid}", created_by=s_g2_a.id)
    db_session.add_all([g1, g2])
    db_session.flush()

    db_session.add_all([
        WorkspaceMembership(workspace_id=ws.id, user_id=s_g1_b.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws.id, user_id=s_g1_a.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws.id, user_id=s_g2_b.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws.id, user_id=s_g2_a.id, role="STUDENT", status="ACTIVE"),
    ])
    db_session.flush()

    # Enroll Group 2 BEFORE Group 1 in WorkspaceGroup to verify Group.id ASC ordering!
    db_session.add(WorkspaceGroup(workspace_id=ws.id, group_id=g2.id, enrolled_by=s_g2_a.id))
    db_session.add(WorkspaceGroup(workspace_id=ws.id, group_id=g1.id, enrolled_by=s_g1_a.id))

    db_session.add_all([
        GroupMembership(workspace_id=ws.id, group_id=g1.id, user_id=s_g1_b.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws.id, group_id=g1.id, user_id=s_g1_a.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws.id, group_id=g2.id, user_id=s_g2_b.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws.id, group_id=g2.id, user_id=s_g2_a.id, status="ACTIVE"),
    ])

    p1 = Project(name="Raft Consensus", workspace_id=ws.id, group_id=g1.id, created_by=s_g1_a.id)
    p2 = Project(name="Quorum KV Store", workspace_id=ws.id, group_id=g2.id, created_by=s_g2_a.id)
    db_session.add_all([p1, p2])

    rnd = ReviewRound(
        workspace_id=ws.id,
        title="Round 1: Architecture & Demo",
        order_index=1,
        due_date=datetime.now(timezone.utc) + timedelta(days=7),
        max_score=50.0,
        is_open=True,
    )
    db_session.add(rnd)
    db_session.commit()

    return {
        "staff": staff,
        "other_staff": other_staff,
        "ws": ws,
        "round": rnd,
        "g1": g1,
        "g2": g2,
        "s_g1_a": s_g1_a,
        "s_g1_b": s_g1_b,
        "s_g2_a": s_g2_a,
        "s_g2_b": s_g2_b,
        "staff_headers": auth_headers(staff.email),
        "other_staff_headers": auth_headers(other_staff.email),
        "s_g1_a_headers": auth_headers(s_g1_a.email),
        "s_g2_a_headers": auth_headers(s_g2_a.email),
    }


def test_complete_results_lifecycle_ordering_and_privacy(results_env):
    env = results_env
    ws_id = env["ws"].id
    round_id = env["round"].id

    # 1. Staff Results Overview
    ov_resp = client.get("/api/v1/results/staff/overview", headers=env["staff_headers"])
    assert ov_resp.status_code == 200
    ov_data = ov_resp.json()
    assert "Fall 2026" in ov_data["academic_years"]
    rec = next(r for r in ov_data["records"] if r["round_id"] == round_id)
    assert rec["groups_count"] == 2
    assert rec["students_count"] == 4
    assert rec["result_status"] == "DRAFT"

    # 2. Configure Individual vs Group-Shared Assessment Components
    comp_resp = client.put(
        f"/api/v1/results/workspace/{ws_id}/rounds/{round_id}/components",
        json={
            "components": [
                {"name": "System Architecture", "max_score": 20, "assessment_type": "GROUP_SHARED", "order_index": 1},
                {"name": "Individual Viva", "max_score": 30, "assessment_type": "INDIVIDUAL", "order_index": 2},
            ]
        },
        headers=env["staff_headers"],
    )
    assert comp_resp.status_code == 200
    comps = comp_resp.json()
    comp_group = next(c for c in comps if c["assessment_type"] == "GROUP_SHARED")
    comp_indiv = next(c for c in comps if c["assessment_type"] == "INDIVIDUAL")

    # 3. Group-wise ordering: Group ID ASC, Roll Number ASC
    grp_resp = client.get(
        f"/api/v1/results/workspace/{ws_id}/rounds/{round_id}/groups",
        headers=env["staff_headers"],
    )
    assert grp_resp.status_code == 200
    groups = grp_resp.json()["groups"]
    assert [g["group_id"] for g in groups] == [env["g1"].id, env["g2"].id]
    assert [s["roll_number"] for s in groups[0]["students"]] == [env["s_g1_a"].roll_number, env["s_g1_b"].roll_number]
    assert [s["roll_number"] for s in groups[1]["students"]] == [env["s_g2_a"].roll_number, env["s_g2_b"].roll_number]

    # 4. Invalid marks rejected
    bad_resp = client.put(
        f"/api/v1/results/workspace/{ws_id}/rounds/{round_id}/marks",
        json={
            "entries": [
                {"student_id": env["s_g1_a"].id, "component_scores": {str(comp_indiv["id"]): 99}}
            ]
        },
        headers=env["staff_headers"],
    )
    assert bad_resp.status_code == 400

    # 5. Missing marks block submission for review
    partial_resp = client.put(
        f"/api/v1/results/workspace/{ws_id}/rounds/{round_id}/marks",
        json={
            "entries": [
                {
                    "student_id": env["s_g1_a"].id,
                    "feedback": "Good invariants",
                    "component_scores": {str(comp_group["id"]): 18, str(comp_indiv["id"]): 26},
                }
            ]
        },
        headers=env["staff_headers"],
    )
    assert partial_resp.status_code == 200
    submit_fail = client.post(
        f"/api/v1/results/workspace/{ws_id}/rounds/{round_id}/submit-review",
        headers=env["staff_headers"],
    )
    assert submit_fail.status_code == 400

    # Verify GROUP_SHARED component synced to s_g1_b while INDIVIDUAL stayed missing for s_g1_b
    grp_after_partial = client.get(
        f"/api/v1/results/workspace/{ws_id}/rounds/{round_id}/groups",
        headers=env["staff_headers"],
    ).json()["groups"]
    g1_b_row = next(s for s in grp_after_partial[0]["students"] if s["student_id"] == env["s_g1_b"].id)
    g1_b_group_comp = next(c for c in g1_b_row["component_scores"] if c["component_id"] == comp_group["id"])
    g1_b_indiv_comp = next(c for c in g1_b_row["component_scores"] if c["component_id"] == comp_indiv["id"])
    assert g1_b_group_comp["score"] == 18.0
    assert g1_b_indiv_comp["score"] is None

    # 6. Complete marks for all 4 students
    save_all = client.put(
        f"/api/v1/results/workspace/{ws_id}/rounds/{round_id}/marks",
        json={
            "entries": [
                {"student_id": env["s_g1_b"].id, "feedback": "Solid demo", "component_scores": {str(comp_indiv["id"]): 28}},
                {"student_id": env["s_g2_a"].id, "feedback": "Clear presentation", "component_scores": {str(comp_group["id"]): 16, str(comp_indiv["id"]): 25}},
                {"student_id": env["s_g2_b"].id, "feedback": "Needs benchmarks", "component_scores": {str(comp_indiv["id"]): 27}},
            ]
        },
        headers=env["staff_headers"],
    )
    assert save_all.status_code == 200
    assert save_all.json()["missing_count"] == 0

    # 7. Student privacy: unpublished marks must NOT be visible
    stu_pre_pub = client.get("/api/v1/results/me/group-results", headers=env["s_g1_a_headers"])
    assert stu_pre_pub.status_code == 200
    assert stu_pre_pub.json()["workspaces"] == []

    # 8. Submit for Review -> Return for Revision -> Re-submit -> Approve (must NOT auto-publish!)
    assert client.post(
        f"/api/v1/results/workspace/{ws_id}/rounds/{round_id}/submit-review",
        headers=env["staff_headers"],
    ).status_code == 200

    ret_resp = client.post(
        f"/api/v1/results/workspace/{ws_id}/rounds/{round_id}/return-revision",
        json={"notes": "Double check Viva rubric"},
        headers=env["staff_headers"],
    )
    assert ret_resp.status_code == 200
    assert ret_resp.json()["result_status"] == "DRAFT"

    assert client.post(
        f"/api/v1/results/workspace/{ws_id}/rounds/{round_id}/submit-review",
        headers=env["staff_headers"],
    ).status_code == 200

    app_resp = client.post(
        f"/api/v1/results/workspace/{ws_id}/rounds/{round_id}/approve",
        headers=env["staff_headers"],
    )
    assert app_resp.status_code == 200
    assert app_resp.json()["result_status"] == "APPROVED"

    # Approval must NOT auto-publish to students
    assert client.get("/api/v1/results/me/group-results", headers=env["s_g1_a_headers"]).json()["workspaces"] == []

    # Unauthorized staff cannot publish
    unauth_pub = client.post(
        f"/api/v1/results/workspace/{ws_id}/rounds/{round_id}/publish",
        headers=env["other_staff_headers"],
    )
    assert unauth_pub.status_code == 404

    # 9. Explicit Publish (requires confirm=true)
    pub_resp = client.post(
        f"/api/v1/results/workspace/{ws_id}/rounds/{round_id}/publish",
        json={"confirm": True},
        headers=env["staff_headers"],
    )
    assert pub_resp.status_code == 200
    assert pub_resp.json()["published_count"] == 4

    # 10. Student Group-wise Results & Access Restrictions
    stu_grp_resp = client.get("/api/v1/results/me/group-results", headers=env["s_g1_a_headers"])
    assert stu_grp_resp.status_code == 200
    stu_ws = stu_grp_resp.json()["workspaces"]
    assert len(stu_ws) == 1
    members = stu_ws[0]["rounds"][0]["members"]
    # Only Group 1 members visible, sorted by Roll Number ASC
    assert [m["roll_number"] for m in members] == [env["s_g1_a"].roll_number, env["s_g1_b"].roll_number]
    s1a_entry_id = members[0]["result_entry_id"]
    s1b_entry_id = members[1]["result_entry_id"]

    # Student can view own detail with component breakdown
    detail_resp = client.get(f"/api/v1/results/me/entry/{s1a_entry_id}", headers=env["s_g1_a_headers"])
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["score"] == 44.0
    assert len(detail["components"]) == 2

    # Student CANNOT view another student's individual detail endpoint
    forbidden_detail = client.get(f"/api/v1/results/me/entry/{s1b_entry_id}", headers=env["s_g1_a_headers"])
    assert forbidden_detail.status_code == 404

    # 11. Correction & Revision History
    corr_resp = client.patch(
        f"/api/v1/results/{s1a_entry_id}/correct",
        json={"new_score": 47.0, "reason": "Re-evaluated benchmark evidence"},
        headers=env["staff_headers"],
    )
    assert corr_resp.status_code == 200

    detail_after = client.get(f"/api/v1/results/me/entry/{s1a_entry_id}", headers=env["s_g1_a_headers"]).json()
    assert detail_after["score"] == 47.0
    assert detail_after["status"] == "CORRECTED"
    assert len(detail_after["history"]) == 2
    assert detail_after["history"][0]["event_type"] == "PUBLISHED"
    assert detail_after["history"][1]["event_type"] == "CORRECTED"
    assert detail_after["history"][1]["old_score"] == 44.0
    assert detail_after["history"][1]["new_score"] == 47.0
