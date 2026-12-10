import re
from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Request, Query
import httpx
from sqlalchemy.orm import Session, joinedload, selectinload
from app.api.deps import get_db, get_current_user, get_current_student, get_current_staff
from app.models.user import User
from app.models.project import Project, ProjectUpdate, UpdateComment
from app.models.group import Group, GroupMembership
from app.models.workspace import Workspace, WorkspaceStaff
from app.models.github import GithubLink, GithubCommit
from app.models.review import ReviewRound, Submission, SubmissionVersion, Review, ResultEntry
from app.schemas.project import (
    ProjectCreate,
    ProjectResponse,
    ProjectMemberInfo,
    ProjectUpdateCreate,
    ProjectUpdateResponse,
    UpdateCommentCreate,
    UpdateCommentResponse,
    ProjectMilestoneStatusUpdate,
    ProjectThreadResponse,
    ProjectProgressResponse,
    ProjectProgressUpdate,
    ProjectResearchFlagUpdate,
    VALID_RESEARCH_FLAGS,
    ProjectReviewsResponse,
    ProjectReviewItem,
    StaffProjectOversightItem,
    StaffProjectDetailResponse,
    StaffProjectSubmissionItem,
    StaffProjectResultItem,
    ApprovedRoundInfo,
)
from app.schemas.github import (
    GithubLinkCreate,
    GithubLinkResponse,
    GithubCommitResponse,
)
from app.core.permissions import (
    can_access_project,
    can_create_project,
    is_user_group_member,
    can_access_workspace,
    is_workspace_staff,
)
from app.services.audit_service import log_audit
from app.core.cache import (
    cache,
    key_project_detail,
    key_project_updates,
    key_project_github,
    key_project_progress,
    key_project_reviews,
    invalidate_project,
    invalidate_workspace,
    invalidate_group,
)

router = APIRouter()

from app.services.project_service import calculate_project_progress, get_project_progress_details

def build_project_response(project: Project, db: Session) -> ProjectResponse:
    """Builds a ProjectResponse with derived group members list and progress percentage."""
    memberships = (
        db.query(GroupMembership)
        .options(joinedload(GroupMembership.user))
        .filter(GroupMembership.group_id == project.group_id)
        .order_by(GroupMembership.joined_at.asc())
        .all()
    )
    members_list = [
        ProjectMemberInfo(
            id=m.user.id,
            full_name=m.user.full_name,
            email=m.user.email
        )
        for m in memberships if m.user
    ]

    github_url = project.github_link.repo_url if project.github_link else None
    prog_pct = calculate_project_progress(db, project.id)

    return ProjectResponse(
        id=project.id,
        workspace_id=project.workspace_id,
        workspace_name=project.workspace.name if project.workspace else project.workspace_id,
        group_id=project.group_id,
        group_name=project.group.name if project.group else f"Group #{project.group_id}",
        name=project.name,
        description=project.description,
        abstract=project.abstract,
        created_at=project.created_at,
        members=members_list,
        github_repo_url=github_url,
        progress_percentage=prog_pct,
        milestone_status=project.milestone_status or "IN_PROGRESS",
        research_flag=project.research_flag,
        research_flagged_at=project.research_flagged_at,
        research_flagged_by_name=project.research_flagger.full_name if project.research_flagger else None,
    )

@router.post("/", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    project_in: ProjectCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student)
):
    """
    Create a project for the student's group in a specified workspace.
    - Group must have >= 2 members.
    - Group must be actively enrolled in the workspace.
    - A group can only have ONE project per workspace.
    """
    allowed, reason, group = can_create_project(db, current_student.id, project_in.workspace_id.strip())
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=reason or "Project creation disallowed."
        )

    new_project = Project(
        workspace_id=project_in.workspace_id.strip(),
        group_id=group.id,
        name=project_in.name.strip(),
        description=project_in.description.strip() if project_in.description else None,
        abstract=project_in.abstract.strip(),
        created_by=current_student.id
    )
    db.add(new_project)
    db.flush()

    client_ip = request.client.host if request.client else None
    log_audit(
        db=db,
        actor_id=current_student.id,
        action_type="PROJECT_CREATED",
        entity_type="PROJECT",
        entity_id=new_project.id,
        workspace_id=new_project.workspace_id,
        new_value={"name": new_project.name, "workspace_id": new_project.workspace_id, "group_id": new_project.group_id},
        ip_address=client_ip
    )

    db.commit()
    db.refresh(new_project)
    invalidate_workspace(new_project.workspace_id)
    invalidate_group(group.id)
    cache.invalidate_prefix("ws:list:")

    return build_project_response(new_project, db)

@router.get("/staff/oversight", response_model=List[StaffProjectOversightItem])
def list_staff_projects_oversight(
    workspace_id: Optional[str] = Query(None),
    research_flag: Optional[str] = Query(
        None,
        description="Filter by research flag: CONFERENCE_PAPER, JOURNAL_PAPER, PATENT, ANY_RESEARCH, or UNFLAGGED",
    ),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff lists all projects across all authorized workspaces (or filtered by workspace_id
    and/or research_flag) with detailed oversight metrics: group info, members, submissions count,
    latest submission status, grading status, results publication status, and research classification.
    """
    ws_staff = db.query(WorkspaceStaff.workspace_id).filter(WorkspaceStaff.user_id == current_staff.id).all()
    owned_ws = db.query(Workspace.id).filter(Workspace.owner_id == current_staff.id).all()
    accessible_ids = list(set([r[0] for r in ws_staff] + [r[0] for r in owned_ws]))

    if workspace_id:
        if workspace_id not in accessible_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have staff access to this workspace."
            )
        target_ws_ids = [workspace_id]
    else:
        target_ws_ids = accessible_ids

    if not target_ws_ids:
        return []

    query = (
        db.query(Project)
        .options(
            joinedload(Project.workspace),
            joinedload(Project.group)
            .joinedload(Group.memberships)
            .joinedload(GroupMembership.user),
            joinedload(Project.github_link),
            joinedload(Project.research_flagger),
            joinedload(Project.submissions).joinedload(Submission.round),
            joinedload(Project.submissions).joinedload(Submission.versions).joinedload(SubmissionVersion.review).joinedload(Review.result_entries),
        )
        .filter(Project.workspace_id.in_(target_ws_ids))
    )

    if research_flag is not None and research_flag.strip():
        normalized_flag = research_flag.strip().upper()
        if normalized_flag in ("ANY_RESEARCH", "RESEARCH"):
            query = query.filter(Project.research_flag.isnot(None))
        elif normalized_flag in ("UNFLAGGED", "NONE"):
            query = query.filter(Project.research_flag.is_(None))
        elif normalized_flag in VALID_RESEARCH_FLAGS:
            query = query.filter(Project.research_flag == normalized_flag)
        else:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Invalid research_flag filter. Must be CONFERENCE_PAPER, JOURNAL_PAPER, PATENT, ANY_RESEARCH, or UNFLAGGED.",
            )

    projects = query.order_by(Project.created_at.desc()).all()

    items = []
    for proj in projects:
        group = proj.group
        members_data = []
        if group:
            members_data = [
                ProjectMemberInfo(
                    id=m.user.id,
                    full_name=m.user.full_name,
                    email=m.user.email,
                )
                for m in group.memberships
                if m.user
            ]

        prog_pct = calculate_project_progress(db, proj.id)
        github_url = proj.github_link.repo_url if proj.github_link else None

        sub_count = 0
        latest_ver_num = None
        latest_round_title = None
        latest_sub_status = None
        any_released = False
        any_graded = False

        all_vers = []
        for sub in (proj.submissions or []):
            round_obj = sub.round
            for ver in (sub.versions or []):
                sub_count += 1
                rev = ver.review
                is_rel = any(re.is_released for re in rev.result_entries) if (rev and rev.result_entries) else False
                has_sc = bool(rev and rev.result_entries)
                if is_rel:
                    any_released = True
                if has_sc:
                    any_graded = True
                all_vers.append((ver.submitted_at or ver.created_at, ver.version_number, round_obj.title if round_obj else f"Round #{sub.round_id}", ver.status))

        if all_vers:
            all_vers.sort(key=lambda x: x[0], reverse=True)
            latest_ver_num = all_vers[0][1]
            latest_round_title = all_vers[0][2]
            latest_sub_status = all_vers[0][3]

        grading_status = latest_sub_status or ("PENDING" if sub_count > 0 else "NOT_SUBMITTED")
        results_status = "PUBLISHED" if any_released else ("DRAFT" if any_graded else "PENDING")

        items.append(
            StaffProjectOversightItem(
                project_id=proj.id,
                name=proj.name,
                description=proj.description,
                abstract=proj.abstract,
                created_at=proj.created_at,
                progress_percentage=prog_pct,
                github_repo_url=github_url,
                workspace_id=proj.workspace_id,
                workspace_name=proj.workspace.name if proj.workspace else proj.workspace_id,
                group_id=proj.group_id,
                group_name=group.name if group else None,
                group_code=group.code if group else None,
                members=members_data,
                submission_count=sub_count,
                latest_round_title=latest_round_title,
                latest_version_number=latest_ver_num,
                latest_submission_status=latest_sub_status,
                grading_status=grading_status,
                results_status=results_status,
                research_flag=proj.research_flag,
                research_flagged_at=proj.research_flagged_at,
                research_flagged_by_name=proj.research_flagger.full_name if proj.research_flagger else None,
            )
        )

    return items

@router.get("/{project_id}", response_model=ProjectResponse)
def get_project_details(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Get project details.
    Access is strictly derived from current group membership.
    If a student left the group, 404 is returned immediately.
    """
    project = (
        db.query(Project)
        .options(
            joinedload(Project.workspace),
            joinedload(Project.group),
            joinedload(Project.github_link),
        )
        .filter(Project.id == project_id)
        .first()
    )
    if not project or not can_access_project(db, current_user.id, project):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found or access denied."
        )

    c_key = key_project_detail(project_id)
    cached = cache.get(c_key)
    if cached is not None:
        return ProjectResponse(**cached)

    res = build_project_response(project, db)
    cache.set(c_key, res.model_dump(), ttl=120, tags=[f"project:{project_id}", f"workspace:{project.workspace_id}"])
    return res

MILESTONE_STATUS_LABELS = {
    "BLOCKED": "Blocked",
    "IN_PROGRESS": "In Progress",
    "READY_FOR_REVIEW": "Ready for Review",
}


def _require_project_thread_participant(db: Session, current_user: User, project_id: int) -> Project:
    """
    Strictly authorizes ONLY current team members and assigned workspace staff for project threads.
    Administrators, other students, other teams, and unassigned staff receive 403 Forbidden.
    """
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )

    role = (current_user.role or "").lower()
    if role == "student":
        allowed = is_user_group_member(db, current_user.id, project.group_id)
    elif role in ("staff", "teacher"):
        allowed = is_workspace_staff(db, current_user.id, project.workspace_id)
    else:
        allowed = False

    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: only team members and assigned workspace staff can access project threads.",
        )
    return project


def _serialize_project_update(u: ProjectUpdate) -> ProjectUpdateResponse:
    sorted_comments = sorted(u.comments or [], key=lambda c: (c.created_at, c.id))
    comment_responses = [
        UpdateCommentResponse(
            id=c.id,
            update_id=c.update_id,
            author_id=c.author_id,
            author_name=c.author.full_name if c.author else "Unknown",
            author_role=(c.author.role if c.author else "student").lower(),
            content=c.content,
            created_at=c.created_at,
        )
        for c in sorted_comments
    ]
    return ProjectUpdateResponse(
        id=u.id,
        project_id=u.project_id,
        author_id=u.author_id,
        author_name=u.author.full_name if u.author else "Unknown",
        author_role=(u.author.role if u.author else "student").lower(),
        content=u.content,
        link=u.link,
        entry_type=u.entry_type or "UPDATE",
        status_from=u.status_from,
        status_to=u.status_to,
        created_at=u.created_at,
        comments=comment_responses,
    )


@router.get("/{project_id}/updates", response_model=List[ProjectUpdateResponse])
def list_project_updates(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    List all informal updates and comments for a project.
    Accessible to current project members and workspace staff.
    """
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project or not can_access_project(db, current_user.id, project):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found or access denied."
        )

    c_key = key_project_updates(project_id)
    cached = cache.get(c_key)
    if cached is not None:
        return [ProjectUpdateResponse(**x) for x in cached]

    updates = (
        db.query(ProjectUpdate)
        .options(
            joinedload(ProjectUpdate.author),
            selectinload(ProjectUpdate.comments).joinedload(UpdateComment.author),
        )
        .filter(ProjectUpdate.project_id == project.id)
        .order_by(ProjectUpdate.created_at.desc(), ProjectUpdate.id.desc())
        .all()
    )

    results = [_serialize_project_update(u) for u in updates]
    cache.set(c_key, [r.model_dump() for r in results], ttl=120, tags=[f"project:{project_id}:updates", f"project:{project_id}"])
    return results


@router.get("/{project_id}/thread", response_model=ProjectThreadResponse)
def get_project_feedback_thread(
    project_id: int,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Paginated mentor-student project feedback thread in chronological order (oldest -> newest).
    `offset=0` returns the latest `limit` entries in chronological order; increasing `offset`
    loads earlier history for "Load earlier" pagination.
    """
    project = _require_project_thread_participant(db, current_user, project_id)

    total = db.query(ProjectUpdate).filter(ProjectUpdate.project_id == project.id).count()
    page_desc = (
        db.query(ProjectUpdate)
        .options(
            joinedload(ProjectUpdate.author),
            selectinload(ProjectUpdate.comments).joinedload(UpdateComment.author),
        )
        .filter(ProjectUpdate.project_id == project.id)
        .order_by(ProjectUpdate.created_at.desc(), ProjectUpdate.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    page_chronological = list(reversed(page_desc))
    items = [_serialize_project_update(u) for u in page_chronological]
    has_more = (offset + len(page_desc)) < total

    return ProjectThreadResponse(
        project_id=project.id,
        milestone_status=project.milestone_status or "IN_PROGRESS",
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=has_more,
    )


@router.post("/{project_id}/updates", response_model=ProjectUpdateResponse, status_code=status.HTTP_201_CREATED)
def post_project_update(
    project_id: int,
    update_in: ProjectUpdateCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Post a project update or discussion entry in the project feedback thread.
    Allowed for current team members and assigned workspace staff.
    """
    project = _require_project_thread_participant(db, current_user, project_id)

    new_update = ProjectUpdate(
        project_id=project.id,
        author_id=current_user.id,
        content=update_in.content,
        link=update_in.link,
        entry_type="UPDATE",
    )
    db.add(new_update)
    db.flush()

    client_ip = request.client.host if request.client else None
    log_audit(
        db=db,
        actor_id=current_user.id,
        action_type="UPDATE_POSTED",
        entity_type="PROJECT_UPDATE",
        entity_id=new_update.id,
        workspace_id=project.workspace_id,
        new_value={"project_id": project.id, "content_snippet": new_update.content[:50]},
        ip_address=client_ip
    )

    db.commit()
    db.refresh(new_update)
    cache.invalidate_tag(f"project:{project_id}:updates")

    return ProjectUpdateResponse(
        id=new_update.id,
        project_id=new_update.project_id,
        author_id=new_update.author_id,
        author_name=current_user.full_name,
        author_role=(current_user.role or "student").lower(),
        content=new_update.content,
        link=new_update.link,
        entry_type=new_update.entry_type,
        status_from=None,
        status_to=None,
        created_at=new_update.created_at,
        comments=[]
    )


@router.post("/{project_id}/updates/{update_id}/comments", response_model=UpdateCommentResponse, status_code=status.HTTP_201_CREATED)
def post_update_comment(
    project_id: int,
    update_id: int,
    comment_in: UpdateCommentCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Post a reply comment on a project update.
    Allowed strictly for current group members and assigned workspace staff.
    """
    project = _require_project_thread_participant(db, current_user, project_id)

    update_obj = db.query(ProjectUpdate).filter(ProjectUpdate.id == update_id, ProjectUpdate.project_id == project.id).first()
    if not update_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Update not found."
        )

    comment = UpdateComment(
        update_id=update_obj.id,
        author_id=current_user.id,
        content=comment_in.content
    )
    db.add(comment)
    db.flush()

    client_ip = request.client.host if request.client else None
    log_audit(
        db=db,
        actor_id=current_user.id,
        action_type="COMMENT_POSTED",
        entity_type="UPDATE_COMMENT",
        entity_id=comment.id,
        workspace_id=project.workspace_id,
        new_value={"update_id": update_obj.id, "project_id": project.id},
        ip_address=client_ip
    )

    db.commit()
    db.refresh(comment)
    cache.invalidate_tag(f"project:{project_id}:updates")

    return UpdateCommentResponse(
        id=comment.id,
        update_id=comment.update_id,
        author_id=comment.author_id,
        author_name=current_user.full_name,
        author_role=(current_user.role or "student").lower(),
        content=comment.content,
        created_at=comment.created_at
    )


@router.patch("/{project_id}/milestone-status")
def update_project_milestone_status(
    project_id: int,
    payload: ProjectMilestoneStatusUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Updates the lightweight project milestone status (BLOCKED, IN_PROGRESS, READY_FOR_REVIEW).
    Both current team members and assigned workspace staff may update status.
    Records an immutable STATUS_CHANGE event in the project feedback thread history.
    """
    project = _require_project_thread_participant(db, current_user, project_id)

    old_status = project.milestone_status or "IN_PROGRESS"
    new_status = payload.milestone_status

    if old_status == new_status and not payload.note:
        return {
            "project_id": project.id,
            "milestone_status": new_status,
            "event": None,
        }

    old_label = MILESTONE_STATUS_LABELS.get(old_status, old_status)
    new_label = MILESTONE_STATUS_LABELS.get(new_status, new_status)
    event_text = f"Status changed from {old_label} to {new_label}"
    if payload.note:
        event_text = f"{event_text}: {payload.note}"

    project.milestone_status = new_status
    event_entry = ProjectUpdate(
        project_id=project.id,
        author_id=current_user.id,
        content=event_text,
        entry_type="STATUS_CHANGE",
        status_from=old_status,
        status_to=new_status,
    )
    db.add(event_entry)
    db.flush()

    client_ip = request.client.host if request.client else None
    log_audit(
        db=db,
        actor_id=current_user.id,
        action_type="PROJECT_MILESTONE_STATUS_UPDATED",
        entity_type="PROJECT",
        entity_id=project.id,
        workspace_id=project.workspace_id,
        old_value={"milestone_status": old_status},
        new_value={"milestone_status": new_status, "note": payload.note},
        ip_address=client_ip,
    )

    db.commit()
    db.refresh(event_entry)
    invalidate_project(project.id, project.workspace_id)

    return {
        "project_id": project.id,
        "milestone_status": new_status,
        "event": ProjectUpdateResponse(
            id=event_entry.id,
            project_id=event_entry.project_id,
            author_id=event_entry.author_id,
            author_name=current_user.full_name,
            author_role=(current_user.role or "student").lower(),
            content=event_entry.content,
            link=None,
            entry_type="STATUS_CHANGE",
            status_from=old_status,
            status_to=new_status,
            created_at=event_entry.created_at,
            comments=[],
        ),
    }

from app.services.github_analytics_service import (
    InvalidGithubRepoUrlError,
    parse_and_validate_github_url,
    sync_github_link_commits,
)


def parse_repo_owner_and_name(repo_url: str):
    try:
        owner, repo, _ = parse_and_validate_github_url(repo_url)
        return owner, repo
    except InvalidGithubRepoUrlError:
        return None, None


def sync_github_commits_from_api(link_obj: GithubLink, db: Session, incremental: bool = True) -> None:
    """Fetch commits from GitHub repository via paginated analytics sync service."""
    sync_github_link_commits(link_obj, db, incremental=incremental, raise_on_error=False)


def _to_github_commit_response(c: GithubCommit) -> GithubCommitResponse:
    return GithubCommitResponse(
        commit_sha=c.commit_sha,
        commit_message=c.commit_message,
        author_name=c.author_name,
        github_author_login=c.github_author_login,
        github_author_id=c.github_author_id,
        author_email=c.author_email,
        author_avatar_url=c.author_avatar_url,
        committed_at=c.committed_at,
    )


def _to_github_link_response(link: GithubLink, limit: int = 100) -> GithubLinkResponse:
    commits = [_to_github_commit_response(c) for c in (link.commits or [])[:limit]]
    return GithubLinkResponse(
        id=link.id,
        project_id=link.project_id,
        repo_url=link.repo_url,
        repo_owner=link.repo_owner,
        repo_name=link.repo_name,
        default_branch=link.default_branch,
        sync_status=link.sync_status,
        sync_error=link.sync_error,
        last_synced_at=link.last_synced_at,
        created_at=link.created_at,
        commits=commits,
    )


@router.get("/{project_id}/github", response_model=Optional[GithubLinkResponse])
def get_project_github_info(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """View linked GitHub repository details for a project."""
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project or not can_access_project(db, current_user.id, project):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found or access denied."
        )

    c_key = key_project_github(project_id)
    cached = cache.get(c_key)
    if cached is not None:
        return GithubLinkResponse(**cached) if cached else None

    link = db.query(GithubLink).options(selectinload(GithubLink.commits)).filter(GithubLink.project_id == project.id).first()
    if not link:
        cache.set(c_key, None, ttl=180, tags=[f"project:{project_id}:github", f"project:{project_id}"])
        return None

    # Auto-sync once if commits have never been attempted
    if not link.commits and not link.last_synced_at and (link.sync_status or "NEVER_SYNCED") == "NEVER_SYNCED":
        sync_github_commits_from_api(link, db, incremental=False)
        db.refresh(link)

    res = _to_github_link_response(link)
    cache.set(c_key, res.model_dump(), ttl=180, tags=[f"project:{project_id}:github", f"project:{project_id}"])
    return res

@router.post("/{project_id}/github", response_model=GithubLinkResponse)
def link_project_github_repo(
    project_id: int,
    github_in: GithubLinkCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student)
):
    """
    Link a GitHub repository to the project and sync initial commit history.
    Restricted to current group members.
    """
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project or not is_user_group_member(db, current_student.id, project.group_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found or access denied."
        )

    try:
        owner, repo, canonical_url = parse_and_validate_github_url(github_in.repo_url)
    except InvalidGithubRepoUrlError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )

    existing_link = db.query(GithubLink).filter(GithubLink.project_id == project.id).first()
    repo_changed = False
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
            linked_by=current_student.id,
            sync_status="NEVER_SYNCED",
        )
        db.add(link_obj)

    db.flush()

    client_ip = request.client.host if request.client else None
    log_audit(
        db=db,
        actor_id=current_student.id,
        action_type="GITHUB_LINKED",
        entity_type="PROJECT",
        entity_id=project.id,
        new_value={"repo_url": canonical_url},
        ip_address=client_ip
    )
    db.commit()

    sync_github_commits_from_api(link_obj, db, incremental=False)
    db.refresh(link_obj)
    invalidate_project(project_id, project.workspace_id)

    return _to_github_link_response(link_obj)

@router.post("/{project_id}/github/sync", response_model=GithubLinkResponse)
def sync_project_github_repo(
    project_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Manually sync commits for the linked GitHub repository.
    Allowed for group members and workspace staff.
    """
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project or not can_access_project(db, current_user.id, project):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found or access denied."
        )

    link = db.query(GithubLink).options(selectinload(GithubLink.commits)).filter(GithubLink.project_id == project.id).first()
    if not link:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No GitHub repository linked to this project."
        )

    sync_github_commits_from_api(link, db, incremental=True)
    db.refresh(link)
    invalidate_project(project_id, project.workspace_id)

    return _to_github_link_response(link)

@router.delete("/{project_id}/github", status_code=status.HTTP_200_OK)
def unlink_project_github_repo(
    project_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student)
):
    """
    Disconnect linked GitHub repository from the project.
    Restricted to current group members.
    """
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project or not is_user_group_member(db, current_student.id, project.group_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found or access denied."
        )

    link = db.query(GithubLink).options(selectinload(GithubLink.commits)).filter(GithubLink.project_id == project.id).first()
    if link:
        db.delete(link)
        db.commit()
        invalidate_project(project_id, project.workspace_id)

        client_ip = request.client.host if request.client else None
        log_audit(
            db=db,
            actor_id=current_student.id,
            action_type="GITHUB_UNLINKED",
            entity_type="PROJECT",
            entity_id=project.id,
            new_value=None,
            ip_address=client_ip
        )
    return {"message": "GitHub repository disconnected successfully."}

@router.get("/{project_id}/progress", response_model=ProjectProgressResponse)
def get_project_progress_endpoint(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Get dynamically weighted progress and course weight calculation details for a project.
    Accessible to current group members and workspace staff.
    """
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project or not can_access_project(db, current_user.id, project):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found or access denied."
        )

    data = get_project_progress_details(db, project_id)
    return ProjectProgressResponse(**data)


@router.patch("/{project_id}/research-flag", response_model=ProjectResponse)
def update_project_research_flag(
    project_id: int,
    payload: ProjectResearchFlagUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Faculty/Staff research classification endpoint.
    Allows assigned workspace staff or superadmin to flag a project as
    CONFERENCE_PAPER, JOURNAL_PAPER, or PATENT, or clear the flag (null).
    """
    project = (
        db.query(Project)
        .options(
            joinedload(Project.workspace),
            joinedload(Project.group),
            joinedload(Project.github_link),
            joinedload(Project.research_flagger),
        )
        .filter(Project.id == project_id)
        .first()
    )
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )

    if not (is_workspace_staff(db, current_user.id, project.workspace_id) or current_user.role == "SUPERADMIN"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only assigned workspace faculty/staff or superadmin can update project research flags.",
        )

    old_flag = project.research_flag
    new_flag = payload.research_flag

    if new_flag is None:
        project.research_flag = None
        project.research_flagged_at = None
        project.research_flagged_by = None
        action_detail = "Cleared research classification flag"
    else:
        project.research_flag = new_flag
        project.research_flagged_at = datetime.now(timezone.utc)
        project.research_flagged_by = current_user.id
        action_detail = f"Flagged project for research as {new_flag}"

    db.commit()
    db.refresh(project)

    invalidate_project(project_id, project.workspace_id)

    log_audit(
        db=db,
        action_type="project_research_flag_updated",
        entity_type="project",
        actor_id=current_user.id,
        entity_id=project_id,
        workspace_id=project.workspace_id,
        new_value={
            "project_name": project.name,
            "old_research_flag": old_flag,
            "new_research_flag": project.research_flag,
            "summary": action_detail,
        },
    )

    return build_project_response(project, db)

@router.patch("/{project_id}/progress", response_model=ProjectProgressResponse)
def update_project_progress_endpoint(
    project_id: int,
    payload: ProjectProgressUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Staff-controlled progress override.
    Allows assigned workspace staff or superadmin to set project progress or reset to calculated milestone completion.
    """
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found."
        )

    if not (is_workspace_staff(db, current_user.id, project.workspace_id) or current_user.role == "SUPERADMIN"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only assigned workspace staff or superadmin can update project progress."
        )

    old_progress = project.custom_progress
    if payload.reset_to_calculated:
        project.custom_progress = None
        project.progress_updated_at = None
        project.progress_updated_by = None
        action_detail = "Reset project progress to calculated milestone completion"
    else:
        if payload.progress_percentage is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="progress_percentage must be provided when reset_to_calculated is false."
            )
        project.custom_progress = round(float(payload.progress_percentage), 2)
        project.progress_updated_at = datetime.now(timezone.utc)
        project.progress_updated_by = current_user.id
        action_detail = f"Updated project progress to {project.custom_progress}%"

    db.commit()
    db.refresh(project)

    # Invalidate cache
    invalidate_project(project_id, project.workspace_id)

    # Audit log
    log_audit(
        db=db,
        action_type="project_progress_updated",
        entity_type="project",
        actor_id=current_user.id,
        entity_id=project_id,
        workspace_id=project.workspace_id,
        new_value={
            "project_name": project.name,
            "old_custom_progress": old_progress,
            "new_custom_progress": project.custom_progress,
            "reset_to_calculated": payload.reset_to_calculated,
            "summary": action_detail,
        }
    )

    data = get_project_progress_details(db, project_id)
    return ProjectProgressResponse(**data)


@router.patch("/{project_id}/research-flag", response_model=ProjectResponse)
def update_project_research_flag(
    project_id: int,
    payload: ProjectResearchFlagUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Faculty/Staff research classification endpoint.
    Allows assigned workspace staff or superadmin to flag a project as
    CONFERENCE_PAPER, JOURNAL_PAPER, or PATENT, or clear the flag (null).
    """
    project = (
        db.query(Project)
        .options(
            joinedload(Project.workspace),
            joinedload(Project.group),
            joinedload(Project.github_link),
            joinedload(Project.research_flagger),
        )
        .filter(Project.id == project_id)
        .first()
    )
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )

    if not (is_workspace_staff(db, current_user.id, project.workspace_id) or current_user.role == "SUPERADMIN"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only assigned workspace faculty/staff or superadmin can update project research flags.",
        )

    old_flag = project.research_flag
    new_flag = payload.research_flag

    if new_flag is None:
        project.research_flag = None
        project.research_flagged_at = None
        project.research_flagged_by = None
        action_detail = "Cleared research classification flag"
    else:
        project.research_flag = new_flag
        project.research_flagged_at = datetime.now(timezone.utc)
        project.research_flagged_by = current_user.id
        action_detail = f"Flagged project for research as {new_flag}"

    db.commit()
    db.refresh(project)

    invalidate_project(project_id, project.workspace_id)

    log_audit(
        db=db,
        action_type="project_research_flag_updated",
        entity_type="project",
        actor_id=current_user.id,
        entity_id=project_id,
        workspace_id=project.workspace_id,
        new_value={
            "project_name": project.name,
            "old_research_flag": old_flag,
            "new_research_flag": project.research_flag,
            "summary": action_detail,
        },
    )

    return build_project_response(project, db)

@router.get("/{project_id}/reviews", response_model=ProjectReviewsResponse)
def get_project_reviews_endpoint(
    project_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Get formal faculty evaluation remarks and notes for a project.
    Accessible to current group members and workspace staff.
    """
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project or not can_access_project(db, current_user.id, project):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found or access denied."
        )

    c_key = key_project_reviews(project_id)
    cached = cache.get(c_key)
    if cached is not None:
        return ProjectReviewsResponse(**cached)

    submissions = (
        db.query(Submission)
        .options(
            joinedload(Submission.round),
            selectinload(Submission.versions).joinedload(SubmissionVersion.review).joinedload(Review.reviewer),
        )
        .filter(Submission.project_id == project.id)
        .all()
    )

    review_items = []
    for s in submissions:
        for v in s.versions:
            if v.review and v.review.feedback:
                reviewer_name = v.review.reviewer.full_name if v.review.reviewer else "Faculty Reviewer"
                review_items.append(
                    ProjectReviewItem(
                        submission_id=s.id,
                        round_id=s.round_id,
                        round_title=s.round.title if s.round else f"Round #{s.round_id}",
                        version_number=v.version_number,
                        status=v.status,
                        feedback=v.review.feedback,
                        reviewer_name=reviewer_name,
                        reviewed_at=v.review.completed_at,
                    )
                )

    res = ProjectReviewsResponse(project_id=project.id, reviews=review_items)
    cache.set(c_key, res.model_dump(), ttl=120, tags=[f"project:{project_id}", f"workspace:{project.workspace_id}"])
    return res

@router.get("/{project_id}/oversight", response_model=StaffProjectDetailResponse)
def get_staff_project_oversight(
    project_id: int,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff inspection of complete project details: project metadata,
    all submissions with versions, reviews, score items, and workspace rounds.
    """
    project = (
        db.query(Project)
        .options(
            joinedload(Project.workspace),
            joinedload(Project.group).joinedload(Group.memberships).joinedload(GroupMembership.user),
            joinedload(Project.github_link),
        )
        .filter(Project.id == project_id)
        .first()
    )
    if not project or not is_workspace_staff(db, current_staff.id, project.workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found or staff access denied."
        )

    project_resp = build_project_response(project, db)

    # Submissions
    submissions = (
        db.query(Submission)
        .options(
            joinedload(Submission.round),
            selectinload(Submission.versions).joinedload(SubmissionVersion.submitter),
            selectinload(Submission.versions).joinedload(SubmissionVersion.review).joinedload(Review.reviewer),
            selectinload(Submission.versions).joinedload(SubmissionVersion.review).joinedload(Review.result_entries),
        )
        .filter(Submission.project_id == project_id)
        .all()
    )

    submission_items: List[StaffProjectSubmissionItem] = []
    result_items: List[StaffProjectResultItem] = []

    for sub in submissions:
        round_obj = sub.round
        for ver in sub.versions:
            rev = ver.review
            is_evaluated = rev is not None and rev.status in ["APPROVED", "REVISION_REQUESTED"]
            is_released = any(re.is_released for re in rev.result_entries) if (rev and rev.result_entries) else False

            submission_items.append(
                StaffProjectSubmissionItem(
                    id=sub.id,
                    version_id=ver.id,
                    version_number=ver.version_number,
                    round_id=sub.round_id,
                    round_name=round_obj.title if round_obj else f"Round #{sub.round_id}",
                    round_number=round_obj.order_index if round_obj else 1,
                    max_score=round_obj.max_score if round_obj else 100.0,
                    due_date=round_obj.due_date if round_obj else None,
                    status=ver.status,
                    submitted_by=ver.submitted_by,
                    submitter_name=ver.submitter.full_name if ver.submitter else None,
                    submitted_at=ver.submitted_at or ver.created_at,
                    commit_hash=ver.github_commit_sha,
                    submission_notes=ver.notes,
                    repo_url=ver.link,
                    feedback=rev.feedback if rev else None,
                    reviewer_name=rev.reviewer.full_name if (rev and rev.reviewer) else None,
                    is_evaluated=is_evaluated,
                    is_released=is_released,
                )
            )

            if rev and rev.result_entries:
                for re_entry in rev.result_entries:
                    student = db.query(User).filter(User.id == re_entry.student_id).first()
                    max_sc = round_obj.max_score if round_obj and round_obj.max_score > 0 else 100.0
                    score_val = re_entry.score if re_entry.score is not None else 0.0
                    result_items.append(
                        StaffProjectResultItem(
                            id=re_entry.id,
                            student_id=re_entry.student_id,
                            student_name=student.full_name if student else f"Student #{re_entry.student_id}",
                            student_email=student.email if student else "",
                            roll_number=student.roll_number if student else None,
                            round_id=sub.round_id,
                            round_name=round_obj.title if round_obj else f"Round #{sub.round_id}",
                            score=score_val,
                            max_score=max_sc,
                            percentage=round((score_val / max_sc) * 100, 2) if max_sc > 0 else 0.0,
                            feedback=re_entry.feedback or (rev.feedback if rev else None),
                            reviewer_name=rev.reviewer.full_name if (rev and rev.reviewer) else None,
                            is_released=re_entry.is_released,
                            released_at=re_entry.released_at,
                        )
                    )

    # Rounds
    rounds = (
        db.query(ReviewRound)
        .filter(ReviewRound.workspace_id == project.workspace_id)
        .order_by(ReviewRound.order_index.asc())
        .all()
    )
    round_infos = [
        ApprovedRoundInfo(
            round_id=r.id,
            round_title=r.title,
            order_index=r.order_index,
            max_score=r.max_score,
        )
        for r in rounds
    ]

    return StaffProjectDetailResponse(
        project=project_resp,
        submissions=submission_items,
        results=result_items,
        rounds=round_infos,
    )



