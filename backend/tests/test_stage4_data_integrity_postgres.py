"""
Stage 4 Real PostgreSQL Data Integrity, State Machine, Audit & Concurrency Suite (ADR-004).

Runs against an isolated PostgreSQL 18 database (`nexavault_stage4_test`) migrated via Alembic
to `s9t0u1v2w3x4` — NEVER SQLite, NEVER mocks, NEVER production.
"""

from __future__ import annotations

import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.orm import sessionmaker

from app.api.deps import get_db
from app.core.cache import cache, key_results_me
from app.core.security import create_access_token, hash_password
from app.domain.results_state_machine import ResultsDomainError
from app.main import app
from app.models.audit import AuditLog
from app.models.group import Group, GroupMembership
from app.models.project import Project
from app.models.review import (
    AssessmentComponent,
    ComponentScore,
    MarkChangeHistory,
    ResultCorrection,
    ResultEntry,
    ResultPublicationSnapshot,
    Review,
    ReviewRound,
    RoundLifecycleEvent,
    Submission,
    SubmissionVersion,
)
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceGroup, WorkspaceMembership, WorkspaceStaff

PG_TEST_URL = os.getenv(
    "STAGE4_PG_TEST_URL",
    "postgresql://postgres:postgres@localhost:5432/nexavault_stage4_test",
)
PG_APP_ROLE_URL = os.getenv(
    "STAGE4_PG_APP_URL",
    "postgresql://nexavault_stage4_app:stage4_app_pass@localhost:5432/nexavault_stage4_test",
)

pg_engine = create_engine(PG_TEST_URL, pool_size=12, max_overflow=12, pool_pre_ping=True)
PgSession = sessionmaker(autocommit=False, autoflush=False, bind=pg_engine)


def _hdr(user: User, request_id: str | None = None, extra: dict | None = None) -> dict:
    tok = create_access_token(
        subject=user.email,
        role=user.role,
        extra_claims={"id": user.id, "tv": user.token_version},
    )
    h = {"Authorization": f"Bearer {tok}"}
    if request_id:
        h["X-Request-ID"] = request_id
    if extra:
        h.update(extra)
    return h


@pytest.fixture(scope="module")
def _ensure_pg_migrated():
    with pg_engine.connect() as conn:
        ver = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        assert ver == "t0u1v2w3x4y5", f"Expected t0u1v2w3x4y5 on {PG_TEST_URL}, got {ver}"


@pytest.fixture
def pg_env(_ensure_pg_migrated):
    cache.clear()

    def override_get_db():
        db = PgSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    db = PgSession()
    try:
        yield client, db
    finally:
        db.close()
        app.dependency_overrides.clear()
        cache.clear()


def _seed_workspace_round(db, *, require_separate_approver: bool = False):
    uid = uuid.uuid4().hex[:8].upper()
    staff1 = User(
        email=f"s4_staff1_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Prof One",
        role="staff",
        is_active=True,
    )
    staff2 = User(
        email=f"s4_staff2_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Prof Two",
        role="staff",
        is_active=True,
    )
    other_staff = User(
        email=f"s4_other_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Outsider Staff",
        role="staff",
        is_active=True,
    )
    mentor = User(
        email=f"s4_mentor_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Undefined Mentor",
        role="mentor",
        is_active=True,
    )
    st1 = User(
        email=f"s4_st1_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Alice",
        roll_number=f"R{uid[:4]}1",
        role="student",
        is_active=True,
    )
    st2 = User(
        email=f"s4_st2_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Bob",
        roll_number=f"R{uid[:4]}2",
        role="student",
        is_active=True,
    )
    db.add_all([staff1, staff2, other_staff, mentor, st1, st2])
    db.flush()

    ws = Workspace(
        id=f"S4-{uid}",
        name=f"Stage4 Studio {uid}",
        term="Fall 2026",
        owner_id=staff1.id,
        is_open=True,
        require_separate_approver=require_separate_approver,
    )
    ws_other = Workspace(
        id=f"S4O-{uid}",
        name=f"Other Studio {uid}",
        term="Fall 2026",
        owner_id=other_staff.id,
        is_open=True,
    )
    db.add_all([ws, ws_other])
    db.flush()
    db.add_all([
        WorkspaceStaff(workspace_id=ws.id, user_id=staff1.id, role="owner"),
        WorkspaceStaff(workspace_id=ws.id, user_id=staff2.id, role="costaff"),
        WorkspaceStaff(workspace_id=ws_other.id, user_id=other_staff.id, role="owner"),
        WorkspaceMembership(workspace_id=ws.id, user_id=st1.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws.id, user_id=st2.id, role="STUDENT", status="ACTIVE"),
    ])
    grp = Group(workspace_id=ws.id, name=f"Group {uid}", code=f"C{uid[:5]}", created_by=st1.id)
    db.add(grp)
    db.flush()
    db.add(WorkspaceGroup(workspace_id=ws.id, group_id=grp.id, enrolled_by=st1.id))
    db.add_all([
        GroupMembership(workspace_id=ws.id, group_id=grp.id, user_id=st1.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws.id, group_id=grp.id, user_id=st2.id, status="ACTIVE"),
    ])
    proj = Project(workspace_id=ws.id, group_id=grp.id, name=f"Project {uid}", created_by=st1.id)
    db.add(proj)
    rnd = ReviewRound(
        workspace_id=ws.id,
        title=f"Round {uid}",
        order_index=1,
        due_date=datetime.now(timezone.utc) + timedelta(days=7),
        max_score=Decimal("50.00"),
        weight=Decimal("100.00"),
        is_open=True,
    )
    rnd_other = ReviewRound(
        workspace_id=ws_other.id,
        title=f"Other Round {uid}",
        order_index=1,
        due_date=datetime.now(timezone.utc) + timedelta(days=7),
        max_score=Decimal("50.00"),
        weight=Decimal("100.00"),
        is_open=True,
    )
    db.add_all([rnd, rnd_other])
    db.commit()
    return {
        "uid": uid,
        "ws": ws,
        "ws_other": ws_other,
        "round": rnd,
        "round_other": rnd_other,
        "group": grp,
        "project": proj,
        "staff1": staff1,
        "staff2": staff2,
        "other_staff": other_staff,
        "mentor": mentor,
        "st1": st1,
        "st2": st2,
    }


def test_round_state_machine_transitions_and_direct_write_blocks(pg_env):
    client, db = pg_env
    e = _seed_workspace_round(db, require_separate_approver=True)
    ws_id, rid = e["ws"].id, e["round"].id
    s1_hdr = _hdr(e["staff1"], request_id="req-s4-sm-001")
    s2_hdr = _hdr(e["staff2"], request_id="req-s4-sm-002")

    # Direct ORM status mutation forbidden
    with pytest.raises(ResultsDomainError) as orm_exc:
        e["round"].result_status = "PUBLISHED"
    assert orm_exc.value.error_code == "DIRECT_STATUS_WRITE_FORBIDDEN"
    db.rollback()

    # Direct SQL status mutation forbidden by PostgreSQL trigger
    with pytest.raises(DBAPIError) as sql_exc:
        db.execute(text("UPDATE review_rounds SET result_status = 'PUBLISHED' WHERE id = :rid"), {"rid": rid})
    assert "Direct update of review_rounds.result_status" in str(sql_exc.value)
    db.rollback()

    # Invalid transitions rejected with machine-readable error_code
    r_app = client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/approve", headers=s1_hdr)
    assert r_app.status_code == 409 and r_app.json()["error_code"] == "INVALID_ROUND_TRANSITION"
    r_pub = client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/publish", json={"confirm": True}, headers=s1_hdr)
    assert r_pub.status_code == 409 and r_pub.json()["error_code"] == "INVALID_ROUND_TRANSITION"

    # Undefined role (mentor) denied by default
    r_mentor = client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/submit-review", headers=_hdr(e["mentor"]))
    assert r_mentor.status_code == 403

    # Save marks for st1 only -> submit blocked with exact blocking reasons for st2
    assert client.put(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/marks",
        json={"entries": [{"student_id": e["st1"].id, "score": 0}]},  # explicit zero!
        headers=s1_hdr,
    ).status_code == 200
    sub_blocked = client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/submit-review", headers=s1_hdr)
    assert sub_blocked.status_code == 400
    assert sub_blocked.json()["error_code"] == "SUBMIT_BLOCKED_INCOMPLETE_ROWS"
    assert any(b["student_id"] == e["st2"].id for b in sub_blocked.json()["blocking_reasons"])

    # Mark st2 absent without reason -> rejected
    abs_bad = client.patch(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/students/{e['st2'].id}/row-meta",
        json={"is_absent": True, "absent_reason": "   "},
        headers=s1_hdr,
    )
    assert abs_bad.status_code == 400 and abs_bad.json()["error_code"] == "ABSENT_REASON_REQUIRED"

    # Mark st2 absent with valid reason -> submit succeeds!
    assert client.patch(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/students/{e['st2'].id}/row-meta",
        json={"is_absent": True, "absent_reason": "Medical leave verified"},
        headers=s1_hdr,
    ).status_code == 200
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/submit-review", headers=s1_hdr).status_code == 200

    # Edits rejected in UNDER_REVIEW
    edit_ur = client.put(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/marks",
        json={"entries": [{"student_id": e["st1"].id, "score": 10}]},
        headers=s1_hdr,
    )
    assert edit_ur.status_code == 409 and edit_ur.json()["error_code"] == "ROUND_NOT_EDITABLE"

    # Return for revision requires mandatory comment
    ret_bad = client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/return-revision", json={"notes": " "}, headers=s2_hdr)
    assert ret_bad.status_code == 400 and ret_bad.json()["error_code"] == "COMMENT_REQUIRED"
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/return-revision", json={"notes": "Verify score 0"}, headers=s2_hdr).status_code == 200

    # Resubmit -> require_separate_approver blocks staff1 (last editor), allows staff2
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/submit-review", headers=s1_hdr).status_code == 200
    same_app = client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/approve", headers=s1_hdr)
    assert same_app.status_code == 403 and same_app.json()["error_code"] == "SEPARATE_APPROVER_REQUIRED"
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/approve", headers=s2_hdr).status_code == 200

    # Edits rejected in APPROVED
    edit_ap = client.put(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/marks",
        json={"entries": [{"student_id": e["st1"].id, "score": 25}]},
        headers=s1_hdr,
    )
    assert edit_ap.status_code == 409 and edit_ap.json()["error_code"] == "ROUND_NOT_EDITABLE"

    # Revoke approval requires mandatory reason
    rev_bad = client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/revoke-approval", json={"notes": ""}, headers=s2_hdr)
    assert rev_bad.status_code == 400 and rev_bad.json()["error_code"] == "REASON_REQUIRED"
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/revoke-approval", json={"notes": "Double check rubric"}, headers=s2_hdr).status_code == 200

    # Resubmit -> Approve -> Publish with confirm=true & Idempotency-Key
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/submit-review", headers=s1_hdr).status_code == 200
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/approve", headers=s2_hdr).status_code == 200
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/publish", json={"confirm": False}, headers=s2_hdr).status_code == 400

    pub_key = f"pub-{uuid.uuid4().hex}"
    pub1 = client.post(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/publish",
        json={"confirm": True},
        headers=_hdr(e["staff2"], extra={"Idempotency-Key": pub_key}),
    )
    assert pub1.status_code == 200
    snap_hash_before = pub1.json()["content_hash"]

    # Idempotent retry returns exact same snapshot
    pub2 = client.post(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/publish",
        json={"confirm": True},
        headers=_hdr(e["staff2"], extra={"Idempotency-Key": pub_key}),
    )
    assert pub2.status_code == 200 and pub2.json()["content_hash"] == snap_hash_before

    # Cannot return PUBLISHED round to DRAFT (domain or raw SQL)
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/return-revision", json={"notes": "oops"}, headers=s2_hdr).status_code == 409
    with pytest.raises(DBAPIError):
        db.execute(text("SET LOCAL nexavault.allow_round_transition = 'on'"))
        db.execute(text("UPDATE review_rounds SET result_status = 'DRAFT' WHERE id = :rid"), {"rid": rid})
    db.rollback()

    # Flag & withhold st1 -> student schema NEVER leaks flags/withheld/counts, and withheld score is hidden!
    grp_data = client.get(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/groups", headers=s1_hdr).json()
    st1_row = next(s for g in grp_data["groups"] for s in g["students"] if s["student_id"] == e["st1"].id)
    assert st1_row["row_status"] == "entered" and st1_row["score"] == 0.0
    entry_id = st1_row["result_entry_id"]

    # Flag st1 + withhold st1
    assert client.patch(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/students/{e['st1'].id}/row-meta",
        json={"is_flagged": True, "flagged_reason": "SECRET_FLAG", "is_withheld": True, "withheld_reason": "SECRET_WITHHOLD"},
        headers=s1_hdr,
    ).status_code == 200
    # Poison cache to prove /results/me ignores cache
    cache.set(key_results_me(e["st1"].id), {"total_earned": 999, "total_possible": 999, "cumulative_percentage": 100, "results": [], "workspaces": []}, ttl=300)
    stu_me = client.get("/api/v1/results/me", headers=_hdr(e["st1"]))
    assert stu_me.status_code == 200
    assert "SECRET_FLAG" not in stu_me.text and "SECRET_WITHHOLD" not in stu_me.text
    assert "999" not in stu_me.text and stu_me.json()["results"] == []

    # Correction transitions PUBLISHED -> CORRECTED while original snapshot stays immutable
    corr = client.patch(f"/api/v1/results/{entry_id}/correct", json={"new_score": 12.5, "reason": "Verified regrade"}, headers=s2_hdr)
    assert corr.status_code == 200
    snap_after = client.get(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/snapshot", headers=s2_hdr).json()
    assert snap_after["content_hash"] == snap_hash_before
    assert snap_after["snapshot_payload"]["entries"][0]["score"] == "0.00"

    # request_id populated on audit_logs
    audit_row = db.query(AuditLog).filter(AuditLog.workspace_id == ws_id, AuditLog.request_id == "req-s4-sm-001").first()
    assert audit_row is not None


def test_exact_decimal_components_soft_clear_and_optimistic_lock(pg_env):
    client, db = pg_env
    e = _seed_workspace_round(db)
    ws_id, rid = e["ws"].id, e["round"].id
    hdr = _hdr(e["staff1"])

    comps = client.put(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/components",
        json={"components": [
            {"name": "Part A", "max_score": 10, "assessment_type": "INDIVIDUAL", "order_index": 1},
            {"name": "Part B", "max_score": 10, "assessment_type": "INDIVIDUAL", "order_index": 2},
        ]},
        headers=hdr,
    )
    assert comps.status_code == 200
    c_a, c_b = comps.json()[0]["id"], comps.json()[1]["id"]

    # Exact Decimal 0.10 + 0.20 = 0.30, ignoring client-supplied total `score: 99`
    save_r = client.put(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/marks",
        json={"entries": [{
            "student_id": e["st1"].id,
            "score": 99,  # MUST BE IGNORED
            "component_scores": {str(c_a): "0.10", str(c_b): "0.20"},
        }]},
        headers=hdr,
    )
    assert save_r.status_code == 200
    grp = client.get(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/groups", headers=hdr).json()
    st1 = next(s for g in grp["groups"] for s in g["students"] if s["student_id"] == e["st1"].id)
    assert st1["score"] == 0.3
    assert st1["row_status"] == "entered"
    entry_id = st1["result_entry_id"]

    # Exact numeric stored in Postgres
    db_score = db.execute(text("SELECT score FROM result_entries WHERE id = :id"), {"id": entry_id}).scalar()
    assert db_score == Decimal("0.30")

    # Optimistic lock conflict returns 409 with current_version
    stale = client.put(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/marks",
        json={"entries": [{
            "student_id": e["st1"].id,
            "component_scores": {str(c_a): 5, str(c_b): 5},
            "expected_version": 999,
        }]},
        headers=hdr,
    )
    assert stale.status_code == 409
    assert stale.json()["error_code"] == "OPTIMISTIC_LOCK_CONFLICT"
    assert stale.json()["current_version"] == st1["version"]

    # Soft clear preserves component_scores row with is_cleared=True, score=NULL
    clr = client.post(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/students/{e['st1'].id}/clear-marks",
        json={"reason": "Reset for re-test", "component_id": c_a},
        headers=hdr,
    )
    assert clr.status_code == 200
    cs_row = db.execute(
        text("SELECT score, is_cleared FROM component_scores WHERE result_entry_id = :eid AND component_id = :cid"),
        {"eid": entry_id, "cid": c_a},
    ).fetchone()
    assert cs_row == (None, True)

    # Hard DELETE on component_scores blocked by DB trigger
    with pytest.raises(DBAPIError) as del_exc:
        db.execute(text("DELETE FROM component_scores WHERE result_entry_id = :eid"), {"eid": entry_id})
    assert "Hard DELETE on component_scores is forbidden" in str(del_exc.value)
    db.rollback()

    # Keyset history records SET, SET, CLEAR
    hist = client.get(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/history?limit=2", headers=hdr).json()
    assert len(hist["items"]) == 2 and hist["has_more"] is True and hist["next_cursor"]
    hist2 = client.get(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/history?limit=2&cursor={hist['next_cursor']}", headers=hdr).json()
    assert len(hist2["items"]) == 1 and hist2["has_more"] is False
    # Malformed cursor rejected
    assert client.get(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/history?cursor=bad!!!", headers=hdr).status_code == 400


def test_concurrency_publish_approve_vs_edit_enrollment_and_submission(pg_env):
    client, db = pg_env
    e = _seed_workspace_round(db)
    ws_id, rid = e["ws"].id, e["round"].id
    hdr = _hdr(e["staff1"])

    # Fill marks & submit & approve
    assert client.put(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/marks",
        json={"entries": [
            {"student_id": e["st1"].id, "score": 40},
            {"student_id": e["st2"].id, "score": 42},
        ]},
        headers=hdr,
    ).status_code == 200
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/submit-review", headers=hdr).status_code == 200
    assert client.post(f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/approve", headers=hdr).status_code == 200

    # 1. Concurrent publish (5 threads) -> exactly 1 snapshot!
    barrier = threading.Barrier(5)

    def _pub(_i):
        local_client = TestClient(app)
        barrier.wait()
        return local_client.post(
            f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/publish",
            json={"confirm": True},
            headers=hdr,
        )

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(_pub, range(5)))
    assert all(r.status_code == 200 for r in results)
    snap_cnt = db.execute(text("SELECT COUNT(*) FROM result_publication_snapshots WHERE round_id = :rid"), {"rid": rid}).scalar()
    assert snap_cnt == 1

    # 2. Concurrent approve vs edit on a fresh round
    e2 = _seed_workspace_round(db)
    ws2_id, r2_id = e2["ws"].id, e2["round"].id
    h2 = _hdr(e2["staff1"])
    assert client.put(
        f"/api/v1/results/workspace/{ws2_id}/rounds/{r2_id}/marks",
        json={"entries": [{"student_id": e2["st1"].id, "score": 30}, {"student_id": e2["st2"].id, "score": 31}]},
        headers=h2,
    ).status_code == 200
    assert client.post(f"/api/v1/results/workspace/{ws2_id}/rounds/{r2_id}/submit-review", headers=h2).status_code == 200
    b2 = threading.Barrier(2)

    def _approve():
        b2.wait()
        return TestClient(app).post(f"/api/v1/results/workspace/{ws2_id}/rounds/{r2_id}/approve", headers=h2)

    def _edit():
        b2.wait()
        return TestClient(app).put(
            f"/api/v1/results/workspace/{ws2_id}/rounds/{r2_id}/marks",
            json={"entries": [{"student_id": e2["st1"].id, "score": 49}]},
            headers=h2,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        fa, fe = pool.submit(_approve), pool.submit(_edit)
        ra, re_ = fa.result(), fe.result()
    assert ra.status_code == 200
    assert re_.status_code == 409

    # 3. Concurrent duplicate enrollment -> exactly 1 workspace_membership
    new_stu = User(
        email=f"s4_conc_{uuid.uuid4().hex[:6]}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Concurrent Student",
        role="student",
        is_active=True,
    )
    db.add(new_stu)
    db.commit()
    new_stu_id = new_stu.id
    enroll_hdr = _hdr(new_stu)
    b3 = threading.Barrier(4)

    def _enroll(_i):
        b3.wait()
        return TestClient(app).post(f"/api/v1/workspaces/{ws2_id}/enroll", headers=enroll_hdr)

    with ThreadPoolExecutor(max_workers=4) as pool:
        er = list(pool.map(_enroll, range(4)))
    assert all(r.status_code == 200 for r in er)
    wm_cnt = db.execute(
        text("SELECT COUNT(*) FROM workspace_memberships WHERE workspace_id = :w AND user_id = :u"),
        {"w": ws2_id, "u": new_stu_id},
    ).scalar()
    assert wm_cnt == 1

    # 4. Concurrent duplicate submission -> exactly 1 Submission row & distinct versions
    proj2_id = e2["project"].id
    st1_hdr = _hdr(e2["st1"])
    b4 = threading.Barrier(3)

    def _submit(_i):
        b4.wait()
        return TestClient(app).post(
            f"/api/v1/projects/{proj2_id}/rounds/{r2_id}/submissions",
            json={"notes": f"Concurrent {_i}", "is_draft": True},
            headers=st1_hdr,
        )

    with ThreadPoolExecutor(max_workers=3) as pool:
        sr = list(pool.map(_submit, range(3)))
    assert all(r.status_code == 201 for r in sr)
    sub_cnt = db.execute(
        text("SELECT COUNT(*) FROM submissions WHERE project_id = :p AND round_id = :r"),
        {"p": proj2_id, "r": r2_id},
    ).scalar()
    ver_nums = [
        row[0]
        for row in db.execute(
            text(
                "SELECT sv.version_number FROM submission_versions sv "
                "JOIN submissions s ON s.id = sv.submission_id WHERE s.project_id = :p AND s.round_id = :r ORDER BY 1"
            ),
            {"p": proj2_id, "r": r2_id},
        ).fetchall()
    ]
    assert sub_cnt == 1 and ver_nums == [1, 2, 3, 4]


def test_direct_db_constraints_and_audit_immutability_via_app_role(_ensure_pg_migrated):
    db = PgSession()
    e = _seed_workspace_round(db)
    ws_id, rid, st1_id = e["ws"].id, e["round"].id, e["st1"].id
    ws_other_id, r_other_id = e["ws_other"].id, e["round_other"].id

    # Create valid submission/review/component chain for constraint tests
    sub = Submission(project_id=e["project"].id, round_id=rid)
    db.add(sub)
    db.flush()
    sv = SubmissionVersion(submission_id=sub.id, version_number=1, submitted_by=st1_id, status="APPROVED")
    db.add(sv)
    db.flush()
    rev = Review(submission_version_id=sv.id, reviewer_id=e["staff1"].id, status="APPROVED")
    comp = AssessmentComponent(round_id=rid, name="C1", max_score=Decimal("10.00"), assessment_type="INDIVIDUAL", order_index=1)
    comp_other = AssessmentComponent(round_id=r_other_id, name="CO", max_score=Decimal("10.00"), assessment_type="INDIVIDUAL", order_index=1)
    db.add_all([rev, comp, comp_other])
    db.flush()
    entry = ResultEntry(workspace_id=ws_id, review_id=rev.id, round_id=rid, student_id=st1_id, score=Decimal("5.00"), row_status="entered")
    db.add(entry)
    db.commit()

    # Negative score rejected
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE result_entries SET score = -1 WHERE id = :id"), {"id": entry.id})
    db.rollback()

    # Over-max score rejected by DB trigger
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE result_entries SET score = 999 WHERE id = :id"), {"id": entry.id})
    db.rollback()

    # Absent without reason rejected by CHECK
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE result_entries SET row_status = 'absent', absent_reason = NULL WHERE id = :id"), {"id": entry.id})
    db.rollback()

    # Flag without reason rejected by CHECK
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE result_entries SET is_flagged = TRUE, flagged_reason = '' WHERE id = :id"), {"id": entry.id})
    db.rollback()

    # Cross-workspace composite FK rejected (round belongs to ws_other, workspace_id=ws_id)
    with pytest.raises(DBAPIError):
        db.execute(
            text(
                "INSERT INTO result_entries (workspace_id, review_id, student_id, round_id, score, row_status, is_released, version, created_at, updated_at) "
                "VALUES (:ws, :rev, :st, :ro, 5, 'entered', FALSE, 1, NOW(), NOW())"
            ),
            {"ws": ws_id, "rev": rev.id, "st": e["st2"].id, "ro": r_other_id},
        )
    db.rollback()

    # Component score over component max rejected by DB trigger
    with pytest.raises(DBAPIError):
        db.execute(
            text("INSERT INTO component_scores (result_entry_id, component_id, score, is_cleared, version, updated_at) VALUES (:eid, :cid, 15, FALSE, 1, NOW())"),
            {"eid": entry.id, "cid": comp.id},
        )
    db.rollback()

    # Cross-round component score rejected by DB trigger
    with pytest.raises(DBAPIError):
        db.execute(
            text("INSERT INTO component_scores (result_entry_id, component_id, score, is_cleared, version, updated_at) VALUES (:eid, :cid, 5, FALSE, 1, NOW())"),
            {"eid": entry.id, "cid": comp_other.id},
        )
    db.rollback()

    # ON DELETE RESTRICT blocks deleting round with result_entries
    with pytest.raises(IntegrityError):
        db.execute(text("DELETE FROM review_rounds WHERE id = :rid"), {"rid": rid})
    db.rollback()

    # Duplicate (round_id, student_id) rejected by UNIQUE
    with pytest.raises(IntegrityError):
        db.execute(
            text(
                "INSERT INTO result_entries (workspace_id, review_id, student_id, round_id, score, row_status, is_released, version, created_at, updated_at) "
                "VALUES (:ws, :rev, :st, :r, 5, 'entered', FALSE, 1, NOW(), NOW())"
            ),
            {"ws": ws_id, "rev": rev.id, "st": st1_id, "r": rid},
        )
    db.rollback()

    # Ensure audit_log entry exists, then prove UPDATE / DELETE / TRUNCATE blocked
    db.add(AuditLog(actor_id=e["staff1"].id, category="SYSTEM", action_type="TEST_IMMUT", entity_type="SYSTEM", status="SUCCESS", workspace_id=ws_id))
    db.commit()
    db.close()

    # Test via DEDICATED NON-SUPERUSER APP ROLE (proving both triggers & least-privilege grants!)
    app_engine = create_engine(PG_APP_ROLE_URL)
    for tbl in ("audit_logs", "mark_change_history", "round_lifecycle_events", "result_publication_snapshots", "result_corrections"):
        with app_engine.connect() as conn:
            for stmt in (f"UPDATE {tbl} SET id = id", f"DELETE FROM {tbl}", f"TRUNCATE TABLE {tbl}"):
                with pytest.raises((ProgrammingError, DBAPIError)):
                    conn.execute(text(stmt))
                conn.rollback()
    app_engine.dispose()


def test_csv_import_idempotency_and_same_tx_audit_rollback(pg_env):
    client, db = pg_env
    e = _seed_workspace_round(db)
    ws_id, rid = e["ws"].id, e["round"].id
    hdr = _hdr(e["staff1"])
    csv_body = f"roll_number,score,feedback\n{e['st1'].roll_number},41.25,Great\n{e['st2'].roll_number},39.50,Good\n"
    idem = f"imp-{uuid.uuid4().hex}"

    r1 = client.post(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/import-csv",
        files={"file": ("marks.csv", csv_body.encode("utf-8"), "text/csv")},
        headers=_hdr(e["staff1"], extra={"Idempotency-Key": idem}),
    )
    assert r1.status_code == 200 and r1.json()["saved_count"] == 2
    hist_cnt_1 = db.query(MarkChangeHistory).filter(MarkChangeHistory.round_id == rid).count()

    # Retry with same key & same CSV -> identical response, zero duplicate history rows
    r2 = client.post(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/import-csv",
        files={"file": ("marks.csv", csv_body.encode("utf-8"), "text/csv")},
        headers=_hdr(e["staff1"], extra={"Idempotency-Key": idem}),
    )
    assert r2.status_code == 200 and r2.json() == r1.json()
    assert db.query(MarkChangeHistory).filter(MarkChangeHistory.round_id == rid).count() == hist_cnt_1

    # Reuse key with different CSV -> 409 IDEMPOTENCY_KEY_CONFLICT
    r3 = client.post(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/import-csv",
        files={"file": ("marks.csv", b"roll_number,score\nX,1\n", "text/csv")},
        headers=_hdr(e["staff1"], extra={"Idempotency-Key": idem}),
    )
    assert r3.status_code == 409 and r3.json()["error_code"] == "IDEMPOTENCY_KEY_CONFLICT"

    # Cross-workspace isolation
    cross = client.get(f"/api/v1/results/workspace/{ws_id}/rounds/{e['round_other'].id}/groups", headers=hdr)
    assert cross.status_code == 404

    # Same-transaction rollback guarantee: failed mark save writes zero audit/history rows
    before_audit = db.query(AuditLog).filter(AuditLog.workspace_id == ws_id).count()
    bad_save = client.put(
        f"/api/v1/results/workspace/{ws_id}/rounds/{rid}/marks",
        json={"entries": [{"student_id": e["st1"].id, "score": 9999}]},
        headers=hdr,
    )
    assert bad_save.status_code == 400
    assert db.query(AuditLog).filter(AuditLog.workspace_id == ws_id).count() == before_audit
