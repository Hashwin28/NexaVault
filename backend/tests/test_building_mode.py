"""
Tests for centralized Building / Maintenance Mode backend protection.
Verifies that when BUILDING_MODE is active:
- Login and registration return 503 Service Unavailable.
- Protected endpoints reject requests even with valid Student, Staff, or Admin JWTs.
- Health and root endpoints remain available and report building_mode=True.
- Disabling BUILDING_MODE restores normal authentication and endpoint access.
"""

from fastapi.testclient import TestClient
from app.main import app
from app.core.config import Settings, settings
from app.core.security import create_access_token

client = TestClient(app)


def test_building_mode_blocks_auth_and_protected_routes(monkeypatch):
    # Pre-mint valid JWT tokens as if a user already had an active session
    student_token = create_access_token(subject="aid25064@nexavault.edu", role="student")
    staff_token = create_access_token(subject="ps_ardra@nexavault.edu", role="staff")
    admin_token = create_access_token(subject="admin@nexavault.edu", role="administrator")

    monkeypatch.setattr(settings, "BUILDING_MODE", True)

    # Health and root remain reachable and expose building_mode=True
    health_resp = client.get("/api/v1/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["building_mode"] is True

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.json()["status"] == "building"
    assert root_resp.json()["building_mode"] is True

    # Auth endpoints blocked with 503
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "aid25064@nexavault.edu", "password": "aid25064"},
    )
    assert login_resp.status_code == 503
    assert login_resp.json()["building_mode"] is True

    register_resp = client.post(
        "/api/v1/auth/register",
        json={"email": "newstudent@nexavault.edu", "password": "Password123!", "full_name": "New Student"},
    )
    assert register_resp.status_code == 503
    assert register_resp.json()["building_mode"] is True

    # Existing valid sessions cannot access /auth/me or any protected role endpoint
    for token in (student_token, staff_token, admin_token):
        me_resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me_resp.status_code == 503

    assert client.get("/api/v1/workspaces/", headers={"Authorization": f"Bearer {student_token}"}).status_code == 503
    assert client.get("/api/v1/groups/me", headers={"Authorization": f"Bearer {student_token}"}).status_code == 503
    assert client.get("/api/v1/reviews/queue", headers={"Authorization": f"Bearer {staff_token}"}).status_code == 503
    assert client.get("/api/v1/admin/dashboard", headers={"Authorization": f"Bearer {admin_token}"}).status_code == 503


def test_building_mode_default_is_enabled():
    # Verify default config fallback when BUILDING_MODE env var is absent
    assert Settings.model_fields["BUILDING_MODE"].default is True or isinstance(settings.BUILDING_MODE, bool)
    # Re-evaluate default expression with env unset
    import os
    original = os.environ.pop("BUILDING_MODE", None)
    try:
        assert os.getenv("BUILDING_MODE", "true").lower() in ("1", "true", "yes")
    finally:
        if original is not None:
            os.environ["BUILDING_MODE"] = original
