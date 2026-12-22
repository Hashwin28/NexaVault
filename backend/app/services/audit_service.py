import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from app.core.logging_config import request_id_ctx
from app.models.audit import AuditLog
from app.models.review import IdempotencyKey, MarkChangeHistory, RoundLifecycleEvent

SENSITIVE_KEYWORDS = {
    "password", "secret", "token", "credential", "auth", "api_key", "private_key", "jwt"
}


def is_sensitive_key(k: str) -> bool:
    kl = str(k).lower()
    return any(sub in kl for sub in SENSITIVE_KEYWORDS)


def sanitize_metadata(data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Recursively removes passwords, tokens, and secret fields from audit metadata."""
    if not isinstance(data, dict):
        return data
    sanitized = {}
    for k, v in data.items():
        if is_sensitive_key(k):
            sanitized[k] = "[REDACTED]"
        elif isinstance(v, Decimal):
            sanitized[k] = str(v)
        elif isinstance(v, dict):
            sanitized[k] = sanitize_metadata(v)
        elif isinstance(v, list):
            sanitized[k] = [sanitize_metadata(item) if isinstance(item, dict) else (str(item) if isinstance(item, Decimal) else item) for item in v]
        else:
            sanitized[k] = v
    return sanitized


sanitize_audit_metadata = sanitize_metadata


def _current_request_id(explicit: Optional[str]) -> Optional[str]:
    if explicit and explicit != "-":
        return explicit
    ctx_val = request_id_ctx.get()
    if ctx_val and ctx_val != "-":
        return ctx_val
    return None


ACTION_META_REGISTRY = {
    # Security
    "USER_REGISTERED": ("SECURITY", "User Registration", "New account registered on NexaVault platform"),
    "USER_LOGIN": ("SECURITY", "User Login", "User authenticated into the platform"),
    "USER_LOGIN_SUCCESS": ("SECURITY", "User Login Succeeded", "User authentication successful"),
    "USER_LOGIN_FAILED": ("SECURITY", "User Login Failed", "User failed authentication attempt"),
    "ACCESS_DENIED": ("SECURITY", "Access Denied", "Unauthorized attempt to access protected resource"),

    # Access & Permissions
    "MEMBER_JOINED": ("ACCESS", "Member Joined Group", "Student enrolled as a member of the group"),
    "MEMBER_REMOVED": ("ACCESS", "Member Removed", "Group membership revoked"),
    "GROUP_CREATED": ("ACCESS", "Group Created", "New student project group formed"),
    "GROUP_MEMBER_ASSIGNED": ("ACCESS", "Group Member Assigned", "Staff assigned student to workspace group"),
    "WORKSPACE_MEMBER_ENROLLED": ("ACCESS", "Workspace Enrolled", "Student enrolled in workspace"),
    "WORKSPACE_MEMBER_LEFT": ("ACCESS", "Workspace Left", "Student departed workspace"),
    "WORKSPACE_MEMBER_ADDED": ("ACCESS", "Workspace Member Added", "Staff added user to workspace"),
    "WORKSPACE_MEMBER_STATUS_UPDATED": ("ACCESS", "Workspace Member Status Updated", "Workspace membership status changed"),
    "WORKSPACE_MEMBER_REMOVED": ("ACCESS", "Workspace Member Removed", "Staff removed member from workspace"),
    "costaff_added": ("ACCESS", "Co-Staff Added", "Staff permissions granted for workspace"),
    "costaff_removed": ("ACCESS", "Co-Staff Removed", "Staff permissions revoked from workspace"),
    "staff_request_created": ("ACCESS", "Staff Access Requested", "User submitted request for staff workspace access"),
    "staff_request_approved": ("ACCESS", "Staff Access Approved", "Workspace access request approved"),
    "staff_request_rejected": ("ACCESS", "Staff Access Rejected", "Workspace access request rejected"),

    # Workspace
    "workspace_created": ("WORKSPACE", "Workspace Initialized", "New academic workspace created"),
    "workspace_archived": ("WORKSPACE", "Workspace Archived", "Workspace archived and marked read-only"),
    "workspace_settings_updated": ("WORKSPACE", "Workspace Settings Updated", "Workspace governance settings updated"),
    "WORKSPACE_ENROLLED": ("WORKSPACE", "Workspace Enrolled", "Group enrolled into workspace curriculum"),

    # Notices
    "notice_created": ("NOTICE", "Notice Published", "Faculty notice published to workspace notice board"),
    "notice_edited": ("NOTICE", "Notice Updated", "Workspace notice content modified"),
    "notice_pinned": ("NOTICE", "Notice Pinned", "Workspace notice pinned to top of board"),
    "notice_unpinned": ("NOTICE", "Notice Unpinned", "Workspace notice unpinned from top"),
    "notice_deleted": ("NOTICE", "Notice Deleted", "Workspace notice and associated media deleted"),
    "notice_archived": ("NOTICE", "Notice Archived", "Workspace notice archived"),

    # Assessments, Marks, Review & Results Lifecycle (Stage 4)
    "round_created": ("ASSESSMENT", "Review Round Created", "New evaluation milestone configured"),
    "round_edited": ("ASSESSMENT", "Review Round Updated", "Review round parameters updated"),
    "round_updated": ("ASSESSMENT", "Review Round Updated", "Review round parameters updated"),
    "round_toggled": ("ASSESSMENT", "Round Status Toggled", "Review round active state changed"),
    "round_deleted": ("ASSESSMENT", "Review Round Deleted", "Review round removed from workspace"),
    "submission_created": ("ASSESSMENT", "Deliverable Submitted", "Student group uploaded milestone submission"),
    "SUBMISSION_SUBMITTED": ("ASSESSMENT", "Deliverable Submitted", "Student group uploaded milestone submission"),
    "SUBMISSION_DRAFT_CREATED": ("ASSESSMENT", "Submission Draft Created", "Student group saved draft submission"),
    "SUBMISSION_DRAFT_UPDATED": ("ASSESSMENT", "Submission Draft Updated", "Student group updated draft submission"),
    "submission_claimed": ("ASSESSMENT", "Review Claimed", "Staff claimed student submission for evaluation"),
    "review_submitted": ("ASSESSMENT", "Evaluation Scored", "Staff completed scoring for student submission"),
    "review_completed": ("ASSESSMENT", "Evaluation Completed", "Staff completed submission evaluation"),
    "revision_requested": ("ASSESSMENT", "Revision Requested", "Staff requested deliverable revision"),
    "score_awarded": ("ASSESSMENT", "Evaluation Scored", "Staff completed scoring for student submission"),
    "score_entered": ("ASSESSMENT", "Score Entered", "Staff entered individual student marks"),
    "assessment_components_configured": ("ASSESSMENT", "Assessment Components Configured", "Evaluation round components updated"),
    "marks_saved": ("ASSESSMENT", "Marks Saved", "Draft marks saved for evaluation round"),
    "marks_imported_csv": ("ASSESSMENT", "Marks Imported (CSV)", "Draft marks imported from validated CSV"),
    "marks_cleared": ("ASSESSMENT", "Marks Cleared (Soft)", "Student marks soft-cleared with history preserved"),
    "row_absence_updated": ("ASSESSMENT", "Absence Recorded", "Student absence state updated with justification"),
    "row_flag_updated": ("ASSESSMENT", "Row Flag Updated", "Student evaluation row flag updated"),
    "row_withhold_updated": ("ASSESSMENT", "Row Withhold Updated", "Student evaluation row withhold state updated"),
    "results_submitted_for_review": ("ASSESSMENT", "Results Submitted for Review", "Round transitioned Draft to Under Review"),
    "results_returned_for_revision": ("ASSESSMENT", "Results Returned for Revision", "Round returned to Draft with mandatory comment"),
    "results_approval_revoked": ("ASSESSMENT", "Results Approval Revoked", "Approved round revoked to Draft with mandatory reason"),
    "results_approved": ("ASSESSMENT", "Results Approved", "Round transitioned Under Review to Approved"),
    "results_published": ("ASSESSMENT", "Results Published", "Approved round published atomically with immutable snapshot"),
    "results_released": ("ASSESSMENT", "Results Released", "Approved evaluation marks released to students"),
    "result_released": ("ASSESSMENT", "Results Released", "Evaluation marks released to enrolled students"),
    "results_exported_csv": ("ASSESSMENT", "Results Exported (CSV)", "Staff exported workspace results CSV"),
    "score_corrected": ("ASSESSMENT", "Grade Corrected", "Published grade correction applied with audit justification"),
    "result_corrected": ("ASSESSMENT", "Grade Corrected", "Grade correction applied with audit justification"),

    # Projects
    "PROJECT_CREATED": ("PROJECT", "Project Created", "New workspace project initiated"),
    "project_created": ("PROJECT", "Project Created", "New workspace project initiated"),
    "project_updated": ("PROJECT", "Project Updated", "Project details modified"),
    "project_repo_linked": ("PROJECT", "GitHub Linked", "GitHub repository linked to student project"),
    "GITHUB_LINKED": ("PROJECT", "GitHub Repository Linked", "GitHub repository associated with project"),
    "GITHUB_UNLINKED": ("PROJECT", "GitHub Repository Unlinked", "GitHub repository disconnected from project"),
    "GITHUB_ANALYTICS_REFRESHED": ("PROJECT", "GitHub Analytics Refreshed", "Project GitHub commit history synchronized"),
    "GITHUB_CONTRIBUTOR_MAPPED": ("PROJECT", "Contributor Identity Verified", "GitHub contributor mapped to verified team member"),
    "GITHUB_CONTRIBUTOR_UNMAPPED": ("PROJECT", "Contributor Mapping Removed", "GitHub contributor mapping removed from team member"),

    # Administrator Operations
    "admin_workspace_updated": ("ADMIN", "Workspace Config Updated", "Administrator modified workspace configuration"),
    "admin_workspace_archived": ("ADMIN", "Workspace Archived by Admin", "Administrator archived workspace"),
    "admin_workspace_unarchived": ("ADMIN", "Workspace Unarchived by Admin", "Administrator unarchived workspace"),
    "admin_staff_assigned": ("ADMIN", "Staff Assigned by Admin", "Administrator assigned staff member to workspace"),
    "admin_staff_removed": ("ADMIN", "Staff Removed by Admin", "Administrator removed staff member from workspace"),
    "admin_account_status_changed": ("ADMIN", "Account Status Changed", "Administrator changed user account active status"),
    "admin_account_provisioned": ("ADMIN", "Admin Account Provisioned", "New administrator account provisioned"),
}


def resolve_action_meta(
    action_type: str,
    category: Optional[str] = None,
    action_name: Optional[str] = None,
    description: Optional[str] = None,
):
    """Infers category, human-readable name, and description if not explicitly provided."""
    reg = ACTION_META_REGISTRY.get(action_type)
    if reg:
        default_cat, default_name, default_desc = reg
        return (category or default_cat, action_name or default_name, description or default_desc)

    cat = category
    if not cat:
        act_lower = action_type.lower()
        if "login" in act_lower or "auth" in act_lower or "denied" in act_lower:
            cat = "SECURITY"
        elif "staff" in act_lower or "member" in act_lower or "group" in act_lower:
            cat = "ACCESS"
        elif "workspace" in act_lower:
            cat = "WORKSPACE"
        elif "notice" in act_lower:
            cat = "NOTICE"
        elif "round" in act_lower or "review" in act_lower or "score" in act_lower or "result" in act_lower or "mark" in act_lower:
            cat = "ASSESSMENT"
        elif "project" in act_lower or "submission" in act_lower:
            cat = "PROJECT"
        else:
            cat = "SYSTEM"

    name = action_name or action_type.replace("_", " ").title()
    desc = description or f"Operation '{name}' performed"
    return cat, name, desc


def log_audit_event(
    db: Session,
    action_type: str,
    category: Optional[str] = None,
    status: str = "SUCCESS",
    actor_id: Optional[int] = None,
    workspace_id: Optional[str] = None,
    action_name: Optional[str] = None,
    resource_type: Optional[str] = None,
    resource_id: Optional[int] = None,
    resource_name: Optional[str] = None,
    description: Optional[str] = None,
    error_reason: Optional[str] = None,
    old_value: Optional[Dict[str, Any]] = None,
    new_value: Optional[Dict[str, Any]] = None,
    ip_address: Optional[str] = None,
    request_id: Optional[str] = None,
) -> AuditLog:
    """
    Centralized, append-only administrative audit event logger.
    Automatically categorizes events, attaches request_id correlation, and scrubs secrets.
    Must be committed in the SAME transaction as the mutation it records.
    """
    cat, name, desc = resolve_action_meta(action_type, category, action_name, description)
    corr_id = _current_request_id(request_id)

    entry = AuditLog(
        actor_id=actor_id,
        category=cat.upper(),
        action_type=action_type,
        action_name=name,
        entity_type=resource_type or "SYSTEM",
        entity_id=resource_id,
        resource_type=resource_type,
        resource_name=resource_name,
        workspace_id=workspace_id,
        status=status.upper(),
        description=desc,
        error_reason=error_reason,
        old_value=sanitize_metadata(old_value),
        new_value=sanitize_metadata(new_value),
        ip_address=ip_address,
        request_id=corr_id,
    )
    db.add(entry)
    return entry


def log_audit(
    db: Session,
    action_type: str,
    entity_type: str = "SYSTEM",
    actor_id: Optional[int] = None,
    entity_id: Optional[int] = None,
    workspace_id: Optional[str] = None,
    old_value: Optional[Dict[str, Any]] = None,
    new_value: Optional[Dict[str, Any]] = None,
    ip_address: Optional[str] = None,
    status: str = "SUCCESS",
    category: Optional[str] = None,
    resource_name: Optional[str] = None,
    description: Optional[str] = None,
    details: Optional[str] = None,
    error_reason: Optional[str] = None,
    request_id: Optional[str] = None,
    **kwargs,
) -> AuditLog:
    """Universal backwards-compatible adapter mapping legacy parameters into log_audit_event."""
    final_desc = description or details
    return log_audit_event(
        db=db,
        action_type=action_type,
        category=category,
        status=status,
        actor_id=actor_id,
        workspace_id=workspace_id,
        resource_type=entity_type,
        resource_id=entity_id,
        resource_name=resource_name,
        description=final_desc,
        old_value=old_value,
        new_value=new_value,
        ip_address=ip_address,
        error_reason=error_reason,
        request_id=request_id,
    )


def append_mark_history(
    db: Session,
    *,
    workspace_id: str,
    round_id: int,
    student_id: int,
    source: str,
    action: str,
    actor_id: Optional[int] = None,
    result_entry_id: Optional[int] = None,
    component_id: Optional[int] = None,
    old_value: Optional[Decimal] = None,
    new_value: Optional[Decimal] = None,
    old_row_status: Optional[str] = None,
    new_row_status: Optional[str] = None,
    reason: Optional[str] = None,
    metadata_json: Optional[Dict[str, Any]] = None,
    request_id: Optional[str] = None,
) -> MarkChangeHistory:
    """Appends an immutable row to `mark_change_history` in the caller's transaction."""
    row = MarkChangeHistory(
        workspace_id=workspace_id,
        round_id=round_id,
        result_entry_id=result_entry_id,
        component_id=component_id,
        student_id=student_id,
        actor_id=actor_id,
        source=source,
        action=action,
        old_value=old_value,
        new_value=new_value,
        old_row_status=old_row_status,
        new_row_status=new_row_status,
        reason=reason,
        request_id=_current_request_id(request_id),
        metadata_json=sanitize_metadata(metadata_json) if metadata_json else None,
        created_at=datetime.now(timezone.utc),
    )
    db.add(row)
    return row


def append_round_lifecycle_event(
    db: Session,
    *,
    workspace_id: str,
    round_id: int,
    from_status: str,
    to_status: str,
    action: str,
    actor_id: Optional[int] = None,
    comment: Optional[str] = None,
    request_id: Optional[str] = None,
) -> RoundLifecycleEvent:
    """Appends an immutable round state-machine transition event in the caller's transaction."""
    ev = RoundLifecycleEvent(
        workspace_id=workspace_id,
        round_id=round_id,
        from_status=from_status,
        to_status=to_status,
        action=action,
        actor_id=actor_id,
        comment=comment,
        request_id=_current_request_id(request_id),
        created_at=datetime.now(timezone.utc),
    )
    db.add(ev)
    return ev


def compute_request_hash(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def lookup_idempotency_key(
    db: Session,
    *,
    scope: str,
    workspace_id: str,
    idempotency_key: str,
    request_hash: str,
) -> Optional[Tuple[int, Dict[str, Any]]]:
    """
    Checks for an existing persisted idempotency record.
    Raises ValueError('IDEMPOTENCY_KEY_CONFLICT') when the same key is reused for a different payload.
    """
    rec = (
        db.query(IdempotencyKey)
        .filter(
            IdempotencyKey.scope == scope,
            IdempotencyKey.workspace_id == workspace_id,
            IdempotencyKey.idempotency_key == idempotency_key,
        )
        .first()
    )
    if not rec:
        return None
    if rec.request_hash != request_hash:
        raise ValueError("IDEMPOTENCY_KEY_CONFLICT")
    return rec.status_code, dict(rec.response_payload)


def store_idempotency_key(
    db: Session,
    *,
    scope: str,
    workspace_id: str,
    idempotency_key: str,
    request_hash: str,
    status_code: int,
    response_payload: Dict[str, Any],
    actor_id: Optional[int] = None,
) -> IdempotencyKey:
    rec = IdempotencyKey(
        scope=scope,
        workspace_id=workspace_id,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        status_code=status_code,
        response_payload=response_payload,
        actor_id=actor_id,
        created_at=datetime.now(timezone.utc),
    )
    db.add(rec)
    return rec
