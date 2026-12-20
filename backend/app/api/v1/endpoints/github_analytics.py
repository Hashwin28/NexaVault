"""
GitHub Contribution Analytics & Webhook Endpoints.

Exposes Staff-scoped repository analytics, manual synchronization,
repository association, verified contributor identity mapping, and
HMAC-verified GitHub webhook handling.
"""

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import get_current_staff, get_db
from app.core.cache import cache, invalidate_project, key_project_github_analytics
from app.core.config import settings
from app.core.rate_limit import get_real_client_ip, limiter
from app.core.permissions import is_user_group_member, is_workspace_staff
from app.models.github import GithubCommit, GithubContributorMapping, GithubLink
from app.models.project import Project
from app.models.user import User
from app.schemas.github import (
    ContributorMappingUpsertRequest,
    GithubContributionAnalyticsResponse,
    GithubLinkCreate,
    GithubRefreshResponse,
)
from app.services.audit_service import log_audit
from app.services.github_analytics_service import (
    GithubSyncError,
    InvalidGithubRepoUrlError,
    build_contribution_analytics,
    parse_and_validate_github_url,
    process_github_webhook_event,
    sync_github_link_commits,
    validate_github_username,
    verify_github_webhook_signature,
)

router = APIRouter()
webhook_router = APIRouter()


def _require_staff_project_access(db: Session, current_staff: User, project_id: int) -> Project:
    """Loads a project and enforces strict workspace-level staff authorization."""
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )

    if not is_workspace_staff(db, current_staff.id, project.workspace_id):
        try:
            log_audit(
                db=db,
                actor_id=current_staff.id,
                action_type="ACCESS_DENIED",
                category="SECURITY",
                status="FAILURE",
                entity_type="PROJECT",
                entity_id=project.id,
                workspace_id=project.workspace_id,
                description=f"Cross-workspace GitHub analytics access denied for staff {current_staff.email}",
                error_reason="Staff member is not assigned to this project's workspace.",
            )
            db.commit()
        except Exception:
            db.rollback()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: you are not authorized for this project's workspace.",
        )

    return project


@router.get("/{project_id}/github/analytics", response_model=GithubContributionAnalyticsResponse)
def get_project_github_analytics(
    project_id: int,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Retrieve aggregated GitHub commit distribution analytics per contributor for a project.
    Reads persisted/cached commit history without issuing a full GitHub API history request on every load.
    Triggers initial full-history sync once if a connected repository has never been synced.
    """
    project = _require_staff_project_access(db, current_staff, project_id)

    c_key = key_project_github_analytics(project_id)
    cached = cache.get(c_key)
    if cached is not None:
        return GithubContributionAnalyticsResponse(**cached)

    link = db.query(GithubLink).filter(GithubLink.project_id == project.id).first()
    if link and (link.sync_status or "NEVER_SYNCED") == "NEVER_SYNCED" and link.last_sync_attempt_at is None:
        # Initial full-history sync once upon first inspection
        sync_github_link_commits(link, db, incremental=False, raise_on_error=False)
        db.refresh(link)

    analytics = build_contribution_analytics(project, db)
    cache.set(
        c_key,
        analytics.model_dump(),
        ttl=180,
        tags=[f"project:{project_id}:github", f"project:{project_id}", f"workspace:{project.workspace_id}"],
    )
    return analytics


@router.post("/{project_id}/github/analytics/refresh", response_model=GithubRefreshResponse)
@limiter.limit("10/minute")
def refresh_project_github_analytics(
    project_id: int,
    request: Request,
    full: bool = Query(False, description="Force a full repository commit history re-sync"),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Manually synchronizes commits from the project's connected GitHub repository
    and returns refreshed contribution analytics.
    """
    project = _require_staff_project_access(db, current_staff, project_id)

    link = db.query(GithubLink).filter(GithubLink.project_id == project.id).first()
    if not link:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No GitHub repository is connected to this project.",
        )

    try:
        sync_result = sync_github_link_commits(
            link,
            db,
            incremental=not full,
            raise_on_error=True,
        )
    except GithubSyncError as exc:
        return JSONResponse(
            status_code=exc.http_status,
            content={"detail": exc.message, "error_code": exc.code},
        )

    client_ip = request.client.host if request.client else None
    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="GITHUB_ANALYTICS_REFRESHED",
        entity_type="PROJECT",
        entity_id=project.id,
        workspace_id=project.workspace_id,
        new_value={
            "repo_url": link.repo_url,
            "new_commits_added": sync_result["new_commits_added"],
            "total_commits": sync_result["total_commits"],
            "incremental": sync_result["incremental"],
        },
        ip_address=client_ip,
    )
    db.commit()

    invalidate_project(project.id, project.workspace_id)
    analytics = build_contribution_analytics(project, db)
    cache.set(
        key_project_github_analytics(project.id),
        analytics.model_dump(),
        ttl=180,
        tags=[f"project:{project.id}:github", f"project:{project.id}", f"workspace:{project.workspace_id}"],
    )

    return GithubRefreshResponse(
        status=sync_result["status"],
        new_commits_added=sync_result["new_commits_added"],
        total_commits=sync_result["total_commits"],
        incremental=sync_result["incremental"],
        analytics=analytics,
    )


@router.put("/{project_id}/github/repository", response_model=GithubContributionAnalyticsResponse)
def associate_project_github_repository(
    project_id: int,
    payload: GithubLinkCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Allows authorized workspace staff to associate or update the GitHub repository URL for a project,
    then performs initial commit history synchronization.
    """
    project = _require_staff_project_access(db, current_staff, project_id)

    try:
        owner, repo, canonical_url = parse_and_validate_github_url(payload.repo_url)
    except InvalidGithubRepoUrlError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )

    existing_link = db.query(GithubLink).filter(GithubLink.project_id == project.id).first()
    if existing_link:
        repo_changed = existing_link.repo_url != canonical_url
        existing_link.repo_url = canonical_url
        existing_link.repo_owner = owner
        existing_link.repo_name = repo
        if repo_changed:
            db.query(GithubCommit).filter(GithubCommit.github_link_id == existing_link.id).delete(synchronize_session=False)
            existing_link.github_repo_id = None
            existing_link.default_branch = None
            existing_link.last_synced_at = None
            existing_link.last_sync_attempt_at = None
            existing_link.last_synced_commit_sha = None
            existing_link.total_commits_count = 0
            existing_link.sync_status = "NEVER_SYNCED"
            existing_link.sync_error = None
            existing_link.sync_error_code = None
        link_obj = existing_link
    else:
        link_obj = GithubLink(
            project_id=project.id,
            repo_url=canonical_url,
            repo_owner=owner,
            repo_name=repo,
            linked_by=current_staff.id,
            sync_status="NEVER_SYNCED",
        )
        db.add(link_obj)

    db.flush()

    client_ip = request.client.host if request.client else None
    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="GITHUB_LINKED",
        entity_type="PROJECT",
        entity_id=project.id,
        workspace_id=project.workspace_id,
        new_value={"repo_url": canonical_url},
        ip_address=client_ip,
    )
    db.commit()

    sync_github_link_commits(link_obj, db, incremental=False, raise_on_error=False)
    invalidate_project(project.id, project.workspace_id)

    analytics = build_contribution_analytics(project, db)
    cache.set(
        key_project_github_analytics(project.id),
        analytics.model_dump(),
        ttl=180,
        tags=[f"project:{project.id}:github", f"project:{project.id}", f"workspace:{project.workspace_id}"],
    )
    return analytics


@router.put("/{project_id}/github/contributors/map", response_model=GithubContributionAnalyticsResponse)
def map_project_github_contributor(
    project_id: int,
    payload: ContributorMappingUpsertRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Explicitly verifies and maps a GitHub username/ID to a NexaVault project team member.
    """
    project = _require_staff_project_access(db, current_staff, project_id)

    if not is_user_group_member(db, payload.user_id, project.group_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Target user is not an active member of this project's team.",
        )

    try:
        clean_login = validate_github_username(payload.github_username)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )

    # Ensure this GitHub login isn't already assigned to another member in the same project
    conflicting_login = (
        db.query(GithubContributorMapping)
        .filter(
            GithubContributorMapping.project_id == project.id,
            func.lower(GithubContributorMapping.github_login) == clean_login.lower(),
            GithubContributorMapping.user_id != payload.user_id,
        )
        .first()
    )
    if conflicting_login:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"GitHub username '@{clean_login}' is already mapped to another team member in this project.",
        )

    # Infer github_user_id from stored commits if not explicitly supplied and unambiguously present
    resolved_gh_id = payload.github_user_id
    if resolved_gh_id is None:
        link = db.query(GithubLink).filter(GithubLink.project_id == project.id).first()
        if link:
            matched_commit = (
                db.query(GithubCommit)
                .filter(
                    GithubCommit.github_link_id == link.id,
                    func.lower(GithubCommit.github_author_login) == clean_login.lower(),
                    GithubCommit.github_author_id.isnot(None),
                )
                .first()
            )
            if matched_commit:
                resolved_gh_id = matched_commit.github_author_id

    now = datetime.now(timezone.utc)
    existing = (
        db.query(GithubContributorMapping)
        .filter(
            GithubContributorMapping.project_id == project.id,
            GithubContributorMapping.user_id == payload.user_id,
        )
        .first()
    )
    if existing:
        existing.github_login = clean_login
        existing.github_user_id = resolved_gh_id
        existing.verified_by = current_staff.id
        existing.verified_at = now
    else:
        db.add(
            GithubContributorMapping(
                project_id=project.id,
                user_id=payload.user_id,
                github_login=clean_login,
                github_user_id=resolved_gh_id,
                verified_by=current_staff.id,
                verified_at=now,
            )
        )

    client_ip = request.client.host if request.client else None
    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="GITHUB_CONTRIBUTOR_MAPPED",
        entity_type="PROJECT",
        entity_id=project.id,
        workspace_id=project.workspace_id,
        new_value={"user_id": payload.user_id, "github_login": clean_login, "github_user_id": resolved_gh_id},
        ip_address=client_ip,
    )
    db.commit()

    invalidate_project(project.id, project.workspace_id)
    analytics = build_contribution_analytics(project, db)
    cache.set(
        key_project_github_analytics(project.id),
        analytics.model_dump(),
        ttl=180,
        tags=[f"project:{project.id}:github", f"project:{project.id}", f"workspace:{project.workspace_id}"],
    )
    return analytics


@router.delete("/{project_id}/github/contributors/map/{user_id}", response_model=GithubContributionAnalyticsResponse)
def unmap_project_github_contributor(
    project_id: int,
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """Removes a project-level verified GitHub contributor mapping for a team member."""
    project = _require_staff_project_access(db, current_staff, project_id)

    mapping = (
        db.query(GithubContributorMapping)
        .filter(
            GithubContributorMapping.project_id == project.id,
            GithubContributorMapping.user_id == user_id,
        )
        .first()
    )
    if mapping:
        old_login = mapping.github_login
        db.delete(mapping)
        client_ip = request.client.host if request.client else None
        log_audit(
            db=db,
            actor_id=current_staff.id,
            action_type="GITHUB_CONTRIBUTOR_UNMAPPED",
            entity_type="PROJECT",
            entity_id=project.id,
            workspace_id=project.workspace_id,
            old_value={"user_id": user_id, "github_login": old_login},
            ip_address=client_ip,
        )
        db.commit()

    invalidate_project(project.id, project.workspace_id)
    analytics = build_contribution_analytics(project, db)
    cache.set(
        key_project_github_analytics(project.id),
        analytics.model_dump(),
        ttl=180,
        tags=[f"project:{project.id}:github", f"project:{project.id}", f"workspace:{project.workspace_id}"],
    )
    return analytics


@webhook_router.post("/github")
async def receive_github_webhook(
    request: Request,
    x_github_event: Optional[str] = Header(None, alias="X-GitHub-Event"),
    x_github_delivery: Optional[str] = Header(None, alias="X-GitHub-Delivery"),
    x_hub_signature_256: Optional[str] = Header(None, alias="X-Hub-Signature-256"),
    db: Session = Depends(get_db),
):
    """
    Receives GitHub repository webhook events (push / ping).
    - Verifies HMAC-SHA256 signature via GITHUB_WEBHOOK_SECRET.
    - Deduplicates repeated deliveries via X-GitHub-Delivery.
    - Incrementally updates affected project analytics on push to default branch.
    """
    secret = (settings.GITHUB_WEBHOOK_SECRET or "").strip()
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GitHub webhook secret is not configured on the server.",
        )

    raw_body = await request.body()
    if not verify_github_webhook_signature(raw_body, x_hub_signature_256, secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid GitHub webhook signature.",
        )

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON webhook payload.",
        )

    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Webhook payload must be a JSON object.",
        )

    event_type = (x_github_event or "unknown").strip().lower()
    result = process_github_webhook_event(
        delivery_id=x_github_delivery.strip() if x_github_delivery else None,
        event_type=event_type,
        payload=payload,
        db=db,
    )
    return result
