from typing import List, Optional, Tuple
from sqlalchemy import func
from sqlalchemy.orm import Session
from app.models.user import User
from app.models.group import Group, GroupMembership
from app.models.workspace import Workspace, WorkspaceGroup, WorkspaceMembership, WorkspaceStaff
from app.models.project import Project, ProjectUpdate
from app.models.review import ReviewRound


def has_active_workspace_membership(db: Session, user_id: int, workspace_id: str) -> bool:
    """Checks whether the user holds an ACTIVE membership in the specified workspace."""
    wm = (
        db.query(WorkspaceMembership.id)
        .filter(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == user_id,
            WorkspaceMembership.status == "ACTIVE",
        )
        .first()
    )
    return wm is not None


def get_user_active_workspace_ids(db: Session, user_id: int) -> List[str]:
    """Returns all workspace IDs in which the user has an ACTIVE workspace membership."""
    rows = (
        db.query(WorkspaceMembership.workspace_id)
        .filter(
            WorkspaceMembership.user_id == user_id,
            WorkspaceMembership.status == "ACTIVE",
        )
        .all()
    )
    return [row[0] for row in rows]


def get_user_workspace_group(db: Session, user_id: int, workspace_id: str) -> Optional[Group]:
    """Returns the user's single ACTIVE group within a specific workspace, or None."""
    membership = (
        db.query(GroupMembership)
        .join(Group, GroupMembership.group_id == Group.id)
        .join(
            WorkspaceMembership,
            (WorkspaceMembership.workspace_id == GroupMembership.workspace_id)
            & (WorkspaceMembership.user_id == GroupMembership.user_id),
        )
        .filter(
            GroupMembership.workspace_id == workspace_id,
            GroupMembership.user_id == user_id,
            GroupMembership.status == "ACTIVE",
            WorkspaceMembership.status == "ACTIVE",
            Group.workspace_id == workspace_id,
            Group.is_deleted == False,
        )
        .first()
    )
    if membership:
        return membership.group
    return None


def get_user_active_groups(db: Session, user_id: int) -> List[Group]:
    """Returns all ACTIVE groups the user currently belongs to across all active workspaces."""
    memberships = (
        db.query(GroupMembership)
        .join(Group, GroupMembership.group_id == Group.id)
        .join(
            WorkspaceMembership,
            (WorkspaceMembership.workspace_id == GroupMembership.workspace_id)
            & (WorkspaceMembership.user_id == GroupMembership.user_id),
        )
        .filter(
            GroupMembership.user_id == user_id,
            GroupMembership.status == "ACTIVE",
            WorkspaceMembership.status == "ACTIVE",
            Group.is_deleted == False,
        )
        .order_by(GroupMembership.joined_at.desc(), GroupMembership.id.desc())
        .all()
    )
    return [m.group for m in memberships if m.group is not None]


def get_user_active_group(
    db: Session, user_id: int, workspace_id: Optional[str] = None
) -> Optional[Group]:
    """
    Returns the user's active group in `workspace_id` when specified, or their most recent
    active group across active workspaces when `workspace_id` is omitted.
    """
    if workspace_id:
        return get_user_workspace_group(db, user_id, workspace_id)
    groups = get_user_active_groups(db, user_id)
    return groups[0] if groups else None


def is_user_group_member(
    db: Session, user_id: int, group_id: int, workspace_id: Optional[str] = None
) -> bool:
    """Checks whether the user holds an ACTIVE membership in the specified group and workspace."""
    query = (
        db.query(GroupMembership.id)
        .join(Group, GroupMembership.group_id == Group.id)
        .join(
            WorkspaceMembership,
            (WorkspaceMembership.workspace_id == GroupMembership.workspace_id)
            & (WorkspaceMembership.user_id == GroupMembership.user_id),
        )
        .filter(
            GroupMembership.user_id == user_id,
            GroupMembership.group_id == group_id,
            GroupMembership.status == "ACTIVE",
            WorkspaceMembership.status == "ACTIVE",
            Group.is_deleted == False,
        )
    )
    if workspace_id is not None:
        query = query.filter(
            GroupMembership.workspace_id == workspace_id,
            Group.workspace_id == workspace_id,
        )
    return query.first() is not None


def can_access_group(db: Session, user_id: int, group_id: int) -> bool:
    """A student can only access details of an active group they currently belong to."""
    return is_user_group_member(db, user_id, group_id)


def can_access_workspace(db: Session, user_id: int, workspace_id: str) -> bool:
    """
    A student can access a workspace if they hold an ACTIVE WorkspaceMembership.
    A staff member can access if they are assigned staff or owner.
    An administrator can access per admin authorization scope.
    """
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        return False

    if is_platform_admin(user) or user.role.lower() == "administrator":
        return is_admin_for_workspace(db, user, workspace_id)

    if user.role.lower() in ["staff", "teacher"]:
        staff_entry = (
            db.query(WorkspaceStaff)
            .filter(WorkspaceStaff.workspace_id == workspace_id, WorkspaceStaff.user_id == user_id)
            .first()
        )
        workspace = db.query(Workspace).filter(Workspace.id == workspace_id).first()
        return staff_entry is not None or (workspace is not None and workspace.owner_id == user_id)

    # Student check: active workspace membership
    return has_active_workspace_membership(db, user_id, workspace_id)

# ---------------------------------------------------------------------------
# Administrator-specific permission helpers
# ---------------------------------------------------------------------------

def is_platform_admin(user: User) -> bool:
    """
    Platform Administrators have platform-wide authority independent of department matching.
    Legacy `administrator` accounts with `department=None` remain fail-closed (0 workspace access)
    to preserve ADR-002 backward compatibility; `platform_admin` role or `department` in
    ("PLATFORM", "ALL", "*") grants platform-wide authority.
    """
    if not user or not user.role:
        return False
    role_lower = user.role.lower()
    if role_lower == "platform_admin":
        return True
    if role_lower == "administrator" and user.department:
        return user.department.strip().upper() in ("PLATFORM", "ALL", "*")
    return False


def is_admin_for_workspace(db: Session, admin_user: User, workspace_id: str) -> bool:
    """
    Returns True if the administrator is authorized to access the given workspace.
    - Platform Administrators (`platform_admin` or `administrator` with PLATFORM/ALL/* scope)
      have platform-wide authority independent of department strings.
    - Default `administrator` role remains department-scoped and fail-closed when department is unset (ADR-002).
    """
    if not admin_user or not admin_user.role:
        return False
    if is_platform_admin(admin_user):
        return db.query(Workspace.id).filter(Workspace.id == workspace_id).first() is not None
    if admin_user.role.lower() != "administrator":
        return False
    if not admin_user.department or not admin_user.department.strip():
        return False
    workspace = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not workspace or not workspace.department:
        return False
    return workspace.department.strip().upper() == admin_user.department.strip().upper()

def get_admin_workspace_ids(db: Session, admin_user: User) -> list:
    """Returns list of workspace IDs accessible to this administrator."""
    if not admin_user or not admin_user.role:
        return []
    if is_platform_admin(admin_user):
        return [ws.id for ws in db.query(Workspace.id).all()]
    if admin_user.role.lower() != "administrator" or not admin_user.department or not admin_user.department.strip():
        return []
    workspaces = (
        db.query(Workspace.id)
        .filter(
            Workspace.department.isnot(None),
            func.upper(Workspace.department) == admin_user.department.strip().upper()
        )
        .all()
    )
    return [ws.id for ws in workspaces]

# ---------------------------------------------------------------------------
# Existing project/workspace permission helpers (unchanged)
# ---------------------------------------------------------------------------

def can_access_project(db: Session, user_id: int, project: Project) -> bool:
    """
    Project access is derived strictly from current group membership.
    If a student left the group, access is immediately revoked.
    Staff can access if assigned to the workspace.
    Administrator can access if workspace is in their department.
    """
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        return False

    if is_platform_admin(user) or user.role.lower() == "administrator":
        return is_admin_for_workspace(db, user, project.workspace_id)

    if user.role.lower() in ["staff", "teacher"]:
        return can_access_workspace(db, user_id, project.workspace_id)

    # Student must currently hold an ACTIVE membership in project's group WITHIN project's workspace
    if not project.workspace_id or not project.group_id:
        return False
    if not is_user_group_member(db, user_id, project.group_id, workspace_id=project.workspace_id):
        return False
    enrolled = db.query(WorkspaceGroup).filter(
        WorkspaceGroup.workspace_id == project.workspace_id,
        WorkspaceGroup.group_id == project.group_id,
    ).first()
    return enrolled is not None

def can_create_project(db: Session, user_id: int, workspace_id: str) -> Tuple[bool, Optional[str], Optional[Group]]:
    """
    A student can create a project in a workspace if:
    1. They hold an ACTIVE membership in the workspace.
    2. They belong to an active group within that workspace.
    3. The group has at least 2 active members.
    4. The group is enrolled in the workspace and owned by the workspace.
    5. The group does NOT already have a project in this workspace.
    6. The workspace is open and not archived.
    """
    workspace = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not workspace:
        return False, "Workspace not found.", None

    if workspace.is_archived or not workspace.is_open:
        return False, "Workspace is currently closed or archived.", None

    if not has_active_workspace_membership(db, user_id, workspace_id):
        return False, "You are not an active member of this workspace.", None

    group = get_user_workspace_group(db, user_id, workspace_id)
    if not group:
        return False, "You do not belong to an active group in this workspace.", None

    member_count = (
        db.query(GroupMembership)
        .filter(
            GroupMembership.workspace_id == workspace_id,
            GroupMembership.group_id == group.id,
            GroupMembership.status == "ACTIVE",
        )
        .count()
    )
    if member_count < 2:
        return False, "Your group must have at least 2 members to create a project.", group

    enrollment = (
        db.query(WorkspaceGroup)
        .filter(WorkspaceGroup.workspace_id == workspace_id, WorkspaceGroup.group_id == group.id)
        .first()
    )
    if not enrollment and group.workspace_id != workspace_id:
        return False, "Your group is not enrolled in this workspace.", group

    existing_project = (
        db.query(Project)
        .filter(Project.workspace_id == workspace_id, Project.group_id == group.id)
        .first()
    )
    if existing_project:
        return False, f"Your group already has a project '{existing_project.name}' in this workspace.", group

    return True, None, group

def can_submit_to_round(db: Session, user_id: int, project: Project, round_id: int) -> Tuple[bool, Optional[str], Optional[Group]]:
    """
    A student can submit if:
    1. They are a current ACTIVE member of the project's group in the project's workspace.
    2. The group has at least 2 active members.
    3. The workspace is active and not archived.
    4. The round is open.
    5. The group enrollment is active.
    """
    if not project.workspace_id or not project.group_id:
        return False, "Project workspace or group association is invalid.", None

    if not is_user_group_member(db, user_id, project.group_id, workspace_id=project.workspace_id):
        return False, "You are not a current member of this project's group.", None

    group = db.query(Group).filter(Group.id == project.group_id, Group.workspace_id == project.workspace_id).first()
    if not group:
        return False, "Group does not belong to this workspace.", None

    member_count = (
        db.query(GroupMembership)
        .filter(
            GroupMembership.workspace_id == project.workspace_id,
            GroupMembership.group_id == group.id,
            GroupMembership.status == "ACTIVE",
        )
        .count()
    )
    if member_count < 2:
        return False, "Your group must have at least 2 members to submit work.", group

    workspace = db.query(Workspace).filter(Workspace.id == project.workspace_id).first()
    if not workspace or workspace.is_archived:
        return False, "This workspace is archived. Submissions are disabled.", group

    # Check enrollment
    enrollment = (
        db.query(WorkspaceGroup)
        .filter(WorkspaceGroup.workspace_id == project.workspace_id, WorkspaceGroup.group_id == group.id)
        .first()
    )
    if not enrollment and group.workspace_id != project.workspace_id:
        return False, "Your group is no longer enrolled in this workspace.", group

    # Check round
    round_obj = db.query(ReviewRound).filter(ReviewRound.id == round_id, ReviewRound.workspace_id == project.workspace_id).first()
    if not round_obj:
        return False, "Review round not found.", group

    if not round_obj.is_open:
        return False, f"Review round '{round_obj.title}' is closed for submissions.", group

    return True, None, group

def is_workspace_owner(db: Session, user_id: int, workspace_id: str) -> bool:
    """Checks if user is the owner of the workspace."""
    workspace = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not workspace:
        return False
    if workspace.owner_id == user_id:
        return True
    staff_entry = (
        db.query(WorkspaceStaff)
        .filter(WorkspaceStaff.workspace_id == workspace_id, WorkspaceStaff.user_id == user_id, WorkspaceStaff.role == "owner")
        .first()
    )
    return staff_entry is not None

def is_workspace_staff(db: Session, user_id: int, workspace_id: str) -> bool:
    """Checks if user is assigned staff (owner or costaff) of the workspace."""
    workspace = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not workspace:
        return False
    if workspace.owner_id == user_id:
        return True
    staff_entry = (
        db.query(WorkspaceStaff)
        .filter(WorkspaceStaff.workspace_id == workspace_id, WorkspaceStaff.user_id == user_id)
        .first()
    )
    return staff_entry is not None

def can_manage_workspace(db: Session, user_id: int, workspace_id: str) -> bool:
    """Staff member authorized for the workspace."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user or user.role.lower() not in ["staff", "teacher"]:
        return False
    return is_workspace_staff(db, user_id, workspace_id)

def can_manage_notice(db: Session, user_id: int, workspace_id: str) -> bool:
    """Only authorized workspace staff can create/edit/pin/archive notices."""
    return can_manage_workspace(db, user_id, workspace_id)

def can_manage_round(db: Session, user_id: int, workspace_id: str) -> bool:
    """Only authorized workspace staff can create/edit/toggle/delete review rounds."""
    return can_manage_workspace(db, user_id, workspace_id)

def can_review_submission(db: Session, user_id: int, submission_version_id: int) -> bool:
    """Staff can review a submission if authorized for its workspace."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user or user.role.lower() not in ["staff", "teacher"]:
        return False
    from app.models.review import SubmissionVersion, Submission
    version = db.query(SubmissionVersion).filter(SubmissionVersion.id == submission_version_id).first()
    if not version:
        return False
    submission = db.query(Submission).filter(Submission.id == version.submission_id).first()
    if not submission:
        return False
    project = db.query(Project).filter(Project.id == submission.project_id).first()
    if not project:
        return False
    return is_workspace_staff(db, user_id, project.workspace_id)

def can_release_result(db: Session, user_id: int, submission_version_id: int) -> bool:
    """Staff can release results if authorized for the submission's workspace."""
    return can_review_submission(db, user_id, submission_version_id)

def can_correct_result(db: Session, user_id: int, result_entry_id: int) -> bool:
    """Staff can correct a result entry if authorized for the workspace."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user or user.role.lower() not in ["staff", "teacher"]:
        return False
    from app.models.review import ResultEntry, ReviewRound
    entry = db.query(ResultEntry).filter(ResultEntry.id == result_entry_id).first()
    if not entry:
        return False
    round_obj = db.query(ReviewRound).filter(ReviewRound.id == entry.round_id).first()
    if not round_obj:
        return False
    return is_workspace_staff(db, user_id, round_obj.workspace_id)
