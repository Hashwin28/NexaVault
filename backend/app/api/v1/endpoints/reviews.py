from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session, joinedload, selectinload
from sqlalchemy import asc, exists
from app.api.deps import get_db, get_current_staff
from app.core.pagination import DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT, OffsetPaginatedResponse, build_offset_meta
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceStaff
from app.models.project import Project
from app.models.group import Group, GroupMembership
from app.models.review import ReviewRound, Submission, SubmissionVersion, Review, ResultEntry
from app.schemas.review import (
    QueueItemResponse,
    ReviewEvaluationInput,
    ReviewEvaluationResponse,
)
from app.core.permissions import can_review_submission, is_workspace_staff
from app.domain.results_state_machine import (
    MarkAction,
    MarkSource,
    ResultsDomainError,
    RowStatus,
    require_draft_for_edit,
    to_exact_decimal,
    validate_score_bounds,
)
from app.services.audit_service import append_mark_history, log_audit
from app.services.results_service import publish_round_atomic
from app.core.cache import (
    cache,
    key_review_queue,
    invalidate_project,
    invalidate_results,
    invalidate_workspace,
)

router = APIRouter(prefix="/reviews", tags=["Reviews"])

@router.get("/queue", response_model=OffsetPaginatedResponse[QueueItemResponse])
def get_review_queue(
    status_filter: Optional[str] = Query(None, description="Queue filter: 'PENDING', 'IN_REVIEW', 'EVALUATED', 'PUBLISHED', or 'ALL'"),
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT, description="Maximum number of queue items to return"),
    offset: int = Query(0, ge=0, description="Queue pagination offset"),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff review queue across workspaces the staff is authorized to manage.
    Ordered deterministically by Review Round due_date ASC, submitted_at ASC, created_at ASC, id ASC.
    Uses eager loading and SQL EXISTS filtering (zero N+1, accurate pagination totals).
    """
    c_key = f"{key_review_queue(current_staff.id, limit, offset)}:{status_filter or 'pending'}"
    cached = cache.get(c_key)
    if isinstance(cached, dict) and "items" in cached:
        return OffsetPaginatedResponse(
            items=[QueueItemResponse(**x) for x in cached["items"]],
            total=cached["total"],
            limit=cached["limit"],
            offset=cached["offset"],
            page=cached["page"],
            total_pages=cached["total_pages"],
        )

    staff_entries = db.query(WorkspaceStaff.workspace_id).filter(WorkspaceStaff.user_id == current_staff.id).all()
    ws_ids = {s[0] for s in staff_entries}
    owned = db.query(Workspace.id).filter(Workspace.owner_id == current_staff.id).all()
    for (oid,) in owned:
        ws_ids.add(oid)

    if not ws_ids:
        return OffsetPaginatedResponse(items=[], **build_offset_meta(0, limit, offset))

    query = (
        db.query(SubmissionVersion)
        .join(Submission, SubmissionVersion.submission_id == Submission.id)
        .join(Project, Submission.project_id == Project.id)
        .join(ReviewRound, Submission.round_id == ReviewRound.id)
        .filter(Project.workspace_id.in_(ws_ids))
    )

    released_exists = exists().where(
        Review.submission_version_id == SubmissionVersion.id,
        ResultEntry.review_id == Review.id,
        ResultEntry.is_released == True,
    )

    if status_filter == "PENDING":
        query = query.filter(
            SubmissionVersion.status.in_(["SUBMITTED", "NEW_SUBMISSION"]),
            SubmissionVersion.claimed_by_id.is_(None),
        )
    elif status_filter == "IN_REVIEW":
        query = query.filter(
            (SubmissionVersion.status == "IN_REVIEW") | (
                SubmissionVersion.claimed_by_id.isnot(None) & SubmissionVersion.status.in_(["SUBMITTED", "NEW_SUBMISSION"])
            )
        )
    elif status_filter == "EVALUATED":
        query = query.filter(
            SubmissionVersion.status.in_(["APPROVED", "REVISION_REQUESTED"]),
            ~released_exists,
        )
    elif status_filter == "PUBLISHED":
        query = query.filter(
            SubmissionVersion.status.in_(["APPROVED", "REVISION_REQUESTED"]),
            released_exists,
        )
    elif status_filter == "ALL":
        pass
    else:
        query = query.filter(SubmissionVersion.status.in_(["SUBMITTED", "IN_REVIEW", "NEW_SUBMISSION"]))

    total = query.count()
    versions = (
        query.options(
            joinedload(SubmissionVersion.submitter),
            joinedload(SubmissionVersion.claimed_by),
            joinedload(SubmissionVersion.submission).joinedload(Submission.round),
            joinedload(SubmissionVersion.submission).joinedload(Submission.project).joinedload(Project.workspace),
            joinedload(SubmissionVersion.submission).joinedload(Submission.project).joinedload(Project.group),
            joinedload(SubmissionVersion.review).selectinload(Review.result_entries).joinedload(ResultEntry.student),
        )
        .order_by(
            asc(ReviewRound.due_date),
            asc(SubmissionVersion.submitted_at),
            asc(SubmissionVersion.created_at),
            asc(SubmissionVersion.id),
        )
        .offset(offset)
        .limit(limit)
        .all()
    )

    result = []
    for ver in versions:
        sub = ver.submission
        proj = sub.project
        round_obj = sub.round
        workspace = proj.workspace
        group = proj.group if proj else None

        submitter_name = ver.submitter.full_name if ver.submitter else None
        claimed_name = ver.claimed_by.full_name if ver.claimed_by else None

        rev = ver.review
        results_released = any(re.is_released for re in rev.result_entries) if (rev and rev.result_entries) else False

        scores_data = None
        if rev and rev.result_entries:
            scores_data = [
                {
                    "student_id": re.student_id,
                    "student_name": re.student.full_name if re.student else None,
                    "score": float(re.score) if re.score is not None else None,
                    "feedback": re.feedback,
                    "is_released": re.is_released,
                    "released_at": re.released_at.isoformat() if re.released_at else None,
                }
                for re in rev.result_entries
            ]

        result.append(
            QueueItemResponse(
                version_id=ver.id,
                submission_id=sub.id,
                project_id=proj.id,
                project_name=proj.name,
                workspace_id=workspace.id,
                workspace_name=workspace.name,
                group_id=group.id if group else None,
                group_name=group.name if group else None,
                group_code=group.code if group else None,
                round_id=round_obj.id,
                round_title=round_obj.title,
                round_due_date=round_obj.due_date,
                round_max_score=float(round_obj.max_score) if round_obj and round_obj.max_score is not None else 100.0,
                version_number=ver.version_number,
                status=ver.status,
                submitted_by=ver.submitted_by,
                submitter_name=submitter_name,
                submitted_at=ver.submitted_at,
                claimed_by_id=ver.claimed_by_id,
                claimed_by_name=claimed_name,
                is_late=ver.is_late,
                results_released=results_released,
                github_commit_sha=ver.github_commit_sha,
                submission_notes=ver.notes,
                deliverable_link=ver.link,
                changelog=ver.changelog,
                has_previous_version=ver.version_number > 1,
                evaluation_verdict=rev.status if rev else None,
                evaluation_feedback=rev.feedback if rev else None,
                reviewed_at=rev.completed_at if rev else None,
                roster_snapshot=ver.roster_snapshot or [],
                scores=scores_data,
            )
        )

    env = OffsetPaginatedResponse(items=result, **build_offset_meta(total, limit, offset))
    cache.set(c_key, env.model_dump(), ttl=30, tags=["review:queue"])
    return env

@router.post("/{version_id}/claim")
def claim_submission(
    version_id: int,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff claims a submission version for review using PostgreSQL row-level locking.
    """
    if not can_review_submission(db, current_staff.id, version_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission version not found or access denied."
        )

    # Row-level lock on PostgreSQL
    version = (
        db.query(SubmissionVersion)
        .filter(SubmissionVersion.id == version_id)
        .with_for_update(skip_locked=True)
        .first()
    )

    if not version:
        # Check if version exists or was locked/claimed by another process
        existing = db.query(SubmissionVersion).filter(SubmissionVersion.id == version_id).first()
        if existing and existing.claimed_by_id and existing.claimed_by_id != current_staff.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Submission version already claimed by staff user #{existing.claimed_by_id}."
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission version not found or lock unavailable."
        )

    if version.claimed_by_id and version.claimed_by_id != current_staff.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Submission version already claimed by staff user #{version.claimed_by_id}."
        )

    version.claimed_by_id = current_staff.id
    version.status = "IN_REVIEW"

    # Create/update review record
    review = db.query(Review).filter(Review.submission_version_id == version_id).first()
    if not review:
        review = Review(
            submission_version_id=version_id,
            reviewer_id=current_staff.id,
            status="IN_REVIEW",
            claimed_at=datetime.now(timezone.utc),
        )
        db.add(review)
    else:
        review.reviewer_id = current_staff.id
        review.status = "IN_REVIEW"
        review.claimed_at = datetime.now(timezone.utc)

    proj = version.submission.project

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="submission_claimed",
        entity_type="submission_version",
        entity_id=version.id,
        workspace_id=proj.workspace_id,
    )

    db.commit()
    db.refresh(version)
    cache.invalidate_prefix("review:queue")

    return {"message": f"Submission version {version_id} claimed successfully.", "version_id": version_id, "claimed_by": current_staff.id}

@router.post("/{version_id}/release-claim")
def release_submission_claim(
    version_id: int,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff releases claim on a submission version.
    """
    if not can_review_submission(db, current_staff.id, version_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission version not found or access denied."
        )

    version = db.query(SubmissionVersion).filter(SubmissionVersion.id == version_id).first()
    if not version:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission version not found.")

    version.claimed_by_id = None
    if version.status == "IN_REVIEW":
        version.status = "SUBMITTED"

    review = db.query(Review).filter(Review.submission_version_id == version_id).first()
    if review:
        review.status = "NEW_SUBMISSION"
        review.reviewer_id = None

    proj = version.submission.project

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="submission_claim_released",
        entity_type="submission_version",
        entity_id=version.id,
        workspace_id=proj.workspace_id,
    )

    db.commit()
    cache.invalidate_prefix("review:queue")
    return {"message": f"Claim released for submission version {version_id}."}

@router.post("/{version_id}/evaluate", response_model=ReviewEvaluationResponse)
def evaluate_submission(
    version_id: int,
    payload: ReviewEvaluationInput,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Staff evaluates a submission version.
    Verdict: 'APPROVED' or 'REVISION_REQUESTED'.
    If APPROVED: score MUST be provided for EVERY student in roster_snapshot!
    """
    if not can_review_submission(db, current_staff.id, version_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission version not found or access denied."
        )

    version = db.query(SubmissionVersion).filter(SubmissionVersion.id == version_id).first()
    if not version:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission version not found.")

    verdict = payload.verdict.upper()
    if verdict not in ["APPROVED", "REVISION_REQUESTED"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verdict must be 'APPROVED' or 'REVISION_REQUESTED'."
        )

    submission = version.submission
    round_obj = submission.round
    require_draft_for_edit(round_obj.result_status, operation="evaluate and update marks")
    max_score = Decimal(str(round_obj.max_score)).quantize(Decimal("0.01"))
    proj = submission.project

    review = db.query(Review).filter(Review.submission_version_id == version_id).first()
    if not review:
        review = Review(
            submission_version_id=version_id,
            reviewer_id=current_staff.id,
            status=verdict,
            feedback=payload.feedback,
            completed_at=datetime.now(timezone.utc),
        )
        db.add(review)
        db.flush()
    else:
        review.reviewer_id = current_staff.id
        review.status = verdict
        review.feedback = payload.feedback
        review.completed_at = datetime.now(timezone.utc)

    created_scores = []

    if verdict == "APPROVED":
        # Check roster
        roster = version.roster_snapshot or []
        roster_user_ids = {item.get("id") or item.get("user_id") for item in roster if item.get("id") or item.get("user_id")}
        
        # If roster empty, fallback to active project members in this workspace
        if not roster_user_ids:
            memberships = (
                db.query(GroupMembership)
                .filter(
                    GroupMembership.group_id == proj.group_id,
                    GroupMembership.workspace_id == proj.workspace_id,
                    GroupMembership.status == "ACTIVE",
                )
                .all()
            )
            roster_user_ids = {m.user_id for m in memberships}

        scores_input = payload.student_scores or []
        submitted_user_ids = {s.user_id for s in scores_input}

        if roster_user_ids and submitted_user_ids != roster_user_ids:
            missing = roster_user_ids - submitted_user_ids
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Individual scores must be provided for every roster member. Missing student IDs: {list(missing)}"
            )

        for s_in in scores_input:
            score_dec = to_exact_decimal(s_in.score, field_name="score")
            validate_score_bounds(score_dec, max_score, label=f"Score for user {s_in.user_id}")

            # Check if result entry exists
            existing_result = (
                db.query(ResultEntry)
                .filter(ResultEntry.round_id == round_obj.id, ResultEntry.student_id == s_in.user_id)
                .first()
            )
            if existing_result:
                old_sc = Decimal(str(existing_result.score)).quantize(Decimal("0.01")) if existing_result.score is not None else None
                old_st = existing_result.row_status
                existing_result.review_id = review.id
                existing_result.workspace_id = proj.workspace_id
                existing_result.score = score_dec
                existing_result.row_status = RowStatus.ENTERED.value
                existing_result.feedback = s_in.feedback or payload.feedback
                existing_result.version = int(existing_result.version or 1) + 1
                existing_result.updated_at = datetime.now(timezone.utc)
                target_entry = existing_result
                h_action = MarkAction.UPDATE.value if old_sc is not None else MarkAction.SET.value
            else:
                old_sc = None
                old_st = RowStatus.NOT_STARTED.value
                res_entry = ResultEntry(
                    workspace_id=proj.workspace_id,
                    review_id=review.id,
                    student_id=s_in.user_id,
                    round_id=round_obj.id,
                    score=score_dec,
                    row_status=RowStatus.ENTERED.value,
                    feedback=s_in.feedback or payload.feedback,
                    is_released=False,
                    version=1,
                )
                db.add(res_entry)
                db.flush()
                target_entry = res_entry
                h_action = MarkAction.SET.value

            append_mark_history(
                db,
                workspace_id=proj.workspace_id,
                round_id=round_obj.id,
                result_entry_id=target_entry.id,
                student_id=s_in.user_id,
                actor_id=current_staff.id,
                source=MarkSource.REVIEW_EVAL.value,
                action=h_action,
                old_value=old_sc,
                new_value=score_dec,
                old_row_status=old_st,
                new_row_status=RowStatus.ENTERED.value,
            )
            created_scores.append({"student_id": s_in.user_id, "score": float(score_dec), "feedback": s_in.feedback or payload.feedback})

        round_obj.last_edited_by_id = current_staff.id
        round_obj.version = int(round_obj.version or 1) + 1
        version.status = "APPROVED"

        log_audit(
            db=db,
            actor_id=current_staff.id,
            action_type="review_completed",
            entity_type="review",
            entity_id=review.id,
            workspace_id=proj.workspace_id,
            new_value={"verdict": "APPROVED", "scores": created_scores},
        )
        log_audit(
            db=db,
            actor_id=current_staff.id,
            action_type="score_entered",
            entity_type="submission_version",
            entity_id=version.id,
            workspace_id=proj.workspace_id,
            new_value={"scores": created_scores},
        )
    else:
        # REVISION_REQUESTED
        version.status = "REVISION_REQUESTED"
        log_audit(
            db=db,
            actor_id=current_staff.id,
            action_type="revision_requested",
            entity_type="review",
            entity_id=review.id,
            workspace_id=proj.workspace_id,
            new_value={"verdict": "REVISION_REQUESTED", "feedback": payload.feedback},
        )

    db.commit()
    db.refresh(version)
    cache.invalidate_prefix("review:queue")
    invalidate_project(proj.id, proj.workspace_id)
    invalidate_results()
    cache.invalidate_prefix("project:progress:")

    return ReviewEvaluationResponse(
        version_id=version.id,
        status=version.status,
        verdict=verdict,
        feedback=payload.feedback,
        scores=created_scores,
    )

@router.post("/{version_id}/release-results", status_code=status.HTTP_200_OK)
def release_results(
    version_id: int,
    confirm: bool = Query(default=False, description="Explicit confirmation required to publish round results."),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """
    Legacy release endpoint routed strictly through the Stage 4 round publication state machine.
    Cannot bypass APPROVED status or confirmation checks.
    """
    if not can_review_submission(db, current_staff.id, version_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission version not found or access denied."
        )

    version = db.query(SubmissionVersion).filter(SubmissionVersion.id == version_id).first()
    if not version:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission version not found.")

    review = db.query(Review).filter(Review.submission_version_id == version_id).first()
    if not review:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Submission version has not been evaluated yet."
        )

    proj = version.submission.project
    round_obj = version.submission.round
    res = publish_round_atomic(
        db,
        proj.workspace_id,
        round_obj.id,
        current_staff.id,
        confirm=confirm,
    )
    cache.invalidate_prefix("review:queue")
    invalidate_project(proj.id, proj.workspace_id)
    return {
        "message": res.message,
        "released_count": res.published_count,
        "already_published": res.already_published,
        "snapshot_id": res.snapshot_id,
    }
