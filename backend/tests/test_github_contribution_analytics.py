"""
Comprehensive Backend Tests for NexaVault GitHub Contribution Analytics.

Covers:
- GitHub URL parsing & validation (valid formats, invalid/SSRF rejection)
- Full commit-history retrieval with multi-page Link header pagination
- Empty repository handling (409 Conflict)
- Contributor aggregation & stable identity resolution (gh_id, gh_login, git_email, git_name, anonymous)
- Duplicate commit prevention (in-batch & DB unique constraint)
- Verified contributor mapping (never auto-guessed by display name) & unmapped contributor handling
- Incremental synchronization without double-counting
- GitHub API error handling (rate limits, 403/404 inaccessible/private, 401 auth failure, network errors, incomplete pagination)
- GitHub webhook HMAC-SHA256 signature verification & duplicate delivery idempotency
- Staff authorization & cross-workspace/role access rejection
"""

import hashlib
import hmac
import json
import uuid
from datetime import datetime, timezone
from typing import Callable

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
from app.models.github import GithubCommit, GithubLink
from app.models.group import Group, GroupMembership
from app.models.project import Project
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceGroup, WorkspaceStaff
from app.services import github_analytics_service as gh_service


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
    cache.clear()
    Base.metadata.create_all(bind=engine)
    app.dependency_overrides[get_db] = override_get_db
    yield
    Base.metadata.drop_all(bind=engine)
    app.dependency_overrides.pop(get_db, None)
    cache.clear()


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


def auth_headers(user: User) -> dict:
    token = create_access_token(
        subject=user.email,
        role=user.role,
        extra_claims={"id": user.id, "department": user.department, "full_name": user.full_name},
    )
    return {"Authorization": f"Bearer {token}"}


def make_commit_payload(
    sha: str,
    *,
    gh_id: int = None,
    gh_login: str = None,
    author_name: str = "Dev",
    author_email: str = "dev@example.com",
    message: str = "feat: commit",
    date_str: str = "2026-11-20T10:00:00Z",
):
    author_obj = None
    if gh_id is not None or gh_login is not None:
        author_obj = {
            "id": gh_id,
            "login": gh_login,
            "avatar_url": f"https://avatars.githubusercontent.com/u/{gh_id or 1}" if gh_login else None,
        }
    return {
        "sha": sha,
        "commit": {
            "message": message,
            "author": {
                "name": author_name,
                "email": author_email,
                "date": date_str,
            },
        },
        "author": author_obj,
    }


def patch_httpx_client(monkeypatch, handler: Callable[[httpx.Request], httpx.Response]):
    transport = httpx.MockTransport(handler)
    real_client_cls = httpx.Client

    def mock_client_factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real_client_cls(*args, **kwargs)

    monkeypatch.setattr(gh_service.httpx, "Client", mock_client_factory)


@pytest.fixture
def analytics_env(db):
    uid = uuid.uuid4().hex[:6].upper()
    staff1 = User(
        email=f"staff1_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Dr. Staff One",
        role="staff",
        is_active=True,
    )
    staff_other = User(
        email=f"staff2_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Dr. Staff Two",
        role="staff",
        is_active=True,
    )
    admin_user = User(
        email=f"admin_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Dept Admin",
        role="administrator",
        department="CS",
        is_active=True,
    )
    alice = User(
        email=f"alice_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Alice Johnson",
        roll_number="23AID001",
        role="student",
        github_username="alice-gh",
        github_user_id=101,
        is_active=True,
    )
    bob = User(
        email=f"bob_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Bob Smith",
        roll_number="23AID002",
        role="student",
        # Intentionally NO github_username on profile to test explicit mapping & non-auto-guessing
        is_active=True,
    )
    outsider_student = User(
        email=f"outsider_{uid}@nexavault.edu",
        hashed_password=hash_password("Pass123!"),
        full_name="Outsider Student",
        role="student",
        is_active=True,
    )
    db.add_all([staff1, staff_other, admin_user, alice, bob, outsider_student])
    db.flush()

    ws1 = Workspace(id=f"CS204-{uid}", name="DSA", term="Fall 2026", department="CS", owner_id=staff1.id)
    ws2 = Workspace(id=f"AI301-{uid}", name="AI", term="Fall 2026", department="CS", owner_id=staff_other.id)
    db.add_all([ws1, ws2])
    db.flush()

    db.add(WorkspaceStaff(workspace_id=ws1.id, user_id=staff1.id, role="owner"))
    db.add(WorkspaceStaff(workspace_id=ws2.id, user_id=staff_other.id, role="owner"))

    from app.models.workspace import WorkspaceMembership

    group = Group(workspace_id=ws1.id, name="Team Quantum", code=f"TQ{uid}", created_by=alice.id, is_deleted=False)
    db.add(group)
    db.flush()

    db.add_all([
        WorkspaceMembership(workspace_id=ws1.id, user_id=alice.id, role="STUDENT", status="ACTIVE"),
        WorkspaceMembership(workspace_id=ws1.id, user_id=bob.id, role="STUDENT", status="ACTIVE"),
    ])
    db.flush()

    db.add_all([
        GroupMembership(workspace_id=ws1.id, group_id=group.id, user_id=alice.id, status="ACTIVE"),
        GroupMembership(workspace_id=ws1.id, group_id=group.id, user_id=bob.id, status="ACTIVE"),
        WorkspaceGroup(workspace_id=ws1.id, group_id=group.id, enrolled_by=staff1.id),
    ])

    project = Project(
        workspace_id=ws1.id,
        group_id=group.id,
        name="Distributed Cache Engine",
        description="LSM + Cache",
        created_by=alice.id,
    )
    db.add(project)
    db.commit()

    return {
        "staff1": staff1,
        "staff_other": staff_other,
        "admin": admin_user,
        "alice": alice,
        "bob": bob,
        "outsider_student": outsider_student,
        "ws1": ws1,
        "ws2": ws2,
        "group": group,
        "project": project,
    }


def test_github_url_validation_formats():
    assert gh_service.parse_and_validate_github_url("https://github.com/Hashwin28/NexaVault") == (
        "Hashwin28", "NexaVault", "https://github.com/Hashwin28/NexaVault"
    )
    assert gh_service.parse_and_validate_github_url("https://www.github.com/org-1/my.repo.git/") == (
        "org-1", "my.repo", "https://github.com/org-1/my.repo"
    )
    assert gh_service.parse_and_validate_github_url("git@github.com:octocat/Hello-World.git") == (
        "octocat", "Hello-World", "https://github.com/octocat/Hello-World"
    )
    assert gh_service.parse_and_validate_github_url("octocat/Hello-World") == (
        "octocat", "Hello-World", "https://github.com/octocat/Hello-World"
    )

    invalid_urls = [
        "",
        "https://gitlab.com/org/repo",
        "http://127.0.0.1:8000/org/repo",
        "https://github.com/only-owner",
        "https://github.com/owner/repo/issues",
        "https://github.com/owner/repo?tab=commits",
        "https://github.com/-badowner/repo",
    ]
    for bad in invalid_urls:
        with pytest.raises(gh_service.InvalidGithubRepoUrlError):
            gh_service.parse_and_validate_github_url(bad)


def test_staff_authorization_and_cross_workspace_rejection(client, analytics_env):
    proj = analytics_env["project"]
    staff1 = analytics_env["staff1"]
    staff_other = analytics_env["staff_other"]
    alice = analytics_env["alice"]
    admin_user = analytics_env["admin"]

    # Unauthenticated -> 401
    assert client.get(f"/api/v1/projects/{proj.id}/github/analytics").status_code == 401

    # Student -> 403
    assert client.get(f"/api/v1/projects/{proj.id}/github/analytics", headers=auth_headers(alice)).status_code == 403

    # Administrator -> 403
    assert client.get(f"/api/v1/projects/{proj.id}/github/analytics", headers=auth_headers(admin_user)).status_code == 403

    # Cross-workspace staff -> 403
    assert client.get(f"/api/v1/projects/{proj.id}/github/analytics", headers=auth_headers(staff_other)).status_code == 403
    assert client.post(f"/api/v1/projects/{proj.id}/github/analytics/refresh", headers=auth_headers(staff_other)).status_code == 403
    assert client.put(
        f"/api/v1/projects/{proj.id}/github/repository",
        json={"repo_url": "https://github.com/org/repo"},
        headers=auth_headers(staff_other),
    ).status_code == 403

    # Authorized workspace staff -> 200 (no repository connected yet)
    resp = client.get(f"/api/v1/projects/{proj.id}/github/analytics", headers=auth_headers(staff1))
    assert resp.status_code == 200
    data = resp.json()
    assert data["project_id"] == proj.id
    assert data["has_repository"] is False
    assert data["sync_status"] == "NO_REPOSITORY"
    assert data["total_commits"] == 0


def test_full_history_pagination_aggregation_and_deduplication(client, db, analytics_env, monkeypatch):
    proj = analytics_env["project"]
    staff1 = analytics_env["staff1"]

    # 3 pages of commit history:
    # - Alice (gh_id=101, login=alice-gh): 3 commits (1 with different email/name, same gh_id -> still aggregated together!)
    # - Bob lookalike (author=None, author_name="Bob Smith", author_email="bob@personal.dev") -> 2 commits, MUST stay unmapped until verified!
    # - External contributor (gh_id=999, login=ext-dev) -> 1 commit
    # - Anonymous commit (author=None, name="", email="") -> 1 commit
    # - Duplicate SHA "sha_alice_1" appearing on page 2 as well -> MUST NOT be double-counted!
    page1 = [
        make_commit_payload("sha_alice_3", gh_id=101, gh_login="alice-gh", author_name="Alice", author_email="a1@edu.org"),
        make_commit_payload("sha_alice_2", gh_id=101, gh_login="alice-gh", author_name="Alice J", author_email="a2@gmail.com"),
        make_commit_payload("sha_alice_1", gh_id=101, gh_login="alice-gh", author_name="Alice", author_email="a1@edu.org"),
    ]
    page2 = [
        make_commit_payload("sha_alice_1", gh_id=101, gh_login="alice-gh", author_name="Alice", author_email="a1@edu.org"),  # duplicate!
        make_commit_payload("sha_bob_2", gh_id=None, gh_login=None, author_name="Bob Smith", author_email="bob@personal.dev"),
        make_commit_payload("sha_bob_1", gh_id=None, gh_login=None, author_name="Bob Smith", author_email="bob@personal.dev"),
    ]
    page3 = [
        make_commit_payload("sha_ext_1", gh_id=999, gh_login="ext-dev", author_name="External", author_email="ext@dev.io"),
        make_commit_payload("sha_anon_1", gh_id=None, gh_login=None, author_name="", author_email=""),
    ]

    api_calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        api_calls.append(str(request.url))
        if request.url.path == "/repos/nexa/cache-engine":
            return httpx.Response(200, json={
                "id": 777001,
                "full_name": "nexa/cache-engine",
                "default_branch": "main",
                "private": False,
            })
        if request.url.path == "/repos/nexa/cache-engine/commits":
            page = request.url.params.get("page", "1")
            if page == "1":
                return httpx.Response(
                    200,
                    json=page1,
                    headers={"Link": '<https://api.github.com/repos/nexa/cache-engine/commits?per_page=100&page=2>; rel="next"'},
                )
            if page == "2":
                return httpx.Response(
                    200,
                    json=page2,
                    headers={"Link": '<https://api.github.com/repos/nexa/cache-engine/commits?per_page=100&page=3>; rel="next"'},
                )
            if page == "3":
                return httpx.Response(200, json=page3)
        return httpx.Response(404, json={"message": "Not Found"})

    patch_httpx_client(monkeypatch, handler)

    # Staff associates repository -> triggers full history sync
    assoc_resp = client.put(
        f"/api/v1/projects/{proj.id}/github/repository",
        json={"repo_url": "https://github.com/nexa/cache-engine"},
        headers=auth_headers(staff1),
    )
    assert assoc_resp.status_code == 200, assoc_resp.text
    data = assoc_resp.json()

    assert data["has_repository"] is True
    assert data["sync_status"] == "SYNCED"
    assert data["repository"]["github_repo_id"] == 777001
    assert data["repository"]["default_branch"] == "main"
    assert data["last_synced_at"] is not None
    assert data["last_synced_commit_sha"] == "sha_alice_3"

    # Total unique commits = 3 (alice) + 2 (bob lookalike) + 1 (ext) + 1 (anon) = 7
    assert data["total_commits"] == 7
    assert data["total_contributors"] == 4
    assert data["identified_contributors_count"] == 1  # Only Alice is verified!
    assert data["unmapped_contributors_count"] == 3    # Bob lookalike, ext-dev, Anonymous MUST remain unmapped

    by_key = {c["contributor_key"]: c for c in data["contributors"]}
    assert by_key["gh_id:101"]["commit_count"] == 3
    assert by_key["gh_id:101"]["is_mapped"] is True
    assert by_key["gh_id:101"]["member"]["full_name"] == "Alice Johnson"

    # Display name similarity ("Bob Smith") did NOT auto-map Bob!
    assert by_key["git_email:bob@personal.dev"]["commit_count"] == 2
    assert by_key["git_email:bob@personal.dev"]["is_mapped"] is False
    assert by_key["git_email:bob@personal.dev"]["member"] is None

    assert by_key["gh_id:999"]["commit_count"] == 1
    assert by_key["gh_id:999"]["is_mapped"] is False

    assert by_key["unknown:anonymous"]["commit_count"] == 1
    assert by_key["unknown:anonymous"]["display_name"] == "Anonymous Contributor"
    assert by_key["unknown:anonymous"]["is_mapped"] is False

    # Subsequent GET /analytics serves from DB/cache without hitting GitHub API again
    calls_before = len(api_calls)
    get_resp = client.get(f"/api/v1/projects/{proj.id}/github/analytics", headers=auth_headers(staff1))
    assert get_resp.status_code == 200
    assert len(api_calls) == calls_before


def test_explicit_verified_contributor_mapping_and_validation(client, db, analytics_env, monkeypatch):
    proj = analytics_env["project"]
    staff1 = analytics_env["staff1"]
    bob = analytics_env["bob"]
    alice = analytics_env["alice"]
    outsider = analytics_env["outsider_student"]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/nexa/map-test":
            return httpx.Response(200, json={"id": 888, "full_name": "nexa/map-test", "default_branch": "main", "private": False})
        if request.url.path == "/repos/nexa/map-test/commits":
            return httpx.Response(200, json=[
                make_commit_payload("s1", gh_id=101, gh_login="alice-gh", author_name="Alice"),
                make_commit_payload("s2", gh_id=202, gh_login="bob-dev", author_name="Bobby"),
                make_commit_payload("s3", gh_id=202, gh_login="bob-dev", author_name="Bobby"),
                make_commit_payload("s4", gh_id=303, gh_login="mentor-ext", author_name="Mentor"),
            ])
        return httpx.Response(404)

    patch_httpx_client(monkeypatch, handler)

    client.put(
        f"/api/v1/projects/{proj.id}/github/repository",
        json={"repo_url": "https://github.com/nexa/map-test"},
        headers=auth_headers(staff1),
    )

    # Before mapping Bob: bob-dev is unmapped
    before = client.get(f"/api/v1/projects/{proj.id}/github/analytics", headers=auth_headers(staff1)).json()
    assert before["identified_contributors_count"] == 1
    assert before["unmapped_contributors_count"] == 2

    # Cannot map an outsider student who is not in the project team
    bad_member = client.put(
        f"/api/v1/projects/{proj.id}/github/contributors/map",
        json={"user_id": outsider.id, "github_username": "bob-dev"},
        headers=auth_headers(staff1),
    )
    assert bad_member.status_code == 400

    # Staff explicitly verifies Bob -> @bob-dev
    map_resp = client.put(
        f"/api/v1/projects/{proj.id}/github/contributors/map",
        json={"user_id": bob.id, "github_username": "@bob-dev"},
        headers=auth_headers(staff1),
    )
    assert map_resp.status_code == 200, map_resp.text
    after = map_resp.json()
    assert after["identified_contributors_count"] == 2
    assert after["unmapped_contributors_count"] == 1
    bob_item = next(c for c in after["contributors"] if c["github_login"] == "bob-dev")
    assert bob_item["is_mapped"] is True
    assert bob_item["mapping_source"] == "project_mapping"
    assert bob_item["member"]["user_id"] == bob.id
    assert bob_item["commit_count"] == 2

    # Conflict if trying to map same github_login to Alice too
    conflict = client.put(
        f"/api/v1/projects/{proj.id}/github/contributors/map",
        json={"user_id": alice.id, "github_username": "bob-dev"},
        headers=auth_headers(staff1),
    )
    assert conflict.status_code == 409

    # Unmap Bob -> returns to unmapped state
    unmap_resp = client.delete(
        f"/api/v1/projects/{proj.id}/github/contributors/map/{bob.id}",
        headers=auth_headers(staff1),
    )
    assert unmap_resp.status_code == 200
    assert unmap_resp.json()["identified_contributors_count"] == 1
    assert unmap_resp.json()["unmapped_contributors_count"] == 2


def test_incremental_sync_and_manual_refresh(client, db, analytics_env, monkeypatch):
    proj = analytics_env["project"]
    staff1 = analytics_env["staff1"]

    phase = {"step": 1}
    commit_requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/nexa/inc-repo":
            return httpx.Response(200, json={"id": 555, "full_name": "nexa/inc-repo", "default_branch": "main", "private": False})
        if request.url.path == "/repos/nexa/inc-repo/commits":
            page = request.url.params.get("page", "1")
            commit_requests.append((phase["step"], page))
            if phase["step"] == 1:
                if page == "1":
                    return httpx.Response(
                        200,
                        json=[make_commit_payload("sha_2", gh_id=101, gh_login="alice-gh")],
                        headers={"Link": '<https://api.github.com/repos/nexa/inc-repo/commits?per_page=100&page=2>; rel="next"'},
                    )
                return httpx.Response(200, json=[make_commit_payload("sha_1", gh_id=101, gh_login="alice-gh")])
            else:
                # Step 2: 2 new commits pushed on top of sha_2; page 1 stops at marker sha_2 without needing page 2!
                if page == "1":
                    return httpx.Response(
                        200,
                        json=[
                            make_commit_payload("sha_4", gh_id=202, gh_login="bob-gh"),
                            make_commit_payload("sha_3", gh_id=101, gh_login="alice-gh"),
                            make_commit_payload("sha_2", gh_id=101, gh_login="alice-gh"),
                        ],
                        headers={"Link": '<https://api.github.com/repos/nexa/inc-repo/commits?per_page=100&page=2>; rel="next"'},
                    )
                raise AssertionError("Incremental sync should have stopped at sha_2 without requesting page 2!")
        return httpx.Response(404)

    patch_httpx_client(monkeypatch, handler)

    # Initial link & full sync
    r1 = client.put(
        f"/api/v1/projects/{proj.id}/github/repository",
        json={"repo_url": "https://github.com/nexa/inc-repo"},
        headers=auth_headers(staff1),
    )
    assert r1.status_code == 200
    assert r1.json()["total_commits"] == 2

    # New commits pushed -> manual refresh (incremental)
    phase["step"] = 2
    # Passing manipulated repo_url query/body must NOT alter target repository
    r2 = client.post(
        f"/api/v1/projects/{proj.id}/github/analytics/refresh?repo_url=https://github.com/evil/other",
        headers=auth_headers(staff1),
    )
    assert r2.status_code == 200, r2.text
    res2 = r2.json()
    assert res2["incremental"] is True
    assert res2["new_commits_added"] == 2
    assert res2["total_commits"] == 4
    assert res2["analytics"]["repository"]["full_name"] == "nexa/inc-repo"
    assert res2["analytics"]["last_synced_commit_sha"] == "sha_4"
    assert (2, "2") not in commit_requests


def test_github_api_failures_rate_limits_and_incomplete_pagination(client, db, analytics_env, monkeypatch):
    proj = analytics_env["project"]
    staff1 = analytics_env["staff1"]

    mode = {"case": "ok"}

    def handler(request: httpx.Request) -> httpx.Response:
        if mode["case"] == "ok":
            if request.url.path == "/repos/nexa/err-repo":
                return httpx.Response(200, json={"id": 444, "full_name": "nexa/err-repo", "default_branch": "main", "private": False})
            return httpx.Response(200, json=[make_commit_payload("sha_init", gh_id=101, gh_login="alice-gh")])

        if mode["case"] == "rate_limit":
            return httpx.Response(
                403,
                json={"message": "API rate limit exceeded"},
                headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1800000000"},
            )

        if mode["case"] == "private_404":
            return httpx.Response(404, json={"message": "Not Found"})

        if mode["case"] == "auth_401":
            return httpx.Response(401, json={"message": "Bad credentials"})

        if mode["case"] == "network":
            raise httpx.ConnectTimeout("Timed out connecting to api.github.com")

        if mode["case"] == "empty_repo":
            if request.url.path == "/repos/nexa/err-repo":
                return httpx.Response(200, json={"id": 444, "full_name": "nexa/err-repo", "default_branch": "main", "private": False})
            return httpx.Response(409, json={"message": "Git Repository is empty."})

        if mode["case"] == "incomplete_pagination":
            if request.url.path == "/repos/nexa/err-repo":
                return httpx.Response(200, json={"id": 444, "full_name": "nexa/err-repo", "default_branch": "main", "private": False})
            return httpx.Response(
                200,
                json=[make_commit_payload("sha_p1", gh_id=101, gh_login="alice-gh")],
                headers={"Link": '<https://api.github.com/repos/nexa/err-repo/commits?page=2>; rel="next"'},
            )
        return httpx.Response(500)

    patch_httpx_client(monkeypatch, handler)

    # 1. Seed initial synced state (1 commit)
    r_ok = client.put(
        f"/api/v1/projects/{proj.id}/github/repository",
        json={"repo_url": "https://github.com/nexa/err-repo"},
        headers=auth_headers(staff1),
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["total_commits"] == 1

    # 2. Rate Limit -> 429, preserves previously persisted commit!
    mode["case"] = "rate_limit"
    r_rl = client.post(f"/api/v1/projects/{proj.id}/github/analytics/refresh", headers=auth_headers(staff1))
    assert r_rl.status_code == 429
    assert r_rl.json()["error_code"] == "RATE_LIMITED"
    persisted = client.get(f"/api/v1/projects/{proj.id}/github/analytics", headers=auth_headers(staff1)).json()
    assert persisted["sync_status"] == "RATE_LIMITED"
    assert persisted["total_commits"] == 1  # Previously synced data preserved

    # 3. Private/Not Found -> 404
    mode["case"] = "private_404"
    r_nf = client.post(f"/api/v1/projects/{proj.id}/github/analytics/refresh", headers=auth_headers(staff1))
    assert r_nf.status_code == 404
    assert r_nf.json()["error_code"] == "REPO_NOT_FOUND"

    # 4. Auth failure -> 502 (without exposing secret)
    mode["case"] = "auth_401"
    r_auth = client.post(f"/api/v1/projects/{proj.id}/github/analytics/refresh", headers=auth_headers(staff1))
    assert r_auth.status_code == 502
    assert r_auth.json()["error_code"] == "AUTH_FAILED"

    # 5. Network timeout -> 502
    mode["case"] = "network"
    r_net = client.post(f"/api/v1/projects/{proj.id}/github/analytics/refresh", headers=auth_headers(staff1))
    assert r_net.status_code == 502
    assert r_net.json()["error_code"] == "NETWORK_ERROR"

    # 6. Incomplete pagination -> 502, must NOT mark SYNCED
    mode["case"] = "incomplete_pagination"
    monkeypatch.setattr(settings, "GITHUB_SYNC_MAX_PAGES", 1)
    r_inc = client.post(
        f"/api/v1/projects/{proj.id}/github/analytics/refresh?full=true",
        headers=auth_headers(staff1),
    )
    assert r_inc.status_code == 502
    assert r_inc.json()["error_code"] == "INCOMPLETE_PAGINATION"
    monkeypatch.setattr(settings, "GITHUB_SYNC_MAX_PAGES", 200)

    # 7. Empty repository (409) -> 200 with EMPTY_REPO and 0 commits
    mode["case"] = "empty_repo"
    r_empty = client.post(
        f"/api/v1/projects/{proj.id}/github/analytics/refresh?full=true",
        headers=auth_headers(staff1),
    )
    assert r_empty.status_code == 200
    assert r_empty.json()["status"] == "EMPTY_REPO"
    assert r_empty.json()["total_commits"] == 0


def test_webhook_signature_verification_and_duplicate_delivery(client, db, analytics_env, monkeypatch):
    proj = analytics_env["project"]
    staff1 = analytics_env["staff1"]

    step = {"phase": 1}
    sync_calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/nexa/hook-repo":
            return httpx.Response(200, json={"id": 999111, "full_name": "nexa/hook-repo", "default_branch": "main", "private": False})
        if request.url.path == "/repos/nexa/hook-repo/commits":
            sync_calls.append(step["phase"])
            if step["phase"] == 1:
                return httpx.Response(200, json=[make_commit_payload("wh_sha_1", gh_id=101, gh_login="alice-gh")])
            return httpx.Response(200, json=[
                make_commit_payload("wh_sha_2", gh_id=101, gh_login="alice-gh"),
                make_commit_payload("wh_sha_1", gh_id=101, gh_login="alice-gh"),
            ])
        return httpx.Response(404)

    patch_httpx_client(monkeypatch, handler)

    client.put(
        f"/api/v1/projects/{proj.id}/github/repository",
        json={"repo_url": "https://github.com/nexa/hook-repo"},
        headers=auth_headers(staff1),
    )

    push_payload = {
        "ref": "refs/heads/main",
        "repository": {
            "id": 999111,
            "full_name": "nexa/hook-repo",
            "default_branch": "main",
        },
    }
    raw_body = json.dumps(push_payload).encode("utf-8")

    # 1. Missing webhook secret configured -> 503
    monkeypatch.setattr(settings, "GITHUB_WEBHOOK_SECRET", None)
    r_no_secret = client.post(
        "/api/v1/webhooks/github",
        content=raw_body,
        headers={"Content-Type": "application/json", "X-GitHub-Event": "push"},
    )
    assert r_no_secret.status_code == 503

    # Configure secret
    secret = "super_secret_webhook_key_123"
    monkeypatch.setattr(settings, "GITHUB_WEBHOOK_SECRET", secret)

    # 2. Invalid signature -> 401
    r_bad_sig = client.post(
        "/api/v1/webhooks/github",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": "push",
            "X-GitHub-Delivery": "deliv-001",
            "X-Hub-Signature-256": "sha256=deadbeef",
        },
    )
    assert r_bad_sig.status_code == 401

    # 3. Valid signature on push -> processes incrementally & updates analytics
    step["phase"] = 2
    valid_sig = "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    r_ok = client.post(
        "/api/v1/webhooks/github",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": "push",
            "X-GitHub-Delivery": "deliv-001",
            "X-Hub-Signature-256": valid_sig,
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json()["status"] == "processed"
    assert proj.id in r_ok.json()["updated_projects"]

    calls_after_first = len(sync_calls)
    analytics = client.get(f"/api/v1/projects/{proj.id}/github/analytics", headers=auth_headers(staff1)).json()
    assert analytics["total_commits"] == 2

    # 4. Duplicate delivery with same X-GitHub-Delivery -> ignored idempotently, no extra GitHub API sync!
    r_dup = client.post(
        "/api/v1/webhooks/github",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": "push",
            "X-GitHub-Delivery": "deliv-001",
            "X-Hub-Signature-256": valid_sig,
        },
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["status"] == "duplicate_ignored"
    assert len(sync_calls) == calls_after_first



def test_bot_exclusion_counting_rule_and_token_privacy(client, db, analytics_env, monkeypatch):
    from app.core.config import settings
    from app.services.github_analytics_service import COMMIT_COUNTING_RULE

    proj = analytics_env["project"]
    staff1 = analytics_env["staff1"]

    monkeypatch.setattr(settings, "GITHUB_API_TOKEN", "ghp_super_secret_token_never_leak")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/nexa/bot-repo":
            return httpx.Response(200, json={"id": 999, "full_name": "nexa/bot-repo", "default_branch": "main", "private": False})
        if request.url.path == "/repos/nexa/bot-repo/commits":
            return httpx.Response(
                200,
                json=[
                    make_commit_payload("sha_human_1", gh_id=101, gh_login="alice-gh", message="feat: core"),
                    make_commit_payload("sha_merge_1", gh_id=101, gh_login="alice-gh", message="Merge pull request #12"),
                    {
                        "sha": "sha_bot_1",
                        "commit": {"message": "chore(deps): bump", "author": {"name": "dependabot[bot]", "email": "49699333+dependabot[bot]@users.noreply.github.com", "date": "2026-10-02T12:00:00Z"}},
                        "author": {"id": 49699333, "login": "dependabot[bot]", "type": "Bot"},
                    },
                ],
            )
        return httpx.Response(404)

    patch_httpx_client(monkeypatch, handler)

    res = client.put(
        f"/api/v1/projects/{proj.id}/github/repository",
        json={"repo_url": "https://github.com/nexa/bot-repo"},
        headers=auth_headers(staff1),
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["total_commits"] == 2
    assert data["counting_rule"] == COMMIT_COUNTING_RULE
    assert all("dependabot" not in c["display_name"].lower() for c in data["contributors"])
    assert "ghp_super_secret_token_never_leak" not in res.text

    get_res = client.get(f"/api/v1/projects/{proj.id}/github/analytics", headers=auth_headers(staff1))
    assert get_res.status_code == 200
    assert get_res.json()["counting_rule"] == COMMIT_COUNTING_RULE
    assert "ghp_super_secret_token_never_leak" not in get_res.text
