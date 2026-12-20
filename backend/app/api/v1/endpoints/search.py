from typing import List, Optional
from fastapi import APIRouter, Depends, Query, HTTPException, Request, status
from sqlalchemy.orm import Session
from sqlalchemy import or_, String
from app.api.deps import get_db, get_current_user
from app.core.config import settings
from app.core.rate_limit import limiter
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceStaff, WorkspaceGroup
from app.models.group import Group, GroupMembership
from app.models.project import Project
from app.models.review import Submission, SubmissionVersion
from app.schemas.search import SmartSearchResponse
from app.core.permissions import (
    get_user_active_groups,
    get_user_active_workspace_ids,
    get_admin_workspace_ids,
    is_platform_admin,
)

router = APIRouter(prefix="/search", tags=["Smart Search"])


def _escape_like(raw: str) -> str:
    """Escape SQL LIKE/ILIKE wildcards (%, _, \\) to prevent wildcard abuse."""
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("", response_model=SmartSearchResponse)
@router.get("/", response_model=SmartSearchResponse)
@limiter.limit(settings.RATE_LIMIT_SEARCH)
def smart_search(
    request: Request,
    q: str = Query(..., min_length=1, max_length=120, description="Search term"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Role-isolated Smart Search.
    - For Staff: searches across managed workspaces, enrolled groups, projects, deliverables, and student roster.
    - For Students: scopes strictly to current group, enrolled workspaces, projects, and deliverables.
    - Excludes Group Codes and Workspace IDs from searchable text and responses.
    - Safe limit of 50 items per category.
    """
    term = f"%{_escape_like(q.strip())}%"

    if current_user.role.lower() == "staff":
        # Find authorized workspaces for this staff member
        staff_entries = db.query(WorkspaceStaff).filter(WorkspaceStaff.user_id == current_user.id).all()
        ws_ids = {s.workspace_id for s in staff_entries}
        owned = db.query(Workspace).filter(Workspace.owner_id == current_user.id).all()
        for o in owned:
            ws_ids.add(o.id)

        if not ws_ids:
            return SmartSearchResponse(
                query=q,
                workspaces=[],
                groups=[],
                projects=[],
                submissions=[],
                students=[],
            )

        # 1. Search Workspaces (name, description, term) - excludes Workspace IDs (max 50)
        workspaces = (
            db.query(Workspace)
            .filter(
                Workspace.id.in_(ws_ids),
                or_(
                    Workspace.name.ilike(term, escape="\\"),
                    Workspace.description.ilike(term, escape="\\"),
                    Workspace.term.ilike(term, escape="\\"),
                )
            )
            .limit(50)
            .all()
        )
        ws_results = [
            {"id": w.id, "name": w.name, "description": w.description, "term": w.term}
            for w in workspaces
        ]

        # 2. Search Groups enrolled in managed workspaces (name ONLY - excludes code) (max 50)
        groups = (
            db.query(Group)
            .join(WorkspaceGroup, WorkspaceGroup.group_id == Group.id)
            .filter(
                WorkspaceGroup.workspace_id.in_(ws_ids),
                Group.is_deleted == False,
                Group.name.ilike(term, escape="\\"),
            )
            .limit(50)
            .all()
        )
        group_results = [
            {"id": g.id, "name": g.name}
            for g in groups
        ]

        # 3. Search Projects in managed workspaces (name, description) (max 50)
        projects = (
            db.query(Project)
            .filter(
                Project.workspace_id.in_(ws_ids),
                or_(
                    Project.name.ilike(term, escape="\\"),
                    Project.description.ilike(term, escape="\\"),
                )
            )
            .limit(50)
            .all()
        )
        project_results = [
            {"id": p.id, "name": p.name, "description": p.description, "workspace_id": p.workspace_id}
            for p in projects
        ]

        # 4. Search Submissions / Deliverables in managed workspaces (max 50)
        versions = (
            db.query(SubmissionVersion)
            .join(Submission, SubmissionVersion.submission_id == Submission.id)
            .join(Project, Submission.project_id == Project.id)
            .filter(
                Project.workspace_id.in_(ws_ids),
                or_(
                    SubmissionVersion.notes.ilike(term, escape="\\"),
                    SubmissionVersion.link.ilike(term, escape="\\"),
                    SubmissionVersion.github_commit_sha.ilike(term, escape="\\"),
                )
            )
            .limit(50)
            .all()
        )
        submission_results = [
            {
                "version_id": v.id,
                "submission_id": v.submission_id,
                "version_number": v.version_number,
                "status": v.status,
                "notes": v.notes,
                "link": v.link,
                "github_commit_sha": v.github_commit_sha,
                "workspace_id": v.submission.project.workspace_id if v.submission and v.submission.project else None,
            }
            for v in versions
        ]

        # 5. Search Enrolled Students (full_name, email) (max 50)
        students = (
            db.query(User)
            .join(GroupMembership, GroupMembership.user_id == User.id)
            .join(Group, GroupMembership.group_id == Group.id)
            .join(WorkspaceGroup, WorkspaceGroup.group_id == Group.id)
            .filter(
                WorkspaceGroup.workspace_id.in_(ws_ids),
                GroupMembership.workspace_id.in_(ws_ids),
                GroupMembership.status == "ACTIVE",
                User.role.ilike("student"),
                or_(
                    User.full_name.ilike(term, escape="\\"),
                    User.email.ilike(term, escape="\\"),
                )
            )
            .distinct()
            .limit(50)
            .all()
        )
        student_results = [
            {"id": s.id, "full_name": s.full_name, "email": s.email}
            for s in students
        ]

        return SmartSearchResponse(
            query=q,
            workspaces=ws_results,
            groups=group_results,
            projects=project_results,
            submissions=submission_results,
            students=student_results,
        )

    if is_platform_admin(current_user) or current_user.role.lower() == "administrator":
        ws_ids = set(get_admin_workspace_ids(db, current_user))
        if not ws_ids:
            return SmartSearchResponse(
                query=q,
                workspaces=[],
                groups=[],
                projects=[],
                submissions=[],
                students=[],
            )

        # 1. Search Workspaces in admin's department
        workspaces = (
            db.query(Workspace)
            .filter(
                Workspace.id.in_(ws_ids),
                or_(
                    Workspace.name.ilike(term, escape="\\"),
                    Workspace.description.ilike(term, escape="\\"),
                    Workspace.term.ilike(term, escape="\\"),
                )
            )
            .limit(50)
            .all()
        )
        ws_results = [
            {"id": w.id, "name": w.name, "description": w.description, "term": w.term}
            for w in workspaces
        ]

        # 2. Search Groups enrolled in admin's department workspaces
        groups = (
            db.query(Group)
            .join(WorkspaceGroup, Group.id == WorkspaceGroup.group_id)
            .filter(
                WorkspaceGroup.workspace_id.in_(ws_ids),
                Group.is_deleted == False,
                Group.name.ilike(term, escape="\\"),
            )
            .distinct()
            .limit(50)
            .all()
        )
        group_results = [
            {"id": g.id, "name": g.name}
            for g in groups
        ]

        # 3. Search Projects in admin's department workspaces
        projects = (
            db.query(Project)
            .filter(
                Project.workspace_id.in_(ws_ids),
                or_(
                    Project.name.ilike(term, escape="\\"),
                    Project.description.ilike(term, escape="\\"),
                )
            )
            .limit(50)
            .all()
        )
        project_results = [
            {"id": p.id, "name": p.name, "description": p.description, "workspace_id": p.workspace_id}
            for p in projects
        ]

        # 4. Search Submissions
        project_ids_subq = db.query(Project.id).filter(Project.workspace_id.in_(ws_ids)).subquery()
        submissions = (
            db.query(SubmissionVersion)
            .join(Submission, SubmissionVersion.submission_id == Submission.id)
            .join(Project, Submission.project_id == Project.id)
            .filter(
                Submission.project_id.in_(project_ids_subq),
                or_(
                    SubmissionVersion.notes.ilike(term, escape="\\"),
                    SubmissionVersion.link.ilike(term, escape="\\"),
                    Project.name.ilike(term, escape="\\"),
                )
            )
            .limit(50)
            .all()
        )
        submission_results = [
            {
                "submission_id": s.submission_id,
                "version_number": s.version_number,
                "status": s.status,
                "notes": s.notes,
                "project_name": s.submission.project.name if s.submission and s.submission.project else None,
            }
            for s in submissions
        ]

        # 5. Search Students enrolled in admin's department workspaces
        enrolled_group_ids = (
            db.query(WorkspaceGroup.group_id)
            .filter(WorkspaceGroup.workspace_id.in_(ws_ids))
            .distinct()
            .subquery()
        )
        students = (
            db.query(User)
            .join(GroupMembership, GroupMembership.user_id == User.id)
            .filter(
                GroupMembership.group_id.in_(enrolled_group_ids),
                GroupMembership.workspace_id.in_(ws_ids),
                GroupMembership.status == "ACTIVE",
                User.role == "student",
                or_(
                    User.full_name.ilike(term, escape="\\"),
                    User.email.ilike(term, escape="\\"),
                    User.roll_number.ilike(term, escape="\\"),
                )
            )
            .distinct()
            .limit(50)
            .all()
        )
        student_results = [
            {
                "id": u.id,
                "full_name": u.full_name,
                "email": u.email,
                "roll_number": u.roll_number,
                "department": u.department,
            }
            for u in students
        ]

        return SmartSearchResponse(
            query=q,
            workspaces=ws_results,
            groups=group_results,
            projects=project_results,
            submissions=submission_results,
            students=student_results,
        )

    # Student Scoped Search across ALL active workspace memberships & workspace-scoped groups
    enrolled_ws_ids = set(get_user_active_workspace_ids(db, current_user.id))
    active_groups = get_user_active_groups(db, current_user.id)
    active_group_ids = [g.id for g in active_groups]

    if not enrolled_ws_ids and not active_group_ids:
        return SmartSearchResponse(
            query=q,
            workspaces=[],
            groups=[],
            projects=[],
            submissions=[],
            students=[],
        )

    # 1. Enrolled Workspaces matching query
    workspaces = (
        db.query(Workspace)
        .filter(
            Workspace.id.in_(enrolled_ws_ids),
            or_(
                Workspace.name.ilike(term, escape="\\"),
                Workspace.description.ilike(term, escape="\\"),
                Workspace.term.ilike(term, escape="\\"),
            )
        )
        .limit(50)
        .all()
    ) if enrolled_ws_ids else []
    ws_results = [
        {"id": w.id, "name": w.name, "description": w.description, "term": w.term}
        for w in workspaces
    ]

    # 2. Active groups across enrolled workspaces matching query (name only, no code)
    q_lower = q.strip().lower()
    group_results = [
        {"id": g.id, "name": g.name, "workspace_id": g.workspace_id}
        for g in active_groups
        if q_lower in g.name.lower()
    ]

    # 3. Student's Projects across all active groups/workspaces
    projects = (
        db.query(Project)
        .filter(
            Project.group_id.in_(active_group_ids),
            Project.workspace_id.in_(enrolled_ws_ids),
            or_(
                Project.name.ilike(term, escape="\\"),
                Project.description.ilike(term, escape="\\"),
            )
        )
        .limit(50)
        .all()
    ) if (active_group_ids and enrolled_ws_ids) else []
    project_results = [
        {"id": p.id, "name": p.name, "description": p.description, "workspace_id": p.workspace_id}
        for p in projects
    ]

    # 4. Student's Submissions across all their projects
    all_student_proj_ids = {
        row[0]
        for row in db.query(Project.id)
        .filter(Project.group_id.in_(active_group_ids), Project.workspace_id.in_(enrolled_ws_ids))
        .all()
    } if (active_group_ids and enrolled_ws_ids) else set()
    if all_student_proj_ids:
        versions = (
            db.query(SubmissionVersion)
            .join(Submission, SubmissionVersion.submission_id == Submission.id)
            .filter(
                Submission.project_id.in_(all_student_proj_ids),
                or_(
                    SubmissionVersion.notes.ilike(term, escape="\\"),
                    SubmissionVersion.link.ilike(term, escape="\\"),
                    SubmissionVersion.github_commit_sha.ilike(term, escape="\\"),
                )
            )
            .limit(50)
            .all()
        )
        submission_results = [
            {
                "version_id": v.id,
                "submission_id": v.submission_id,
                "version_number": v.version_number,
                "status": v.status,
                "notes": v.notes,
                "link": v.link,
                "github_commit_sha": v.github_commit_sha,
                "workspace_id": v.submission.project.workspace_id if v.submission and v.submission.project else None,
            }
            for v in versions
        ]
    else:
        submission_results = []

    return SmartSearchResponse(
        query=q,
        workspaces=ws_results,
        groups=group_results,
        projects=project_results,
        submissions=submission_results,
        students=[],  # Students cannot search student directory
    )
