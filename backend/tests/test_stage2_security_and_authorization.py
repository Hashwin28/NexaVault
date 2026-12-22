"""
Stage 2 Security & Authorization Integration Test Suite.

Verifies:
- Invalid & expired access tokens, and token_version revocation
- Refresh-token rotation, logout revocation, and replay detection
- Rate-limit enforcement (429) & untrusted X-Forwarded-For protection
- Workspace isolation, staff assignment enforcement, and Workspace Authority scoping
- Platform Administrator access independent of department matching
- can_access_project re-verifying WorkspaceGroup enrollment
- Unauthorized submission & result access prevention
- Privilege escalation prevention on public registration
- CSV formula-injection sanitization
- Security headers & CORS/CSP baseline
"""
from datetime import datetime, timedelta, timezone
import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.core.config import settings
from app.core.permissions import can_access_project, can_access_workspace, is_admin_for_workspace
from app.core.rate_limit import limiter
from app.core.security import create_access_token, hash_password, hash_refresh_token
from app.db.base import Base
from app.main import app
from app.models.audit import AuditLog
from app.models.group import Group, GroupMembership
from app.models.project import Project
from app.models.review import ResultEntry, Review, ReviewRound, Submission, SubmissionVersion
from app.models.user import RefreshToken, User
from app.models.workspace import Workspace, WorkspaceGroup, WorkspaceStaff


engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(scope="function", autouse=True)
def setup_database():
    Base.metadata.create_all(bind=engine)
    app.dependency_overrides[get_db] = override_get_db
    yield
    Base.metadata.drop_all(bind=engine)
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def db():
    database = TestingSessionLocal()
    try:
        yield database
    finally:
        database.close()


def _create_user(db, email: str, role: str = "student", department: str = None, full_name: str = "Test User") -> User:
    user = User(
        email=email,
        hashed_password=hash_password("StrongPass123!"),
        full_name=full_name,
        role=role,
        department=department,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# ---------------------------------------------------------------------------
# 1. Token Lifecycle: Invalid, Expired, Rotation, Revocation & Replay
# ---------------------------------------------------------------------------

def test_invalid_and_expired_access_tokens_rejected(client, db):
    user = _create_user(db, "expired@nexavault.edu", role="student")

    # Malformed token
    res_bad = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-valid-jwt"})
    assert res_bad.status_code == 401

    # Expired token
    expired_token = create_access_token(
        subject=user.email,
        role=user.role,
        expires_delta=timedelta(minutes=-5),
        extra_claims={"id": user.id, "tv": user.token_version},
    )
    res_exp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired_token}"})
    assert res_exp.status_code == 401


def test_refresh_token_rotation_and_replay_detection(client, db):
    _create_user(db, "rotate@nexavault.edu", role="student")

    login_res = client.post(
        "/api/v1/auth/login",
        json={"email": "rotate@nexavault.edu", "password": "StrongPass123!"},
    )
    assert login_res.status_code == 200
    body1 = login_res.json()
    rt1 = body1["refresh_token"]
    at1 = body1["access_token"]
    assert rt1

    # Rotate rt1 -> rt2
    refresh_res = client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
    assert refresh_res.status_code == 200
    body2 = refresh_res.json()
    rt2 = body2["refresh_token"]
    at2 = body2["access_token"]
    assert rt2 and rt2 != rt1

    # New access token works
    me_res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {at2}"})
    assert me_res.status_code == 200

    # Replay rt1 -> must return 401, revoke rt2 family, bump token_version, and audit log
    replay_res = client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
    assert replay_res.status_code == 401

    # rt2 is now revoked too
    rt2_res = client.post("/api/v1/auth/refresh", json={"refresh_token": rt2})
    assert rt2_res.status_code == 401

    # Prior access tokens at1 / at2 are now invalid due to token_version bump
    me_after_replay = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {at2}"})
    assert me_after_replay.status_code == 401
    me_at1 = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {at1}"})
    assert me_at1.status_code == 401

    audit_entry = (
        db.query(AuditLog)
        .filter(AuditLog.action_type == "REFRESH_TOKEN_REPLAY_DETECTED")
        .first()
    )
    assert audit_entry is not None


def test_logout_revokes_refresh_and_access_tokens(client, db):
    _create_user(db, "logout@nexavault.edu", role="student")
    login_res = client.post(
        "/api/v1/auth/login",
        json={"email": "logout@nexavault.edu", "password": "StrongPass123!"},
    )
    assert login_res.status_code == 200
    at = login_res.json()["access_token"]
    rt = login_res.json()["refresh_token"]

    logout_res = client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": rt},
        headers={"Authorization": f"Bearer {at}"},
    )
    assert logout_res.status_code == 200

    # Access token is rejected after logout (token_version incremented)
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {at}"}).status_code == 401
    # Refresh token is rejected after logout
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": rt}).status_code == 401


def test_expired_refresh_token_rejected(client, db):
    user = _create_user(db, "exp_rt@nexavault.edu", role="student")
    raw_rt = "expired-raw-token-value"
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_refresh_token(raw_rt),
            family_id="fam-expired",
            expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
        )
    )
    db.commit()

    res = client.post("/api/v1/auth/refresh", json={"refresh_token": raw_rt})
    assert res.status_code == 401


# ---------------------------------------------------------------------------
# 2. Rate Limiting Enforcement & Proxy Header Protection
# ---------------------------------------------------------------------------

def test_rate_limit_enforcement_and_proxy_header_ignored(client, db, monkeypatch):
    _create_user(db, "ratelimit@nexavault.edu", role="student")
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", False)
    monkeypatch.setattr(limiter, "enabled", True)
    limiter._storage.reset()

    # RATE_LIMIT_LOGIN is 10/minute: 10 requests allowed, 11th must 429 even if X-Forwarded-For changes
    for idx in range(10):
        res = client.post(
            "/api/v1/auth/login",
            json={"email": "ratelimit@nexavault.edu", "password": "WrongPassword!"},
            headers={"X-Forwarded-For": f"10.0.0.{idx + 1}"},
        )
        assert res.status_code == 401

    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": "ratelimit@nexavault.edu", "password": "WrongPassword!"},
        headers={"X-Forwarded-For": "10.0.0.250"},
    )
    assert blocked.status_code == 429
    assert "X-Request-ID" in blocked.headers


# ---------------------------------------------------------------------------
# 3. Workspace, Group, Project, Submission & Result Authorization
# ---------------------------------------------------------------------------

def test_workspace_and_project_isolation_and_platform_admin(client, db):
    staff_a = _create_user(db, "staff_a@nexavault.edu", role="staff")
    staff_b = _create_user(db, "staff_b@nexavault.edu", role="staff")
    dept_admin_cs = _create_user(db, "admin_cs@nexavault.edu", role="administrator", department="CS")
    null_admin = _create_user(db, "admin_null@nexavault.edu", role="administrator", department=None)
    platform_admin = _create_user(db, "plat_admin@nexavault.edu", role="platform_admin", department=None)
    student_1 = _create_user(db, "stud1@nexavault.edu", role="student")
    student_outsider = _create_user(db, "stud_out@nexavault.edu", role="student")

    ws_cs = Workspace(id="WS-CS-101", name="CS Workspace", term="Fall 2026", owner_id=staff_a.id, department="CS", is_open=True)
    ws_ece = Workspace(id="WS-ECE-201", name="ECE Workspace", term="Fall 2026", owner_id=staff_b.id, department="ECE", is_open=True)
    db.add_all([ws_cs, ws_ece])
    db.flush()

    db.add_all([
        WorkspaceStaff(workspace_id=ws_cs.id, user_id=staff_a.id, role="owner"),
        WorkspaceStaff(workspace_id=ws_ece.id, user_id=staff_b.id, role="owner"),
    ])

    from app.models.workspace import WorkspaceMembership

    grp1 = Group(workspace_id=ws_cs.id, name="Team Kestrel", code="KESTREL1", created_by=student_1.id)
    grp2 = Group(workspace_id=ws_ece.id, name="Team Unenrolled", code="UNENR001", created_by=student_outsider.id)
    db.add_all([grp1, grp2])
    db.flush()

    db.add_all([
        WorkspaceMembership(workspace_id=ws_cs.id, user_id=student_1.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws_ece.id, user_id=student_outsider.id, role="STUDENT", status="ACTIVE"),
    ])
    db.flush()

    db.add_all([
        GroupMembership(workspace_id=ws_cs.id, user_id=student_1.id, group_id=grp1.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws_ece.id, user_id=student_outsider.id, group_id=grp2.id, status="ACTIVE"),
        WorkspaceGroup(workspace_id=ws_cs.id, group_id=grp1.id, enrolled_by=student_1.id),
        # Note: grp2 is NOT enrolled in ws_cs or ws_ece
    ])

    proj_cs = Project(
        name="CS Project",
        workspace_id=ws_cs.id,
        group_id=grp1.id,
        created_by=student_1.id,
    )
    proj_stale = Project(
        name="Stale Project In Unenrolled Group",
        workspace_id=ws_cs.id,
        group_id=grp2.id,
        created_by=student_outsider.id,
    )
    db.add_all([proj_cs, proj_stale])
    db.flush()

    rr = ReviewRound(
        workspace_id=ws_cs.id,
        title="Round 1",
        order_index=1,
        due_date=datetime.now(timezone.utc) + timedelta(days=7),
        max_score=50.0,
        is_open=True,
    )
    db.add(rr)
    db.flush()

    sub = Submission(
        project_id=proj_cs.id,
        round_id=rr.id,
    )
    db.add(sub)
    db.flush()

    sv = SubmissionVersion(
        submission_id=sub.id,
        version_number=1,
        submitted_by=student_1.id,
    )
    db.add(sv)
    db.flush()

    rev = Review(
        submission_version_id=sv.id,
        reviewer_id=staff_a.id,
        status="COMPLETED",
    )
    db.add(rev)
    db.flush()

    res_draft = ResultEntry(
        workspace_id=ws_cs.id,
        review_id=rev.id,
        student_id=student_1.id,
        round_id=rr.id,
        score=45.0,
        row_status="entered",
        is_released=False,
    )
    db.add(res_draft)
    db.commit()

    # Staff isolation: staff_b cannot access ws_cs
    assert can_access_workspace(db, staff_a.id, ws_cs.id) is True
    assert can_access_workspace(db, staff_b.id, ws_cs.id) is False

    # Workspace Authority / Department Admin isolation & fail-closed null admin
    assert is_admin_for_workspace(db, dept_admin_cs, ws_cs.id) is True
    assert is_admin_for_workspace(db, dept_admin_cs, ws_ece.id) is False
    assert is_admin_for_workspace(db, null_admin, ws_cs.id) is False

    # Platform Administrator has access across all departments
    assert is_admin_for_workspace(db, platform_admin, ws_cs.id) is True
    assert is_admin_for_workspace(db, platform_admin, ws_ece.id) is True
    assert can_access_workspace(db, platform_admin.id, ws_ece.id) is True

    # can_access_project enforces BOTH group membership AND WorkspaceGroup enrollment
    assert can_access_project(db, student_1.id, proj_cs) is True
    assert can_access_project(db, student_outsider.id, proj_cs) is False
    assert can_access_project(db, student_outsider.id, proj_stale) is False

    # HTTP-level cross-workspace & unauthorized submission/result checks
    staff_b_token = create_access_token(subject=staff_b.email, role=staff_b.role, extra_claims={"id": staff_b.id, "tv": 0})
    outsider_token = create_access_token(subject=student_outsider.email, role=student_outsider.role, extra_claims={"id": student_outsider.id, "tv": 0})
    student1_token = create_access_token(subject=student_1.email, role=student_1.role, extra_claims={"id": student_1.id, "tv": 0})

    # Staff B cannot read ws_cs results (403 or 404 fail-closed)
    r_staff = client.get(
        f"/api/v1/results/workspace/{ws_cs.id}",
        headers={"Authorization": f"Bearer {staff_b_token}"},
    )
    assert r_staff.status_code in (403, 404)

    # Outsider student cannot access proj_cs
    r_proj = client.get(
        f"/api/v1/projects/{proj_cs.id}",
        headers={"Authorization": f"Bearer {outsider_token}"},
    )
    assert r_proj.status_code in (403, 404)

    # Outsider student cannot view ws_cs student results
    r_stud_res = client.get(
        f"/api/v1/results/student/workspace/{ws_cs.id}",
        headers={"Authorization": f"Bearer {outsider_token}"},
    )
    assert r_stud_res.status_code in (403, 404)

    # Student 1 cannot see DRAFT (unpublished) marks in student results portal
    r_draft = client.get(
        f"/api/v1/results/student/workspace/{ws_cs.id}",
        headers={"Authorization": f"Bearer {student1_token}"},
    )
    if r_draft.status_code == 200:
        payload = r_draft.json()
        # No published marks should leak for a DRAFT round
        assert payload.get("rounds", []) == [] or all(
            m.get("marks") is None for rd in payload.get("rounds", []) for m in rd.get("members", [])
        )


def test_public_registration_prevents_privilege_escalation(client, db):
    res = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"escalate_{uuid.uuid4().hex[:6]}@nexavault.edu",
            "password": "StrongPassword123!",
            "full_name": "Escalation Tester",
            "role": "platform_admin",
        },
    )
    assert res.status_code == 201
    assert res.json()["user"]["role"] == "student"


# ---------------------------------------------------------------------------
# 4. CSV Formula Injection & Security Headers
# ---------------------------------------------------------------------------

def test_csv_formula_injection_sanitized(client, db):
    staff = _create_user(db, "csv_staff@nexavault.edu", role="staff")
    student = _create_user(db, "csv_student@nexavault.edu", role="student", full_name="=CMD|'/C calc'!A0")

    ws = Workspace(id="WS-CSV-1", name="CSV Security", term="Fall 2026", owner_id=staff.id, is_open=True)
    db.add(ws)
    db.flush()
    db.add(WorkspaceStaff(workspace_id=ws.id, user_id=staff.id, role="owner"))

    from app.models.workspace import WorkspaceMembership

    grp = Group(workspace_id=ws.id, name="+TeamFormula", code="CSVFRM1", created_by=student.id)
    db.add(grp)
    db.flush()
    db.add(WorkspaceMembership(workspace_id=ws.id, user_id=student.id, role="STUDENT", status="ACTIVE"))
    db.flush()
    db.add(GroupMembership(workspace_id=ws.id, user_id=student.id, group_id=grp.id, status="ACTIVE"))
    db.add(WorkspaceGroup(workspace_id=ws.id, group_id=grp.id, enrolled_by=student.id))
    db.commit()

    staff_token = create_access_token(subject=staff.email, role=staff.role, extra_claims={"id": staff.id, "tv": 0})
    res = client.get(
        f"/api/v1/results/workspace/{ws.id}/export-csv",
        headers={"Authorization": f"Bearer {staff_token}"},
    )
    assert res.status_code == 200
    csv_text = res.content.decode("utf-8-sig")
    assert "'=CMD|'/C calc'!A0" in csv_text
    assert "'+TeamFormula" in csv_text


def test_security_headers_present_on_api_responses(client):
    res = client.get("/health/live")
    assert res.status_code == 200
    assert res.headers.get("X-Content-Type-Options") == "nosniff"
    assert res.headers.get("X-Frame-Options") == "DENY"
    assert res.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert "camera=()" in (res.headers.get("Permissions-Policy") or "")
    assert "frame-ancestors 'none'" in (res.headers.get("Content-Security-Policy") or "")
    assert res.headers.get("X-Request-ID")



def test_csrf_untrusted_origin_rejected_on_refresh_and_logout(client, db):
    _create_user(db, "csrf@nexavault.edu", role="student")
    login_res = client.post(
        "/api/v1/auth/login",
        json={"email": "csrf@nexavault.edu", "password": "StrongPass123!"},
    )
    assert login_res.status_code == 200
    rt = login_res.json()["refresh_token"]

    res_refresh = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": rt},
        headers={"Origin": "https://evil-attacker.example.com"},
    )
    assert res_refresh.status_code == 403

    res_logout = client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": rt},
        headers={"Origin": "https://evil-attacker.example.com"},
    )
    assert res_logout.status_code == 403


def test_platform_admin_endpoints_and_user_deactivation_revokes_tokens(client, db):
    staff_cs = _create_user(db, "pstaff_cs@nexavault.edu", role="staff", department="CS")
    staff_ece = _create_user(db, "pstaff_ece@nexavault.edu", role="staff", department="ECE")
    plat_admin = _create_user(db, "plat2@nexavault.edu", role="platform_admin", department=None)
    target_student = _create_user(db, "deact@nexavault.edu", role="student")

    ws_cs = Workspace(id="WS-PLAT-1", name="Distributed Systems", term="Fall 2026", owner_id=staff_cs.id, department="CS", is_open=True)
    ws_ece = Workspace(id="WS-PLAT-2", name="VLSI Design", term="Fall 2026", owner_id=staff_ece.id, department="ECE", is_open=True)
    db.add_all([ws_cs, ws_ece])
    db.commit()

    plat_token = create_access_token(subject=plat_admin.email, role=plat_admin.role, extra_claims={"id": plat_admin.id, "tv": 0})

    # Platform admin sees cross-department workspaces & staff even with department=None
    dash = client.get("/api/v1/admin/dashboard", headers={"Authorization": f"Bearer {plat_token}"})
    assert dash.status_code == 200
    assert dash.json()["total_workspaces"] >= 2
    assert dash.json()["total_staff"] >= 2

    staff_list = client.get("/api/v1/admin/staff", headers={"Authorization": f"Bearer {plat_token}"})
    assert staff_list.status_code == 200
    assert staff_list.json()["total"] >= 2

    # Platform admin Smart Search searches across workspaces rather than falling back to student scope
    search_res = client.get("/api/v1/search?q=Distributed", headers={"Authorization": f"Bearer {plat_token}"})
    assert search_res.status_code == 200
    assert any(w["id"] == "WS-PLAT-1" for w in search_res.json()["workspaces"])

    # Search wildcard escaping: "%" must NOT match all workspaces
    wildcard_res = client.get("/api/v1/search?q=%25", headers={"Authorization": f"Bearer {plat_token}"})
    assert wildcard_res.status_code == 200
    assert wildcard_res.json()["workspaces"] == []

    # Student logs in, then Platform Admin deactivates the student -> refresh & access tokens revoked
    stud_login = client.post("/api/v1/auth/login", json={"email": "deact@nexavault.edu", "password": "StrongPass123!"})
    assert stud_login.status_code == 200
    stud_rt = stud_login.json()["refresh_token"]

    deact = client.patch(
        f"/api/v1/admin/users/{target_student.id}/status",
        json={"is_active": False, "reason": "Violation"},
        headers={"Authorization": f"Bearer {plat_token}"},
    )
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False

    # Refresh token must now fail
    rt_after = client.post("/api/v1/auth/refresh", json={"refresh_token": stud_rt})
    assert rt_after.status_code == 401


def test_unenrolled_group_blocked_from_draft_thread_github_and_revoked_notice_image(client, db):
    staff = _create_user(db, "own@nexavault.edu", role="staff")
    other_staff = _create_user(db, "other@nexavault.edu", role="staff")
    student = _create_user(db, "unenr@nexavault.edu", role="student")

    ws = Workspace(id="WS-UNENR-1", name="Unenrolled Guard", term="Fall 2026", owner_id=staff.id, is_open=True)
    db.add(ws)
    db.flush()
    db.add(WorkspaceStaff(workspace_id=ws.id, user_id=staff.id, role="owner"))

    from app.models.workspace import WorkspaceMembership

    # Group exists & has student, project & draft submission exist, but WorkspaceGroup enrollment was removed
    grp = Group(workspace_id=ws.id, name="Detached Group", code="DETACH1", created_by=student.id)
    db.add(grp)
    db.flush()
    db.add(WorkspaceMembership(workspace_id=ws.id, user_id=student.id, role="STUDENT", status="ACTIVE"))
    db.flush()
    db.add(GroupMembership(workspace_id=ws.id, user_id=student.id, group_id=grp.id, status="ACTIVE"))

    proj = Project(name="Detached Project", workspace_id=ws.id, group_id=grp.id, created_by=student.id)
    db.add(proj)
    db.flush()

    rr = ReviewRound(
        workspace_id=ws.id,
        title="Round 1",
        order_index=1,
        due_date=datetime.now(timezone.utc) + timedelta(days=5),
        max_score=50.0,
        is_open=True,
    )
    db.add(rr)
    db.flush()

    sub = Submission(project_id=proj.id, round_id=rr.id)
    db.add(sub)
    db.flush()
    db.add(SubmissionVersion(submission_id=sub.id, version_number=1, submitted_by=student.id, status="DRAFT"))
    db.commit()

    stud_token = create_access_token(subject=student.email, role=student.role, extra_claims={"id": student.id, "tv": 0})
    other_staff_token = create_access_token(subject=other_staff.email, role=other_staff.role, extra_claims={"id": other_staff.id, "tv": 0})

    # Draft update, thread, GitHub link must reject student whose group isn't enrolled in workspace
    assert client.patch(
        f"/api/v1/submissions/{sub.id}/draft",
        json={"notes": "bypass attempt"},
        headers={"Authorization": f"Bearer {stud_token}"},
    ).status_code == 404

    assert client.get(
        f"/api/v1/projects/{proj.id}/thread",
        headers={"Authorization": f"Bearer {stud_token}"},
    ).status_code == 403

    assert client.post(
        f"/api/v1/projects/{proj.id}/github",
        json={"repo_url": "https://github.com/octocat/Hello-World"},
        headers={"Authorization": f"Bearer {stud_token}"},
    ).status_code == 404

    # Cross-workspace GitHub analytics blocked for unassigned staff
    assert client.get(
        f"/api/v1/projects/{proj.id}/github/analytics",
        headers={"Authorization": f"Bearer {other_staff_token}"},
    ).status_code == 403

    # Revoked token (tv mismatch) rejected on notice image endpoint
    student.token_version = 1
    db.commit()
    stale_img_token = create_access_token(subject=student.email, role=student.role, extra_claims={"id": student.id, "tv": 0})
    assert client.get(
        f"/api/v1/workspaces/notices/images/nonexistent.webp?token={stale_img_token}",
    ).status_code == 401

    # Workspace costaff delegation writes ACCESS audit event
    staff_token = create_access_token(subject=staff.email, role=staff.role, extra_claims={"id": staff.id, "tv": 0})
    del_res = client.post(
        f"/api/v1/workspaces/{ws.id}/costaff/{other_staff.id}",
        headers={"Authorization": f"Bearer {staff_token}"},
    )
    assert del_res.status_code == 200
    access_log = (
        db.query(AuditLog)
        .filter(AuditLog.action_type == "costaff_assigned", AuditLog.workspace_id == ws.id)
        .first()
    )
    assert access_log is not None
    assert access_log.category == "ACCESS"



def test_trusted_proxy_rightmost_hop_prevents_xff_spoofing_and_separates_buckets(client, db, monkeypatch):
    _create_user(db, "proxy_user@nexavault.edu", role="student")
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "TRUST_PROXY_HEADERS", True)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
    monkeypatch.setattr(limiter, "enabled", True)
    limiter._storage.reset()

    # 1. Attacker attempts to spoof leftmost X-Forwarded-For on every request,
    # while Render's proxy appends attacker's real IP (198.51.100.10) on the right.
    for idx in range(10):
        res = client.post(
            "/api/v1/auth/login",
            json={"email": "proxy_user@nexavault.edu", "password": "WrongPassword!"},
            headers={"X-Forwarded-For": f"10.0.0.{idx + 1}, 198.51.100.10"},
        )
        assert res.status_code == 401

    # 11th request from 198.51.100.10 with a new spoofed leftmost IP MUST still hit 429
    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": "proxy_user@nexavault.edu", "password": "WrongPassword!"},
        headers={"X-Forwarded-For": "203.0.113.99, 198.51.100.10"},
    )
    assert blocked.status_code == 429

    # 2. A distinct legitimate client IP (198.51.100.20) has its own rate-limit bucket
    other_client = client.post(
        "/api/v1/auth/login",
        json={"email": "proxy_user@nexavault.edu", "password": "StrongPass123!"},
        headers={"X-Forwarded-For": "198.51.100.20"},
    )
    assert other_client.status_code == 200

    # 3. Multi-hop topology (e.g., Vercel Edge + Render proxy -> TRUSTED_PROXY_HOPS=2):
    # Rightmost hop is proxy (172.16.0.5), 2nd-from-right is real client (198.51.100.30)
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 2)
    limiter._storage.reset()
    for idx in range(10):
        res = client.post(
            "/api/v1/auth/login",
            json={"email": "proxy_user@nexavault.edu", "password": "WrongPassword!"},
            headers={"X-Forwarded-For": f"1.1.1.{idx + 1}, 198.51.100.30, 172.16.0.5"},
        )
        assert res.status_code == 401

    blocked_multihop = client.post(
        "/api/v1/auth/login",
        json={"email": "proxy_user@nexavault.edu", "password": "WrongPassword!"},
        headers={"X-Forwarded-For": "8.8.8.8, 198.51.100.30, 172.16.0.6"},
    )
    assert blocked_multihop.status_code == 429
