import os
import math
from datetime import datetime, timezone, timedelta
from typing import List, Optional, Any, Dict
from fastapi import APIRouter, Depends, HTTPException, Request, status, Query, Header
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import and_, case, func, or_

from app.api.deps import get_db, get_current_admin, get_optional_current_user
from app.core.pagination import (
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    decode_cursor,
    encode_cursor,
)
from app.core.config import settings
from app.core.rate_limit import get_real_client_ip, limiter
from app.models.user import RefreshToken, User
from app.models.workspace import Workspace, WorkspaceStaff, WorkspaceGroup, WorkspaceMembership, WorkspaceNotice
from app.models.group import Group, GroupMembership
from app.models.project import Project, ProjectUpdate
from app.models.review import ReviewRound, Submission, SubmissionVersion, Review, ResultEntry
from app.models.audit import AuditLog
from app.core.permissions import is_admin_for_workspace, get_admin_workspace_ids, is_platform_admin
from app.schemas.workspace import WorkspaceResponse, WorkspaceUpdate
from app.schemas.audit import (
    AuditEventResponse,
    AuditActivityPaginatedResponse,
    AuditStatsResponse,
    AuditFiltersResponse,
    AuditFilterOption,
)
from app.services.audit_service import log_audit
from app.core.cache import cache, invalidate_workspace
from app.core.security import hash_password

router = APIRouter(prefix="/admin", tags=["Administrator"])

# ---------------------------------------------------------------------------
# Department Health Analytics Thresholds & Ageing Buckets
# ---------------------------------------------------------------------------
QUEUE_AGEING_BUCKETS = (
    ("0-2 days", 0, 2),
    ("3-7 days", 3, 7),
    ("8+ days", 8, None),
)
DELAYED_EVALUATION_DAYS = 3
INACTIVITY_THRESHOLD_DAYS = 7


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)

# ---------------------------------------------------------------------------
# Inline Pydantic Schemas
# ---------------------------------------------------------------------------

class AdminUserResponse(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    department: Optional[str] = None
    is_active: bool
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class AdminWorkspaceDetailResponse(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    term: str
    department: Optional[str] = None
    owner_id: int
    owner_name: Optional[str] = None
    is_open: bool
    is_archived: bool
    created_at: datetime
    staff_count: int
    group_count: int
    project_count: int


class AdminProjectResponse(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    workspace_id: str
    workspace_name: Optional[str] = None
    group_id: int
    group_name: Optional[str] = None
    created_at: datetime
    custom_progress: Optional[float] = None
    submission_count: int
    has_github: bool


class AdminStaffDetailResponse(BaseModel):
    id: int
    email: str
    full_name: str
    department: Optional[str] = None
    is_active: bool
    created_at: datetime
    workspace_count: int
    workspaces: List[Dict[str, Any]]


class AdminStudentDetailResponse(BaseModel):
    id: int
    email: str
    full_name: str
    roll_number: Optional[str] = None
    department: Optional[str] = None
    is_active: bool
    created_at: datetime
    group_id: Optional[int] = None
    group_name: Optional[str] = None
    workspace_count: int


class AdminDashboardStats(BaseModel):
    total_workspaces: int
    active_workspaces: int
    archived_workspaces: int
    total_staff: int
    total_students: int
    total_projects: int
    total_groups: int
    open_review_rounds: int
    total_submissions: int
    department: Optional[str] = None


class AccountStatusUpdate(BaseModel):
    is_active: bool
    reason: Optional[str] = None


class AdminStaffAssignRequest(BaseModel):
    user_id: int


class AdminProvisionRequest(BaseModel):
    email: str
    full_name: str
    password: str
    department: Optional[str] = None


class PaginatedResponse(BaseModel):
    items: List[Any]
    total: int
    page: int
    total_pages: int
    limit: int
    offset: int


class ArchiveRequest(BaseModel):
    reason: Optional[str] = None


# ---------------------------------------------------------------------------
# Internal Helpers
# ---------------------------------------------------------------------------

def _build_workspace_detail(db: Session, ws: Workspace) -> AdminWorkspaceDetailResponse:
    """Builds an AdminWorkspaceDetailResponse with counts for a single workspace."""
    owner_name = ws.owner.full_name if ws.owner else None
    staff_count = db.query(WorkspaceStaff).filter(WorkspaceStaff.workspace_id == ws.id).count()
    group_count = db.query(WorkspaceGroup).filter(WorkspaceGroup.workspace_id == ws.id).count()
    project_count = db.query(Project).filter(Project.workspace_id == ws.id).count()
    return AdminWorkspaceDetailResponse(
        id=ws.id,
        name=ws.name,
        description=ws.description,
        term=ws.term,
        department=ws.department,
        owner_id=ws.owner_id,
        owner_name=owner_name,
        is_open=ws.is_open,
        is_archived=ws.is_archived,
        created_at=ws.created_at,
        staff_count=staff_count,
        group_count=group_count,
        project_count=project_count,
    )


def _apply_audit_time_range(query, time_range: Optional[str], start_date: Optional[datetime], end_date: Optional[datetime]):
    """Applies time-based filtering to an audit query using UTC timestamps."""
    now_utc = datetime.now(timezone.utc)
    if start_date:
        query = query.filter(AuditLog.created_at >= start_date)
    elif time_range == "24h":
        query = query.filter(AuditLog.created_at >= (now_utc - timedelta(hours=24)))
    elif time_range == "7d":
        query = query.filter(AuditLog.created_at >= (now_utc - timedelta(days=7)))
    elif time_range == "30d":
        query = query.filter(AuditLog.created_at >= (now_utc - timedelta(days=30)))
    if end_date:
        query = query.filter(AuditLog.created_at <= end_date)
    return query


def _format_audit_event(log: AuditLog) -> AuditEventResponse:
    """Serializes an AuditLog ORM row to AuditEventResponse."""
    actor_name = (
        log.actor.full_name
        if log.actor
        else ("System / Automated" if not log.actor_id else f"User #{log.actor_id}")
    )
    actor_email = log.actor.email if log.actor else None
    actor_role = log.actor.role if log.actor else None
    ws_name = log.workspace.name if log.workspace else None
    return AuditEventResponse(
        id=log.id,
        timestamp=log.created_at,
        action=log.action_name or log.action_type,
        action_type=log.action_type,
        category=log.category or "SYSTEM",
        status=log.status or "SUCCESS",
        outcome=log.status or "SUCCESS",
        actor_id=log.actor_id,
        actor_name=actor_name,
        actor_email=actor_email,
        actor_role=actor_role,
        workspace_id=log.workspace_id,
        workspace_name=ws_name,
        resource_type=log.resource_type or log.entity_type,
        resource_id=log.entity_id,
        resource_name=log.resource_name,
        description=log.description,
        details=log.description or log.action_name or log.action_type,
        error_reason=log.error_reason,
        request_id=log.request_id,
        ip_address=log.ip_address,
        old_value=log.old_value,
        new_value=log.new_value,
    )


# ---------------------------------------------------------------------------
# 1. GET /admin/dashboard
# ---------------------------------------------------------------------------

@router.get("/dashboard", response_model=AdminDashboardStats)
def get_admin_dashboard(
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """
    Returns high-level administrative statistics scoped to the admin's department.
    Fail-closed: Administrators without an assigned department see 0 across all metrics (ADR-002).
    """
    platform_admin = is_platform_admin(current_admin)
    if not platform_admin and (not current_admin.department or not current_admin.department.strip()):
        return AdminDashboardStats(
            total_workspaces=0,
            active_workspaces=0,
            archived_workspaces=0,
            total_staff=0,
            total_students=0,
            total_projects=0,
            total_groups=0,
            open_review_rounds=0,
            total_submissions=0,
            department=None,
        )

    ws_ids = get_admin_workspace_ids(db, current_admin)

    # Workspace counts
    total_workspaces = len(ws_ids)
    if ws_ids:
        active_workspaces = (
            db.query(Workspace)
            .filter(Workspace.id.in_(ws_ids), Workspace.is_archived == False)
            .count()
        )
        archived_workspaces = (
            db.query(Workspace)
            .filter(Workspace.id.in_(ws_ids), Workspace.is_archived == True)
            .count()
        )
    else:
        active_workspaces = 0
        archived_workspaces = 0

    # Staff count: Platform Admin sees all staff; department Admin scoped strictly to department
    if platform_admin:
        total_staff = db.query(User).filter(User.role == "staff").count()
    else:
        total_staff = (
            db.query(User)
            .filter(
                User.role == "staff",
                User.department.isnot(None),
                func.upper(User.department) == current_admin.department.strip().upper(),
            )
            .count()
        )

    # Students enrolled in dept workspaces
    if ws_ids:
        student_group_ids = (
            db.query(WorkspaceGroup.group_id)
            .filter(WorkspaceGroup.workspace_id.in_(ws_ids))
            .distinct()
            .subquery()
        )
        total_students = (
            db.query(GroupMembership.user_id)
            .filter(
                GroupMembership.group_id.in_(student_group_ids),
                GroupMembership.workspace_id.in_(ws_ids),
                GroupMembership.status == "ACTIVE",
            )
            .join(User, GroupMembership.user_id == User.id)
            .filter(User.role == "student")
            .distinct()
            .count()
        )

        # Projects
        total_projects = (
            db.query(Project)
            .filter(Project.workspace_id.in_(ws_ids))
            .count()
        )

        # Distinct groups via WorkspaceGroup
        total_groups = (
            db.query(WorkspaceGroup.group_id)
            .filter(WorkspaceGroup.workspace_id.in_(ws_ids))
            .distinct()
            .count()
        )

        # Open review rounds
        open_review_rounds = (
            db.query(ReviewRound)
            .filter(ReviewRound.workspace_id.in_(ws_ids), ReviewRound.is_open == True)
            .count()
        )

        # Submissions via projects
        project_ids_subq = (
            db.query(Project.id)
            .filter(Project.workspace_id.in_(ws_ids))
            .subquery()
        )
        total_submissions = (
            db.query(Submission)
            .filter(Submission.project_id.in_(project_ids_subq))
            .count()
        )
    else:
        total_students = 0
        total_projects = 0
        total_groups = 0
        open_review_rounds = 0
        total_submissions = 0

    return AdminDashboardStats(
        total_workspaces=total_workspaces,
        active_workspaces=active_workspaces,
        archived_workspaces=archived_workspaces,
        total_staff=total_staff,
        total_students=total_students,
        total_projects=total_projects,
        total_groups=total_groups,
        open_review_rounds=open_review_rounds,
        total_submissions=total_submissions,
        department=current_admin.department,
    )


# ---------------------------------------------------------------------------
# 2. GET /admin/workspaces
# ---------------------------------------------------------------------------

@router.get("/workspaces")
def list_admin_workspaces(
    search: Optional[str] = Query(None),
    is_archived: Optional[bool] = Query(None),
    department: Optional[str] = Query(None),
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """
    Returns a paginated list of workspaces scoped to the admin's department,
    with optional filters for search string, archived status, and department.
    """
    ws_ids = get_admin_workspace_ids(db, current_admin)

    query = db.query(Workspace).options(joinedload(Workspace.owner))
    if ws_ids:
        query = query.filter(Workspace.id.in_(ws_ids))
    else:
        # No accessible workspaces
        return {
            "items": [],
            "total": 0,
            "page": 1,
            "total_pages": 1,
            "limit": limit,
            "offset": offset,
        }

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                Workspace.name.ilike(pattern),
                Workspace.id.ilike(pattern),
                Workspace.description.ilike(pattern),
            )
        )

    if is_archived is not None:
        query = query.filter(Workspace.is_archived == is_archived)

    if department and department.strip():
        query = query.filter(Workspace.department == department.strip())

    total = query.count()
    workspaces = (
        query.order_by(Workspace.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    items = [_build_workspace_detail(db, ws) for ws in workspaces]
    current_page = (offset // limit) + 1 if limit > 0 else 1
    total_pages = max(1, math.ceil(total / limit)) if limit > 0 else 1

    return {
        "items": [item.model_dump() for item in items],
        "total": total,
        "page": current_page,
        "total_pages": total_pages,
        "limit": limit,
        "offset": offset,
    }


# ---------------------------------------------------------------------------
# 3. GET /admin/workspaces/{workspace_id}
# ---------------------------------------------------------------------------

@router.get("/workspaces/{workspace_id}", response_model=AdminWorkspaceDetailResponse)
def get_admin_workspace(
    workspace_id: str,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """Returns detailed information about a single workspace, including staff and group lists."""
    if not is_admin_for_workspace(db, current_admin, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied.",
        )
    ws = (
        db.query(Workspace)
        .options(joinedload(Workspace.owner))
        .filter(Workspace.id == workspace_id)
        .first()
    )
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    return _build_workspace_detail(db, ws)


# ---------------------------------------------------------------------------
# 4. PATCH /admin/workspaces/{workspace_id}
# ---------------------------------------------------------------------------

@router.patch("/workspaces/{workspace_id}", response_model=AdminWorkspaceDetailResponse)
def update_admin_workspace(
    workspace_id: str,
    body: WorkspaceUpdate,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """
    Updates workspace configuration fields (name, description, term, department, is_open).
    Administrators cannot change owner_id or any grading fields.
    Logs an audit event and invalidates the workspace cache.
    """
    if not is_admin_for_workspace(db, current_admin, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied.",
        )
    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    old_value: Dict[str, Any] = {
        "name": ws.name,
        "description": ws.description,
        "term": ws.term,
        "department": ws.department,
        "is_open": ws.is_open,
    }

    update_data = body.model_dump(exclude_unset=True)
    if not is_platform_admin(current_admin) and "department" in update_data and update_data["department"] is not None:
        if not current_admin.department or update_data["department"].strip().upper() != current_admin.department.strip().upper():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Administrators cannot reassign workspaces to another department.",
            )
    for field, value in update_data.items():
        setattr(ws, field, value)

    new_value: Dict[str, Any] = {
        "name": ws.name,
        "description": ws.description,
        "term": ws.term,
        "department": ws.department,
        "is_open": ws.is_open,
    }

    log_audit(
        db=db,
        action_type="admin_workspace_updated",
        entity_type="workspace",
        actor_id=current_admin.id,
        workspace_id=workspace_id,
        old_value=old_value,
        new_value=new_value,
        description=f"Admin {current_admin.email} updated workspace '{ws.name}'",
    )

    db.commit()
    db.refresh(ws)
    invalidate_workspace(workspace_id)

    return _build_workspace_detail(db, ws)


# ---------------------------------------------------------------------------
# 5. POST /admin/workspaces/{workspace_id}/archive
# ---------------------------------------------------------------------------

@router.post("/workspaces/{workspace_id}/archive")
def archive_workspace(
    workspace_id: str,
    body: ArchiveRequest,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """Archives a workspace (sets is_archived=True, is_open=False) and logs the event."""
    if not is_admin_for_workspace(db, current_admin, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied.",
        )
    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    if ws.is_archived:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Workspace is already archived.",
        )

    ws.is_archived = True
    ws.is_open = False

    log_audit(
        db=db,
        action_type="admin_workspace_archived",
        entity_type="workspace",
        actor_id=current_admin.id,
        workspace_id=workspace_id,
        description=f"Admin {current_admin.email} archived workspace '{ws.name}'. Reason: {body.reason or 'Not provided'}",
        new_value={"reason": body.reason},
    )

    db.commit()
    invalidate_workspace(workspace_id)

    return {"message": f"Workspace '{workspace_id}' has been archived successfully."}


# ---------------------------------------------------------------------------
# 6. POST /admin/workspaces/{workspace_id}/unarchive
# ---------------------------------------------------------------------------

@router.post("/workspaces/{workspace_id}/unarchive")
def unarchive_workspace(
    workspace_id: str,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """Restores an archived workspace (sets is_archived=False) and logs the event."""
    if not is_admin_for_workspace(db, current_admin, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied.",
        )
    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    if not ws.is_archived:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Workspace is not archived.",
        )

    ws.is_archived = False

    log_audit(
        db=db,
        action_type="admin_workspace_unarchived",
        entity_type="workspace",
        actor_id=current_admin.id,
        workspace_id=workspace_id,
        description=f"Admin {current_admin.email} unarchived workspace '{ws.name}'.",
    )

    db.commit()
    invalidate_workspace(workspace_id)

    return {"message": f"Workspace '{workspace_id}' has been unarchived successfully."}


# ---------------------------------------------------------------------------
# 7. POST /admin/workspaces/{workspace_id}/staff
# ---------------------------------------------------------------------------

@router.post("/workspaces/{workspace_id}/staff")
def assign_staff_to_workspace(
    workspace_id: str,
    body: AdminStaffAssignRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """Assigns a staff user to a workspace as 'costaff'. Validates the target user role."""
    if not is_admin_for_workspace(db, current_admin, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied.",
        )
    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    target_user = db.query(User).filter(User.id == body.user_id).first()
    if not target_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    if target_user.role.lower() not in ["staff", "teacher"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Target user must have the 'staff' role.",
        )

    existing = (
        db.query(WorkspaceStaff)
        .filter(WorkspaceStaff.workspace_id == workspace_id, WorkspaceStaff.user_id == body.user_id)
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User is already assigned to this workspace.",
        )

    new_entry = WorkspaceStaff(
        workspace_id=workspace_id,
        user_id=body.user_id,
        role="costaff",
    )
    db.add(new_entry)

    log_audit(
        db=db,
        action_type="admin_staff_assigned",
        category="ACCESS",
        status="SUCCESS",
        entity_type="workspace_staff",
        actor_id=current_admin.id,
        workspace_id=workspace_id,
        description=f"Admin {current_admin.email} assigned staff '{target_user.email}' to workspace '{ws.name}'.",
        new_value={"user_id": body.user_id, "email": target_user.email, "role": "costaff"},
        ip_address=get_real_client_ip(request),
    )

    db.commit()
    return {"message": f"Staff member '{target_user.full_name}' assigned to workspace '{workspace_id}' successfully."}


# ---------------------------------------------------------------------------
# 8. DELETE /admin/workspaces/{workspace_id}/staff/{user_id}
# ---------------------------------------------------------------------------

@router.delete("/workspaces/{workspace_id}/staff/{user_id}")
def remove_staff_from_workspace(
    workspace_id: str,
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """Removes a staff member from a workspace. Cannot remove the workspace owner."""
    if not is_admin_for_workspace(db, current_admin, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied.",
        )
    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    if ws.owner_id == user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot remove the workspace owner from the workspace.",
        )

    target_user = db.query(User).filter(User.id == user_id).first()
    staff_entry = (
        db.query(WorkspaceStaff)
        .filter(WorkspaceStaff.workspace_id == workspace_id, WorkspaceStaff.user_id == user_id)
        .first()
    )
    if not staff_entry:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Staff assignment not found for this workspace.",
        )

    db.delete(staff_entry)

    log_audit(
        db=db,
        action_type="admin_staff_removed",
        category="ACCESS",
        status="SUCCESS",
        entity_type="workspace_staff",
        actor_id=current_admin.id,
        workspace_id=workspace_id,
        description=f"Admin {current_admin.email} removed staff user_id={user_id} from workspace '{ws.name}'.",
        old_value={"user_id": user_id, "email": target_user.email if target_user else None},
        ip_address=get_real_client_ip(request),
    )

    db.commit()
    return {"message": f"Staff member removed from workspace '{workspace_id}' successfully."}


# ---------------------------------------------------------------------------
# 9. GET /admin/projects
# ---------------------------------------------------------------------------

@router.get("/projects")
def list_admin_projects(
    workspace_id: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    has_github: Optional[bool] = Query(None),
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """
    Returns a paginated list of projects scoped to the admin's department workspaces.
    Optionally filters by workspace_id, search term, and GitHub link presence.
    """
    admin_ws_ids = get_admin_workspace_ids(db, current_admin)

    if not admin_ws_ids:
        return {"items": [], "total": 0, "page": 1, "total_pages": 1, "limit": limit, "offset": offset}

    query = (
        db.query(Project)
        .options(
            joinedload(Project.workspace),
            joinedload(Project.group),
            joinedload(Project.github_link),
        )
        .filter(Project.workspace_id.in_(admin_ws_ids))
    )

    if workspace_id:
        if workspace_id not in admin_ws_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found or access denied.",
            )
        query = query.filter(Project.workspace_id == workspace_id)

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                Project.name.ilike(pattern),
                Project.description.ilike(pattern),
            )
        )

    if has_github is not None:
        from app.models.github import GithubLink
        if has_github:
            query = query.filter(Project.github_link != None)
        else:
            query = query.filter(Project.github_link == None)

    total = query.count()
    projects = (
        query.order_by(Project.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    items = []
    for p in projects:
        sub_count = db.query(Submission).filter(Submission.project_id == p.id).count()
        items.append(
            AdminProjectResponse(
                id=p.id,
                name=p.name,
                description=p.description,
                workspace_id=p.workspace_id,
                workspace_name=p.workspace.name if p.workspace else None,
                group_id=p.group_id,
                group_name=p.group.name if p.group else None,
                created_at=p.created_at,
                custom_progress=p.custom_progress,
                submission_count=sub_count,
                has_github=p.github_link is not None,
            )
        )

    current_page = (offset // limit) + 1 if limit > 0 else 1
    total_pages = max(1, math.ceil(total / limit)) if limit > 0 else 1

    return {
        "items": [item.model_dump() for item in items],
        "total": total,
        "page": current_page,
        "total_pages": total_pages,
        "limit": limit,
        "offset": offset,
    }


# ---------------------------------------------------------------------------
# 10. GET /admin/projects/{project_id}
# ---------------------------------------------------------------------------

@router.get("/projects/{project_id}")
def get_admin_project(
    project_id: int,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """
    Returns detailed project information including group members, submission history,
    and review rounds. Validates admin access to the project's workspace.
    """
    project = (
        db.query(Project)
        .options(
            joinedload(Project.workspace),
            joinedload(Project.group),
            joinedload(Project.github_link),
            joinedload(Project.submissions).joinedload(Submission.round),
            joinedload(Project.submissions).joinedload(Submission.versions),
        )
        .filter(Project.id == project_id)
        .first()
    )
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

    if not is_admin_for_workspace(db, current_admin, project.workspace_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: project is not in your department's workspaces.",
        )

    # Group members (ACTIVE in this workspace)
    memberships = (
        db.query(GroupMembership)
        .options(joinedload(GroupMembership.user))
        .filter(
            GroupMembership.group_id == project.group_id,
            GroupMembership.workspace_id == project.workspace_id,
            GroupMembership.status == "ACTIVE",
        )
        .all()
    )
    members = [
        {
            "user_id": m.user_id,
            "full_name": m.user.full_name if m.user else None,
            "email": m.user.email if m.user else None,
            "roll_number": m.user.roll_number if m.user else None,
        }
        for m in memberships
    ]

    # Review rounds in the workspace
    rounds = (
        db.query(ReviewRound)
        .filter(ReviewRound.workspace_id == project.workspace_id)
        .order_by(ReviewRound.order_index)
        .all()
    )

    # Submission summary
    submissions_summary = []
    for sub in project.submissions:
        latest_version = max(sub.versions, key=lambda v: v.version_number, default=None)
        submissions_summary.append(
            {
                "submission_id": sub.id,
                "round_id": sub.round_id,
                "round_title": sub.round.title if sub.round else None,
                "version_count": len(sub.versions),
                "latest_status": latest_version.status if latest_version else None,
                "created_at": sub.created_at.isoformat() if sub.created_at else None,
            }
        )

    return {
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "workspace_id": project.workspace_id,
        "workspace_name": project.workspace.name if project.workspace else None,
        "group_id": project.group_id,
        "group_name": project.group.name if project.group else None,
        "created_at": project.created_at.isoformat() if project.created_at else None,
        "custom_progress": project.custom_progress,
        "has_github": project.github_link is not None,
        "github_url": project.github_link.repo_url if project.github_link else None,
        "members": members,
        "review_rounds": [
            {
                "id": r.id,
                "title": r.title,
                "order_index": r.order_index,
                "is_open": r.is_open,
                "due_date": r.due_date.isoformat() if r.due_date else None,
            }
            for r in rounds
        ],
        "submissions": submissions_summary,
    }


# ---------------------------------------------------------------------------
# 11. GET /admin/staff
# ---------------------------------------------------------------------------

@router.get("/staff")
def list_admin_staff(
    search: Optional[str] = Query(None),
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """
    Returns a paginated list of staff users strictly scoped to the admin's department.
    Includes workspace_count per staff member.
    """
    platform_admin = is_platform_admin(current_admin)
    if not platform_admin and (not current_admin.department or not current_admin.department.strip()):
        return {"items": [], "total": 0, "page": 1, "total_pages": 1, "limit": limit, "offset": offset}

    query = db.query(User).filter(User.role == "staff")
    if not platform_admin:
        query = query.filter(
            User.department.isnot(None),
            func.upper(User.department) == current_admin.department.strip().upper(),
        )

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                User.full_name.ilike(pattern),
                User.email.ilike(pattern),
            )
        )

    total = query.count()
    staff_users = (
        query.order_by(User.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    items = []
    for u in staff_users:
        ws_count = db.query(WorkspaceStaff).filter(WorkspaceStaff.user_id == u.id).count()
        # Also count owned workspaces
        owned_count = db.query(Workspace).filter(Workspace.owner_id == u.id).count()
        total_ws_count = ws_count + owned_count
        items.append(
            {
                **AdminUserResponse.model_validate(u).model_dump(),
                "workspace_count": total_ws_count,
            }
        )

    current_page = (offset // limit) + 1 if limit > 0 else 1
    total_pages = max(1, math.ceil(total / limit)) if limit > 0 else 1

    return {
        "items": items,
        "total": total,
        "page": current_page,
        "total_pages": total_pages,
        "limit": limit,
        "offset": offset,
    }


# ---------------------------------------------------------------------------
# 12. GET /admin/staff/{user_id}
# ---------------------------------------------------------------------------

@router.get("/staff/{user_id}", response_model=AdminStaffDetailResponse)
def get_admin_staff_detail(
    user_id: int,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """
    Returns detailed information about a specific staff member including their workspace list.
    Validates the target user is accessible to the requesting admin.
    """
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    if target.role.lower() not in ["staff", "teacher"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Target user is not a staff member.",
        )

    # Strict department access check (ADR-002) for department-scoped administrators;
    # Platform Administrators have platform-wide authority independent of department matching.
    if not is_platform_admin(current_admin):
        if not current_admin.department or not current_admin.department.strip():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: Administrator has no department assignment.",
            )
        if not target.department or target.department.strip().upper() != current_admin.department.strip().upper():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: staff member is not in your department.",
            )

    # Workspace assignments
    staff_entries = (
        db.query(WorkspaceStaff)
        .options(joinedload(WorkspaceStaff.workspace))
        .filter(WorkspaceStaff.user_id == user_id)
        .all()
    )
    owned = (
        db.query(Workspace)
        .filter(Workspace.owner_id == user_id)
        .all()
    )

    workspaces: List[Dict[str, Any]] = []
    seen_ws_ids = set()

    for ws in owned:
        if ws.id not in seen_ws_ids:
            seen_ws_ids.add(ws.id)
            workspaces.append({"workspace_id": ws.id, "workspace_name": ws.name, "role": "owner"})

    for entry in staff_entries:
        if entry.workspace_id not in seen_ws_ids:
            seen_ws_ids.add(entry.workspace_id)
            ws_name = entry.workspace.name if entry.workspace else entry.workspace_id
            workspaces.append({"workspace_id": entry.workspace_id, "workspace_name": ws_name, "role": entry.role})

    return AdminStaffDetailResponse(
        id=target.id,
        email=target.email,
        full_name=target.full_name,
        department=target.department,
        is_active=target.is_active,
        created_at=target.created_at,
        workspace_count=len(workspaces),
        workspaces=workspaces,
    )


# ---------------------------------------------------------------------------
# 13. GET /admin/students
# ---------------------------------------------------------------------------

@router.get("/students")
def list_admin_students(
    search: Optional[str] = Query(None),
    workspace_id: Optional[str] = Query(None),
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """
    Returns a paginated list of students enrolled in the admin's department workspaces.
    Optionally scoped by workspace_id. Includes group info and workspace count.
    """
    admin_ws_ids = get_admin_workspace_ids(db, current_admin)

    if not admin_ws_ids:
        return {"items": [], "total": 0, "page": 1, "total_pages": 1, "limit": limit, "offset": offset}

    if workspace_id:
        if workspace_id not in admin_ws_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found or access denied.",
            )
        effective_ws_ids = [workspace_id]
    else:
        effective_ws_ids = admin_ws_ids

    # Get group IDs enrolled in the effective workspaces
    enrolled_group_ids_subq = (
        db.query(WorkspaceGroup.group_id)
        .filter(WorkspaceGroup.workspace_id.in_(effective_ws_ids))
        .distinct()
        .subquery()
    )

    # Get user IDs in those groups or workspaces
    query = (
        db.query(User)
        .join(GroupMembership, GroupMembership.user_id == User.id)
        .filter(
            User.role == "student",
            GroupMembership.group_id.in_(enrolled_group_ids_subq),
            GroupMembership.workspace_id.in_(effective_ws_ids),
            GroupMembership.status == "ACTIVE",
        )
    )

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                User.full_name.ilike(pattern),
                User.email.ilike(pattern),
                User.roll_number.ilike(pattern),
            )
        )

    total = query.distinct(User.id).count()
    students = (
        query.distinct(User.id)
        .order_by(User.id, User.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    items = []
    for u in students:
        membership = (
            db.query(GroupMembership)
            .options(joinedload(GroupMembership.group))
            .filter(
                GroupMembership.user_id == u.id,
                GroupMembership.workspace_id.in_(effective_ws_ids),
                GroupMembership.status == "ACTIVE",
            )
            .first()
        )
        group_id = membership.group_id if membership else None
        group_name = membership.group.name if membership and membership.group else None

        ws_count = (
            db.query(WorkspaceMembership)
            .filter(
                WorkspaceMembership.user_id == u.id,
                WorkspaceMembership.status == "ACTIVE",
            )
            .count()
        )

        items.append(
            AdminStudentDetailResponse(
                id=u.id,
                email=u.email,
                full_name=u.full_name,
                roll_number=u.roll_number,
                department=u.department,
                is_active=u.is_active,
                created_at=u.created_at,
                group_id=group_id,
                group_name=group_name,
                workspace_count=ws_count,
            ).model_dump()
        )

    current_page = (offset // limit) + 1 if limit > 0 else 1
    total_pages = max(1, math.ceil(total / limit)) if limit > 0 else 1

    return {
        "items": items,
        "total": total,
        "page": current_page,
        "total_pages": total_pages,
        "limit": limit,
        "offset": offset,
    }


# ---------------------------------------------------------------------------
# 14. GET /admin/students/{user_id}
# ---------------------------------------------------------------------------

@router.get("/students/{user_id}", response_model=AdminStudentDetailResponse)
def get_admin_student_detail(
    user_id: int,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """
    Returns detailed information about a specific student.
    Validates the student is enrolled in one of the admin's department workspaces.
    """
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    if target.role.lower() != "student":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Target user is not a student.")

    admin_ws_ids = get_admin_workspace_ids(db, current_admin)

    # Check student's workspace/group enrollments in admin's workspaces
    memberships = (
        db.query(GroupMembership)
        .options(joinedload(GroupMembership.group))
        .filter(GroupMembership.user_id == user_id, GroupMembership.status == "ACTIVE")
        .all()
    )
    active_wms = (
        db.query(WorkspaceMembership)
        .filter(WorkspaceMembership.user_id == user_id, WorkspaceMembership.status == "ACTIVE")
        .all()
    )
    active_ws_ids = {wm.workspace_id for wm in active_wms} | {m.workspace_id for m in memberships}
    ws_count = len(active_ws_ids)
    enrolled_in_admin_ws = any(wid in admin_ws_ids for wid in active_ws_ids)
    membership = next((m for m in memberships if m.workspace_id in admin_ws_ids), memberships[0] if memberships else None)

    if not enrolled_in_admin_ws:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student not found or not enrolled in your department's workspaces.",
        )

    group_id = membership.group_id if membership else None
    group_name = membership.group.name if membership and membership.group else None

    return AdminStudentDetailResponse(
        id=target.id,
        email=target.email,
        full_name=target.full_name,
        roll_number=target.roll_number,
        department=target.department,
        is_active=target.is_active,
        created_at=target.created_at,
        group_id=group_id,
        group_name=group_name,
        workspace_count=ws_count,
    )


# ---------------------------------------------------------------------------
# 15. PATCH /admin/users/{user_id}/status
# ---------------------------------------------------------------------------

@router.patch("/users/{user_id}/status", response_model=AdminUserResponse)
def update_user_account_status(
    user_id: int,
    body: AccountStatusUpdate,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """
    Activates or deactivates a user account (staff or student).
    Cannot deactivate other administrators. Logs an audit event.
    """
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    if target.id == current_admin.id or target.role.lower() in ("administrator", "platform_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot change the status of another administrator account.",
        )

    # Department check for department-scoped administrators; Platform Admins are platform-wide.
    if not is_platform_admin(current_admin):
        if not current_admin.department or not current_admin.department.strip():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: Administrator has no department assignment.",
            )

        if target.role.lower() in ["staff", "teacher"]:
            if not target.department or target.department.strip().upper() != current_admin.department.strip().upper():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied: user is not in your department.",
                )
        elif target.role.lower() == "student":
            # Verify student is enrolled in admin's department workspaces
            admin_ws_ids = get_admin_workspace_ids(db, current_admin)
            if not admin_ws_ids:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied: student is not enrolled in your department's workspaces.",
                )
            memberships = (
                db.query(GroupMembership)
                .filter(GroupMembership.user_id == user_id, GroupMembership.status == "ACTIVE")
                .all()
            )
            wms = (
                db.query(WorkspaceMembership)
                .filter(WorkspaceMembership.user_id == user_id, WorkspaceMembership.status == "ACTIVE")
                .all()
            )
            active_ws_ids = {wm.workspace_id for wm in wms} | {m.workspace_id for m in memberships}
            enrolled_in_admin_ws = any(wid in admin_ws_ids for wid in active_ws_ids)
            if not enrolled_in_admin_ws:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied: student is not enrolled in your department's workspaces.",
                )

    old_status = target.is_active
    target.is_active = body.is_active
    if not body.is_active:
        target.token_version = (target.token_version or 0) + 1
        db.query(RefreshToken).filter(
            RefreshToken.user_id == target.id,
            RefreshToken.revoked_at.is_(None),
        ).update({"revoked_at": datetime.now(timezone.utc)}, synchronize_session=False)

    log_audit(
        db=db,
        action_type="admin_account_status_changed",
        category="SECURITY",
        status="SUCCESS",
        entity_type="user",
        entity_id=user_id,
        actor_id=current_admin.id,
        description=(
            f"Admin {current_admin.email} set user '{target.email}' "
            f"is_active={body.is_active}. Reason: {body.reason or 'Not provided'}"
        ),
        old_value={"is_active": old_status},
        new_value={"is_active": body.is_active, "reason": body.reason},
    )

    db.commit()
    db.refresh(target)
    return AdminUserResponse.model_validate(target)


# ---------------------------------------------------------------------------
# 16. GET /admin/audit
# ---------------------------------------------------------------------------

@router.get("/audit", response_model=AuditActivityPaginatedResponse)
def get_admin_audit(
    workspace_id: Optional[str] = Query(None),
    actor_id: Optional[int] = Query(None),
    category: Optional[str] = Query(None),
    action_type: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    time_range: Optional[str] = Query("all"),
    start_date: Optional[datetime] = Query(None),
    end_date: Optional[datetime] = Query(None),
    search: Optional[str] = Query(None),
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    cursor: Optional[str] = Query(None, description="Optional keyset pagination cursor"),
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """
    Returns paginated audit log events scoped to the admin's department workspaces.
    Includes global/null-workspace events as well.
    """
    admin_ws_ids = get_admin_workspace_ids(db, current_admin)

    query = (
        db.query(AuditLog)
        .options(joinedload(AuditLog.actor), joinedload(AuditLog.workspace))
    )

    if workspace_id:
        if workspace_id not in admin_ws_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found or access denied.",
            )
        query = query.filter(AuditLog.workspace_id == workspace_id)
    else:
        query = query.filter(
            or_(
                AuditLog.workspace_id.in_(admin_ws_ids),
                AuditLog.workspace_id.is_(None),
            )
        )

    if category and category.upper() != "ALL":
        query = query.filter(AuditLog.category == category.upper())

    if action_type and action_type.strip():
        query = query.filter(AuditLog.action_type == action_type.strip())

    if status_filter and status_filter.upper() != "ALL":
        query = query.filter(AuditLog.status == status_filter.upper())

    if actor_id:
        query = query.filter(AuditLog.actor_id == actor_id)

    query = _apply_audit_time_range(query, time_range, start_date, end_date)

    if search and search.strip():
        escaped = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        query = query.outerjoin(User, AuditLog.actor_id == User.id)
        query = query.filter(
            or_(
                AuditLog.action_name.ilike(pattern, escape="\\"),
                AuditLog.action_type.ilike(pattern, escape="\\"),
                AuditLog.description.ilike(pattern, escape="\\"),
                AuditLog.resource_name.ilike(pattern, escape="\\"),
                AuditLog.workspace_id.ilike(pattern, escape="\\"),
                User.full_name.ilike(pattern, escape="\\"),
                User.email.ilike(pattern, escape="\\"),
            )
        )

    total = query.count()
    if cursor is not None:
        try:
            c_ts, c_id = decode_cursor(cursor)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        if c_ts is not None:
            query = query.filter(
                or_(AuditLog.created_at < c_ts, and_(AuditLog.created_at == c_ts, AuditLog.id < c_id))
            )
        else:
            query = query.filter(AuditLog.id < c_id)
        rows = query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit + 1).all()
    else:
        rows = (
            query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .offset(offset)
            .limit(limit + 1)
            .all()
        )
    has_more = len(rows) > limit
    logs = rows[:limit]
    next_cursor = encode_cursor(logs[-1].created_at, logs[-1].id) if (has_more and logs) else None

    items = [_format_audit_event(log) for log in logs]
    current_page = (offset // limit) + 1 if limit > 0 else 1
    total_pages = max(1, math.ceil(total / limit)) if limit > 0 else 1

    return AuditActivityPaginatedResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        page=current_page,
        total_pages=total_pages,
        next_cursor=next_cursor,
        has_more=has_more,
    )


# ---------------------------------------------------------------------------
# 17. GET /admin/audit/stats
# ---------------------------------------------------------------------------

@router.get("/audit/stats", response_model=AuditStatsResponse)
def get_admin_audit_stats(
    workspace_id: Optional[str] = Query(None),
    time_range: str = Query("all"),
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """Returns aggregated audit statistics for the admin's department workspaces."""
    admin_ws_ids = get_admin_workspace_ids(db, current_admin)

    query = db.query(AuditLog)

    if workspace_id:
        if workspace_id not in admin_ws_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found or access denied.",
            )
        query = query.filter(AuditLog.workspace_id == workspace_id)
    else:
        query = query.filter(
            or_(
                AuditLog.workspace_id.in_(admin_ws_ids),
                AuditLog.workspace_id.is_(None),
            )
        )

    query = _apply_audit_time_range(query, time_range, None, None)

    row = query.with_entities(
        func.count(AuditLog.id),
        func.coalesce(func.sum(case((AuditLog.category == "WORKSPACE", 1), else_=0)), 0),
        func.coalesce(func.sum(case((AuditLog.category == "ACCESS", 1), else_=0)), 0),
        func.coalesce(func.sum(case((AuditLog.category == "SECURITY", 1), else_=0)), 0),
        func.coalesce(func.sum(case((AuditLog.status == "FAILURE", 1), else_=0)), 0),
    ).one()

    return AuditStatsResponse(
        total_events=int(row[0] or 0),
        workspace_changes=int(row[1] or 0),
        access_changes=int(row[2] or 0),
        security_events=int(row[3] or 0),
        failure_count=int(row[4] or 0),
        time_range=time_range,
    )


# ---------------------------------------------------------------------------
# 18. GET /admin/audit/filters
# ---------------------------------------------------------------------------

@router.get("/audit/filters", response_model=AuditFiltersResponse)
def get_admin_audit_filters(
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """Returns dynamically populated filter options for the admin's department audit log."""
    admin_ws_ids = get_admin_workspace_ids(db, current_admin)

    workspaces = (
        db.query(Workspace)
        .filter(Workspace.id.in_(admin_ws_ids))
        .order_by(Workspace.name.asc())
        .all()
    )
    ws_options = [AuditFilterOption(id=ws.id, label=f"{ws.name} (#{ws.id})") for ws in workspaces]

    categories = ["ALL", "WORKSPACE", "ACCESS", "SECURITY", "ASSESSMENT", "NOTICE", "PROJECT", "ADMIN"]

    actions = (
        db.query(AuditLog.action_type, AuditLog.action_name)
        .filter(
            or_(
                AuditLog.workspace_id.in_(admin_ws_ids),
                AuditLog.workspace_id.is_(None),
            )
        )
        .distinct()
        .all()
    )
    action_options = [
        AuditFilterOption(id=a[0], label=a[1] or a[0].replace("_", " ").title())
        for a in actions
        if a[0]
    ]

    actors = (
        db.query(User.id, User.full_name, User.email)
        .join(AuditLog, User.id == AuditLog.actor_id)
        .filter(
            or_(
                AuditLog.workspace_id.in_(admin_ws_ids),
                AuditLog.workspace_id.is_(None),
            )
        )
        .distinct()
        .all()
    )
    actor_options = [
        AuditFilterOption(id=str(act[0]), label=f"{act[1]} ({act[2]})")
        for act in actors
    ]

    return AuditFiltersResponse(
        workspaces=ws_options,
        categories=categories,
        action_types=action_options,
        actors=actor_options,
    )


# ---------------------------------------------------------------------------
# 19. GET /admin/reports/overview
# ---------------------------------------------------------------------------

@router.get("/reports/overview")
def get_admin_reports_overview(
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """
    Returns analytics for the admin's department:
    workspace status breakdown, projects per workspace, submission status distribution,
    staff assignment counts, and review round open/closed counts.
    """
    admin_ws_ids = get_admin_workspace_ids(db, current_admin)

    if not admin_ws_ids:
        return {
            "workspaces_by_status": {"active": 0, "archived": 0},
            "projects_by_workspace": [],
            "submission_status": {"submitted": 0, "in_review": 0, "reviewed": 0},
            "staff_assignments": [],
            "review_round_completion": [],
        }

    # Workspace status breakdown
    ws_list = db.query(Workspace).filter(Workspace.id.in_(admin_ws_ids)).all()
    active_ws = sum(1 for w in ws_list if not w.is_archived)
    archived_ws = sum(1 for w in ws_list if w.is_archived)
    workspaces_by_status = {"active": active_ws, "archived": archived_ws}

    # Projects per workspace
    proj_counts = (
        db.query(Project.workspace_id, func.count(Project.id).label("project_count"))
        .filter(Project.workspace_id.in_(admin_ws_ids))
        .group_by(Project.workspace_id)
        .all()
    )
    ws_name_map = {ws.id: ws.name for ws in ws_list}
    projects_by_workspace = [
        {
            "workspace_id": row.workspace_id,
            "workspace_name": ws_name_map.get(row.workspace_id, row.workspace_id),
            "project_count": row.project_count,
        }
        for row in proj_counts
    ]

    # Submission status distribution (via SubmissionVersion latest status)
    project_ids_subq = (
        db.query(Project.id)
        .filter(Project.workspace_id.in_(admin_ws_ids))
        .subquery()
    )
    submission_ids_subq = (
        db.query(Submission.id)
        .filter(Submission.project_id.in_(project_ids_subq))
        .subquery()
    )
    # Count SubmissionVersions by status
    version_status_counts = (
        db.query(SubmissionVersion.status, func.count(SubmissionVersion.id).label("cnt"))
        .filter(SubmissionVersion.submission_id.in_(submission_ids_subq))
        .group_by(SubmissionVersion.status)
        .all()
    )
    submitted = 0
    in_review = 0
    reviewed = 0
    for row in version_status_counts:
        s = (row.status or "").upper()
        if s in ("SUBMITTED",):
            submitted += row.cnt
        elif s in ("IN_REVIEW", "REVISION_REQUESTED"):
            in_review += row.cnt
        elif s in ("APPROVED", "COMPLETED"):
            reviewed += row.cnt
    submission_status = {"submitted": submitted, "in_review": in_review, "reviewed": reviewed}

    # Staff assignment counts
    staff_ws_counts = (
        db.query(WorkspaceStaff.user_id, func.count(WorkspaceStaff.workspace_id).label("ws_count"))
        .filter(WorkspaceStaff.workspace_id.in_(admin_ws_ids))
        .group_by(WorkspaceStaff.user_id)
        .order_by(func.count(WorkspaceStaff.workspace_id).desc())
        .limit(20)
        .all()
    )
    staff_user_ids = [row.user_id for row in staff_ws_counts]
    staff_users_map = {}
    if staff_user_ids:
        staff_users = db.query(User).filter(User.id.in_(staff_user_ids)).all()
        staff_users_map = {u.id: u for u in staff_users}
    staff_assignments = [
        {
            "staff_id": row.user_id,
            "staff_name": staff_users_map[row.user_id].full_name if row.user_id in staff_users_map else f"User #{row.user_id}",
            "workspace_count": row.ws_count,
        }
        for row in staff_ws_counts
    ]

    # Review round open/closed per workspace
    rounds_data = (
        db.query(
            ReviewRound.workspace_id,
            ReviewRound.is_open,
            func.count(ReviewRound.id).label("cnt"),
        )
        .filter(ReviewRound.workspace_id.in_(admin_ws_ids))
        .group_by(ReviewRound.workspace_id, ReviewRound.is_open)
        .all()
    )
    round_map: Dict[str, Dict[str, int]] = {}
    for row in rounds_data:
        wid = row.workspace_id
        if wid not in round_map:
            round_map[wid] = {"open_rounds": 0, "closed_rounds": 0}
        if row.is_open:
            round_map[wid]["open_rounds"] += row.cnt
        else:
            round_map[wid]["closed_rounds"] += row.cnt
    review_round_completion = [
        {
            "workspace_id": wid,
            "workspace_name": ws_name_map.get(wid, wid),
            "open_rounds": counts["open_rounds"],
            "closed_rounds": counts["closed_rounds"],
        }
        for wid, counts in round_map.items()
    ]

    return {
        "workspaces_by_status": workspaces_by_status,
        "projects_by_workspace": projects_by_workspace,
        "submission_status": submission_status,
        "staff_assignments": staff_assignments,
        "review_round_completion": review_round_completion,
    }


# ---------------------------------------------------------------------------
# 19b. GET /admin/department-health (Strictly Read-Only Department Telemetry)
# ---------------------------------------------------------------------------

@router.get("/department-health")
def get_admin_department_health(
    workspace_id: Optional[str] = Query(None, description="Optional workspace filter within admin's department"),
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
):
    """
    Strictly read-only operational health analytics scoped to the administrator's department.
    Reveals NO individual student marks or private evaluator feedback.
    Uses batch aggregate queries (no N+1).
    """
    empty_response = {
        "department": current_admin.department,
        "thresholds": {
            "delayed_evaluation_days": DELAYED_EVALUATION_DAYS,
            "inactivity_threshold_days": INACTIVITY_THRESHOLD_DAYS,
        },
        "review_queue_ageing": {
            "buckets": [{"label": b[0], "count": 0} for b in QUEUE_AGEING_BUCKETS],
            "total_pending": 0,
            "delayed_evaluations_count": 0,
        },
        "teams_at_risk": {
            "total_at_risk": 0,
            "items": [],
        },
        "workspace_evaluation_progress": [],
        "submission_statistics": {
            "total_submissions": 0,
            "pending_review": 0,
            "in_review": 0,
            "evaluated": 0,
            "published": 0,
            "publication_rate_pct": 0.0,
        },
        "needs_attention": [],
    }

    admin_ws_ids = get_admin_workspace_ids(db, current_admin)
    if not admin_ws_ids:
        return empty_response

    if workspace_id:
        if workspace_id not in admin_ws_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found or access denied.",
            )
        target_ws_ids = [workspace_id]
    else:
        target_ws_ids = admin_ws_ids

    ws_rows = (
        db.query(Workspace.id, Workspace.name, Workspace.is_archived)
        .filter(Workspace.id.in_(target_ws_ids))
        .all()
    )
    ws_name_map = {r.id: r.name for r in ws_rows}
    active_ws_ids = [r.id for r in ws_rows if not r.is_archived]

    if not ws_rows:
        return empty_response

    now_utc = datetime.now(timezone.utc)

    # Batch 1: Projects in scope
    proj_rows = (
        db.query(Project.id, Project.name, Project.workspace_id, Project.group_id, Project.created_at)
        .filter(Project.workspace_id.in_(target_ws_ids))
        .all()
    )
    proj_by_id = {p.id: p for p in proj_rows}
    proj_ids = list(proj_by_id.keys())
    projects_by_ws: Dict[str, List[Any]] = {}
    for p in proj_rows:
        projects_by_ws.setdefault(p.workspace_id, []).append(p)

    # Batch 2: Review rounds in scope
    round_rows = (
        db.query(ReviewRound.id, ReviewRound.workspace_id, ReviewRound.title, ReviewRound.due_date, ReviewRound.is_open)
        .filter(ReviewRound.workspace_id.in_(target_ws_ids))
        .all()
    )
    rounds_by_ws: Dict[str, List[Any]] = {}
    for r in round_rows:
        rounds_by_ws.setdefault(r.workspace_id, []).append(r)

    # Batch 3: Latest non-draft SubmissionVersion per (project_id, round_id)
    latest_version_by_proj_round: Dict[tuple, Any] = {}
    last_sub_activity_by_proj: Dict[int, datetime] = {}
    submitted_rounds_by_proj: Dict[int, set] = {}

    if proj_ids:
        sub_version_rows = (
            db.query(
                Submission.id.label("submission_id"),
                Submission.project_id,
                Submission.round_id,
                SubmissionVersion.id.label("version_id"),
                SubmissionVersion.version_number,
                SubmissionVersion.status,
                SubmissionVersion.submitted_at,
                SubmissionVersion.created_at,
                SubmissionVersion.claimed_by_id,
            )
            .join(SubmissionVersion, SubmissionVersion.submission_id == Submission.id)
            .filter(
                Submission.project_id.in_(proj_ids),
                SubmissionVersion.status != "DRAFT",
            )
            .all()
        )
        for row in sub_version_rows:
            key = (row.project_id, row.round_id)
            prev = latest_version_by_proj_round.get(key)
            if prev is None or row.version_number > prev.version_number:
                latest_version_by_proj_round[key] = row

            ts = _ensure_utc(row.submitted_at or row.created_at)
            if ts:
                prev_ts = last_sub_activity_by_proj.get(row.project_id)
                if prev_ts is None or ts > prev_ts:
                    last_sub_activity_by_proj[row.project_id] = ts
            submitted_rounds_by_proj.setdefault(row.project_id, set()).add(row.round_id)

    # Batch 4: Publication boolean counts per (round_id, review_id) without touching scores
    published_review_ids = set()
    latest_ver_ids = [v.version_id for v in latest_version_by_proj_round.values()]
    review_by_version_id: Dict[int, tuple] = {}
    if latest_ver_ids:
        rev_rows = (
            db.query(Review.id, Review.submission_version_id, Review.status)
            .filter(Review.submission_version_id.in_(latest_ver_ids))
            .all()
        )
        rev_ids = [r.id for r in rev_rows]
        for r in rev_rows:
            review_by_version_id[r.submission_version_id] = (r.id, r.status)
        if rev_ids:
            pub_rows = (
                db.query(ResultEntry.review_id)
                .filter(ResultEntry.review_id.in_(rev_ids), ResultEntry.is_released == True)
                .distinct()
                .all()
            )
            published_review_ids = {r.review_id for r in pub_rows}

    # Batch 5: Latest ProjectUpdate timestamp per project
    last_update_by_proj: Dict[int, datetime] = {}
    if proj_ids:
        upd_rows = (
            db.query(ProjectUpdate.project_id, func.max(ProjectUpdate.created_at).label("last_at"))
            .filter(ProjectUpdate.project_id.in_(proj_ids))
            .group_by(ProjectUpdate.project_id)
            .all()
        )
        for u in upd_rows:
            if u.last_at:
                last_update_by_proj[u.project_id] = _ensure_utc(u.last_at)

    # 1. Review Queue Ageing & Submission Statistics
    bucket_counts = {b[0]: 0 for b in QUEUE_AGEING_BUCKETS}
    total_pending = 0
    delayed_evaluations_count = 0
    pending_review_cnt = 0
    in_review_cnt = 0
    evaluated_cnt = 0
    published_cnt = 0

    ws_submitted_counts: Dict[str, int] = {wid: 0 for wid in target_ws_ids}
    ws_evaluated_counts: Dict[str, int] = {wid: 0 for wid in target_ws_ids}
    ws_published_counts: Dict[str, int] = {wid: 0 for wid in target_ws_ids}

    for (pid, _rid), ver in latest_version_by_proj_round.items():
        proj = proj_by_id.get(pid)
        if not proj:
            continue
        wid = proj.workspace_id
        ws_submitted_counts[wid] = ws_submitted_counts.get(wid, 0) + 1

        st = (ver.status or "").upper()
        rev_info = review_by_version_id.get(ver.version_id)
        is_pub = bool(rev_info and rev_info[0] in published_review_ids)

        if st in ("SUBMITTED", "NEW_SUBMISSION", "IN_REVIEW"):
            total_pending += 1
            if st == "IN_REVIEW" or ver.claimed_by_id is not None:
                in_review_cnt += 1
            else:
                pending_review_cnt += 1

            ref_ts = _ensure_utc(ver.submitted_at or ver.created_at)
            if ref_ts:
                age_float = max(0.0, (now_utc - ref_ts).total_seconds() / 86400.0)
                age_days = int(age_float)
                for label, min_d, max_d in QUEUE_AGEING_BUCKETS:
                    if age_days >= min_d and (max_d is None or age_days <= max_d):
                        bucket_counts[label] += 1
                        break
                if age_float >= DELAYED_EVALUATION_DAYS:
                    delayed_evaluations_count += 1
        elif st in ("APPROVED", "REVISION_REQUESTED"):
            evaluated_cnt += 1
            ws_evaluated_counts[wid] = ws_evaluated_counts.get(wid, 0) + 1
            if is_pub:
                published_cnt += 1
                ws_published_counts[wid] = ws_published_counts.get(wid, 0) + 1

    total_submissions_cnt = len(latest_version_by_proj_round)
    publication_rate_pct = round((published_cnt / evaluated_cnt) * 100.0, 1) if evaluated_cnt > 0 else 0.0

    # 2. Teams at Risk (missed open deadline OR inactive >= INACTIVITY_THRESHOLD_DAYS)
    at_risk_items = []
    for p in proj_rows:
        if p.workspace_id not in active_ws_ids:
            continue
        reasons = []
        ws_rounds = rounds_by_ws.get(p.workspace_id, [])
        proj_sub_rounds = submitted_rounds_by_proj.get(p.id, set())

        missed_count = 0
        for r in ws_rounds:
            due_utc = _ensure_utc(r.due_date)
            if r.is_open and due_utc and due_utc < now_utc and r.id not in proj_sub_rounds:
                missed_count += 1
        if missed_count > 0:
            reasons.append(f"Missed {missed_count} open round deadline(s)")

        activity_candidates = [
            dt
            for dt in (
                _ensure_utc(p.created_at),
                last_sub_activity_by_proj.get(p.id),
                last_update_by_proj.get(p.id),
            )
            if dt is not None
        ]
        last_activity = max(activity_candidates) if activity_candidates else _ensure_utc(p.created_at)
        inactivity_days = (now_utc - last_activity).total_seconds() / 86400.0 if last_activity else 0.0
        if inactivity_days >= INACTIVITY_THRESHOLD_DAYS:
            reasons.append(f"Inactive for {int(inactivity_days)} days")

        if reasons:
            at_risk_items.append({
                "project_id": p.id,
                "project_name": p.name,
                "workspace_id": p.workspace_id,
                "workspace_name": ws_name_map.get(p.workspace_id, p.workspace_id),
                "reasons": reasons,
                "inactivity_days": int(inactivity_days),
                "missed_deadlines_count": missed_count,
            })

    at_risk_items.sort(key=lambda x: (-x["missed_deadlines_count"], -x["inactivity_days"], x["project_name"]))

    # 3. Workspace Evaluation Completion Progress
    workspace_progress = []
    for wid in target_ws_ids:
        ws_projs = len(projects_by_ws.get(wid, []))
        ws_rnds = len(rounds_by_ws.get(wid, []))
        expected = ws_projs * ws_rnds
        sub_cnt = ws_submitted_counts.get(wid, 0)
        eval_cnt = ws_evaluated_counts.get(wid, 0)
        pub_cnt = ws_published_counts.get(wid, 0)
        completion_pct = round((eval_cnt / expected) * 100.0, 1) if expected > 0 else 0.0
        workspace_progress.append({
            "workspace_id": wid,
            "workspace_name": ws_name_map.get(wid, wid),
            "projects_count": ws_projs,
            "rounds_count": ws_rnds,
            "expected_submissions": expected,
            "submitted_count": sub_cnt,
            "evaluated_count": eval_cnt,
            "published_count": pub_cnt,
            "completion_percentage": completion_pct,
        })

    # 4. Compact "Needs Attention" Summary
    needs_attention = []
    if delayed_evaluations_count > 0:
        needs_attention.append({
            "severity": "high",
            "title": f"{delayed_evaluations_count} delayed evaluation(s)",
            "detail": f"Pending submissions waiting >= {DELAYED_EVALUATION_DAYS} days for staff review.",
            "target_view": "reports",
            "workspace_id": workspace_id,
        })
    if len(at_risk_items) > 0:
        needs_attention.append({
            "severity": "high",
            "title": f"{len(at_risk_items)} team(s) at risk",
            "detail": f"Missed open round deadlines or inactive >= {INACTIVITY_THRESHOLD_DAYS} days.",
            "target_view": "projects",
            "workspace_id": at_risk_items[0]["workspace_id"],
        })
    unpublished_evals = max(0, evaluated_cnt - published_cnt)
    if unpublished_evals > 0:
        needs_attention.append({
            "severity": "medium",
            "title": f"{unpublished_evals} evaluated submission(s) awaiting publication",
            "detail": "Evaluated rounds not yet released to students.",
            "target_view": "workspaces",
            "workspace_id": workspace_id,
        })

    return {
        "department": current_admin.department,
        "thresholds": {
            "delayed_evaluation_days": DELAYED_EVALUATION_DAYS,
            "inactivity_threshold_days": INACTIVITY_THRESHOLD_DAYS,
        },
        "review_queue_ageing": {
            "buckets": [{"label": b[0], "count": bucket_counts[b[0]]} for b in QUEUE_AGEING_BUCKETS],
            "total_pending": total_pending,
            "delayed_evaluations_count": delayed_evaluations_count,
        },
        "teams_at_risk": {
            "total_at_risk": len(at_risk_items),
            "items": at_risk_items[:5],
        },
        "workspace_evaluation_progress": workspace_progress,
        "submission_statistics": {
            "total_submissions": total_submissions_cnt,
            "pending_review": pending_review_cnt,
            "in_review": in_review_cnt,
            "evaluated": evaluated_cnt,
            "published": published_cnt,
            "publication_rate_pct": publication_rate_pct,
        },
        "needs_attention": needs_attention,
    }


# ---------------------------------------------------------------------------
# 20. POST /admin/provision (Shared secret OR Authenticated Administrator)
# ---------------------------------------------------------------------------

@router.post("/provision", response_model=AdminUserResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.RATE_LIMIT_LOGIN)
def provision_admin_account(
    body: AdminProvisionRequest,
    request: Request,
    x_provision_secret: Optional[str] = Header(None, alias="x-provision-secret"),
    current_user: Optional[User] = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
):
    """
    Creates a new administrator account.
    Authorized via:
      1) Valid X-Provision-Secret header matching ADMIN_PROVISION_SECRET, OR
      2) Authenticated Administrator / Platform Administrator Bearer token.
    Public registration as Administrator is strictly prevented.
    """
    is_authorized = False
    actor_id: Optional[int] = None
    provision_secret = os.getenv("ADMIN_PROVISION_SECRET")

    # Check 1: Shared provision secret (requires explicit ADMIN_PROVISION_SECRET in environment; fallback prohibited)
    if x_provision_secret:
        if not provision_secret or x_provision_secret != provision_secret:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid provision secret.",
            )
        is_authorized = True

    # Check 2: Authenticated Administrator / Platform Administrator
    elif current_user and (is_platform_admin(current_user) or current_user.role.lower() == "administrator"):
        actor_id = current_user.id
        if not is_platform_admin(current_user):
            if not current_user.department or not current_user.department.strip():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Administrator has no department assignment.",
                )
            clean_target_dept = body.department.strip().upper() if body.department else ""
            if clean_target_dept != current_user.department.strip().upper():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Department Administrators may only provision administrators for their own department ({current_user.department}).",
                )
        is_authorized = True

    if not is_authorized:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unauthorized: Provisioning requires a valid X-Provision-Secret header or an active Administrator session.",
        )

    # Department validation (ADR-002: Default Administrator role is department-scoped)
    if not body.department or not body.department.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Administrator department is required. NexaVault administrators must be department-scoped.",
        )

    if len(body.password) < 8 or len(body.password) > 128:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be between 8 and 128 characters long.",
        )

    existing = db.query(User).filter(User.email == body.email.strip().lower()).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"A user with email '{body.email}' already exists.",
        )

    clean_dept = body.department.strip().upper()
    hashed = hash_password(body.password)
    new_admin = User(
        email=body.email.strip().lower(),
        full_name=body.full_name.strip(),
        hashed_password=hashed,
        role="administrator",
        department=clean_dept,
        is_active=True,
    )
    db.add(new_admin)
    db.flush()

    log_audit(
        db=db,
        actor_id=actor_id,
        action_type="admin_account_provisioned",
        category="SECURITY",
        status="SUCCESS",
        entity_type="user",
        entity_id=new_admin.id,
        description=f"Administrator account provisioned for '{body.email}' (dept: {body.department or 'global'}).",
        new_value={"email": body.email, "full_name": body.full_name, "department": body.department},
        ip_address=get_real_client_ip(request),
    )

    db.commit()
    db.refresh(new_admin)
    return AdminUserResponse.model_validate(new_admin)
