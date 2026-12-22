from datetime import datetime, timezone
import random
import string
from typing import List, Optional, Tuple
from fastapi import APIRouter, Depends, HTTPException, status, Request, Query
from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from app.api.deps import get_db, get_current_user, get_current_student, get_current_staff
from app.core.pagination import (
    CursorPaginatedResponse,
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    OffsetPaginatedResponse,
    build_offset_meta,
    decode_cursor,
    encode_cursor,
)
from app.models.user import User
from app.models.group import Group, GroupMembership, GroupAnnouncement
from app.models.workspace import Workspace, WorkspaceGroup, WorkspaceMembership, WorkspaceStaff
from app.models.project import Project
from app.models.review import ReviewRound, Submission, SubmissionVersion, Review, ResultEntry
from app.services.project_service import calculate_project_progress, calculate_projects_progress_batch
from app.schemas.group import (
    GroupCreate,
    GroupJoin,
    GroupCodeUpdate,
    GroupResponse,
    GroupMemberResponse,
    GroupEnrollRequest,
    GroupMessageResponse,
    StaffGroupOversightItem,
    GroupAnnouncementCreate,
    GroupAnnouncementResponse,
)
from app.core.config import settings
from app.core.rate_limit import get_real_client_ip, limiter
from app.core.permissions import (
    get_user_active_group,
    get_user_active_groups,
    get_user_workspace_group,
    is_user_group_member,
    is_workspace_staff,
)
from app.services.audit_service import log_audit
from app.core.cache import (
    cache,
    key_group_detail,
    key_group_me,
    invalidate_group,
    invalidate_user,
    invalidate_workspace,
)

router = APIRouter()

def generate_unique_alphanumeric_code(
    db: Session, workspace_id: Optional[str] = None, length: int = 7
) -> str:
    """Generates a random unique alphanumeric group code scoped to a workspace."""
    chars = string.ascii_uppercase + string.digits
    for _ in range(50):
        candidate = "".join(random.choices(chars, k=length))
        q = db.query(Group).filter(Group.code == candidate)
        if workspace_id:
            q = q.filter(Group.workspace_id == workspace_id)
        existing = q.first()
        if not existing:
            return candidate
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Failed to generate a unique group code. Please provide one manually."
    )

def build_group_response(group: Group, db: Session) -> GroupResponse:
    """Builds a leaderless GroupResponse with all ACTIVE members in the group's workspace."""
    memberships = (
        db.query(GroupMembership)
        .filter(
            GroupMembership.group_id == group.id,
            GroupMembership.workspace_id == group.workspace_id,
            GroupMembership.status == "ACTIVE",
        )
        .order_by(GroupMembership.joined_at.asc())
        .all()
    )
    members_list = [
        GroupMemberResponse(
            id=m.user.id,
            full_name=m.user.full_name,
            email=m.user.email,
            joined_at=m.joined_at
        )
        for m in memberships if m.user
    ]
    ws = db.query(Workspace).filter(Workspace.id == group.workspace_id).first()

    return GroupResponse(
        id=group.id,
        workspace_id=group.workspace_id,
        workspace_name=ws.name if ws else None,
        name=group.name,
        code=group.code,
        created_at=group.created_at,
        member_count=len(members_list),
        members=members_list,
        is_member=True
    )

@router.post("/", response_model=GroupResponse, status_code=status.HTTP_201_CREATED)
def create_group(
    group_in: GroupCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student)
):
    """
    Creates a new Group scoped strictly to `group_in.workspace_id`.
    - Creator becomes the first equal member (no leader).
    - A student can belong to at most ONE active group per workspace.
    - Students can belong to different groups across different workspaces.
    """
    ws_id = group_in.workspace_id.strip()
    workspace = db.query(Workspace).filter(Workspace.id == ws_id).first()
    if not workspace:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workspace '{ws_id}' not found."
        )
    if workspace.is_archived or not workspace.is_open:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This workspace is closed or archived and cannot accept new groups."
        )

    # Check existing workspace membership lifecycle under lock/savepoint
    ws_lock = db.query(Workspace).filter(Workspace.id == ws_id)
    if db.get_bind() is not None and db.get_bind().dialect.name == "postgresql":
        ws_lock = ws_lock.with_for_update()
    ws_lock.first()

    wm = (
        db.query(WorkspaceMembership)
        .filter(
            WorkspaceMembership.workspace_id == ws_id,
            WorkspaceMembership.user_id == current_student.id,
        )
        .first()
    )
    if wm:
        if wm.status in ("SUSPENDED", "REMOVED"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your membership in this workspace has been suspended or removed."
            )
        if wm.status in ("INVITED", "LEFT"):
            wm.status = "ACTIVE"
            wm.revoked_at = None
            db.flush()
    else:
        try:
            with db.begin_nested():
                wm = WorkspaceMembership(
                    workspace_id=ws_id,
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
                    WorkspaceMembership.workspace_id == ws_id,
                    WorkspaceMembership.user_id == current_student.id,
                )
                .first()
            )
            if not wm or wm.status in ("SUSPENDED", "REMOVED"):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Workspace membership conflict.")

    # Check if student already belongs to an active group in THIS workspace
    existing_group = get_user_workspace_group(db, current_student.id, ws_id)
    if existing_group:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"You are already a member of active group '{existing_group.name}' in this workspace. You must leave it before creating a new one."
        )

    # Validate or generate unique code within this workspace
    if group_in.code and group_in.code.strip():
        code = group_in.code.strip().upper()
        existing_code = (
            db.query(Group)
            .filter(Group.workspace_id == ws_id, Group.code == code)
            .first()
        )
        if existing_code:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Group code '{code}' is already in use in this workspace. Please select a different code."
            )
    else:
        code = generate_unique_alphanumeric_code(db, workspace_id=ws_id)

    new_group = Group(
        workspace_id=ws_id,
        name=group_in.name.strip(),
        code=code,
        created_by=current_student.id,
        is_deleted=False
    )
    db.add(new_group)
    db.flush()

    # Register workspace-group ownership link
    wg = (
        db.query(WorkspaceGroup)
        .filter(WorkspaceGroup.workspace_id == ws_id, WorkspaceGroup.group_id == new_group.id)
        .first()
    )
    if not wg:
        db.add(WorkspaceGroup(workspace_id=ws_id, group_id=new_group.id, enrolled_by=current_student.id))
        db.flush()

    # Add creator as first equal active member in this workspace
    membership = GroupMembership(
        workspace_id=ws_id,
        group_id=new_group.id,
        user_id=current_student.id,
        status="ACTIVE",
    )
    db.add(membership)
    db.flush()

    client_ip = get_real_client_ip(request)
    log_audit(
        db=db,
        actor_id=current_student.id,
        action_type="GROUP_CREATED",
        entity_type="GROUP",
        entity_id=new_group.id,
        workspace_id=ws_id,
        new_value={"name": new_group.name, "code": new_group.code, "workspace_id": ws_id},
        ip_address=client_ip
    )

    db.commit()
    db.refresh(new_group)
    invalidate_user(current_student.id)
    invalidate_workspace(ws_id)
    cache.invalidate_prefix("ws:list:")

    return build_group_response(new_group, db)

@router.get("/me", response_model=GroupResponse)
def get_my_current_group(
    workspace_id: Optional[str] = Query(None, description="Optional workspace filter"),
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student)
):
    """Returns the student's active group (for `workspace_id` when supplied, or most recent active group)."""
    c_key = key_group_me(current_student.id, workspace_id)
    cached = cache.get(c_key)
    if cached is not None:
        return GroupResponse(**cached)

    group = get_user_active_group(db, current_student.id, workspace_id=workspace_id)
    if not group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="You do not currently belong to any active group."
        )
    res = build_group_response(group, db)
    cache.set(c_key, res.model_dump(), ttl=180, tags=[f"user:{current_student.id}", f"group:{group.id}"])
    return res

@router.get("/my-workspaces", response_model=OffsetPaginatedResponse[GroupResponse])
def get_my_workspace_groups(
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student),
):
    """Returns active groups the student belongs to across active workspaces (paginated)."""
    groups = sorted(get_user_active_groups(db, current_student.id), key=lambda g: g.id)
    total = len(groups)
    page_groups = groups[offset : offset + limit]
    items = [build_group_response(g, db) for g in page_groups]
    return OffsetPaginatedResponse(items=items, **build_offset_meta(total, limit, offset))

@router.get("/{group_id}", response_model=GroupResponse)
def get_group_details(
    group_id: int,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student)
):
    """
    Returns group details.
    Restricted strictly to current members of the group.
    """
    if not is_user_group_member(db, current_student.id, group_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Group not found or access denied."
        )

    c_key = key_group_detail(group_id)
    cached = cache.get(c_key)
    if cached is not None:
        return GroupResponse(**cached)

    group = db.query(Group).filter(Group.id == group_id, Group.is_deleted == False).first()
    if not group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Group not found."
        )

    res = build_group_response(group, db)
    cache.set(c_key, res.model_dump(), ttl=180, tags=[f"group:{group_id}"])
    return res

@router.post("/join", response_model=GroupResponse)
@limiter.limit("20/minute")
def join_group(
    join_in: GroupJoin,
    request: Request,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student)
):
    """
    Join an active group using its unique alphanumeric code (optionally scoped by workspace_id).
    - Immediate join, no approval required.
    - A student can belong to at most ONE active group per workspace.
    - Strictly blocks joining if group already has 5 active members.
    """
    code = join_in.code.strip().upper()
    query = db.query(Group).filter(Group.code == code, Group.is_deleted == False)
    if join_in.workspace_id and join_in.workspace_id.strip():
        query = query.filter(Group.workspace_id == join_in.workspace_id.strip())
        group = query.with_for_update().first()
    else:
        candidates = query.with_for_update().all()
        if len(candidates) > 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Multiple workspaces contain a group with this code. Please select the target workspace first."
            )
        group = candidates[0] if candidates else None

    if not group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid Group Code. No active group found matching this code."
        )

    ws = db.query(Workspace).filter(Workspace.id == group.workspace_id).first()
    if ws and ws.is_archived:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This workspace is archived and cannot accept group joins."
        )

    # Ensure active WorkspaceMembership for this group's workspace
    wm = (
        db.query(WorkspaceMembership)
        .filter(
            WorkspaceMembership.workspace_id == group.workspace_id,
            WorkspaceMembership.user_id == current_student.id,
        )
        .first()
    )
    if wm:
        if wm.status in ("SUSPENDED", "REMOVED"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your membership in this workspace has been suspended or removed."
            )
        if wm.status in ("INVITED", "LEFT"):
            wm.status = "ACTIVE"
            wm.revoked_at = None
            db.flush()
    else:
        wm = WorkspaceMembership(
            workspace_id=group.workspace_id,
            user_id=current_student.id,
            role="STUDENT",
            status="ACTIVE",
        )
        db.add(wm)
        db.flush()

    # Check per-workspace single active group constraint
    active_group = get_user_workspace_group(db, current_student.id, group.workspace_id)
    if active_group:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"You are already a member of '{active_group.name}' in this workspace. You must leave it before joining another group."
        )

    # Check maximum active member limit while holding row lock
    member_count = (
        db.query(GroupMembership)
        .filter(
            GroupMembership.workspace_id == group.workspace_id,
            GroupMembership.group_id == group.id,
            GroupMembership.status == "ACTIVE",
        )
        .count()
    )
    if member_count >= 5:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Group '{group.name}' has reached its maximum capacity of 5 members."
        )

    membership = GroupMembership(
        workspace_id=group.workspace_id,
        group_id=group.id,
        user_id=current_student.id,
        status="ACTIVE",
    )
    db.add(membership)
    db.flush()

    client_ip = get_real_client_ip(request)
    log_audit(
        db=db,
        actor_id=current_student.id,
        action_type="MEMBER_JOINED",
        entity_type="GROUP",
        entity_id=group.id,
        workspace_id=group.workspace_id,
        new_value={"user_id": current_student.id, "email": current_student.email, "workspace_id": group.workspace_id},
        ip_address=client_ip
    )

    db.commit()
    db.refresh(group)
    invalidate_group(group.id)
    invalidate_user(current_student.id)
    invalidate_workspace(group.workspace_id)
    cache.invalidate_prefix("ws:list:")

    return build_group_response(group, db)

@router.patch("/{group_id}/code", response_model=GroupResponse)
def change_group_code(
    group_id: int,
    code_in: GroupCodeUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student)
):
    """
    Any current group member can change the group code.
    The old code stops working immediately.
    """
    if not is_user_group_member(db, current_student.id, group_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Group not found or access denied."
        )

    group = db.query(Group).filter(Group.id == group_id, Group.is_deleted == False).first()
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found.")

    old_code = group.code
    if code_in.code and code_in.code.strip():
        new_code = code_in.code.strip().upper()
        existing = (
            db.query(Group)
            .filter(
                Group.workspace_id == group.workspace_id,
                Group.code == new_code,
                Group.id != group.id,
            )
            .first()
        )
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Group code '{new_code}' is already in use by another group in this workspace."
            )
    else:
        new_code = generate_unique_alphanumeric_code(db, workspace_id=group.workspace_id)

    group.code = new_code
    db.flush()

    client_ip = get_real_client_ip(request)
    log_audit(
        db=db,
        actor_id=current_student.id,
        action_type="GROUP_CODE_CHANGED",
        entity_type="GROUP",
        entity_id=group.id,
        workspace_id=group.workspace_id,
        old_value={"code": old_code},
        new_value={"code": new_code},
        ip_address=client_ip
    )

    db.commit()
    db.refresh(group)
    invalidate_group(group.id)
    invalidate_user(current_student.id)

    return build_group_response(group, db)

@router.post("/{group_id}/leave", response_model=GroupMessageResponse)
def leave_group(
    group_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student)
):
    """
    Voluntarily leave a group.
    - Retains membership record with status='INACTIVE' and left_at timestamp for auditability.
    - If the last active member leaves, the group is soft-deleted (is_deleted=True).
    """
    membership = (
        db.query(GroupMembership)
        .filter(
            GroupMembership.group_id == group_id,
            GroupMembership.user_id == current_student.id,
            GroupMembership.status == "ACTIVE",
        )
        .first()
    )
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You are not a member of this group."
        )

    group = db.query(Group).filter(Group.id == group_id).first()
    group_name = group.name if group else f"Group #{group_id}"
    ws_id = group.workspace_id if group else membership.workspace_id

    membership.status = "INACTIVE"
    membership.left_at = datetime.now(timezone.utc)
    db.flush()

    # Check remaining active members
    remaining_count = (
        db.query(GroupMembership)
        .filter(
            GroupMembership.group_id == group_id,
            GroupMembership.status == "ACTIVE",
        )
        .count()
    )
    client_ip = get_real_client_ip(request)

    if remaining_count == 0:
        if group:
            group.is_deleted = True
        log_audit(
            db=db,
            actor_id=current_student.id,
            action_type="GROUP_DISSOLVED",
            entity_type="GROUP",
            entity_id=group_id,
            workspace_id=ws_id,
            new_value={"reason": "Last member left group"},
            ip_address=client_ip
        )
        msg = f"You have left '{group_name}'. As the last member, the group has been dissolved."
    else:
        log_audit(
            db=db,
            actor_id=current_student.id,
            action_type="MEMBER_LEFT",
            entity_type="GROUP",
            entity_id=group_id,
            workspace_id=ws_id,
            new_value={"user_id": current_student.id, "remaining_members": remaining_count},
            ip_address=client_ip
        )
        msg = f"You have successfully left the group '{group_name}'."

    db.commit()
    invalidate_group(group_id)
    invalidate_user(current_student.id)
    cache.invalidate_prefix("ws:")
    return GroupMessageResponse(message=msg)

@router.post("/{group_id}/enroll", response_model=GroupMessageResponse)
def enroll_group_in_workspace(
    group_id: int,
    enroll_in: GroupEnrollRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student)
):
    """
    Confirms/activates group enrollment into its owning workspace.
    - Groups are workspace-scoped; enrolling a group into a different workspace is rejected.
    - Requires group to have at least 2 active members.
    - Workspace must be open and not archived.
    """
    if not is_user_group_member(db, current_student.id, group_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Group not found or access denied."
        )

    group = db.query(Group).filter(Group.id == group_id, Group.is_deleted == False).first()
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found.")

    ws_id = enroll_in.workspace_id.strip()
    if group.workspace_id != ws_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Group '{group.name}' belongs to workspace '{group.workspace_id}' and cannot be enrolled in '{ws_id}'."
        )

    member_count = (
        db.query(GroupMembership)
        .filter(
            GroupMembership.workspace_id == group.workspace_id,
            GroupMembership.group_id == group.id,
            GroupMembership.status == "ACTIVE",
        )
        .count()
    )
    if member_count < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A group must have at least 2 members before it can enroll in a workspace."
        )

    workspace = db.query(Workspace).filter(Workspace.id == ws_id).first()
    if not workspace:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workspace with ID '{ws_id}' not found. Please verify the Workspace ID."
        )

    if workspace.is_archived:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This workspace is archived and no longer accepting enrollments."
        )

    if not workspace.is_open:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Enrollment for this workspace is currently closed."
        )

    # Ensure all active group members have ACTIVE workspace memberships
    active_member_ids = [
        row[0]
        for row in db.query(GroupMembership.user_id)
        .filter(
            GroupMembership.workspace_id == workspace.id,
            GroupMembership.group_id == group.id,
            GroupMembership.status == "ACTIVE",
        )
        .all()
    ]
    for uid in active_member_ids:
        wm = (
            db.query(WorkspaceMembership)
            .filter(WorkspaceMembership.workspace_id == workspace.id, WorkspaceMembership.user_id == uid)
            .first()
        )
        if not wm:
            db.add(WorkspaceMembership(workspace_id=workspace.id, user_id=uid, role="STUDENT", status="ACTIVE"))

    # Check existing enrollment
    existing_enrollment = (
        db.query(WorkspaceGroup)
        .filter(WorkspaceGroup.workspace_id == workspace.id, WorkspaceGroup.group_id == group.id)
        .first()
    )
    if existing_enrollment:
        db.commit()
        return GroupMessageResponse(
            message=f"Group '{group.name}' is active in workspace '{workspace.name}' ({workspace.id}).",
            group=build_group_response(group, db)
        )

    enrollment = WorkspaceGroup(
        workspace_id=workspace.id,
        group_id=group.id,
        enrolled_by=current_student.id
    )
    db.add(enrollment)
    db.flush()

    client_ip = get_real_client_ip(request)
    log_audit(
        db=db,
        actor_id=current_student.id,
        action_type="WORKSPACE_ENROLLED",
        entity_type="WORKSPACE",
        entity_id=None,
        workspace_id=workspace.id,
        new_value={"workspace_id": workspace.id, "group_id": group.id},
        ip_address=client_ip
    )

    db.commit()
    invalidate_group(group_id)
    invalidate_workspace(workspace.id)
    invalidate_user(current_student.id)
    cache.invalidate_prefix("ws:list:")

    return GroupMessageResponse(
        message=f"Group '{group.name}' successfully enrolled in workspace '{workspace.name}' ({workspace.id}).",
        group=build_group_response(group, db)
    )


# --- DEDICATED STAFF GROUPS OVERSIGHT ENDPOINTS ---

@router.get("/staff/oversight", response_model=OffsetPaginatedResponse[StaffGroupOversightItem])
def list_staff_groups_oversight(
    workspace_id: Optional[str] = Query(None, description="Optional workspace filter"),
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff oversight endpoint for groups.
    Lists all distinct groups enrolled in workspaces managed by the current staff member.
    Includes group metadata, member rosters with roll numbers, connected project info,
    submission status, review verdicts, and results publication state.
    Eliminates N+1 queries.
    """
    # 1. Determine authorized workspaces for staff
    staff_entries = db.query(WorkspaceStaff).filter(WorkspaceStaff.user_id == current_staff.id).all()
    ws_ids = {s.workspace_id for s in staff_entries}
    owned = db.query(Workspace).filter(Workspace.owner_id == current_staff.id).all()
    for o in owned:
        ws_ids.add(o.id)

    if not ws_ids:
        return OffsetPaginatedResponse(items=[], **build_offset_meta(0, limit, offset))

    if workspace_id:
        if workspace_id not in ws_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found or access denied."
            )
        target_ws_ids = [workspace_id]
    else:
        target_ws_ids = list(ws_ids)

    base_enr_q = (
        db.query(WorkspaceGroup)
        .join(Group, WorkspaceGroup.group_id == Group.id)
        .filter(WorkspaceGroup.workspace_id.in_(target_ws_ids), Group.is_deleted == False)
    )
    total = base_enr_q.count()

    # 2. Fetch paginated enrollments with eager loading and unique tiebreaker
    enrollments = (
        base_enr_q
        .options(
            joinedload(WorkspaceGroup.workspace),
            joinedload(WorkspaceGroup.group).joinedload(Group.creator),
            joinedload(WorkspaceGroup.group).joinedload(Group.memberships).joinedload(GroupMembership.user),
        )
        .order_by(WorkspaceGroup.enrolled_at.asc(), WorkspaceGroup.id.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    group_ids = [enr.group_id for enr in enrollments if enr.group and not enr.group.is_deleted]

    # 3. Pre-fetch associated projects & batched progress (zero N+1)
    projects = (
        db.query(Project)
        .options(
            joinedload(Project.github_link),
            joinedload(Project.submissions).joinedload(Submission.round),
            joinedload(Project.submissions).joinedload(Submission.versions).joinedload(SubmissionVersion.review).joinedload(Review.reviewer),
            joinedload(Project.submissions).joinedload(Submission.versions).joinedload(SubmissionVersion.review).joinedload(Review.result_entries),
        )
        .filter(Project.workspace_id.in_(target_ws_ids), Project.group_id.in_(group_ids))
        .all()
    ) if group_ids else []
    project_by_ws_group = {(p.workspace_id, p.group_id): p for p in projects}
    progress_by_proj = calculate_projects_progress_batch(db, projects)

    result = []
    for enr in enrollments:
        group = enr.group
        ws = enr.workspace
        if not group or group.is_deleted or not ws:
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

        proj = project_by_ws_group.get((ws.id, group.id))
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
                    scores_cnt = len(rev.result_entries) if (rev and rev.result_entries) else 0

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
                        "scores_count": scores_cnt,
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

        result.append(
            StaffGroupOversightItem(
                id=group.id,
                name=group.name,
                code=group.code,
                group_id=group.id,
                group_name=group.name,
                group_code=group.code,
                created_at=group.created_at,
                created_by=group.created_by,
                creator_name=group.creator.full_name if group.creator else None,
                workspace_id=ws.id,
                workspace_name=ws.name,
                enrolled_at=enr.enrolled_at,
                member_count=len(members_data),
                members=members_data,
                has_project=proj is not None,
                project=project_overview,
                latest_submission=latest_sub_dict,
                submissions=submissions_data,
                review_status=review_status,
                results_status=results_status,
            )
        )

    return OffsetPaginatedResponse(items=result, **build_offset_meta(total, limit, offset))


@router.get("/{group_id}/oversight", response_model=StaffGroupOversightItem)
def get_staff_group_oversight_detail(
    group_id: int,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Dedicated detail view for staff to inspect a group:
    Includes group metadata, member roster with roll numbers, connected project details,
    all review round submissions, evaluations, and publication status.
    """
    group = (
        db.query(Group)
        .options(
            joinedload(Group.creator),
            joinedload(Group.memberships).joinedload(GroupMembership.user),
            joinedload(Group.enrolled_workspaces).joinedload(WorkspaceGroup.workspace),
        )
        .filter(Group.id == group_id, Group.is_deleted == False)
        .first()
    )
    if not group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Group not found."
        )

    # Check staff authorization across workspaces in which group is enrolled
    staff_entries = db.query(WorkspaceStaff).filter(WorkspaceStaff.user_id == current_staff.id).all()
    authorized_ws_ids = {s.workspace_id for s in staff_entries}
    owned = db.query(Workspace).filter(Workspace.owner_id == current_staff.id).all()
    for o in owned:
        authorized_ws_ids.add(o.id)

    enrolled_ws = [ew.workspace for ew in group.enrolled_workspaces if ew.workspace and ew.workspace.id in authorized_ws_ids]
    if not enrolled_ws:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Group not found or access denied in managed workspaces."
        )

    primary_ws = enrolled_ws[0]

    # Pre-fetch project
    proj = (
        db.query(Project)
        .options(
            joinedload(Project.github_link),
            joinedload(Project.submissions).joinedload(Submission.round),
            joinedload(Project.submissions).joinedload(Submission.versions).joinedload(SubmissionVersion.review).joinedload(Review.reviewer),
            joinedload(Project.submissions).joinedload(Submission.versions).joinedload(SubmissionVersion.review).joinedload(Review.result_entries),
        )
        .filter(Project.group_id == group.id, Project.workspace_id == primary_ws.id)
        .first()
    )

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

    submissions_data = []
    latest_sub_dict = None
    review_status = "NO_PROJECT"
    results_status = "PENDING"
    prog_pct = 0.0

    if proj:
        prog_pct = calculate_project_progress(db, proj.id)
        all_versions = []
        for sub in (proj.submissions or []):
            round_obj = sub.round
            for ver in (sub.versions or []):
                rev = ver.review
                is_rel = any(re.is_released for re in rev.result_entries) if (rev and rev.result_entries) else False
                has_scores = bool(rev and rev.result_entries)
                scores_cnt = len(rev.result_entries) if (rev and rev.result_entries) else 0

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
                    "scores_count": scores_cnt,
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

    # Find enrollment timestamp
    enr = next((ew for ew in group.enrolled_workspaces if ew.workspace_id == primary_ws.id), None)
    enrolled_at = enr.enrolled_at if enr else None

    return StaffGroupOversightItem(
        id=group.id,
        name=group.name,
        code=group.code,
        group_id=group.id,
        group_name=group.name,
        group_code=group.code,
        created_at=group.created_at,
        created_by=group.created_by,
        creator_name=group.creator.full_name if group.creator else None,
        workspace_id=primary_ws.id,
        workspace_name=primary_ws.name,
        enrolled_at=enrolled_at,
        member_count=len(members_data),
        members=members_data,
        has_project=proj is not None,
        project=project_overview,
        latest_submission=latest_sub_dict,
        submissions=submissions_data,
        review_status=review_status,
        results_status=results_status,
    )


# ---------------------------------------------------------------------------
# Per-Group Announcements & Faculty-Student Group Messaging
# ---------------------------------------------------------------------------

def _require_group_channel_access(db: Session, current_user: User, group_id: int) -> Tuple[Group, bool]:
    """
    Verifies that the user is authorized to read/post in this group's private channel.
    Returns (group, is_faculty).
    - Superadmin / assigned workspace staff for any workspace the group is enrolled in -> is_faculty=True
    - Active student member of this specific group -> is_faculty=False
    - Non-members and unaffiliated staff -> 403 Forbidden
    """
    group = db.query(Group).filter(Group.id == group_id, Group.is_deleted == False).first()
    if not group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Group not found.",
        )

    role_lower = (current_user.role or "").lower()
    if role_lower == "superadmin":
        return group, True

    if role_lower in ("staff", "teacher"):
        if group.workspace_id and is_workspace_staff(db, current_user.id, group.workspace_id):
            return group, True
        enrolled_ws_ids = [
            row[0]
            for row in db.query(WorkspaceGroup.workspace_id)
            .filter(WorkspaceGroup.group_id == group_id)
            .all()
        ]
        if any(is_workspace_staff(db, current_user.id, ws_id) for ws_id in enrolled_ws_ids):
            return group, True
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have faculty access to this group.",
        )

    if is_user_group_member(db, current_user.id, group_id, workspace_id=group.workspace_id):
        return group, False

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Only members of this group or its faculty can access group announcements and messages.",
    )


def _serialize_group_announcement(item: GroupAnnouncement) -> GroupAnnouncementResponse:
    return GroupAnnouncementResponse(
        id=item.id,
        group_id=item.group_id,
        author_id=item.author_id,
        author_name=item.author.full_name if item.author else f"User #{item.author_id}",
        author_role=item.author.role if item.author else "student",
        message_type=item.message_type,
        title=item.title,
        content=item.content,
        created_at=item.created_at,
    )


@router.get("/{group_id}/announcements", response_model=CursorPaginatedResponse[GroupAnnouncementResponse])
def list_group_announcements(
    group_id: int,
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: Optional[str] = Query(None, description="Keyset pagination cursor"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    List faculty announcements and student-faculty messages for a specific group (keyset paginated).
    Strictly scoped to members of that group and its subjected faculty.
    """
    _require_group_channel_access(db, current_user, group_id)
    q = (
        db.query(GroupAnnouncement)
        .options(joinedload(GroupAnnouncement.author))
        .filter(GroupAnnouncement.group_id == group_id)
    )
    if cursor is not None:
        try:
            c_ts, c_id = decode_cursor(cursor)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        if c_ts is not None:
            q = q.filter(
                or_(
                    GroupAnnouncement.created_at < c_ts,
                    and_(GroupAnnouncement.created_at == c_ts, GroupAnnouncement.id < c_id),
                )
            )
        else:
            q = q.filter(GroupAnnouncement.id < c_id)
    rows = q.order_by(GroupAnnouncement.created_at.desc(), GroupAnnouncement.id.desc()).limit(limit + 1).all()
    has_more = len(rows) > limit
    items = rows[:limit]
    next_cursor = encode_cursor(items[-1].created_at, items[-1].id) if (has_more and items) else None
    return CursorPaginatedResponse(
        items=[_serialize_group_announcement(item) for item in items],
        next_cursor=next_cursor,
        has_more=has_more,
        limit=limit,
    )


@router.post(
    "/{group_id}/announcements",
    response_model=GroupAnnouncementResponse,
    status_code=status.HTTP_201_CREATED,
)
def post_group_announcement(
    group_id: int,
    payload: GroupAnnouncementCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Post an announcement (faculty only) or message (group student members & faculty)
    to a specific group's private channel.
    """
    group, is_faculty = _require_group_channel_access(db, current_user, group_id)

    if payload.message_type == "ANNOUNCEMENT" and not is_faculty:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only faculty can send announcements. Students can send messages to faculty.",
        )

    effective_type = payload.message_type if is_faculty else "MESSAGE"
    effective_title = payload.title if (is_faculty and effective_type == "ANNOUNCEMENT") else None

    entry = GroupAnnouncement(
        group_id=group.id,
        author_id=current_user.id,
        message_type=effective_type,
        title=effective_title,
        content=payload.content,
    )
    db.add(entry)
    db.flush()

    client_ip = request.client.host if request.client else None
    log_audit(
        db=db,
        actor_id=current_user.id,
        action_type="GROUP_ANNOUNCEMENT_POSTED" if effective_type == "ANNOUNCEMENT" else "GROUP_MESSAGE_POSTED",
        entity_type="GROUP",
        entity_id=group.id,
        new_value={
            "group_name": group.name,
            "message_type": effective_type,
            "title": effective_title,
        },
        ip_address=client_ip,
    )

    db.commit()
    db.refresh(entry)
    return _serialize_group_announcement(entry)
