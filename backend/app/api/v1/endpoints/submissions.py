from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Request, Query
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload
from app.api.deps import get_db, get_current_user, get_current_student
from app.models.user import User
from app.models.project import Project
from app.models.group import GroupMembership
from app.models.review import ReviewRound, Submission, SubmissionVersion, Review
from app.schemas.submission import (
    ReadinessChecklistInput,
    RevisionComparisonVersionSummary,
    RevisionFieldDiff,
    SubmissionComparisonResponse,
    SubmissionVersionCreate,
    SubmissionDraftUpdate,
    SubmissionVersionResponse,
    SubmissionResponse,
)
from app.core.permissions import (
    can_access_project,
    can_submit_to_round,
    is_user_group_member,
    is_workspace_staff,
)
from app.services.audit_service import log_audit
from app.core.config import settings
from app.core.pagination import DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT, OffsetPaginatedResponse, build_offset_meta
from app.core.cache import (
    cache,
    key_project_submissions,
    invalidate_project,
)

router = APIRouter()

def build_version_response(v: SubmissionVersion) -> SubmissionVersionResponse:
    return SubmissionVersionResponse(
        id=v.id,
        submission_id=v.submission_id,
        version_number=v.version_number,
        submitted_by=v.submitted_by,
        submitter_name=v.submitter.full_name if v.submitter else "Unknown",
        status=v.status,
        notes=v.notes,
        link=v.link,
        github_commit_sha=v.github_commit_sha,
        changelog=v.changelog,
        readiness_checklist=v.readiness_checklist,
        is_late=v.is_late,
        submitted_at=v.submitted_at,
        roster_snapshot=v.roster_snapshot or [],
        feedback=v.review.feedback if v.review else None,
        reviewer_name=v.review.reviewer.full_name if (v.review and v.review.reviewer) else None,
        reviewed_at=v.review.completed_at if v.review else None,
        created_at=v.created_at
    )

def build_submission_response(s: Submission) -> SubmissionResponse:
    version_responses = [build_version_response(v) for v in s.versions]
    latest = version_responses[-1] if version_responses else None
    return SubmissionResponse(
        id=s.id,
        project_id=s.project_id,
        round_id=s.round_id,
        round_title=s.round.title if s.round else f"Round #{s.round_id}",
        max_score=float(s.round.max_score) if s.round else 100.0,
        is_round_open=s.round.is_open if s.round else False,
        versions=version_responses,
        latest_version=latest
    )

@router.get("/projects/{project_id}/submissions", response_model=OffsetPaginatedResponse[SubmissionResponse])
def list_project_submissions(
    project_id: int,
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    List submissions and version histories for a project (offset paginated).
    Accessible to current group members and workspace staff.
    """
    project = db.query(Project).filter(Project.id == project_id).first()
    if not project or not can_access_project(db, current_user.id, project):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found or access denied."
        )

    submissions_cache_key = f"{key_project_submissions(project_id)}:l={limit}:o={offset}"
    cached = cache.get(submissions_cache_key)
    if isinstance(cached, dict) and "items" in cached:
        return cached

    base_q = db.query(Submission).filter(Submission.project_id == project.id)
    total = base_q.count()
    submissions = (
        base_q.options(
            joinedload(Submission.round),
            selectinload(Submission.versions).joinedload(SubmissionVersion.submitter),
            selectinload(Submission.versions).joinedload(SubmissionVersion.review).joinedload(Review.reviewer),
        )
        .order_by(Submission.round_id.asc(), Submission.id.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    items = [build_submission_response(s).model_dump(mode="json") for s in submissions]
    result = {"items": items, **build_offset_meta(total, limit, offset)}
    cache.set(
        submissions_cache_key,
        result,
        ttl=settings.CACHE_DEFAULT_TTL,
        tags=[f"project:{project_id}", f"workspace:{project.workspace_id}"]
    )
    return result

@router.post("/projects/{project_id}/rounds/{round_id}/submissions", response_model=SubmissionResponse, status_code=status.HTTP_201_CREATED)
@router.post("/projects/{project_id}/submissions/{round_id}", response_model=SubmissionResponse, status_code=status.HTTP_201_CREATED)
def submit_round_deliverable(
    project_id: int,
    round_id: int,
    sub_in: SubmissionVersionCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student)
):
    """
    Create a submission deliverable (Draft or Submitted).
    - Checks group size >= 2.
    - Checks round is open and workspace is active.
    - If submitted: freezes immutable roster snapshot of current group members.
    - Detects late submissions (submitted_at > round.due_date).
    """
    project_q = db.query(Project).filter(Project.id == project_id)
    if db.get_bind() is not None and db.get_bind().dialect.name == "postgresql":
        project_q = project_q.with_for_update()
    project = project_q.first()
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

    allowed, reason, group = can_submit_to_round(db, current_student.id, project, round_id)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=reason or "Submission disallowed."
        )

    round_obj = db.query(ReviewRound).filter(ReviewRound.id == round_id).first()

    # Find or create root Submission entity safely under project row lock + savepoint
    submission = (
        db.query(Submission)
        .filter(Submission.project_id == project.id, Submission.round_id == round_id)
        .first()
    )
    if not submission:
        try:
            with db.begin_nested():
                submission = Submission(project_id=project.id, round_id=round_id)
                db.add(submission)
                db.flush()
        except IntegrityError:
            submission = (
                db.query(Submission)
                .filter(Submission.project_id == project.id, Submission.round_id == round_id)
                .first()
            )
            if not submission:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Concurrent submission conflict.")

    # Determine next version number strictly using MAX under lock
    max_v = (
        db.query(func.coalesce(func.max(SubmissionVersion.version_number), 0))
        .filter(SubmissionVersion.submission_id == submission.id)
        .scalar()
    )
    version_num = int(max_v or 0) + 1

    has_prior_submitted = (
        db.query(SubmissionVersion)
        .filter(
            SubmissionVersion.submission_id == submission.id,
            SubmissionVersion.status != "DRAFT",
        )
        .first()
        is not None
    )

    if not sub_in.is_draft and has_prior_submitted:
        if not sub_in.readiness_checklist or not sub_in.readiness_checklist.is_complete():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please complete all readiness checklist items before resubmitting.",
            )
        if not sub_in.changelog or not sub_in.changelog.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please provide a brief summary of changes (changelog) before resubmitting.",
            )

    now = datetime.now(timezone.utc)
    if sub_in.is_draft:
        status_val = "DRAFT"
        submitted_at_val = None
        is_late_val = False
        roster_snapshot_val = []
    else:
        status_val = "SUBMITTED"
        submitted_at_val = now
        due_utc = (
            round_obj.due_date.replace(tzinfo=timezone.utc)
            if (round_obj and round_obj.due_date and round_obj.due_date.tzinfo is None)
            else (round_obj.due_date.astimezone(timezone.utc) if round_obj and round_obj.due_date else None)
        )
        is_late_val = (now > due_utc) if due_utc else False
        # Snapshot current active group members in this workspace
        memberships = (
            db.query(GroupMembership)
            .filter(
                GroupMembership.group_id == group.id,
                GroupMembership.workspace_id == project.workspace_id,
                GroupMembership.status == "ACTIVE",
            )
            .all()
        )
        roster_snapshot_val = [
            {"user_id": m.user.id, "full_name": m.user.full_name, "email": m.user.email}
            for m in memberships if m.user
        ]

    version = SubmissionVersion(
        submission_id=submission.id,
        version_number=version_num,
        submitted_by=current_student.id,
        status=status_val,
        notes=sub_in.notes.strip() if sub_in.notes else None,
        link=sub_in.link.strip() if sub_in.link else None,
        github_commit_sha=sub_in.github_commit_sha.strip() if sub_in.github_commit_sha else None,
        changelog=sub_in.changelog.strip() if sub_in.changelog else None,
        readiness_checklist=sub_in.readiness_checklist.model_dump() if sub_in.readiness_checklist else None,
        is_late=is_late_val,
        submitted_at=submitted_at_val,
        roster_snapshot=roster_snapshot_val
    )
    db.add(version)
    db.flush()

    client_ip = request.client.host if request.client else None
    log_audit(
        db=db,
        actor_id=current_student.id,
        action_type="SUBMISSION_SUBMITTED" if not sub_in.is_draft else "SUBMISSION_DRAFT_CREATED",
        entity_type="SUBMISSION_VERSION",
        entity_id=version.id,
        workspace_id=project.workspace_id,
        new_value={
            "submission_id": submission.id,
            "version": version.version_number,
            "status": version.status,
            "is_late": version.is_late,
            "roster_count": len(roster_snapshot_val)
        },
        ip_address=client_ip
    )

    db.commit()
    invalidate_project(project.id, project.workspace_id)
    cache.invalidate_prefix("review:queue")
    db.refresh(submission)

    return build_submission_response(submission)

@router.patch("/submissions/{submission_id}/draft", response_model=SubmissionResponse)
def update_draft_submission(
    submission_id: int,
    draft_in: SubmissionDraftUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student)
):
    """
    Update a draft submission before final submission.
    Submitted versions are immutable and cannot be updated.
    """
    submission = db.query(Submission).filter(Submission.id == submission_id).first()
    if not submission or not submission.project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

    if not can_access_project(db, current_student.id, submission.project):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Access denied.")

    if submission.project.workspace and submission.project.workspace.is_archived:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This workspace is archived. Draft updates are disabled.",
        )

    latest_version = (
        db.query(SubmissionVersion)
        .filter(SubmissionVersion.submission_id == submission.id)
        .order_by(SubmissionVersion.version_number.desc())
        .first()
    )
    if not latest_version or latest_version.status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No active editable draft found. Submitted versions are immutable."
        )

    if draft_in.notes is not None:
        latest_version.notes = draft_in.notes.strip()
    if draft_in.link is not None:
        latest_version.link = draft_in.link.strip()
    if draft_in.github_commit_sha is not None:
        latest_version.github_commit_sha = draft_in.github_commit_sha.strip()
    if draft_in.changelog is not None:
        latest_version.changelog = draft_in.changelog.strip()
    if draft_in.readiness_checklist is not None:
        latest_version.readiness_checklist = draft_in.readiness_checklist.model_dump()

    client_ip = request.client.host if request.client else None
    log_audit(
        db=db,
        actor_id=current_student.id,
        action_type="SUBMISSION_DRAFT_UPDATED",
        entity_type="SUBMISSION_VERSION",
        entity_id=latest_version.id,
        workspace_id=submission.project.workspace_id,
        new_value={"submission_id": submission.id, "version": latest_version.version_number},
        ip_address=client_ip,
    )

    db.commit()
    invalidate_project(submission.project_id, submission.project.workspace_id)
    db.refresh(submission)
    return build_submission_response(submission)

@router.post("/submissions/{submission_id}/submit", response_model=SubmissionResponse)
def finalize_draft_submission(
    submission_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student)
):
    """
    Finalize a draft submission into SUBMITTED status.
    Freezes immutable roster snapshot of active group members.
    """
    submission = db.query(Submission).filter(Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

    allowed, reason, group = can_submit_to_round(db, current_student.id, submission.project, submission.round_id)
    if not allowed:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=reason or "Submission disallowed.")

    latest_version = (
        db.query(SubmissionVersion)
        .filter(SubmissionVersion.submission_id == submission.id)
        .order_by(SubmissionVersion.version_number.desc())
        .first()
    )
    if not latest_version or latest_version.status != "DRAFT":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No draft version found to submit."
        )

    has_prior_submitted = (
        db.query(SubmissionVersion)
        .filter(
            SubmissionVersion.submission_id == submission.id,
            SubmissionVersion.id != latest_version.id,
            SubmissionVersion.status != "DRAFT",
        )
        .first()
        is not None
    )
    if has_prior_submitted:
        checklist_obj = None
        if isinstance(latest_version.readiness_checklist, dict):
            checklist_obj = ReadinessChecklistInput(**latest_version.readiness_checklist)
        if not checklist_obj or not checklist_obj.is_complete():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please complete all readiness checklist items before resubmitting.",
            )
        if not latest_version.changelog or not latest_version.changelog.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please provide a brief summary of changes (changelog) before resubmitting.",
            )

    now = datetime.now(timezone.utc)
    round_obj = submission.round

    # Freeze snapshot
    memberships = (
        db.query(GroupMembership)
        .filter(
            GroupMembership.group_id == group.id,
            GroupMembership.workspace_id == group.workspace_id,
            GroupMembership.status == "ACTIVE",
        )
        .all()
    )
    roster_snapshot_val = [
        {"user_id": m.user.id, "full_name": m.user.full_name, "email": m.user.email}
        for m in memberships if m.user
    ]

    latest_version.status = "SUBMITTED"
    latest_version.submitted_at = now
    due_utc = (
        round_obj.due_date.replace(tzinfo=timezone.utc)
        if (round_obj and round_obj.due_date and round_obj.due_date.tzinfo is None)
        else (round_obj.due_date.astimezone(timezone.utc) if round_obj and round_obj.due_date else None)
    )
    latest_version.is_late = (now > due_utc) if due_utc else False
    latest_version.roster_snapshot = roster_snapshot_val
    latest_version.submitted_by = current_student.id

    client_ip = request.client.host if request.client else None
    log_audit(
        db=db,
        actor_id=current_student.id,
        action_type="SUBMISSION_SUBMITTED",
        entity_type="SUBMISSION_VERSION",
        entity_id=latest_version.id,
        workspace_id=submission.project.workspace_id,
        new_value={
            "submission_id": submission.id,
            "version": latest_version.version_number,
            "is_late": latest_version.is_late,
            "roster_count": len(roster_snapshot_val)
        },
        ip_address=client_ip
    )

    db.commit()
    invalidate_project(submission.project_id, submission.project.workspace_id)
    cache.invalidate_prefix("review:queue")
    db.refresh(submission)
    return build_submission_response(submission)


def _to_comparison_summary(v: SubmissionVersion) -> RevisionComparisonVersionSummary:
    return RevisionComparisonVersionSummary(
        id=v.id,
        version_number=v.version_number,
        status=v.status,
        submitted_at=v.submitted_at,
        submitter_name=v.submitter.full_name if v.submitter else None,
        notes=v.notes,
        link=v.link,
        github_commit_sha=v.github_commit_sha,
        changelog=v.changelog,
        feedback=v.review.feedback if v.review else None,
        reviewer_name=v.review.reviewer.full_name if (v.review and v.review.reviewer) else None,
    )


def _build_status_trail(versions: List[SubmissionVersion]) -> List[str]:
    trail: List[str] = []
    for idx, v in enumerate(versions):
        if idx == 0:
            trail.append(f"Submitted (v{v.version_number})")
        else:
            trail.append(f"Resubmitted (v{v.version_number})")
        if v.status == "REVISION_REQUESTED":
            trail.append("Revision Requested")
        elif v.status == "IN_REVIEW":
            trail.append("In Review")
        elif v.status == "APPROVED":
            trail.append("Re-evaluated (Approved)" if idx > 0 else "Evaluated (Approved)")
    return trail


@router.get("/submissions/{submission_id}/compare", response_model=SubmissionComparisonResponse)
def compare_submission_versions(
    submission_id: int,
    base_version_number: Optional[int] = Query(None, ge=1),
    target_version_number: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Compares two non-draft versions of a submission (defaults to latest vs immediately previous).
    Strictly restricted to current group members of the project and assigned workspace staff.
    """
    submission = (
        db.query(Submission)
        .options(
            joinedload(Submission.project),
            joinedload(Submission.round),
            selectinload(Submission.versions).joinedload(SubmissionVersion.submitter),
            selectinload(Submission.versions).joinedload(SubmissionVersion.review).joinedload(Review.reviewer),
        )
        .filter(Submission.id == submission_id)
        .first()
    )
    if not submission or not submission.project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

    role = (current_user.role or "").lower()
    if role == "student":
        allowed = can_access_project(db, current_user.id, submission.project)
    elif role in ("staff", "teacher"):
        allowed = is_workspace_staff(db, current_user.id, submission.project.workspace_id)
    else:
        allowed = False

    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: you are not authorized to compare this submission.",
        )

    non_draft = sorted(
        [v for v in (submission.versions or []) if v.status != "DRAFT"],
        key=lambda v: v.version_number,
    )
    available_nums = [v.version_number for v in non_draft]
    trail = _build_status_trail(non_draft)
    round_title = submission.round.title if submission.round else f"Round #{submission.round_id}"

    if len(non_draft) < 2:
        return SubmissionComparisonResponse(
            submission_id=submission.id,
            project_id=submission.project_id,
            round_id=submission.round_id,
            round_title=round_title,
            has_previous=False,
            available_versions=available_nums,
            base_version=None,
            target_version=_to_comparison_summary(non_draft[0]) if non_draft else None,
            diffs=[],
            status_trail=trail,
        )

    by_num = {v.version_number: v for v in non_draft}
    target_v = by_num.get(target_version_number) if target_version_number is not None else non_draft[-1]
    if target_v is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Requested target version not found.")

    if base_version_number is not None:
        base_v = by_num.get(base_version_number)
        if base_v is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Requested base version not found.")
    else:
        # Immediately previous non-draft version before target_v
        prior = [v for v in non_draft if v.version_number < target_v.version_number]
        base_v = prior[-1] if prior else non_draft[0]

    if base_v.id == target_v.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot compare a version with itself.")

    fields_spec = [
        ("notes", "Submission Notes"),
        ("link", "Deliverable Link"),
        ("github_commit_sha", "Commit Reference"),
        ("changelog", "Student Changelog"),
    ]
    diffs: List[RevisionFieldDiff] = []
    for attr, label in fields_spec:
        prev_raw = getattr(base_v, attr, None)
        curr_raw = getattr(target_v, attr, None)
        prev_val = prev_raw.strip() if isinstance(prev_raw, str) and prev_raw.strip() else None
        curr_val = curr_raw.strip() if isinstance(curr_raw, str) and curr_raw.strip() else None
        diffs.append(
            RevisionFieldDiff(
                field=attr,
                label=label,
                previous=prev_val,
                current=curr_val,
                changed=(prev_val != curr_val),
                missing=(prev_val is None and curr_val is None),
            )
        )

    return SubmissionComparisonResponse(
        submission_id=submission.id,
        project_id=submission.project_id,
        round_id=submission.round_id,
        round_title=round_title,
        has_previous=True,
        available_versions=available_nums,
        base_version=_to_comparison_summary(base_v),
        target_version=_to_comparison_summary(target_v),
        diffs=diffs,
        status_trail=trail,
    )
