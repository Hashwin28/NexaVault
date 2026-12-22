import base64
import json
import os
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from typing import List, Optional, Union
from fastapi import APIRouter, Depends, HTTPException, status, Request, Query
from fastapi.responses import FileResponse
from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from app.core.config import settings
from app.core.pagination import (
    CursorPaginatedResponse,
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    OffsetPaginatedResponse,
    build_offset_meta,
)
from app.core.rate_limit import get_real_client_ip, limiter
from app.core.security import decode_access_token
from app.core.permissions import can_access_workspace
from app.services.storage_service import (
    process_and_store_image,
    delete_notice_images,
    cleanup_expired_notices_storage,
    get_storage_dir,
)
from app.api.deps import get_db, get_current_user, get_current_staff, get_current_student, oauth2_scheme
from app.models.user import User
from app.models.workspace import (
    Workspace,
    WorkspaceStaff,
    WorkspaceStaffRequest,
    WorkspaceGroup,
    WorkspaceMembership,
    WorkspaceNotice,
)
from app.models.group import Group, GroupMembership
from app.models.review import AssessmentComponent, ReviewRound, Submission, SubmissionVersion, Review, ResultEntry
from app.models.project import Project
from app.services.project_service import calculate_project_progress, calculate_projects_progress_batch
from app.schemas.workspace import (
    WorkspaceCreate,
    WorkspaceResponse,
    WorkspaceSettingsUpdate,
    WorkspaceStudentResponse,
    WorkspaceMemberResponse,
    WorkspaceMemberAddRequest,
    WorkspaceMemberStatusUpdate,
    GroupAssignMemberRequest,
    WorkspaceStaffRequestResponse,
    WorkspaceStaffRequestResolve,
    WorkspaceNoticeCreate,
    WorkspaceNoticeUpdate,
    WorkspaceNoticeResponse,
    ReviewRoundCreate,
    ReviewRoundUpdate,
    ReviewRoundResponse,
    DashboardDeadlineItem,
    DashboardDeadlinesResponse,
    DashboardNoticeItem,
    DashboardNoticesResponse,
)
from app.core.permissions import (
    get_user_active_workspace_ids,
    get_user_workspace_group,
    can_access_workspace,
    is_workspace_owner,
    is_workspace_staff,
    can_manage_workspace,
    can_manage_notice,
    can_manage_round,
)
from app.services.audit_service import log_audit
from app.core.cache import (
    cache,
    key_ws_list_staff,
    key_ws_list_student,
    key_ws_detail_staff,
    key_ws_detail_student,
    key_ws_groups,
    key_ws_projects,
    key_ws_rounds,
    key_ws_notices,
    invalidate_workspace,
    invalidate_group,
    invalidate_user,
    invalidate_rounds,
    invalidate_notices,
)

router = APIRouter()

# --- WORKSPACE MANAGEMENT ---

@router.post("/", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
def create_workspace(
    payload: WorkspaceCreate,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff creates a new workspace.
    The creating staff user becomes the owner.
    """
    ws_name = (payload.name or payload.title or "").strip()
    if not ws_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Workspace name or title is required."
        )

    ws_id = (payload.id or "").strip()
    if not ws_id:
        import re
        ws_id = re.sub(r'[^a-zA-Z0-9_-]', '-', ws_name).strip('-').upper()
        if not ws_id:
            ws_id = f"WS-{int(datetime.now(timezone.utc).timestamp())}"
        
        base_id = ws_id
        counter = 1
        while db.query(Workspace).filter(Workspace.id == ws_id).first():
            ws_id = f"{base_id}-{counter}"
            counter += 1
    else:
        existing = db.query(Workspace).filter(Workspace.id == ws_id).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Workspace with ID '{ws_id}' already exists."
            )

    ws_term = (payload.term or "Academic Term").strip()

    workspace = Workspace(
        id=ws_id,
        name=ws_name,
        description=payload.description,
        term=ws_term,
        owner_id=current_staff.id,
        is_open=True,
        is_archived=False,
    )
    db.add(workspace)
    db.flush()

    # Assign owner to workspace_staff
    owner_staff = WorkspaceStaff(
        workspace_id=workspace.id,
        user_id=current_staff.id,
        role="owner",
    )
    db.add(owner_staff)

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="workspace_created",
        entity_type="workspace",
        workspace_id=workspace.id,
        new_value={"id": workspace.id, "name": workspace.name, "term": workspace.term},
    )

    db.commit()
    db.refresh(workspace)
    cache.invalidate_prefix("ws:list:")

    return WorkspaceResponse(
        id=workspace.id,
        name=workspace.name,
        description=workspace.description,
        term=workspace.term,
        owner_id=workspace.owner_id,
        owner_name=current_staff.full_name,
        is_open=workspace.is_open,
        is_archived=workspace.is_archived,
        created_at=workspace.created_at,
        role="owner",
    )

@router.get("/")
def list_workspaces(
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Lists workspaces accessible to the authenticated user (offset paginated).
    For Staff: returns workspaces where staff is owner or co-staff.
    For Student: returns workspaces where active membership exists.
    """
    if current_user.role.lower() == "staff":
        c_key = f"{key_ws_list_staff(current_user.id)}:l={limit}:o={offset}"
        cached = cache.get(c_key)
        if isinstance(cached, dict) and "items" in cached:
            return OffsetPaginatedResponse(
                items=[WorkspaceResponse(**x) for x in cached["items"]],
                total=cached["total"],
                limit=cached["limit"],
                offset=cached["offset"],
                page=cached["page"],
                total_pages=cached["total_pages"],
            )

        staff_entries = (
            db.query(WorkspaceStaff.workspace_id)
            .filter(WorkspaceStaff.user_id == current_user.id)
            .all()
        )
        ws_ids = {s[0] for s in staff_entries}
        owned = db.query(Workspace.id).filter(Workspace.owner_id == current_user.id).all()
        for (oid,) in owned:
            ws_ids.add(oid)

        if not ws_ids:
            empty_env = OffsetPaginatedResponse(items=[], **build_offset_meta(0, limit, offset))
            cache.set(c_key, empty_env.model_dump(), ttl=300, tags=[f"user:{current_user.id}:workspaces"])
            return empty_env

        base_q = db.query(Workspace).options(joinedload(Workspace.owner)).filter(Workspace.id.in_(ws_ids))
        total = base_q.count()
        workspaces = (
            base_q.order_by(Workspace.created_at.desc(), Workspace.id.asc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        results = []
        for ws in workspaces:
            role = "owner" if ws.owner_id == current_user.id else "costaff"
            results.append(
                WorkspaceResponse(
                    id=ws.id,
                    name=ws.name,
                    description=ws.description,
                    term=ws.term,
                    owner_id=ws.owner_id,
                    owner_name=ws.owner.full_name if ws.owner else None,
                    is_open=ws.is_open,
                    is_archived=ws.is_archived,
                    require_separate_approver=bool(getattr(ws, "require_separate_approver", False)),
                    created_at=ws.created_at,
                    role=role,
                )
            )
        env = OffsetPaginatedResponse(items=results, **build_offset_meta(total, limit, offset))
        cache.set(c_key, env.model_dump(), ttl=300, tags=[f"user:{current_user.id}:workspaces"])
        return env
    else:
        # Student view - workspace-centric membership + per-workspace group context
        c_key = f"{key_ws_list_student(current_user.id)}:l={limit}:o={offset}"
        cached = cache.get(c_key)
        if isinstance(cached, dict) and "items" in cached:
            return OffsetPaginatedResponse(
                items=[WorkspaceStudentResponse(**x) for x in cached["items"]],
                total=cached["total"],
                limit=cached["limit"],
                offset=cached["offset"],
                page=cached["page"],
                total_pages=cached["total_pages"],
            )

        wm_base = (
            db.query(WorkspaceMembership)
            .join(Workspace, WorkspaceMembership.workspace_id == Workspace.id)
            .filter(
                WorkspaceMembership.user_id == current_user.id,
                WorkspaceMembership.status == "ACTIVE",
                Workspace.is_archived == False,
            )
        )
        total = wm_base.count()
        wm_rows = (
            wm_base.options(joinedload(WorkspaceMembership.workspace))
            .order_by(WorkspaceMembership.joined_at.desc(), WorkspaceMembership.workspace_id.asc())
            .offset(offset)
            .limit(limit)
            .all()
        )

        if not wm_rows:
            empty_env = OffsetPaginatedResponse(items=[], **build_offset_meta(total, limit, offset))
            cache.set(c_key, empty_env.model_dump(), ttl=300, tags=[f"user:{current_user.id}"])
            return empty_env

        ws_ids = [wm.workspace_id for wm in wm_rows]

        # Active group memberships per workspace for this student
        active_gms = (
            db.query(GroupMembership)
            .options(joinedload(GroupMembership.group))
            .join(Group, GroupMembership.group_id == Group.id)
            .filter(
                GroupMembership.user_id == current_user.id,
                GroupMembership.workspace_id.in_(ws_ids),
                GroupMembership.status == "ACTIVE",
                Group.is_deleted == False,
            )
            .all()
        )
        group_by_ws = {gm.workspace_id: gm.group for gm in active_gms if gm.group}
        group_ids = [g.id for g in group_by_ws.values()]

        # 1. Batch load projects for the student's active groups in these workspaces
        projects_by_ws = {}
        if group_ids:
            all_projects = (
                db.query(Project)
                .filter(Project.workspace_id.in_(ws_ids), Project.group_id.in_(group_ids))
                .all()
            )
            for p in all_projects:
                grp = group_by_ws.get(p.workspace_id)
                if grp and grp.id == p.group_id:
                    projects_by_ws[p.workspace_id] = p

        # 2. Batch load notices with eager author joined (exclude expired)
        now_utc = datetime.now(timezone.utc)
        all_notices = (
            db.query(WorkspaceNotice)
            .options(joinedload(WorkspaceNotice.author))
            .filter(
                WorkspaceNotice.workspace_id.in_(ws_ids),
                WorkspaceNotice.is_archived == False,
                WorkspaceNotice.expires_at > now_utc
            )
            .order_by(WorkspaceNotice.is_pinned.desc(), WorkspaceNotice.created_at.desc())
            .all()
        )
        notices_by_ws = defaultdict(list)
        for n in all_notices:
            notices_by_ws[n.workspace_id].append(
                WorkspaceNoticeResponse(
                    id=n.id,
                    workspace_id=n.workspace_id,
                    title=n.title,
                    body=n.body,
                    content=n.body,
                    image_url=n.image_url,
                    image_key=n.image_key,
                    thumbnail_url=n.thumbnail_url,
                    is_pinned=n.is_pinned,
                    is_archived=n.is_archived,
                    created_at=n.created_at,
                    expires_at=n.expires_at,
                    author_name=n.author.full_name if n.author else "Staff"
                )
            )

        # 3. Batch load review rounds
        all_rounds = (
            db.query(ReviewRound)
            .filter(ReviewRound.workspace_id.in_(ws_ids))
            .order_by(ReviewRound.order_index.asc())
            .all()
        )
        rounds_by_ws = defaultdict(list)
        for r in all_rounds:
            rounds_by_ws[r.workspace_id].append(
                ReviewRoundResponse(
                    id=r.id,
                    workspace_id=r.workspace_id,
                    title=r.title,
                    description=r.description,
                    order_index=r.order_index,
                    due_date=r.due_date,
                    max_score=float(r.max_score),
                    is_open=r.is_open,
                    created_at=r.created_at,
                    weight=float(r.weight) if r.weight is not None else 20.0
                )
            )

        # Map WorkspaceGroup enrolled_at timestamps
        wg_rows = (
            db.query(WorkspaceGroup)
            .filter(WorkspaceGroup.workspace_id.in_(ws_ids))
            .all()
        )
        wg_map = {(wg.workspace_id, wg.group_id): wg for wg in wg_rows}

        results = []
        for wm in wm_rows:
            ws = wm.workspace
            if not ws:
                continue
            grp = group_by_ws.get(ws.id)
            wg = wg_map.get((ws.id, grp.id)) if grp else None
            project = projects_by_ws.get(ws.id)
            results.append(
                WorkspaceStudentResponse(
                    id=ws.id,
                    name=ws.name,
                    description=ws.description,
                    term=ws.term,
                    is_open=ws.is_open,
                    created_at=ws.created_at,
                    enrolled_at=wg.enrolled_at if wg else wm.joined_at,
                    membership_status=wm.status,
                    group_id=grp.id if grp else None,
                    group_name=grp.name if grp else None,
                    group_code=grp.code if grp else None,
                    has_project=project is not None,
                    project_id=project.id if project else None,
                    notices=notices_by_ws.get(ws.id, []),
                    review_rounds=rounds_by_ws.get(ws.id, [])
                )
            )
        tags = [f"user:{current_user.id}"] + [f"group:{gid}" for gid in group_ids]
        env = OffsetPaginatedResponse(items=results, **build_offset_meta(total, limit, offset))
        cache.set(c_key, env.model_dump(), ttl=300, tags=tags)
        return env


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _get_dashboard_workspace_scope(db: Session, current_user: User):
    """
    Resolves active (non-archived) workspaces for Student or Staff dashboard widgets.
    Rejects Administrator role (administrators use department-scoped admin endpoints).
    Returns (workspaces_by_id, is_staff, active_group).
    """
    role_lower = (current_user.role or "").lower()
    if role_lower == "administrator":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrators do not have personal workspace deadline or notice feeds.",
        )

    if role_lower in ("staff", "teacher"):
        staff_ws_ids = {
            r[0]
            for r in db.query(WorkspaceStaff.workspace_id)
            .filter(WorkspaceStaff.user_id == current_user.id)
            .all()
        }
        owned_ws_ids = {
            r[0]
            for r in db.query(Workspace.id)
            .filter(Workspace.owner_id == current_user.id)
            .all()
        }
        ws_ids = staff_ws_ids | owned_ws_ids
        if not ws_ids:
            return {}, True, None
        workspaces = (
            db.query(Workspace)
            .filter(Workspace.id.in_(ws_ids), Workspace.is_archived == False)
            .all()
        )
        return {ws.id: ws for ws in workspaces}, True, None

    if role_lower != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unsupported role for workspace dashboard feeds.",
        )

    active_ws_ids = get_user_active_workspace_ids(db, current_user.id)
    if not active_ws_ids:
        return {}, False, None

    workspaces = (
        db.query(Workspace)
        .filter(Workspace.id.in_(active_ws_ids), Workspace.is_archived == False)
        .all()
    )
    ws_map = {ws.id: ws for ws in workspaces}
    return ws_map, False, None


@router.get("/dashboard/deadlines", response_model=DashboardDeadlinesResponse)
def get_dashboard_deadlines(
    limit: int = Query(5, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Returns upcoming and overdue open review-round deadlines across the user's
    accessible (active membership for students, managed for staff) non-archived workspaces,
    sorted soonest-first.
    """
    ws_map, is_staff, _ = _get_dashboard_workspace_scope(db, current_user)
    if not ws_map:
        return DashboardDeadlinesResponse(items=[], total_count=0)

    ws_ids = list(ws_map.keys())
    rounds = (
        db.query(ReviewRound)
        .filter(ReviewRound.workspace_id.in_(ws_ids), ReviewRound.is_open == True)
        .order_by(ReviewRound.due_date.asc(), ReviewRound.order_index.asc())
        .all()
    )

    project_by_ws = {}
    submission_status_by_round = {}
    if not is_staff:
        active_gms = (
            db.query(GroupMembership)
            .filter(
                GroupMembership.user_id == current_user.id,
                GroupMembership.workspace_id.in_(ws_ids),
                GroupMembership.status == "ACTIVE",
            )
            .all()
        )
        group_ids = [gm.group_id for gm in active_gms]
        ws_group_map = {gm.workspace_id: gm.group_id for gm in active_gms}
        if group_ids:
            projects = (
                db.query(Project)
                .filter(Project.workspace_id.in_(ws_ids), Project.group_id.in_(group_ids))
                .all()
            )
            for p in projects:
                if ws_group_map.get(p.workspace_id) == p.group_id:
                    project_by_ws[p.workspace_id] = p
            proj_ids = [p.id for p in project_by_ws.values()]
            if proj_ids:
                submissions = (
                    db.query(Submission)
                    .options(joinedload(Submission.versions))
                    .filter(Submission.project_id.in_(proj_ids))
                    .all()
                )
                for sub in submissions:
                    if sub.versions:
                        latest_v = max(sub.versions, key=lambda v: v.version_number)
                        submission_status_by_round[sub.round_id] = latest_v.status

    now_utc = datetime.now(timezone.utc)
    total_count = len(rounds)
    items = []
    for r in rounds[:limit]:
        ws = ws_map.get(r.workspace_id)
        due_utc = _ensure_utc(r.due_date)
        is_overdue = bool(due_utc and due_utc < now_utc)
        proj = project_by_ws.get(r.workspace_id)
        items.append(
            DashboardDeadlineItem(
                round_id=r.id,
                round_title=r.title,
                order_index=r.order_index,
                due_date=due_utc or r.due_date,
                max_score=float(r.max_score),
                is_open=r.is_open,
                is_overdue=is_overdue,
                workspace_id=r.workspace_id,
                workspace_name=ws.name if ws else r.workspace_id,
                project_id=proj.id if proj else None,
                submission_status=submission_status_by_round.get(r.id),
            )
        )

    return DashboardDeadlinesResponse(items=items, total_count=total_count)


@router.get("/dashboard/notices", response_model=DashboardNoticesResponse)
def get_dashboard_notices(
    limit: int = Query(5, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Returns active (non-expired, non-archived) notices across the user's
    accessible workspaces, ordered pinned-first then newest-first.
    """
    ws_map, _, _ = _get_dashboard_workspace_scope(db, current_user)
    if not ws_map:
        return DashboardNoticesResponse(items=[], total_count=0)

    ws_ids = list(ws_map.keys())
    now_utc = datetime.now(timezone.utc)
    notices = (
        db.query(WorkspaceNotice)
        .options(joinedload(WorkspaceNotice.author))
        .filter(
            WorkspaceNotice.workspace_id.in_(ws_ids),
            WorkspaceNotice.is_archived == False,
            WorkspaceNotice.expires_at > now_utc,
        )
        .order_by(WorkspaceNotice.is_pinned.desc(), WorkspaceNotice.created_at.desc())
        .all()
    )

    active_notices = [
        n for n in notices if n.expires_at is None or _ensure_utc(n.expires_at) > now_utc
    ]
    total_count = len(active_notices)

    items = []
    for n in active_notices[:limit]:
        ws = ws_map.get(n.workspace_id)
        items.append(
            DashboardNoticeItem(
                id=n.id,
                workspace_id=n.workspace_id,
                workspace_name=ws.name if ws else n.workspace_id,
                title=n.title,
                body=n.body,
                is_pinned=bool(n.is_pinned),
                created_at=_ensure_utc(n.created_at) or n.created_at,
                expires_at=_ensure_utc(n.expires_at),
                author_name=n.author.full_name if n.author else "Staff",
            )
        )

    return DashboardNoticesResponse(items=items, total_count=total_count)


@router.get("/{workspace_id}")
def get_workspace_details(
    workspace_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Get detailed view of a workspace. Unauthorized accesses return 404.
    """
    if not can_access_workspace(db, current_user.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    if current_user.role.lower() == "staff":
        c_key = key_ws_detail_staff(workspace_id, current_user.id)
        cached = cache.get(c_key)
        if cached is not None:
            return WorkspaceResponse(**cached)

        ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
        if not ws:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

        role = "owner" if ws.owner_id == current_user.id else "costaff"
        res = WorkspaceResponse(
            id=ws.id,
            name=ws.name,
            description=ws.description,
            term=ws.term,
            owner_id=ws.owner_id,
            owner_name=ws.owner.full_name if ws.owner else None,
            is_open=ws.is_open,
            is_archived=ws.is_archived,
            created_at=ws.created_at,
            role=role,
        )
        cache.set(c_key, res.model_dump(), ttl=300, tags=[f"workspace:{workspace_id}"])
        return res

    # Student view
    active_group = get_user_workspace_group(db, current_user.id, workspace_id)
    wm = (
        db.query(WorkspaceMembership)
        .filter(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == current_user.id,
        )
        .first()
    )
    c_key = key_ws_detail_student(workspace_id, current_user.id, active_group.id if active_group else None)
    cached = cache.get(c_key)
    if cached is not None:
        return WorkspaceStudentResponse(**cached)

    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    enrollment = (
        db.query(WorkspaceGroup)
        .filter(WorkspaceGroup.workspace_id == ws.id, WorkspaceGroup.group_id == active_group.id)
        .first() if active_group else None
    )
    project = (
        db.query(Project)
        .filter(Project.workspace_id == ws.id, Project.group_id == active_group.id)
        .first() if active_group else None
    )
    now_utc = datetime.now(timezone.utc)
    notices = (
        db.query(WorkspaceNotice)
        .filter(
            WorkspaceNotice.workspace_id == ws.id,
            WorkspaceNotice.is_archived == False,
            WorkspaceNotice.expires_at > now_utc
        )
        .order_by(WorkspaceNotice.is_pinned.desc(), WorkspaceNotice.created_at.desc())
        .all()
    )
    notice_responses = [
        WorkspaceNoticeResponse(
            id=n.id,
            workspace_id=n.workspace_id,
            title=n.title,
            body=n.body,
            content=n.body,
            image_url=n.image_url,
            image_key=n.image_key,
            thumbnail_url=n.thumbnail_url,
            is_pinned=n.is_pinned,
            is_archived=n.is_archived,
            created_at=n.created_at,
            expires_at=n.expires_at,
            author_name=n.author.full_name if n.author else "Staff"
        )
        for n in notices
    ]
    rounds = (
        db.query(ReviewRound)
        .filter(ReviewRound.workspace_id == ws.id)
        .order_by(ReviewRound.order_index.asc())
        .all()
    )
    round_responses = [
        ReviewRoundResponse(
            id=r.id,
            workspace_id=r.workspace_id,
            title=r.title,
            description=r.description,
            order_index=r.order_index,
            due_date=r.due_date,
            max_score=float(r.max_score),
            is_open=r.is_open,
            created_at=r.created_at,
            weight=float(r.weight) if r.weight is not None else 20.0
        )
        for r in rounds
    ]

    res = WorkspaceStudentResponse(
        id=ws.id,
        name=ws.name,
        description=ws.description,
        term=ws.term,
        is_open=ws.is_open,
        created_at=ws.created_at,
        enrolled_at=enrollment.enrolled_at if enrollment else (wm.joined_at if wm else None),
        membership_status=wm.status if wm else "ACTIVE",
        group_id=active_group.id if active_group else None,
        group_name=active_group.name if active_group else None,
        group_code=active_group.code if active_group else None,
        has_project=project is not None,
        project_id=project.id if project else None,
        notices=notice_responses,
        review_rounds=round_responses
    )
    cache.set(c_key, res.model_dump(), ttl=300, tags=[f"workspace:{workspace_id}", f"group:{active_group.id if active_group else 0}"])
    return res

# --- STAFF ACCESS REQUESTS & CO-STAFF MANAGEMENT ---

@router.post("/{workspace_id}/staff-request", response_model=WorkspaceStaffRequestResponse, status_code=status.HTTP_201_CREATED)
def request_staff_access(
    workspace_id: str,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff user requests access to a workspace.
    """
    ws = db.query(Workspace).filter(Workspace.id == workspace_id, Workspace.is_archived == False).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    if is_workspace_staff(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You are already authorized staff for this workspace."
        )

    existing_req = (
        db.query(WorkspaceStaffRequest)
        .filter(WorkspaceStaffRequest.workspace_id == workspace_id, WorkspaceStaffRequest.requester_id == current_staff.id, WorkspaceStaffRequest.status == "pending")
        .first()
    )
    if existing_req:
        return WorkspaceStaffRequestResponse(
            id=existing_req.id,
            workspace_id=existing_req.workspace_id,
            requester_id=existing_req.requester_id,
            requester_name=current_staff.full_name,
            requester_email=current_staff.email,
            status=existing_req.status,
            created_at=existing_req.created_at,
            resolved_at=existing_req.resolved_at,
        )

    req = WorkspaceStaffRequest(
        workspace_id=workspace_id,
        requester_id=current_staff.id,
        status="pending",
    )
    db.add(req)
    db.flush()

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="staff_access_requested",
        entity_type="workspace_staff_request",
        entity_id=req.id,
        workspace_id=workspace_id,
    )

    db.commit()
    db.refresh(req)

    return WorkspaceStaffRequestResponse(
        id=req.id,
        workspace_id=req.workspace_id,
        requester_id=req.requester_id,
        requester_name=current_staff.full_name,
        requester_email=current_staff.email,
        status=req.status,
        created_at=req.created_at,
        resolved_at=req.resolved_at,
    )

@router.get("/{workspace_id}/staff-requests", response_model=OffsetPaginatedResponse[WorkspaceStaffRequestResponse])
def list_staff_requests(
    workspace_id: str,
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Workspace owner lists staff access requests (offset paginated).
    """
    if not is_workspace_owner(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or owner permission required."
        )

    base_q = db.query(WorkspaceStaffRequest).filter(WorkspaceStaffRequest.workspace_id == workspace_id)
    total = base_q.count()
    requests = (
        base_q.options(joinedload(WorkspaceStaffRequest.requester))
        .order_by(WorkspaceStaffRequest.created_at.desc(), WorkspaceStaffRequest.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    items = [
        WorkspaceStaffRequestResponse(
            id=r.id,
            workspace_id=r.workspace_id,
            requester_id=r.requester_id,
            requester_name=r.requester.full_name if r.requester else None,
            requester_email=r.requester.email if r.requester else None,
            status=r.status,
            created_at=r.created_at,
            resolved_at=r.resolved_at,
        )
        for r in requests
    ]
    return OffsetPaginatedResponse(items=items, **build_offset_meta(total, limit, offset))

@router.post("/{workspace_id}/staff-request/{request_id}/resolve", response_model=WorkspaceStaffRequestResponse)
def resolve_staff_request(
    workspace_id: str,
    request_id: int,
    payload: WorkspaceStaffRequestResolve,
    request: Request,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Workspace owner approves or rejects a staff access request.
    """
    if not is_workspace_owner(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or owner permission required."
        )

    req = (
        db.query(WorkspaceStaffRequest)
        .filter(WorkspaceStaffRequest.id == request_id, WorkspaceStaffRequest.workspace_id == workspace_id)
        .first()
    )
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Staff request not found.")

    action = payload.action.lower()
    if action not in ["approve", "reject"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Action must be 'approve' or 'reject'.")

    req.resolved_at = datetime.now(timezone.utc)
    if action == "approve":
        req.status = "approved"
        # Add to WorkspaceStaff if not already present
        existing_staff = (
            db.query(WorkspaceStaff)
            .filter(WorkspaceStaff.workspace_id == workspace_id, WorkspaceStaff.user_id == req.requester_id)
            .first()
        )
        if not existing_staff:
            new_staff = WorkspaceStaff(
                workspace_id=workspace_id,
                user_id=req.requester_id,
                role="costaff",
            )
            db.add(new_staff)

        log_audit(
            db=db,
            actor_id=current_staff.id,
            action_type="staff_request_approved",
            category="ACCESS",
            status="SUCCESS",
            entity_type="workspace_staff_request",
            entity_id=req.id,
            workspace_id=workspace_id,
            new_value={"requester_id": req.requester_id},
            ip_address=get_real_client_ip(request),
        )
    else:
        req.status = "rejected"
        log_audit(
            db=db,
            actor_id=current_staff.id,
            action_type="staff_request_rejected",
            category="ACCESS",
            status="SUCCESS",
            entity_type="workspace_staff_request",
            entity_id=req.id,
            workspace_id=workspace_id,
            new_value={"requester_id": req.requester_id},
            ip_address=get_real_client_ip(request),
        )

    db.commit()
    db.refresh(req)
    if action == "approve":
        invalidate_workspace(workspace_id)
        cache.invalidate_prefix(f"ws:list:staff:u{req.requester_id}")

    return WorkspaceStaffRequestResponse(
        id=req.id,
        workspace_id=req.workspace_id,
        requester_id=req.requester_id,
        requester_name=req.requester.full_name if req.requester else None,
        requester_email=req.requester.email if req.requester else None,
        status=req.status,
        created_at=req.created_at,
        resolved_at=req.resolved_at,
    )

@router.post("/{workspace_id}/costaff/{user_id}", status_code=status.HTTP_200_OK)
def assign_costaff(
    workspace_id: str,
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Workspace owner directly assigns a staff user as co-staff.
    """
    if not is_workspace_owner(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or owner permission required."
        )

    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user or target_user.role.lower() != "staff":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Target user must be an active Staff user."
        )

    existing = (
        db.query(WorkspaceStaff)
        .filter(WorkspaceStaff.workspace_id == workspace_id, WorkspaceStaff.user_id == user_id)
        .first()
    )
    if not existing:
        new_staff = WorkspaceStaff(
            workspace_id=workspace_id,
            user_id=user_id,
            role="costaff",
        )
        db.add(new_staff)

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="costaff_assigned",
        category="ACCESS",
        status="SUCCESS",
        entity_type="workspace_staff",
        workspace_id=workspace_id,
        new_value={"assigned_user_id": user_id},
        ip_address=get_real_client_ip(request),
    )

    db.commit()
    invalidate_workspace(workspace_id)
    cache.invalidate_prefix(f"ws:list:staff:u{user_id}")
    return {"message": f"User {user_id} assigned as co-staff for workspace {workspace_id}."}

@router.delete("/{workspace_id}/costaff/{user_id}", status_code=status.HTTP_200_OK)
def remove_costaff(
    workspace_id: str,
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Workspace owner removes a co-staff user from the workspace.
    Cannot remove workspace owner. Releases active submission claims.
    """
    if not is_workspace_owner(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or owner permission required."
        )

    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    if ws.owner_id == user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot remove workspace owner from workspace staff."
        )

    entry = (
        db.query(WorkspaceStaff)
        .filter(WorkspaceStaff.workspace_id == workspace_id, WorkspaceStaff.user_id == user_id)
        .first()
    )
    if entry:
        db.delete(entry)

    # Release any active submission claims held by this user in this workspace
    claimed_versions = (
        db.query(SubmissionVersion)
        .join(Submission, SubmissionVersion.submission_id == Submission.id)
        .join(Project, Submission.project_id == Project.id)
        .filter(Project.workspace_id == workspace_id, SubmissionVersion.claimed_by_id == user_id)
        .all()
    )
    for ver in claimed_versions:
        ver.claimed_by_id = None
        if ver.status == "IN_REVIEW":
            ver.status = "SUBMITTED"

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="costaff_removed",
        category="ACCESS",
        status="SUCCESS",
        entity_type="workspace_staff",
        workspace_id=workspace_id,
        old_value={"removed_user_id": user_id},
        ip_address=get_real_client_ip(request),
    )

    db.commit()
    invalidate_workspace(workspace_id)
    cache.invalidate_prefix(f"ws:list:staff:u{user_id}")
    return {"message": f"Co-staff user {user_id} removed from workspace {workspace_id}."}

@router.post("/{workspace_id}/archive", status_code=status.HTTP_200_OK)
def archive_workspace(
    workspace_id: str,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Workspace owner archives the workspace.
    """
    if not is_workspace_owner(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or owner permission required."
        )

    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    ws.is_archived = True
    ws.is_open = False

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="workspace_archived",
        entity_type="workspace",
        workspace_id=workspace_id,
    )

    db.commit()
    invalidate_workspace(workspace_id)
    cache.invalidate_prefix("ws:list:")
    return {"message": f"Workspace {workspace_id} archived successfully."}

# --- OVERSIGHT: GROUPS & PROJECTS IN WORKSPACE ---

@router.get("/{workspace_id}/groups")
def list_workspace_groups(
    workspace_id: str,
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff inspects enrolled groups in authorized workspace (offset paginated, zero N+1).
    """
    if not is_workspace_staff(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    c_key = f"{key_ws_groups(workspace_id)}:l={limit}:o={offset}"
    cached = cache.get(c_key)
    if isinstance(cached, dict) and "items" in cached:
        return cached

    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found."
        )

    base_q = (
        db.query(WorkspaceGroup)
        .join(Group, WorkspaceGroup.group_id == Group.id)
        .filter(WorkspaceGroup.workspace_id == workspace_id, Group.is_deleted == False)
    )
    total = base_q.count()
    enrollments = (
        base_q.options(
            joinedload(WorkspaceGroup.group)
            .joinedload(Group.creator),
            joinedload(WorkspaceGroup.group)
            .joinedload(Group.memberships)
            .joinedload(GroupMembership.user),
        )
        .order_by(WorkspaceGroup.enrolled_at.asc(), WorkspaceGroup.id.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    group_ids = [enr.group_id for enr in enrollments if enr.group and not enr.group.is_deleted]

    # Pre-fetch projects with GitHub link and submissions in ONE query + batched progress
    projects = (
        db.query(Project)
        .options(
            joinedload(Project.github_link),
            joinedload(Project.submissions)
            .joinedload(Submission.round),
            joinedload(Project.submissions)
            .joinedload(Submission.versions)
            .joinedload(SubmissionVersion.review)
            .joinedload(Review.reviewer),
            joinedload(Project.submissions)
            .joinedload(Submission.versions)
            .joinedload(SubmissionVersion.review)
            .joinedload(Review.result_entries),
        )
        .filter(Project.workspace_id == workspace_id, Project.group_id.in_(group_ids))
        .all()
    ) if group_ids else []
    project_by_group = {p.group_id: p for p in projects}
    progress_by_proj = calculate_projects_progress_batch(db, projects)

    result = []
    for enr in enrollments:
        group = enr.group
        if not group or group.is_deleted:
            continue

        members_data = [
            {
                "id": m.user.id,
                "full_name": m.user.full_name,
                "email": m.user.email,
                "roll_number": m.user.roll_number or m.user.email.split("@")[0],
                "joined_at": m.joined_at,
            }
            for m in group.memberships
            if m.user and m.status == "ACTIVE"
        ]

        proj = project_by_group.get(group.id)

        # Build submissions overview
        submissions_data = []
        latest_sub_dict = None
        review_status = "NO_PROJECT"
        results_status = "PENDING"
        prog_pct = 0.0

        if proj:
            prog_pct = progress_by_proj.get(proj.id, 0.0)
            all_versions = []
            for sub in (proj.submissions or []):
                round_obj = sub.round
                for ver in (sub.versions or []):
                    rev = ver.review
                    is_rel = any(re.is_released for re in rev.result_entries) if (rev and rev.result_entries) else False
                    has_scores = bool(rev and rev.result_entries)

                    sub_item = {
                        "submission_id": sub.id,
                        "round_id": sub.round_id,
                        "round_title": round_obj.title if round_obj else f"Round #{sub.round_id}",
                        "round_order": round_obj.order_index if round_obj else 1,
                        "max_score": float(round_obj.max_score) if round_obj and round_obj.max_score is not None else 100.0,
                        "due_date": round_obj.due_date if round_obj else None,
                        "version_id": ver.id,
                        "version_number": ver.version_number,
                        "status": ver.status,
                        "submitted_at": ver.submitted_at,
                        "verdict": rev.status if rev else None,
                        "reviewer_name": rev.reviewer.full_name if (rev and rev.reviewer) else None,
                        "is_released": is_rel,
                        "has_scores": has_scores,
                    }
                    submissions_data.append(sub_item)
                    all_versions.append((ver.submitted_at or ver.created_at, sub_item, ver.status, is_rel, has_scores))

            if all_versions:
                all_versions.sort(key=lambda x: x[0], reverse=True)
                latest_sub_dict = all_versions[0][1]
                latest_status = all_versions[0][2]
                any_released = any(x[3] for x in all_versions)
                any_graded = any(x[4] for x in all_versions)

                review_status = latest_status or "SUBMITTED"
                results_status = "PUBLISHED" if any_released else ("DRAFT" if any_graded else "PENDING")
            else:
                review_status = "NO_SUBMISSION"
                results_status = "PENDING"

        project_overview = {
            "id": proj.id,
            "name": proj.name,
            "description": proj.description,
            "progress_percentage": prog_pct,
            "github_repo_url": proj.github_link.repo_url if (proj and proj.github_link) else None,
            "created_at": proj.created_at,
        } if proj else None

        result.append({
            "group_id": group.id,
            "group_name": group.name,
            "group_code": group.code,
            "created_by": group.created_by,
            "creator_name": group.creator.full_name if group.creator else None,
            "workspace_id": ws.id,
            "workspace_name": ws.name,
            "enrolled_at": enr.enrolled_at,
            "member_count": len(members_data),
            "members": members_data,
            "has_project": proj is not None,
            "project_id": proj.id if proj else None,
            "project_name": proj.name if proj else None,
            "project": project_overview,
            "latest_submission": latest_sub_dict,
            "submissions": submissions_data,
            "review_status": review_status,
            "results_status": results_status,
        })

    env = {"items": result, **build_offset_meta(total, limit, offset)}
    cache.set(c_key, env, ttl=120, tags=[f"workspace:{workspace_id}"])
    return env

@router.get("/{workspace_id}/projects")
def list_workspace_projects(
    workspace_id: str,
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff inspects projects in authorized workspace (offset paginated, zero N+1).
    """
    if not is_workspace_staff(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    c_key = f"{key_ws_projects(workspace_id)}:l={limit}:o={offset}"
    cached = cache.get(c_key)
    if isinstance(cached, dict) and "items" in cached:
        return cached

    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found."
        )

    base_q = db.query(Project).filter(Project.workspace_id == workspace_id)
    total = base_q.count()
    projects = (
        base_q.options(
            joinedload(Project.group)
            .joinedload(Group.memberships)
            .joinedload(GroupMembership.user),
            joinedload(Project.github_link),
            joinedload(Project.submissions)
            .joinedload(Submission.round),
            joinedload(Project.submissions)
            .joinedload(Submission.versions)
            .joinedload(SubmissionVersion.review)
            .joinedload(Review.reviewer),
            joinedload(Project.submissions)
            .joinedload(Submission.versions)
            .joinedload(SubmissionVersion.review)
            .joinedload(Review.result_entries),
        )
        .order_by(Project.created_at.asc(), Project.id.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    progress_by_proj = calculate_projects_progress_batch(db, projects)

    result = []
    for proj in projects:
        group = proj.group
        members_data = []
        if group:
            members_data = [
                {
                    "id": m.user.id,
                    "full_name": m.user.full_name,
                    "email": m.user.email,
                    "roll_number": m.user.roll_number or m.user.email.split("@")[0],
                }
                for m in group.memberships
                if m.user and m.status == "ACTIVE"
            ]

        prog_pct = progress_by_proj.get(proj.id, 0.0)
        github_url = proj.github_link.repo_url if proj.github_link else None

        submissions_list = []
        latest_ver_num = None
        latest_round_title = None
        latest_sub_status = None
        any_released = False
        any_graded = False

        all_vers = []
        for sub in (proj.submissions or []):
            round_obj = sub.round
            for ver in (sub.versions or []):
                rev = ver.review
                is_rel = any(re.is_released for re in rev.result_entries) if (rev and rev.result_entries) else False
                has_sc = bool(rev and rev.result_entries)
                if is_rel:
                    any_released = True
                if has_sc:
                    any_graded = True

                sub_item = {
                    "submission_id": sub.id,
                    "version_id": ver.id,
                    "version_number": ver.version_number,
                    "round_id": sub.round_id,
                    "round_title": round_obj.title if round_obj else f"Round #{sub.round_id}",
                    "status": ver.status,
                    "submitted_at": ver.submitted_at,
                    "feedback": rev.feedback if rev else None,
                    "verdict": rev.status if rev else None,
                    "reviewer_name": rev.reviewer.full_name if (rev and rev.reviewer) else None,
                    "is_released": is_rel,
                }
                submissions_list.append(sub_item)
                all_vers.append((ver.submitted_at or ver.created_at, ver.version_number, sub_item["round_title"], ver.status))

        if all_vers:
            all_vers.sort(key=lambda x: x[0], reverse=True)
            latest_ver_num = all_vers[0][1]
            latest_round_title = all_vers[0][2]
            latest_sub_status = all_vers[0][3]

        grading_status = latest_sub_status or ("PENDING" if submissions_list else "NOT_SUBMITTED")
        results_status = "PUBLISHED" if any_released else ("DRAFT" if any_graded else "PENDING")

        result.append({
            "project_id": proj.id,
            "name": proj.name,
            "description": proj.description,
            "workspace_id": ws.id,
            "workspace_name": ws.name,
            "group_id": proj.group_id,
            "group_name": group.name if group else None,
            "group_code": group.code if group else None,
            "members": members_data,
            "created_at": proj.created_at,
            "progress_percentage": prog_pct,
            "github_repo_url": github_url,
            "submission_count": len(submissions_list),
            "submissions": submissions_list,
            "latest_round_title": latest_round_title,
            "latest_version_number": latest_ver_num,
            "latest_submission_status": latest_sub_status,
            "grading_status": grading_status,
            "results_status": results_status,
        })

    env = {"items": result, **build_offset_meta(total, limit, offset)}
    cache.set(c_key, env, ttl=120, tags=[f"workspace:{workspace_id}"])
    return env

# --- NOTICE BOARD ---

@router.get("/notices/images/{filename}")
@limiter.limit("60/minute")
def get_notice_image(
    filename: str,
    request: Request,
    token: Optional[str] = Query(None),
    auth_token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
):
    """
    Safely serves uploaded workspace notice images and thumbnails.
    Enforces:
      1. Authentication via Bearer header or query token parameter.
      2. Strict path traversal rejection and file integrity validation.
      3. Workspace authorization: only students in the workspace, assigned staff, or department administrators.
      4. Expiration check: expired or archived notice images cannot be retrieved.
    """
    # 1. Authentication
    active_token = auth_token or token
    if not active_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials required to access uploaded files.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(active_token)
    if not payload or not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = db.query(User).filter(User.email == payload.get("sub")).first()
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found or deactivated.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token_role = payload.get("role")
    if token_role and token_role.lower() != user.role.lower():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if "tv" in payload and payload.get("tv") != user.token_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session revoked. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # 2. Strict path sanitization and traversal prevention
    if not filename or ".." in filename or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid filename format.")

    safe_filename = os.path.basename(filename)
    if safe_filename != filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid filename format.")

    storage_dir = os.path.realpath(get_storage_dir())
    file_path = os.path.realpath(os.path.join(storage_dir, safe_filename))

    if os.path.commonpath([storage_dir, file_path]) != storage_dir:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Path traversal attempt detected.")

    if not os.path.isfile(file_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image attachment not found.")

    # 3. Associate filename with notice and check workspace access
    base_key = safe_filename.replace("_thumb.webp", ".webp") if safe_filename.endswith("_thumb.webp") else safe_filename
    notice = (
        db.query(WorkspaceNotice)
        .filter(
            or_(
                WorkspaceNotice.image_key == base_key,
                WorkspaceNotice.image_key == safe_filename,
            )
        )
        .first()
    )
    if not notice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notice record not found.")

    if not can_access_workspace(db, user.id, notice.workspace_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: You do not have permission to view attachments from this workspace.",
        )

    # 4. Expiration check
    if notice.is_archived:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notice attachment has expired.")

    if notice.expires_at:
        now_utc = datetime.now(timezone.utc)
        exp = notice.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp <= now_utc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notice attachment has expired.")

    return FileResponse(
        file_path,
        media_type="image/webp",
        headers={"Cache-Control": "private, max-age=3600"},
    )

@router.post("/notices/cleanup-expired", status_code=status.HTTP_200_OK)
def trigger_expired_notices_cleanup(
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Explicit endpoint to trigger cleanup of expired notice images from storage.
    """
    cleaned_count = cleanup_expired_notices_storage(db)
    return {"message": f"Successfully cleaned up {cleaned_count} expired notice image(s)."}

def _encode_notice_cursor(is_pinned: bool, created_at: datetime, notice_id: int) -> str:
    dt = created_at.replace(tzinfo=timezone.utc) if created_at.tzinfo is None else created_at.astimezone(timezone.utc)
    raw = json.dumps({"p": bool(is_pinned), "ts": dt.isoformat(), "id": int(notice_id)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_notice_cursor(cursor: str):
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        p = bool(data["p"])
        dt = datetime.fromisoformat(str(data["ts"]).replace("Z", "+00:00"))
        dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        nid = int(data["id"])
        if nid < 0:
            raise ValueError("Invalid notice cursor id.")
        return p, dt, nid
    except Exception as exc:
        raise ValueError("Invalid notice pagination cursor.") from exc


@router.get("/{workspace_id}/notices", response_model=CursorPaginatedResponse[WorkspaceNoticeResponse])
def get_workspace_notices(
    workspace_id: str,
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: Optional[str] = Query(None, description="Keyset pagination cursor"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Get active notices for a workspace (keyset paginated: is_pinned DESC, created_at DESC, id DESC).
    Enforces automatic expiration: only notices where expires_at > now_utc are returned.
    """
    if not can_access_workspace(db, current_user.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    try:
        cleanup_expired_notices_storage(db)
    except Exception:
        pass

    now_utc = datetime.now(timezone.utc)
    q = (
        db.query(WorkspaceNotice)
        .options(joinedload(WorkspaceNotice.author))
        .filter(
            WorkspaceNotice.workspace_id == workspace_id,
            WorkspaceNotice.is_archived == False,
            WorkspaceNotice.expires_at > now_utc,
        )
    )
    if cursor is not None:
        try:
            c_pinned, c_ts, c_id = _decode_notice_cursor(cursor)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        if c_pinned:
            q = q.filter(
                or_(
                    WorkspaceNotice.is_pinned == False,
                    and_(
                        WorkspaceNotice.is_pinned == True,
                        or_(
                            WorkspaceNotice.created_at < c_ts,
                            and_(WorkspaceNotice.created_at == c_ts, WorkspaceNotice.id < c_id),
                        ),
                    ),
                )
            )
        else:
            q = q.filter(
                WorkspaceNotice.is_pinned == False,
                or_(
                    WorkspaceNotice.created_at < c_ts,
                    and_(WorkspaceNotice.created_at == c_ts, WorkspaceNotice.id < c_id),
                ),
            )

    rows = (
        q.order_by(WorkspaceNotice.is_pinned.desc(), WorkspaceNotice.created_at.desc(), WorkspaceNotice.id.desc())
        .limit(limit + 1)
        .all()
    )
    has_more = len(rows) > limit
    notices = rows[:limit]
    next_cursor = (
        _encode_notice_cursor(notices[-1].is_pinned, notices[-1].created_at, notices[-1].id)
        if (has_more and notices)
        else None
    )

    items = [
        WorkspaceNoticeResponse(
            id=n.id,
            workspace_id=n.workspace_id,
            title=n.title,
            body=n.body,
            content=n.body,
            image_url=n.image_url,
            image_key=n.image_key,
            thumbnail_url=n.thumbnail_url,
            is_pinned=n.is_pinned,
            is_archived=n.is_archived,
            created_at=n.created_at,
            expires_at=n.expires_at,
            author_name=n.author.full_name if n.author else "Staff"
        )
        for n in notices
    ]
    return CursorPaginatedResponse(items=items, next_cursor=next_cursor, has_more=has_more, limit=limit)

@router.post("/{workspace_id}/notices", response_model=WorkspaceNoticeResponse, status_code=status.HTTP_201_CREATED)
async def create_notice(
    workspace_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff creates a notice in the workspace with optional direct image upload (multipart/form-data)
    or JSON payload. Automatically assigns expires_at = created_at + 24 hours in UTC.
    """
    if not can_manage_notice(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    content_type = request.headers.get("content-type", "")

    title = ""
    body = ""
    is_pinned = False
    image_key = None
    image_url = None
    thumbnail_url = None

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        form = await request.form()
        title = str(form.get("title", "")).strip()
        body = str(form.get("body") or form.get("content") or "").strip()
        is_pinned_val = form.get("is_pinned", False)
        is_pinned = str(is_pinned_val).lower() in ("true", "1", "yes", "on")

        file_obj = form.get("image") or form.get("file")
        if file_obj and hasattr(file_obj, "filename") and file_obj.filename:
            file_bytes = await file_obj.read()
            if len(file_bytes) > 0:
                storage_res = process_and_store_image(
                    file_bytes=file_bytes,
                    original_filename=file_obj.filename,
                    content_type=getattr(file_obj, "content_type", None)
                )
                image_key = storage_res["image_key"]
                image_url = storage_res["image_url"]
                thumbnail_url = storage_res["thumbnail_url"]
    else:
        try:
            data = await request.json()
        except Exception:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid request payload.")
        payload = WorkspaceNoticeCreate(**data)
        title = payload.title.strip()
        body = (payload.body or payload.content or "").strip()
        is_pinned = payload.is_pinned
        image_url = payload.image_url

    if not title:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Notice title is required.")
    if not body:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Notice content is required.")

    now_utc = datetime.now(timezone.utc)
    expires_at = now_utc + timedelta(hours=settings.NOTICE_EXPIRATION_HOURS)

    notice = WorkspaceNotice(
        workspace_id=workspace_id,
        author_id=current_staff.id,
        title=title,
        body=body,
        image_url=image_url,
        image_key=image_key,
        thumbnail_url=thumbnail_url,
        is_pinned=is_pinned,
        is_archived=False,
        created_at=now_utc,
        updated_at=now_utc,
        expires_at=expires_at,
    )
    db.add(notice)
    db.flush()

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="notice_created",
        entity_type="workspace_notice",
        entity_id=notice.id,
        workspace_id=workspace_id,
        new_value={"title": notice.title, "is_pinned": notice.is_pinned, "has_image": bool(notice.image_key or notice.image_url)},
    )

    db.commit()
    db.refresh(notice)
    invalidate_notices(workspace_id)

    return WorkspaceNoticeResponse(
        id=notice.id,
        workspace_id=notice.workspace_id,
        title=notice.title,
        body=notice.body,
        content=notice.body,
        image_url=notice.image_url,
        image_key=notice.image_key,
        thumbnail_url=notice.thumbnail_url,
        is_pinned=notice.is_pinned,
        is_archived=notice.is_archived,
        created_at=notice.created_at,
        expires_at=notice.expires_at,
        author_name=current_staff.full_name,
    )

@router.patch("/{workspace_id}/notices/{notice_id}", response_model=WorkspaceNoticeResponse)
def edit_notice(
    workspace_id: str,
    notice_id: int,
    payload: WorkspaceNoticeUpdate,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff edits an existing notice.
    """
    if not can_manage_notice(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    notice = (
        db.query(WorkspaceNotice)
        .filter(WorkspaceNotice.id == notice_id, WorkspaceNotice.workspace_id == workspace_id)
        .first()
    )
    if not notice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notice not found.")

    old_val = {"title": notice.title, "body": notice.body, "image_url": notice.image_url, "is_pinned": notice.is_pinned}

    if payload.title is not None:
        notice.title = payload.title
    if payload.body is not None:
        notice.body = payload.body
    if payload.image_url is not None:
        # If removing or replacing image, delete previous image from disk if exists
        if payload.image_url != notice.image_url and notice.image_key:
            delete_notice_images(notice.image_key)
            notice.image_key = None
            notice.thumbnail_url = None
        notice.image_url = payload.image_url
    if payload.is_pinned is not None:
        notice.is_pinned = payload.is_pinned

    notice.updated_at = datetime.now(timezone.utc)

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="notice_edited",
        entity_type="workspace_notice",
        entity_id=notice.id,
        workspace_id=workspace_id,
        old_value=old_val,
        new_value={"title": notice.title, "is_pinned": notice.is_pinned},
    )

    db.commit()
    db.refresh(notice)
    invalidate_notices(workspace_id)

    return WorkspaceNoticeResponse(
        id=notice.id,
        workspace_id=notice.workspace_id,
        title=notice.title,
        body=notice.body,
        content=notice.body,
        image_url=notice.image_url,
        image_key=notice.image_key,
        thumbnail_url=notice.thumbnail_url,
        is_pinned=notice.is_pinned,
        is_archived=notice.is_archived,
        created_at=notice.created_at,
        expires_at=notice.expires_at,
        author_name=notice.author.full_name if notice.author else "Staff",
    )

@router.post("/{workspace_id}/notices/{notice_id}/pin", response_model=WorkspaceNoticeResponse)
def toggle_pin_notice(
    workspace_id: str,
    notice_id: int,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff pins or unpins a notice.
    Pinning is strictly forbidden on expired notices.
    """
    if not can_manage_notice(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    notice = (
        db.query(WorkspaceNotice)
        .filter(WorkspaceNotice.id == notice_id, WorkspaceNotice.workspace_id == workspace_id)
        .first()
    )
    if not notice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notice not found.")

    now_utc = datetime.now(timezone.utc)
    if notice.expires_at and notice.expires_at <= now_utc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot pin an expired notice."
        )

    notice.is_pinned = not notice.is_pinned
    action = "notice_pinned" if notice.is_pinned else "notice_unpinned"

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type=action,
        entity_type="workspace_notice",
        entity_id=notice.id,
        workspace_id=workspace_id,
        new_value={"is_pinned": notice.is_pinned},
    )

    db.commit()
    db.refresh(notice)
    invalidate_notices(workspace_id)

    return WorkspaceNoticeResponse(
        id=notice.id,
        workspace_id=notice.workspace_id,
        title=notice.title,
        body=notice.body,
        content=notice.body,
        image_url=notice.image_url,
        image_key=notice.image_key,
        thumbnail_url=notice.thumbnail_url,
        is_pinned=notice.is_pinned,
        is_archived=notice.is_archived,
        created_at=notice.created_at,
        expires_at=notice.expires_at,
        author_name=notice.author.full_name if notice.author else "Staff",
    )

@router.delete("/{workspace_id}/notices/{notice_id}", status_code=status.HTTP_200_OK)
def delete_notice(
    workspace_id: str,
    notice_id: int,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff permanently deletes a notice.
    Automatically deletes associated image and thumbnail files from storage.
    """
    if not can_manage_notice(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    notice = (
        db.query(WorkspaceNotice)
        .filter(WorkspaceNotice.id == notice_id, WorkspaceNotice.workspace_id == workspace_id)
        .first()
    )
    if not notice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notice not found.")

    # Clean up associated stored files
    if notice.image_key:
        delete_notice_images(notice.image_key)

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="notice_deleted",
        entity_type="workspace_notice",
        entity_id=notice.id,
        workspace_id=workspace_id,
        old_value={"title": notice.title, "image_key": notice.image_key},
    )

    db.delete(notice)
    db.commit()
    invalidate_notices(workspace_id)
    return {"message": f"Notice {notice_id} deleted successfully."}

@router.post("/{workspace_id}/notices/{notice_id}/archive", status_code=status.HTTP_200_OK)
def archive_notice(
    workspace_id: str,
    notice_id: int,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff archives a notice.
    """
    if not can_manage_notice(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    notice = (
        db.query(WorkspaceNotice)
        .filter(WorkspaceNotice.id == notice_id, WorkspaceNotice.workspace_id == workspace_id)
        .first()
    )
    if not notice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notice not found.")

    notice.is_archived = True

    # When archiving, safely clean up storage images to avoid unnecessary disk usage
    if notice.image_key:
        delete_notice_images(notice.image_key)
        notice.image_key = None
        notice.image_url = None
        notice.thumbnail_url = None

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="notice_archived",
        entity_type="workspace_notice",
        entity_id=notice.id,
        workspace_id=workspace_id,
    )

    db.commit()
    invalidate_notices(workspace_id)
    return {"message": f"Notice {notice_id} archived successfully."}

# --- REVIEW ROUNDS ---

@router.get("/{workspace_id}/rounds", response_model=OffsetPaginatedResponse[ReviewRoundResponse])
def get_workspace_review_rounds(
    workspace_id: str,
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Get review rounds list for a workspace (offset paginated).
    """
    if not can_access_workspace(db, current_user.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    c_key = f"{key_ws_rounds(workspace_id)}:l={limit}:o={offset}"
    cached = cache.get(c_key)
    if isinstance(cached, dict) and "items" in cached:
        return OffsetPaginatedResponse(
            items=[ReviewRoundResponse(**x) for x in cached["items"]],
            total=cached["total"],
            limit=cached["limit"],
            offset=cached["offset"],
            page=cached["page"],
            total_pages=cached["total_pages"],
        )

    base_q = db.query(ReviewRound).filter(ReviewRound.workspace_id == workspace_id)
    total = base_q.count()
    rounds = (
        base_q.order_by(ReviewRound.order_index.asc(), ReviewRound.id.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    items = [
        ReviewRoundResponse(
            id=r.id,
            workspace_id=r.workspace_id,
            title=r.title,
            name=r.title,
            description=r.description,
            order_index=r.order_index,
            round_number=r.order_index,
            due_date=r.due_date,
            max_score=float(r.max_score),
            is_open=r.is_open,
            is_active=r.is_open,
            created_at=r.created_at,
            weight=float(r.weight) if r.weight is not None else 20.0
        )
        for r in rounds
    ]
    env = OffsetPaginatedResponse(items=items, **build_offset_meta(total, limit, offset))
    cache.set(c_key, env.model_dump(), ttl=300, tags=[f"workspace:{workspace_id}:rounds", f"workspace:{workspace_id}"])
    return env

@router.post("/{workspace_id}/rounds", response_model=ReviewRoundResponse, status_code=status.HTTP_201_CREATED)
def create_review_round(
    workspace_id: str,
    payload: ReviewRoundCreate,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff creates a review round.
    Rule: max_score >= 1.0, weight between 0.0 and 100.0
    """
    if not can_manage_round(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    if payload.max_score < 1.0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="max_score must be at least 1.0."
        )

    round_title = (payload.title or payload.name or "").strip()
    if not round_title:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Review round title or name is required."
        )

    round_idx = payload.order_index or payload.round_number
    if not round_idx:
        max_idx = db.query(func.coalesce(func.max(ReviewRound.order_index), 0)).filter(ReviewRound.workspace_id == workspace_id).scalar()
        round_idx = max_idx + 1

    is_open = payload.is_open if payload.is_open is not None else (payload.is_active if payload.is_active is not None else True)
    round_weight = payload.weight if payload.weight is not None else 20.0

    round_obj = ReviewRound(
        workspace_id=workspace_id,
        title=round_title,
        description=payload.description,
        order_index=round_idx,
        due_date=payload.due_date,
        max_score=payload.max_score,
        is_open=is_open,
        weight=round_weight,
    )
    db.add(round_obj)
    db.flush()

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="round_created",
        entity_type="review_round",
        entity_id=round_obj.id,
        workspace_id=workspace_id,
        new_value={
            "title": round_obj.title,
            "max_score": float(round_obj.max_score),
            "order_index": round_obj.order_index,
            "weight": float(round_obj.weight),
        },
    )

    db.commit()
    db.refresh(round_obj)
    invalidate_rounds(workspace_id)

    return ReviewRoundResponse(
        id=round_obj.id,
        workspace_id=round_obj.workspace_id,
        title=round_obj.title,
        name=round_obj.title,
        description=round_obj.description,
        order_index=round_obj.order_index,
        round_number=round_obj.order_index,
        due_date=round_obj.due_date,
        max_score=float(round_obj.max_score),
        is_open=round_obj.is_open,
        is_active=round_obj.is_open,
        created_at=round_obj.created_at,
        weight=float(round_obj.weight) if round_obj.weight is not None else 20.0
    )

@router.patch("/{workspace_id}/rounds/{round_id}", response_model=ReviewRoundResponse)
def edit_review_round(
    workspace_id: str,
    round_id: int,
    payload: ReviewRoundUpdate,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff edits a review round. max_score >= 1.0
    """
    if not can_manage_round(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    round_obj = (
        db.query(ReviewRound)
        .filter(ReviewRound.id == round_id, ReviewRound.workspace_id == workspace_id)
        .first()
    )
    if not round_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review round not found.")

    if payload.max_score is not None and payload.max_score < 1.0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="max_score must be at least 1.0."
        )

    old_val = {
        "title": round_obj.title,
        "max_score": float(round_obj.max_score),
        "due_date": round_obj.due_date.isoformat() if round_obj.due_date else None,
        "order_index": round_obj.order_index,
        "weight": float(round_obj.weight) if round_obj.weight is not None else 20.0,
        "is_open": round_obj.is_open,
    }

    if payload.title is not None:
        round_obj.title = payload.title
    elif payload.name is not None:
        round_obj.title = payload.name
    if payload.description is not None:
        round_obj.description = payload.description
    if payload.order_index is not None:
        round_obj.order_index = payload.order_index
    elif payload.round_number is not None:
        round_obj.order_index = payload.round_number
    if payload.due_date is not None:
        round_obj.due_date = payload.due_date
    if payload.max_score is not None:
        round_obj.max_score = payload.max_score
    if payload.is_open is not None:
        round_obj.is_open = payload.is_open
    elif payload.is_active is not None:
        round_obj.is_open = payload.is_active
    if payload.weight is not None:
        round_obj.weight = payload.weight

    new_val = {
        "title": round_obj.title,
        "max_score": float(round_obj.max_score),
        "due_date": round_obj.due_date.isoformat() if round_obj.due_date else None,
        "order_index": round_obj.order_index,
        "weight": float(round_obj.weight) if round_obj.weight is not None else 20.0,
        "is_open": round_obj.is_open,
    }

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="round_edited",
        entity_type="review_round",
        entity_id=round_obj.id,
        workspace_id=workspace_id,
        old_value=old_val,
        new_value=new_val,
    )

    db.commit()
    db.refresh(round_obj)
    invalidate_rounds(workspace_id)

    return ReviewRoundResponse(
        id=round_obj.id,
        workspace_id=round_obj.workspace_id,
        title=round_obj.title,
        name=round_obj.title,
        description=round_obj.description,
        order_index=round_obj.order_index,
        round_number=round_obj.order_index,
        due_date=round_obj.due_date,
        max_score=float(round_obj.max_score),
        is_open=round_obj.is_open,
        is_active=round_obj.is_open,
        created_at=round_obj.created_at,
        weight=float(round_obj.weight) if round_obj.weight is not None else 20.0,
    )

@router.post("/{workspace_id}/rounds/{round_id}/toggle", response_model=ReviewRoundResponse)
def toggle_review_round(
    workspace_id: str,
    round_id: int,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff toggles open/closed state of a review round.
    """
    if not can_manage_round(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    round_obj = (
        db.query(ReviewRound)
        .filter(ReviewRound.id == round_id, ReviewRound.workspace_id == workspace_id)
        .first()
    )
    if not round_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review round not found.")

    round_obj.is_open = not round_obj.is_open

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="round_toggled",
        entity_type="review_round",
        entity_id=round_obj.id,
        workspace_id=workspace_id,
        new_value={"is_open": round_obj.is_open},
    )

    db.commit()
    db.refresh(round_obj)
    invalidate_rounds(workspace_id)

    return ReviewRoundResponse(
        id=round_obj.id,
        workspace_id=round_obj.workspace_id,
        title=round_obj.title,
        name=round_obj.title,
        description=round_obj.description,
        order_index=round_obj.order_index,
        round_number=round_obj.order_index,
        due_date=round_obj.due_date,
        max_score=float(round_obj.max_score),
        is_open=round_obj.is_open,
        is_active=round_obj.is_open,
        created_at=round_obj.created_at,
        weight=float(round_obj.weight) if round_obj.weight is not None else 20.0,
    )

@router.delete("/{workspace_id}/rounds/{round_id}", status_code=status.HTTP_200_OK)
def delete_review_round(
    workspace_id: str,
    round_id: int,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff deletes a review round.
    Rule: Deletion MUST be BLOCKED once submissions exist for this round!
    """
    if not can_manage_round(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied."
        )

    round_obj = (
        db.query(ReviewRound)
        .filter(ReviewRound.id == round_id, ReviewRound.workspace_id == workspace_id)
        .first()
    )
    if not round_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review round not found.")

    existing_submissions = db.query(Submission).filter(Submission.round_id == round_id).count()
    if existing_submissions > 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete review round because submissions already exist for it."
        )
    existing_results = db.query(ResultEntry).filter(ResultEntry.round_id == round_id).count()
    if existing_results > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete review round because result entries exist for it."
        )
    existing_components = db.query(AssessmentComponent).filter(AssessmentComponent.round_id == round_id).count()
    if existing_components > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot delete review round because assessment components exist for it."
        )

    old_val = {
        "title": round_obj.title,
        "order_index": round_obj.order_index,
        "max_score": float(round_obj.max_score),
        "weight": float(round_obj.weight) if round_obj.weight is not None else 20.0,
    }

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="round_deleted",
        entity_type="review_round",
        entity_id=round_obj.id,
        workspace_id=workspace_id,
        old_value=old_val,
    )

    db.delete(round_obj)
    db.commit()
    invalidate_rounds(workspace_id)
    return {"message": f"Review round {round_id} deleted successfully."}


# --- WORKSPACE MEMBERSHIP & SCOPED GROUP ASSIGNMENT ---

VALID_WORKSPACE_MEMBERSHIP_STATUSES = {"INVITED", "ACTIVE", "SUSPENDED", "REMOVED", "LEFT"}


@router.post("/{workspace_id}/enroll", response_model=WorkspaceStudentResponse)
def enroll_in_workspace(
    workspace_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student),
):
    """
    Allows a student to enroll in an open, non-archived workspace independently of group assignment.
    Preserves suspended/removed restrictions and returns the workspace student view.
    """
    ws_q = db.query(Workspace).filter(Workspace.id == workspace_id)
    if db.get_bind() is not None and db.get_bind().dialect.name == "postgresql":
        ws_q = ws_q.with_for_update()
    ws = ws_q.first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")
    if ws.is_archived or not ws.is_open:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Workspace is currently closed or archived.",
        )

    wm = (
        db.query(WorkspaceMembership)
        .filter(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == current_student.id,
        )
        .first()
    )
    if wm:
        if wm.status in ("SUSPENDED", "REMOVED"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your membership in this workspace has been suspended or removed.",
            )
        if wm.status != "ACTIVE":
            wm.status = "ACTIVE"
            wm.revoked_at = None
    else:
        try:
            with db.begin_nested():
                wm = WorkspaceMembership(
                    workspace_id=workspace_id,
                    user_id=current_student.id,
                    role="STUDENT",
                    status="ACTIVE",
                )
                db.add(wm)
                db.flush()
        except IntegrityError:
            wm = (
                db.query(WorkspaceMembership)
                .filter(
                    WorkspaceMembership.workspace_id == workspace_id,
                    WorkspaceMembership.user_id == current_student.id,
                )
                .first()
            )
            if not wm or wm.status in ("SUSPENDED", "REMOVED"):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Workspace membership conflict.")

    db.flush()
    log_audit(
        db=db,
        actor_id=current_student.id,
        action_type="WORKSPACE_MEMBER_ENROLLED",
        entity_type="WORKSPACE",
        workspace_id=workspace_id,
        new_value={"user_id": current_student.id, "status": "ACTIVE"},
        ip_address=get_real_client_ip(request),
    )
    db.commit()
    invalidate_user(current_student.id)
    invalidate_workspace(workspace_id)
    return get_workspace_details(workspace_id=workspace_id, db=db, current_user=current_student)


@router.post("/{workspace_id}/leave")
def leave_workspace(
    workspace_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student),
):
    """
    Allows a student to leave a workspace.
    Atomically deactivates any ACTIVE group membership in this workspace while preserving
    all historical projects, submissions, and results.
    """
    wm = (
        db.query(WorkspaceMembership)
        .filter(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == current_student.id,
            WorkspaceMembership.status == "ACTIVE",
        )
        .first()
    )
    if not wm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You do not hold an active membership in this workspace.",
        )

    now_utc = datetime.now(timezone.utc)
    wm.status = "LEFT"
    wm.revoked_at = now_utc

    active_gms = (
        db.query(GroupMembership)
        .filter(
            GroupMembership.workspace_id == workspace_id,
            GroupMembership.user_id == current_student.id,
            GroupMembership.status == "ACTIVE",
        )
        .all()
    )
    for gm in active_gms:
        gm.status = "INACTIVE"
        gm.left_at = now_utc
        invalidate_group(gm.group_id)

    log_audit(
        db=db,
        actor_id=current_student.id,
        action_type="WORKSPACE_MEMBER_LEFT",
        entity_type="WORKSPACE",
        workspace_id=workspace_id,
        new_value={"user_id": current_student.id, "deactivated_groups": [g.group_id for g in active_gms]},
        ip_address=get_real_client_ip(request),
    )
    db.commit()
    invalidate_user(current_student.id)
    invalidate_workspace(workspace_id)
    return {"message": f"Left workspace '{workspace_id}' successfully."}


@router.get("/{workspace_id}/members", response_model=OffsetPaginatedResponse[WorkspaceMemberResponse])
def list_workspace_members(
    workspace_id: str,
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """Lists workspace memberships and their current group assignments (offset paginated)."""
    if not is_workspace_staff(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied.",
        )

    base_q = db.query(WorkspaceMembership).filter(WorkspaceMembership.workspace_id == workspace_id)
    total = base_q.count()
    wms = (
        base_q.options(joinedload(WorkspaceMembership.user))
        .order_by(WorkspaceMembership.joined_at.asc(), WorkspaceMembership.id.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    user_ids = [wm.user_id for wm in wms]
    active_gms = (
        db.query(GroupMembership)
        .options(joinedload(GroupMembership.group))
        .filter(
            GroupMembership.workspace_id == workspace_id,
            GroupMembership.status == "ACTIVE",
            GroupMembership.user_id.in_(user_ids),
        )
        .all()
    ) if user_ids else []
    gm_by_user = {gm.user_id: gm for gm in active_gms}

    items = []
    for wm in wms:
        if not wm.user:
            continue
        gm = gm_by_user.get(wm.user_id)
        items.append(
            WorkspaceMemberResponse(
                id=wm.id,
                workspace_id=wm.workspace_id,
                user_id=wm.user_id,
                full_name=wm.user.full_name,
                email=wm.user.email,
                roll_number=wm.user.roll_number,
                role=wm.role,
                status=wm.status,
                joined_at=wm.joined_at,
                updated_at=wm.updated_at,
                revoked_at=wm.revoked_at,
                group_id=gm.group_id if gm else None,
                group_name=gm.group.name if (gm and gm.group) else None,
            )
        )
    return OffsetPaginatedResponse(items=items, **build_offset_meta(total, limit, offset))


@router.post("/{workspace_id}/members", response_model=WorkspaceMemberResponse, status_code=status.HTTP_201_CREATED)
def add_workspace_member(
    workspace_id: str,
    member_in: WorkspaceMemberAddRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """Enrolls or invites a user into the workspace."""
    if not is_workspace_staff(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied.",
        )

    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    status_upper = (member_in.status or "ACTIVE").strip().upper()
    if status_upper not in VALID_WORKSPACE_MEMBERSHIP_STATUSES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid workspace membership status.")

    target_user = None
    if member_in.user_id is not None:
        target_user = db.query(User).filter(User.id == member_in.user_id).first()
    elif member_in.email:
        target_user = db.query(User).filter(func.lower(User.email) == member_in.email.strip().lower()).first()
    if not target_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target user not found.")

    existing = (
        db.query(WorkspaceMembership)
        .filter(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == target_user.id,
        )
        .first()
    )
    if existing:
        existing.status = status_upper
        existing.role = (member_in.role or existing.role or "STUDENT").strip().upper()
        if status_upper == "ACTIVE":
            existing.revoked_at = None
        wm = existing
    else:
        wm = WorkspaceMembership(
            workspace_id=workspace_id,
            user_id=target_user.id,
            role=(member_in.role or "STUDENT").strip().upper(),
            status=status_upper,
        )
        db.add(wm)

    db.flush()
    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="WORKSPACE_MEMBER_ADDED",
        entity_type="WORKSPACE",
        workspace_id=workspace_id,
        new_value={"user_id": target_user.id, "status": wm.status, "role": wm.role},
        ip_address=get_real_client_ip(request),
    )
    db.commit()
    db.refresh(wm)
    invalidate_user(target_user.id)
    invalidate_workspace(workspace_id)

    gm = (
        db.query(GroupMembership)
        .options(joinedload(GroupMembership.group))
        .filter(
            GroupMembership.workspace_id == workspace_id,
            GroupMembership.user_id == target_user.id,
            GroupMembership.status == "ACTIVE",
        )
        .first()
    )
    return WorkspaceMemberResponse(
        id=wm.id,
        workspace_id=wm.workspace_id,
        user_id=wm.user_id,
        full_name=target_user.full_name,
        email=target_user.email,
        roll_number=target_user.roll_number,
        role=wm.role,
        status=wm.status,
        joined_at=wm.joined_at,
        updated_at=wm.updated_at,
        revoked_at=wm.revoked_at,
        group_id=gm.group_id if gm else None,
        group_name=gm.group.name if (gm and gm.group) else None,
    )


@router.patch("/{workspace_id}/members/{user_id}", response_model=WorkspaceMemberResponse)
def update_workspace_member_status(
    workspace_id: str,
    user_id: int,
    status_in: WorkspaceMemberStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """Updates workspace membership status and atomically revokes active group memberships if deactivated."""
    if not is_workspace_staff(db, current_staff.id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    new_status = (status_in.status or "").strip().upper()
    if new_status not in VALID_WORKSPACE_MEMBERSHIP_STATUSES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid membership status.")

    wm = (
        db.query(WorkspaceMembership)
        .options(joinedload(WorkspaceMembership.user))
        .filter(WorkspaceMembership.workspace_id == workspace_id, WorkspaceMembership.user_id == user_id)
        .first()
    )
    if not wm:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace membership not found.")

    old_status = wm.status
    wm.status = new_status
    now_utc = datetime.now(timezone.utc)
    if new_status in ("REMOVED", "SUSPENDED", "LEFT"):
        wm.revoked_at = now_utc
        active_gms = (
            db.query(GroupMembership)
            .filter(
                GroupMembership.workspace_id == workspace_id,
                GroupMembership.user_id == user_id,
                GroupMembership.status == "ACTIVE",
            )
            .all()
        )
        gm_status = "REMOVED" if new_status == "REMOVED" else "INACTIVE"
        for gm in active_gms:
            gm.status = gm_status
            gm.left_at = now_utc
            invalidate_group(gm.group_id)
    elif new_status == "ACTIVE":
        wm.revoked_at = None

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="WORKSPACE_MEMBER_STATUS_UPDATED",
        entity_type="WORKSPACE",
        workspace_id=workspace_id,
        old_value={"user_id": user_id, "status": old_status},
        new_value={"user_id": user_id, "status": new_status},
        ip_address=get_real_client_ip(request),
    )
    db.commit()
    db.refresh(wm)
    invalidate_user(user_id)
    invalidate_workspace(workspace_id)

    gm = (
        db.query(GroupMembership)
        .options(joinedload(GroupMembership.group))
        .filter(
            GroupMembership.workspace_id == workspace_id,
            GroupMembership.user_id == user_id,
            GroupMembership.status == "ACTIVE",
        )
        .first()
    )
    return WorkspaceMemberResponse(
        id=wm.id,
        workspace_id=wm.workspace_id,
        user_id=wm.user_id,
        full_name=wm.user.full_name if wm.user else "",
        email=wm.user.email if wm.user else "",
        roll_number=wm.user.roll_number if wm.user else None,
        role=wm.role,
        status=wm.status,
        joined_at=wm.joined_at,
        updated_at=wm.updated_at,
        revoked_at=wm.revoked_at,
        group_id=gm.group_id if gm else None,
        group_name=gm.group.name if (gm and gm.group) else None,
    )


@router.delete("/{workspace_id}/members/{user_id}")
def remove_workspace_member(
    workspace_id: str,
    user_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """Revokes a member's workspace membership and atomically deactivates their group assignment in that workspace."""
    if not is_workspace_staff(db, current_staff.id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    wm = (
        db.query(WorkspaceMembership)
        .filter(WorkspaceMembership.workspace_id == workspace_id, WorkspaceMembership.user_id == user_id)
        .first()
    )
    if not wm:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace membership not found.")

    now_utc = datetime.now(timezone.utc)
    wm.status = "REMOVED"
    wm.revoked_at = now_utc

    active_gms = (
        db.query(GroupMembership)
        .filter(
            GroupMembership.workspace_id == workspace_id,
            GroupMembership.user_id == user_id,
            GroupMembership.status == "ACTIVE",
        )
        .all()
    )
    for gm in active_gms:
        gm.status = "REMOVED"
        gm.left_at = now_utc
        invalidate_group(gm.group_id)

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="WORKSPACE_MEMBER_REMOVED",
        entity_type="WORKSPACE",
        workspace_id=workspace_id,
        new_value={"user_id": user_id, "deactivated_groups": [g.group_id for g in active_gms]},
        ip_address=get_real_client_ip(request),
    )
    db.commit()
    invalidate_user(user_id)
    invalidate_workspace(workspace_id)
    return {"message": f"Member {user_id} removed from workspace '{workspace_id}'."}


@router.post("/{workspace_id}/groups/{group_id}/assign")
def assign_student_to_workspace_group(
    workspace_id: str,
    group_id: int,
    assign_in: GroupAssignMemberRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Assigns or reassigns an active workspace member to a group owned by this workspace.
    Previous active group memberships in this workspace are retained as INACTIVE with left_at set.
    """
    if not is_workspace_staff(db, current_staff.id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    group_q = (
        db.query(Group)
        .filter(Group.id == group_id, Group.workspace_id == workspace_id, Group.is_deleted == False)
    )
    if db.get_bind() is not None and db.get_bind().dialect.name == "postgresql":
        group_q = group_q.with_for_update()
    group = group_q.first()
    if not group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Group not found in this workspace.",
        )

    wm = (
        db.query(WorkspaceMembership)
        .filter(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == assign_in.user_id,
            WorkspaceMembership.status == "ACTIVE",
        )
        .first()
    )
    if not wm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Student must hold an ACTIVE workspace membership before being assigned to a group in this workspace.",
        )

    # Check if already actively in this target group
    current_target = (
        db.query(GroupMembership)
        .filter(
            GroupMembership.workspace_id == workspace_id,
            GroupMembership.group_id == group_id,
            GroupMembership.user_id == assign_in.user_id,
            GroupMembership.status == "ACTIVE",
        )
        .first()
    )
    if current_target:
        return {"message": "Student is already assigned to this group."}

    # Check capacity (5 active members)
    member_count = (
        db.query(GroupMembership)
        .filter(
            GroupMembership.workspace_id == workspace_id,
            GroupMembership.group_id == group_id,
            GroupMembership.status == "ACTIVE",
        )
        .count()
    )
    if member_count >= 5:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Group '{group.name}' has reached its maximum capacity of 5 members.",
        )

    now_utc = datetime.now(timezone.utc)
    # Mark any previous active group in THIS workspace as INACTIVE (preserving history)
    prev_active = (
        db.query(GroupMembership)
        .filter(
            GroupMembership.workspace_id == workspace_id,
            GroupMembership.user_id == assign_in.user_id,
            GroupMembership.status == "ACTIVE",
        )
        .all()
    )
    for pgm in prev_active:
        pgm.status = "INACTIVE"
        pgm.left_at = now_utc
        invalidate_group(pgm.group_id)

    db.add(
        GroupMembership(
            workspace_id=workspace_id,
            group_id=group_id,
            user_id=assign_in.user_id,
            status="ACTIVE",
        )
    )
    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="GROUP_MEMBER_ASSIGNED",
        entity_type="GROUP",
        entity_id=group_id,
        workspace_id=workspace_id,
        new_value={"user_id": assign_in.user_id, "previous_groups": [p.group_id for p in prev_active]},
        ip_address=get_real_client_ip(request),
    )
    db.commit()
    invalidate_group(group_id)
    invalidate_user(assign_in.user_id)
    invalidate_workspace(workspace_id)
    return {"message": f"Assigned user {assign_in.user_id} to group '{group.name}' in workspace '{workspace_id}'."}


@router.patch("/{workspace_id}/settings", response_model=WorkspaceResponse)
def update_workspace_settings(
    workspace_id: str,
    payload: WorkspaceSettingsUpdate,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """Updates workspace governance settings (e.g., require_separate_approver)."""
    if not can_manage_workspace(db, current_staff.id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    old_val = {"require_separate_approver": bool(ws.require_separate_approver)}
    ws.require_separate_approver = bool(payload.require_separate_approver)
    new_val = {"require_separate_approver": bool(ws.require_separate_approver)}

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="workspace_settings_updated",
        category="WORKSPACE",
        entity_type="workspace",
        workspace_id=workspace_id,
        old_value=old_val,
        new_value=new_val,
    )
    db.commit()
    db.refresh(ws)
    invalidate_workspace(workspace_id)
    return WorkspaceResponse(
        id=ws.id,
        name=ws.name,
        description=ws.description,
        term=ws.term,
        department=ws.department,
        owner_id=ws.owner_id,
        owner_name=ws.owner.full_name if ws.owner else None,
        is_open=ws.is_open,
        is_archived=ws.is_archived,
        require_separate_approver=bool(ws.require_separate_approver),
        created_at=ws.created_at,
        role="owner" if ws.owner_id == current_staff.id else "costaff",
    )
