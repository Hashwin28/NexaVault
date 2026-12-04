"""
NexaVault Phase 1 Security Hardening Verification Test Suite.

Comprehensive tests covering:
1. Production configuration and JWT_SECRET validation (ADR-006).
2. Explicit, operator-controlled Administrator bootstrap CLI (idempotency, role protection, department validation).
3. Department-level Administrator isolation (ADR-002: fail-closed for NULL dept, untagged workspace isolation, cross-dept block).
4. Academic operational role boundary enforcement (Admin blocked from evaluation, marks, publishing).
5. Protected uploaded file access (static mount removal, 401 unauthenticated, 403 cross-workspace, path traversal prevention, token query param support).
"""

import os
import io
import pytest
from datetime import datetime, timezone, timedelta
from PIL import Image
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.main import app
from app.api.deps import get_db
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceStaff, WorkspaceGroup, WorkspaceNotice
from app.models.group import Group, GroupMembership
from app.core.security import hash_password, create_access_token, verify_password
from app.core.config import Settings
from app.cli.bootstrap_admin import bootstrap_administrator
from app.services.storage_service import get_storage_dir, delete_notice_images

DATABASE_URL = "sqlite:///:memory:"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool)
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
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


def create_user(db, email, password, role, full_name, department=None, is_active=True):
    user = User(
        email=email,
        hashed_password=hash_password(password),
        role=role,
        full_name=full_name,
        department=department,
        is_active=is_active,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def auth_headers(user):
    token = create_access_token(subject=user.email, role=user.role)
    return {"Authorization": f"Bearer {token}"}


# ===========================================================================
# 1. Production Configuration & JWT_SECRET Validation Tests
# ===========================================================================

def test_production_startup_fails_with_default_secret():
    """In production, using the default fallback JWT secret must raise a critical configuration error."""
    with pytest.raises(ValueError) as exc_info:
        Settings(
            ENVIRONMENT="production",
            JWT_SECRET="nexavault_secret_key_production_grade_32_chars_min"
        )
    assert "CRITICAL SECURITY CONFIGURATION ERROR" in str(exc_info.value)


def test_production_startup_fails_with_missing_or_short_secret():
    """In production, an empty or short (<32 chars) JWT secret must raise a critical configuration error."""
    with pytest.raises(ValueError):
        Settings(ENVIRONMENT="production", JWT_SECRET="")

    with pytest.raises(ValueError):
        Settings(ENVIRONMENT="production", JWT_SECRET="short_secret_under_32_chars")


def test_production_startup_succeeds_with_strong_secret():
    """In production, a strong, unique JWT secret >= 32 characters passes validation."""
    strong_secret = "a_very_strong_production_secret_key_2026_xyz_secure_random"
    settings_obj = Settings(ENVIRONMENT="production", JWT_SECRET=strong_secret)
    assert settings_obj.JWT_SECRET == strong_secret
    assert settings_obj.ENVIRONMENT == "production"


def test_development_allows_default_secret():
    """In development mode, local execution with default secret remains permitted for developer convenience."""
    settings_obj = Settings(ENVIRONMENT="development", JWT_SECRET="nexavault_secret_key_production_grade_32_chars_min")
    assert settings_obj.JWT_SECRET == "nexavault_secret_key_production_grade_32_chars_min"


# ===========================================================================
# 2. Administrator Provisioning CLI Tests (Idempotency & Safety)
# ===========================================================================

def test_bootstrap_admin_success(db):
    """Explicitly provisioning an administrator creates an active department-scoped account."""
    success = bootstrap_administrator(
        email="new.admin.cs@nexavault.edu",
        full_name="CS Lead Admin",
        department="CS",
        password="SuperSecureAdmin2026!",
        db_session=db,
    )
    assert success is True

    user = db.query(User).filter(User.email == "new.admin.cs@nexavault.edu").first()
    assert user is not None
    assert user.role == "administrator"
    assert user.department == "CS"
    assert user.is_active is True
    assert verify_password("SuperSecureAdmin2026!", user.hashed_password)


def test_bootstrap_admin_requires_department(db):
    """ADR-002: Provisioning an administrator without a department is rejected."""
    success = bootstrap_administrator(
        email="global.admin@nexavault.edu",
        full_name="Global Admin",
        department=None,
        password="SuperSecureAdmin2026!",
        db_session=db,
    )
    assert success is False
    assert db.query(User).filter(User.email == "global.admin@nexavault.edu").first() is None


def test_bootstrap_admin_idempotency_does_not_reset_password(db):
    """Running bootstrap a second time for an existing admin is idempotent and does NOT reset password."""
    # First provision
    bootstrap_administrator(
        email="idempotent.admin@nexavault.edu",
        full_name="CS Admin",
        department="CS",
        password="InitialPassword2026!",
        db_session=db,
    )
    admin = db.query(User).filter(User.email == "idempotent.admin@nexavault.edu").first()
    initial_hash = admin.hashed_password

    # Second provision with a different password
    success = bootstrap_administrator(
        email="idempotent.admin@nexavault.edu",
        full_name="CS Admin",
        department="CS",
        password="NewDifferentPassword2026!",
        db_session=db,
    )
    assert success is True

    db.refresh(admin)
    # Password hash must NOT have changed!
    assert admin.hashed_password == initial_hash
    assert verify_password("InitialPassword2026!", admin.hashed_password)
    assert not verify_password("NewDifferentPassword2026!", admin.hashed_password)


def test_bootstrap_admin_cannot_reactivate_deactivated_account(db):
    """Bootstrap provisioning cannot be abused to silently reactivate a disabled admin account."""
    admin = create_user(db, "disabled.admin@nexavault.edu", "pass12345", "administrator", "Disabled Admin", "CS", is_active=False)

    success = bootstrap_administrator(
        email="disabled.admin@nexavault.edu",
        full_name="Disabled Admin",
        department="CS",
        password="NewPassword2026!",
        db_session=db,
    )
    assert success is False
    db.refresh(admin)
    assert admin.is_active is False


def test_bootstrap_admin_cannot_change_existing_user_role(db):
    """Bootstrap provisioning cannot silently escalate an existing student or staff user to administrator."""
    student = create_user(db, "student.tamper@nexavault.edu", "pass12345", "student", "Student User", "CS")

    success = bootstrap_administrator(
        email="student.tamper@nexavault.edu",
        full_name="Student User",
        department="CS",
        password="NewPassword2026!",
        db_session=db,
    )
    assert success is False
    db.refresh(student)
    assert student.role == "student"


# ===========================================================================
# 3. Department Isolation & ADR-002 Enforcement Tests
# ===========================================================================

def test_admin_access_within_department(client, db):
    """Department administrator can access workspaces and resources within their department."""
    staff = create_user(db, "staff.cs@nexavault.edu", "pass", "staff", "CS Staff", "CS")
    ws_cs = Workspace(id="CS-P1", name="CS Capstone", term="2026", department="CS", owner_id=staff.id)
    db.add(ws_cs)
    db.commit()

    admin_cs = create_user(db, "admin.cs.view@nexavault.edu", "pass", "administrator", "CS Admin", "CS")

    res = client.get("/api/v1/admin/workspaces", headers=auth_headers(admin_cs))
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == "CS-P1"


def test_rejection_of_cross_department_access(client, db):
    """Department administrator is rejected (404/403) from accessing another department's workspace."""
    staff_ece = create_user(db, "staff.ece@nexavault.edu", "pass", "staff", "ECE Staff", "ECE")
    ws_ece = Workspace(id="ECE-P1", name="ECE Robotics", term="2026", department="ECE", owner_id=staff_ece.id)
    db.add(ws_ece)
    db.commit()

    admin_cs = create_user(db, "admin.cs.cross@nexavault.edu", "pass", "administrator", "CS Admin", "CS")

    # Listing must NOT include ECE workspace
    res_list = client.get("/api/v1/admin/workspaces", headers=auth_headers(admin_cs))
    assert res_list.status_code == 200
    assert len(res_list.json()["items"]) == 0

    # Direct access to ECE workspace returns 404
    res_direct = client.get("/api/v1/admin/workspaces/ECE-P1", headers=auth_headers(admin_cs))
    assert res_direct.status_code in [403, 404]


def test_rejection_of_access_when_admin_department_is_null(client, db):
    """ADR-002: An administrator with NULL department has NO access to any department resources (fail-closed)."""
    staff_cs = create_user(db, "staff.cs.null@nexavault.edu", "pass", "staff", "CS Staff", "CS")
    ws_cs = Workspace(id="CS-NULL-1", name="CS Capstone", term="2026", department="CS", owner_id=staff_cs.id)
    db.add(ws_cs)
    db.commit()

    admin_null = create_user(db, "admin.null.dept@nexavault.edu", "pass", "administrator", "Null Admin", department=None)

    # Workspaces list returns empty
    res_list = client.get("/api/v1/admin/workspaces", headers=auth_headers(admin_null))
    assert res_list.status_code == 200
    assert len(res_list.json()["items"]) == 0

    # Dashboard returns 0 workspaces and 0 staff
    res_dash = client.get("/api/v1/admin/dashboard", headers=auth_headers(admin_null))
    assert res_dash.status_code == 200
    assert res_dash.json()["total_workspaces"] == 0
    assert res_dash.json()["total_staff"] == 0

    # Direct workspace access rejected
    res_direct = client.get("/api/v1/admin/workspaces/CS-NULL-1", headers=auth_headers(admin_null))
    assert res_direct.status_code in [403, 404]


def test_isolation_of_untagged_workspaces(client, db):
    """ADR-002: Workspaces without a department tag are isolated and never visible to department admins."""
    staff = create_user(db, "staff.untagged@nexavault.edu", "pass", "staff", "General Staff", "CS")
    ws_untagged = Workspace(id="UNTAGGED-1", name="Untagged Workspace", term="2026", department=None, owner_id=staff.id)
    db.add(ws_untagged)
    db.commit()

    admin_cs = create_user(db, "admin.cs.untag@nexavault.edu", "pass", "administrator", "CS Admin", "CS")

    res_list = client.get("/api/v1/admin/workspaces", headers=auth_headers(admin_cs))
    assert res_list.status_code == 200
    ws_ids = [w["id"] for w in res_list.json()["items"]]
    assert "UNTAGGED-1" not in ws_ids

    res_direct = client.get("/api/v1/admin/workspaces/UNTAGGED-1", headers=auth_headers(admin_cs))
    assert res_direct.status_code in [403, 404]


def test_admin_cannot_move_workspace_to_different_department(client, db):
    """ADR-002: An administrator cannot reassign a workspace to another department."""
    staff = create_user(db, "staff.cs.move@nexavault.edu", "pass", "staff", "CS Staff", "CS")
    ws_cs = Workspace(id="CS-MOVE-1", name="CS Capstone", term="2026", department="CS", owner_id=staff.id)
    db.add(ws_cs)
    db.commit()

    admin_cs = create_user(db, "admin.cs.reassign@nexavault.edu", "pass", "administrator", "CS Admin", "CS")

    res = client.patch(
        "/api/v1/admin/workspaces/CS-MOVE-1",
        json={"department": "ECE"},
        headers=auth_headers(admin_cs),
    )
    assert res.status_code == 400
    assert "cannot reassign workspaces" in res.json()["detail"].lower()


# ===========================================================================
# 4. Academic Operational Role Boundaries Tests
# ===========================================================================

def test_admin_strictly_blocked_from_grading_and_evaluation(client, db):
    """Administrators are strictly blocked from reviewing submissions or entering marks."""
    admin = create_user(db, "admin.eval@nexavault.edu", "pass", "administrator", "Admin", "CS")

    res = client.post(
        "/api/v1/reviews/100/evaluate",
        json={"verdict": "APPROVED", "feedback": "Tamper feedback", "scores": []},
        headers=auth_headers(admin),
    )
    assert res.status_code == 403
    assert "Staff role required" in res.json()["detail"]


def test_admin_strictly_blocked_from_publishing_results(client, db):
    """Administrators are strictly blocked from publishing evaluation results."""
    admin = create_user(db, "admin.pub@nexavault.edu", "pass", "administrator", "Admin", "CS")

    res = client.post("/api/v1/results/workspace/CS-P1/publish", headers=auth_headers(admin))
    assert res.status_code == 403
    assert "Staff role required" in res.json()["detail"]


def test_admin_strictly_blocked_from_creating_workspaces(client, db):
    """Administrators are blocked from creating academic workspaces (Staff responsibility)."""
    admin = create_user(db, "admin.ws.create@nexavault.edu", "pass", "administrator", "Admin", "CS")

    res = client.post(
        "/api/v1/workspaces",
        json={"name": "Admin WS", "term": "2026", "description": "Illegal creation"},
        headers=auth_headers(admin),
    )
    assert res.status_code == 403
    assert "Staff role required" in res.json()["detail"]


# ===========================================================================
# 5. Protected Uploaded Files & Notice Images Tests
# ===========================================================================

def test_static_uploads_mount_is_removed(client):
    """The unauthenticated public /uploads static directory mount must be completely removed."""
    res = client.get("/uploads/test.txt")
    assert res.status_code in [404, 405]


def test_notice_image_unauthenticated_request_rejected(client, db):
    """Unauthenticated requests to notice image attachments must return 401 Unauthorized."""
    res = client.get("/api/v1/workspaces/notices/images/some_image_key.webp")
    assert res.status_code == 401
    assert "Authentication credentials required" in res.json()["detail"]


def test_notice_image_path_traversal_rejected(client, db):
    """Path traversal attempts via filename manipulation must be rejected with 400 Bad Request."""
    staff = create_user(db, "staff.pt@nexavault.edu", "pass", "staff", "Staff", "CS")
    headers = auth_headers(staff)

    res1 = client.get("/api/v1/workspaces/notices/images/../../etc/passwd", headers=headers)
    assert res1.status_code in [400, 404]

    res2 = client.get("/api/v1/workspaces/notices/images/..%2F..%2Fsecret.txt", headers=headers)
    assert res2.status_code in [400, 404]


def test_notice_image_cross_workspace_access_rejected(client, db):
    """Users who do NOT belong to the workspace cannot view its notice image attachments (403 Forbidden)."""
    # 1. Staff who owns WS-A
    staff_a = create_user(db, "staff.a@nexavault.edu", "pass", "staff", "Staff A", "CS")
    ws_a = Workspace(id="WS-A", name="Workspace A", term="2026", department="CS", owner_id=staff_a.id)
    db.add(ws_a)
    db.commit()

    # 2. Add an image file to storage
    storage_dir = get_storage_dir()
    test_key = "secure_notice_img_12345.webp"
    test_path = os.path.join(storage_dir, test_key)
    with open(test_path, "wb") as f:
        f.write(b"RIFF....WEBPVP8 ... fake webp bytes")

    # 3. Add notice record
    notice = WorkspaceNotice(
        workspace_id="WS-A",
        author_id=staff_a.id,
        title="Private Notice",
        body="Private attachment",
        image_key=test_key,
        image_url=f"/api/v1/workspaces/notices/images/{test_key}",
        is_archived=False,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
    )
    db.add(notice)
    db.commit()

    # 4. Unrelated student from outside WS-A attempts to view image
    outsider_student = create_user(db, "outsider@nexavault.edu", "pass", "student", "Outsider", "CS")

    res = client.get(
        f"/api/v1/workspaces/notices/images/{test_key}",
        headers=auth_headers(outsider_student),
    )
    assert res.status_code == 403
    assert "Access denied" in res.json()["detail"]

    # Cleanup test file
    try:
        os.remove(test_path)
    except Exception:
        pass


def test_notice_image_authorized_access_via_header_and_query_token(client, db):
    """Authorized users can retrieve notice images via Bearer header or ?token=<jwt> parameter."""
    # 1. Workspace owner (staff)
    staff = create_user(db, "staff.owner.notice@nexavault.edu", "pass", "staff", "Owner", "CS")
    ws = Workspace(id="WS-AUTHORIZED-1", name="Authorized WS", term="2026", department="CS", owner_id=staff.id)
    db.add(ws)
    db.commit()

    # 2. Add image file to storage
    storage_dir = get_storage_dir()
    test_key = "authorized_notice_img_67890.webp"
    test_path = os.path.join(storage_dir, test_key)
    with open(test_path, "wb") as f:
        f.write(b"RIFF....WEBPVP8 ... fake webp bytes")

    # 3. Add notice record
    notice = WorkspaceNotice(
        workspace_id="WS-AUTHORIZED-1",
        author_id=staff.id,
        title="Authorized Notice",
        body="Authorized attachment",
        image_key=test_key,
        image_url=f"/api/v1/workspaces/notices/images/{test_key}",
        is_archived=False,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=24),
    )
    db.add(notice)
    db.commit()

    # Access via Authorization Bearer header
    res_header = client.get(
        f"/api/v1/workspaces/notices/images/{test_key}",
        headers=auth_headers(staff),
    )
    assert res_header.status_code == 200
    assert "private" in res_header.headers.get("cache-control", "")

    # Access via ?token= query parameter (for browser <img> rendering)
    token = create_access_token(subject=staff.email, role=staff.role)
    res_query = client.get(f"/api/v1/workspaces/notices/images/{test_key}?token={token}")
    assert res_query.status_code == 200
    assert "private" in res_query.headers.get("cache-control", "")

    # Cleanup test file
    try:
        os.remove(test_path)
    except Exception:
        pass
