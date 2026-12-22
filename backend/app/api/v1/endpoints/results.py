import csv
import io
from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional, Tuple

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_current_staff, get_current_student, get_db
from app.core.cache import cache, invalidate_results, invalidate_workspace
from app.core.config import settings
from app.core.pagination import (
    CursorPaginatedResponse,
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    build_offset_meta,
)
from app.core.permissions import can_access_workspace, can_correct_result
from app.core.rate_limit import limiter
from app.domain.results_state_machine import (
    QUANT_2DP,
    ResultsDomainError,
    RoundAction,
    RoundStatus,
    RowStatus,
    compute_percentage_decimal,
    compute_weighted_contribution_decimal,
)
from app.models.group import GroupMembership
from app.models.project import Project
from app.models.review import (
    ResultCorrection,
    ResultEntry,
    Review,
    ReviewRound,
    Submission,
    SubmissionVersion,
)
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceGroup
from app.schemas.result import (
    AssessmentComponentSchema,
    AssessmentComponentsUpdateRequest,
    ClearStudentMarksRequest,
    MarkHistoryCursorResponse,
    PublicationSnapshotResponse,
    PublishRoundRequest,
    PublishRoundResultsResponse,
    ResultCorrectionCreate,
    ResultCorrectionResponse,
    ResultHistoryItem,
    RoundColumnHeader,
    RoundGroupResultsResponse,
    RoundLifecycleActionRequest,
    RoundLifecycleEventResponse,
    RoundLifecycleResponse,
    RoundMarksBulkSaveRequest,
    RoundMarksBulkSaveResponse,
    RowMetaUpdateRequest,
    StaffResultsOverviewResponse,
    StudentGroupResultsResponse,
    StudentResultDetailResponse,
    StudentResultResponse,
    StudentResultsSummary,
    StudentRoundOverviewItem,
    StudentRoundScoreDetail,
    StudentWorkspaceResultGroup,
    WorkspaceResultsResponse,
    WorkspaceResultsSummaryStats,
    WorkspaceStudentResultItem,
)
from app.services.audit_service import log_audit
from app.services.results_service import (
    clear_student_marks,
    configure_round_components,
    correct_result_entry,
    get_round_group_results,
    get_round_publication_snapshot,
    get_staff_results_overview,
    get_student_group_results,
    get_student_result_detail,
    import_round_marks_csv,
    list_round_lifecycle_events,
    list_round_mark_history,
    publish_round_atomic,
    save_round_marks,
    transition_round_lifecycle,
    update_student_row_meta,
)

router = APIRouter()


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _dec(val, default: Decimal = Decimal("0.00")) -> Decimal:
    if val is None:
        return default
    return (val if isinstance(val, Decimal) else Decimal(str(val))).quantize(QUANT_2DP)


def _build_result_history(entry: ResultEntry, corrections_by_entry: dict) -> List[ResultHistoryItem]:
    items: List[ResultHistoryItem] = []
    if entry.is_released and entry.released_at:
        items.append(
            ResultHistoryItem(
                event_type="PUBLISHED",
                timestamp=_ensure_utc(entry.released_at),
                actor_name=entry.review.reviewer.full_name if (entry.review and entry.review.reviewer) else None,
                new_score=_dec(entry.score) if entry.score is not None else None,
                reason="Published to student",
            )
        )
    for corr in corrections_by_entry.get(entry.id, []):
        items.append(
            ResultHistoryItem(
                event_type="CORRECTED",
                timestamp=_ensure_utc(corr.created_at),
                actor_name=corr.corrected_by.full_name if corr.corrected_by else None,
                old_score=_dec(corr.old_score),
                new_score=_dec(corr.new_score),
                reason=corr.reason,
            )
        )
    items.sort(key=lambda x: x.timestamp or datetime.min.replace(tzinfo=timezone.utc))
    return items


# --- HELPER FOR WORKSPACE RESULTS COMPILATION (EXACT DECIMAL, ZERO CACHE) ---

def build_workspace_results(
    db: Session,
    workspace_id: str,
    staff_id: int,
) -> Tuple[Workspace, List[RoundColumnHeader], List[WorkspaceStudentResultItem], WorkspaceResultsSummaryStats]:
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied.",
        )

    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    rounds = (
        db.query(ReviewRound)
        .filter(ReviewRound.workspace_id == workspace_id)
        .order_by(ReviewRound.order_index.asc(), ReviewRound.id.asc())
        .all()
    )
    total_possible_max = sum((_dec(r.max_score) for r in rounds), Decimal("0.00"))
    total_weight_configured = sum((_dec(r.weight, Decimal("20.00")) for r in rounds), Decimal("0.00"))
    weight_warning = (
        f"Configured round weights sum to {total_weight_configured:.1f}% instead of 100%."
        if rounds and abs(total_weight_configured - Decimal("100.00")) > Decimal("0.01")
        else None
    )

    enrolled_groups = (
        db.query(WorkspaceGroup)
        .options(joinedload(WorkspaceGroup.group))
        .filter(WorkspaceGroup.workspace_id == workspace_id)
        .order_by(WorkspaceGroup.group_id.asc())
        .all()
    )
    group_ids = [eg.group_id for eg in enrolled_groups if eg.group and not eg.group.is_deleted]
    group_num_by_id = {gid: idx for idx, gid in enumerate(group_ids, 1)}

    projects = (
        db.query(Project)
        .filter(Project.workspace_id == workspace_id, Project.group_id.in_(group_ids))
        .all()
    ) if group_ids else []
    project_by_group = {p.group_id: p for p in projects}
    project_ids = [p.id for p in projects]

    submissions = (
        db.query(Submission)
        .options(
            joinedload(Submission.versions)
            .joinedload(SubmissionVersion.review)
            .joinedload(Review.reviewer)
        )
        .filter(Submission.project_id.in_(project_ids))
        .all()
    ) if project_ids else []
    latest_version_by_proj_round = {}
    for sub in submissions:
        if sub.versions:
            latest_v = max(sub.versions, key=lambda v: v.version_number)
            latest_version_by_proj_round[(sub.project_id, sub.round_id)] = latest_v

    round_ids = [r.id for r in rounds]
    result_entries = (
        db.query(ResultEntry)
        .options(joinedload(ResultEntry.review).joinedload(Review.reviewer))
        .filter(ResultEntry.round_id.in_(round_ids), ResultEntry.workspace_id == workspace_id)
        .all()
    ) if round_ids else []
    result_entry_by_round_student = {(re.round_id, re.student_id): re for re in result_entries}
    entry_ids = [re.id for re in result_entries]
    corrections_by_entry = {}
    if entry_ids:
        corrections = (
            db.query(ResultCorrection)
            .options(joinedload(ResultCorrection.corrected_by))
            .filter(ResultCorrection.result_entry_id.in_(entry_ids))
            .order_by(ResultCorrection.created_at.asc(), ResultCorrection.id.asc())
            .all()
        )
        for corr in corrections:
            corrections_by_entry.setdefault(corr.result_entry_id, []).append(corr)

    entries_by_round = {}
    for re_item in result_entries:
        entries_by_round.setdefault(re_item.round_id, []).append(re_item)

    round_headers = []
    for r in rounds:
        r_entries = entries_by_round.get(r.id, [])
        graded_cnt = len([e for e in r_entries if e.score is not None or e.row_status == RowStatus.ABSENT.value])
        released_cnt = len([e for e in r_entries if e.is_released])
        is_rel = (r.result_status in (RoundStatus.PUBLISHED.value, RoundStatus.CORRECTED.value)) or (
            graded_cnt > 0 and released_cnt == graded_cnt
        )
        round_headers.append(
            RoundColumnHeader(
                id=r.id,
                title=r.title,
                order_index=r.order_index,
                max_score=_dec(r.max_score),
                is_open=r.is_open,
                weight=_dec(r.weight, Decimal("20.00")),
                description=r.description,
                is_released=is_rel,
                released_count=released_cnt,
                graded_count=graded_cnt,
                total_count=0,
                result_status=(r.result_status or RoundStatus.DRAFT.value),
                version=int(r.version or 1),
            )
        )

    memberships = (
        db.query(GroupMembership)
        .options(joinedload(GroupMembership.user), joinedload(GroupMembership.group))
        .filter(
            GroupMembership.group_id.in_(group_ids),
            GroupMembership.workspace_id == workspace_id,
            GroupMembership.status == "ACTIVE",
        )
        .all()
    ) if group_ids else []
    memberships.sort(
        key=lambda m: (
            m.group_id,
            ((m.user.roll_number or m.user.email).lower() if m.user else ""),
            m.user_id,
        )
    )

    students_list = []
    total_pct_sum = Decimal("0.00")
    completed_count = 0
    passed_count = 0

    for m in memberships:
        user = m.user
        group = m.group
        if not user or not group:
            continue

        proj = project_by_group.get(group.id)
        project_topic = proj.name if proj else "No Project Initialized"
        project_id = proj.id if proj else None
        roll_num = user.roll_number or user.email.split("@")[0]

        student_round_results = {}
        graded_rounds_count = 0
        total_student_marks = Decimal("0.00")
        total_weighted_marks = Decimal("0.00")

        for r in rounds:
            r_max = _dec(r.max_score)
            r_weight = _dec(r.weight, Decimal("20.00"))
            re_item = result_entry_by_round_student.get((r.id, user.id))
            latest_v = latest_version_by_proj_round.get((project_id, r.id)) if project_id else None

            if re_item and re_item.score is not None:
                score_val = _dec(re_item.score)
                total_student_marks += score_val
                contrib = compute_weighted_contribution_decimal(score_val, r_max, r_weight)
                total_weighted_marks += contrib
                graded_rounds_count += 1
                pct = compute_percentage_decimal(score_val, r_max)
                fb = re_item.feedback or (re_item.review.feedback if re_item.review else None) or (
                    latest_v.review.feedback if (latest_v and latest_v.review) else None
                )
                reviewer = (re_item.review.reviewer.full_name if (re_item.review and re_item.review.reviewer) else None) or (
                    latest_v.review.reviewer.full_name if (latest_v and latest_v.review and latest_v.review.reviewer) else None
                )
                rev_date = (re_item.review.completed_at if re_item.review else None) or re_item.created_at
                is_rel = bool(re_item.is_released)

                student_round_results[str(r.id)] = StudentRoundScoreDetail(
                    round_id=r.id,
                    round_title=r.title,
                    score=score_val,
                    max_score=r_max,
                    weight=r_weight,
                    weighted_contribution=contrib,
                    criteria=r.description,
                    percentage=pct,
                    feedback=fb,
                    reviewer_id=re_item.review.reviewer_id if re_item.review else None,
                    reviewer_name=reviewer,
                    review_date=rev_date,
                    status="GRADED",
                    row_status=re_item.row_status,
                    is_flagged=bool(re_item.is_flagged),
                    flagged_reason=re_item.flagged_reason,
                    is_withheld=bool(re_item.is_withheld),
                    withheld_reason=re_item.withheld_reason,
                    is_released=is_rel,
                    released_at=re_item.released_at,
                    result_entry_id=re_item.id,
                    version=int(re_item.version or 1),
                    history=_build_result_history(re_item, corrections_by_entry),
                )
            elif re_item:
                fb = re_item.feedback or (re_item.review.feedback if re_item.review else None) or (
                    latest_v.review.feedback if (latest_v and latest_v.review) else None
                )
                reviewer = (re_item.review.reviewer.full_name if (re_item.review and re_item.review.reviewer) else None) or (
                    latest_v.review.reviewer.full_name if (latest_v and latest_v.review and latest_v.review.reviewer) else None
                )
                rev_date = (re_item.review.completed_at if re_item.review else None) or re_item.created_at
                is_rel = bool(re_item.is_released)

                student_round_results[str(r.id)] = StudentRoundScoreDetail(
                    round_id=r.id,
                    round_title=r.title,
                    score=None,
                    max_score=r_max,
                    weight=r_weight,
                    weighted_contribution=None,
                    criteria=r.description,
                    percentage=None,
                    feedback=fb,
                    reviewer_id=re_item.review.reviewer_id if re_item.review else None,
                    reviewer_name=reviewer,
                    review_date=rev_date,
                    status="ABSENT" if re_item.row_status == RowStatus.ABSENT.value else "PENDING",
                    row_status=re_item.row_status,
                    is_flagged=bool(re_item.is_flagged),
                    flagged_reason=re_item.flagged_reason,
                    is_withheld=bool(re_item.is_withheld),
                    withheld_reason=re_item.withheld_reason,
                    is_released=is_rel,
                    released_at=re_item.released_at,
                    result_entry_id=re_item.id,
                    version=int(re_item.version or 1),
                    history=_build_result_history(re_item, corrections_by_entry),
                )
            elif latest_v:
                rev = latest_v.review
                rev_status = rev.status if rev else latest_v.status
                student_round_results[str(r.id)] = StudentRoundScoreDetail(
                    round_id=r.id,
                    round_title=r.title,
                    score=None,
                    max_score=r_max,
                    weight=r_weight,
                    weighted_contribution=None,
                    criteria=r.description,
                    percentage=None,
                    feedback=rev.feedback if rev else None,
                    reviewer_id=rev.reviewer_id if rev else None,
                    reviewer_name=rev.reviewer.full_name if (rev and rev.reviewer) else None,
                    review_date=rev.completed_at if rev else None,
                    status=rev_status or "SUBMITTED",
                    row_status=RowStatus.NOT_STARTED.value,
                    is_released=False,
                    released_at=None,
                    result_entry_id=None,
                )
            else:
                now_utc = datetime.now(timezone.utc)
                due_utc = _ensure_utc(r.due_date)
                is_past_due = bool(due_utc and due_utc < now_utc)
                missing_status = "MISSING" if (is_past_due or not r.is_open) else "NOT_SUBMITTED"
                student_round_results[str(r.id)] = StudentRoundScoreDetail(
                    round_id=r.id,
                    round_title=r.title,
                    score=None,
                    max_score=r_max,
                    weight=r_weight,
                    weighted_contribution=None,
                    criteria=r.description,
                    percentage=None,
                    feedback=None,
                    reviewer_id=None,
                    reviewer_name=None,
                    review_date=None,
                    status=missing_status,
                    row_status=RowStatus.NOT_STARTED.value,
                    is_released=False,
                    released_at=None,
                    result_entry_id=None,
                )

        total_rounds_num = len(rounds)
        if total_rounds_num > 0 and graded_rounds_count == total_rounds_num:
            completion_status = "COMPLETED"
            completed_count += 1
        elif graded_rounds_count > 0:
            completion_status = "IN_PROGRESS"
        else:
            completion_status = "PENDING"

        if total_weight_configured > Decimal("0"):
            student_pct = compute_percentage_decimal(total_weighted_marks, total_weight_configured)
        else:
            student_pct = compute_percentage_decimal(total_student_marks, total_possible_max)
        total_pct_sum += student_pct

        if completion_status == "COMPLETED":
            if student_pct >= Decimal("60.00"):
                final_status = "PASS"
                passed_count += 1
            else:
                final_status = "FAIL"
        else:
            final_status = "INCOMPLETE" if graded_rounds_count > 0 else "PENDING"

        students_list.append(
            WorkspaceStudentResultItem(
                student_id=user.id,
                student_name=user.full_name,
                student_email=user.email,
                roll_number=roll_num,
                group_id=group.id,
                group_number=group_num_by_id.get(group.id, 1),
                group_name=group.name,
                group_code=group.code,
                project_id=project_id,
                project_topic=project_topic,
                rounds=student_round_results,
                total_marks=total_student_marks.quantize(QUANT_2DP),
                max_marks=total_possible_max.quantize(QUANT_2DP),
                weighted_total=total_weighted_marks.quantize(QUANT_2DP),
                weighted_max_possible=total_weight_configured.quantize(QUANT_2DP),
                percentage=student_pct,
                review_completion_status=completion_status,
                final_result_status=final_status,
            )
        )

    total_students = len(students_list)
    total_groups = len(group_ids)
    avg_pct = (total_pct_sum / Decimal(total_students)).quantize(QUANT_2DP) if total_students > 0 else Decimal("0.00")
    if completed_count > 0:
        pass_rate = ((Decimal(passed_count) / Decimal(completed_count)) * Decimal("100")).quantize(QUANT_2DP)
    elif total_students > 0:
        pass_rate = ((Decimal(passed_count) / Decimal(total_students)) * Decimal("100")).quantize(QUANT_2DP)
    else:
        pass_rate = Decimal("0.00")

    summary = WorkspaceResultsSummaryStats(
        total_students=total_students,
        total_groups=total_groups,
        completed_students=completed_count,
        average_percentage=avg_pct,
        pass_rate=pass_rate,
        total_weight_configured=total_weight_configured.quantize(QUANT_2DP),
        weight_warning=weight_warning,
    )
    for rh in round_headers:
        rh.total_count = total_students

    return ws, round_headers, students_list, summary


# --- WORKSPACE RESULTS DASHBOARD & STREAMING CSV EXPORT ---

@router.get("/workspace/{workspace_id}", response_model=WorkspaceResultsResponse)
def get_workspace_results_dashboard(
    workspace_id: str,
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    ws, rounds, students, summary = build_workspace_results(db, workspace_id, current_staff.id)
    total = len(students)
    page_students = students[offset : offset + limit]
    return WorkspaceResultsResponse(
        workspace_id=ws.id,
        workspace_name=ws.name,
        total_weight_configured=summary.total_weight_configured,
        weight_warning=summary.weight_warning,
        rounds=rounds,
        students=page_students,
        summary=summary,
        **build_offset_meta(total, limit, offset),
    )


def _sanitize_csv_cell(value) -> str:
    """Prevent CSV formula injection (DDE/Excel/Calc) by prefixing dangerous leading characters."""
    if value is None:
        return ""
    text_val = str(value)
    if text_val and text_val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text_val
    return text_val


@router.get("/workspace/{workspace_id}/export-csv")
def export_workspace_results_csv(
    workspace_id: str,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """Streaming UTF-8 BOM CSV export with formula-injection neutralization and row cap."""
    ws, rounds, students, _summary = build_workspace_results(db, workspace_id, current_staff.id)
    if len(students) > settings.CSV_EXPORT_MAX_ROWS:
        raise ResultsDomainError(
            400,
            "EXPORT_ROW_LIMIT_EXCEEDED",
            f"Export exceeds maximum allowed row count ({settings.CSV_EXPORT_MAX_ROWS}). Filter by round or group.",
        )

    export_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    clean_ws_id = ws.id.replace("/", "_").replace("\\", "_")
    filename = f"NexaVault_Results_{clean_ws_id}_{export_date}.csv"

    log_audit(
        db=db,
        actor_id=current_staff.id,
        action_type="results_exported_csv",
        category="ASSESSMENT",
        status="SUCCESS",
        entity_type="workspace",
        entity_id=None,
        workspace_id=ws.id,
        resource_name=f"Workspace Results CSV ({filename})",
        description=f"Staff exported workspace results CSV containing {len(students)} student rows",
        details=f"Exported {len(students)} student records for workspace {ws.id}",
    )
    db.commit()

    def _generate_csv():
        buf = io.StringIO()
        writer = csv.writer(buf, quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
        headers = ["Group Number", "Group Name", "Project Topic", "Student Name", "Roll Number"]
        for idx, _r in enumerate(rounds, 1):
            headers.extend([
                f"Review Round {idx} Marks",
                f"Review Round {idx} Feedback",
                f"Review Round {idx} Reviewer",
                f"Review Round {idx} Date",
            ])
        headers.extend([
            "Individual Total Marks",
            "Maximum Possible Marks",
            "Percentage",
            "Review Completion Status",
            "Final Result Status",
        ])
        writer.writerow([_sanitize_csv_cell(h) for h in headers])
        yield ("\ufeff" + buf.getvalue()).encode("utf-8")
        buf.seek(0)
        buf.truncate(0)

        seen_groups = set()
        for s in students:
            is_first_in_group = s.group_id not in seen_groups
            seen_groups.add(s.group_id)
            group_num_val = str(s.group_number or s.group_id)
            if is_first_in_group:
                row = [group_num_val, s.group_name, s.project_topic, s.student_name, s.roll_number]
            else:
                row = ["", "", "", s.student_name, s.roll_number]
            has_any_score = False
            for r in rounds:
                r_res = s.rounds.get(str(r.id))
                if r_res and r_res.score is not None:
                    row.append(f"{r_res.score:.2f}")
                    has_any_score = True
                else:
                    row.append("")
                row.append(r_res.feedback or "" if r_res else "")
                row.append(r_res.reviewer_name or "" if r_res else "")
                row.append(r_res.review_date.strftime("%Y-%m-%d") if (r_res and r_res.review_date) else "")

            if not has_any_score and s.review_completion_status == "PENDING":
                row.extend(["", f"{s.max_marks:.2f}", "", "PENDING", "PENDING"])
            else:
                row.extend([
                    f"{s.total_marks:.2f}",
                    f"{s.max_marks:.2f}",
                    f"{s.percentage:.1f}%",
                    s.review_completion_status,
                    s.final_result_status,
                ])
            writer.writerow([_sanitize_csv_cell(cell) for cell in row])
            yield buf.getvalue().encode("utf-8")
            buf.seek(0)
            buf.truncate(0)

    return StreamingResponse(
        _generate_csv(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


# --- STUDENT RESULTS (ALWAYS DB AUTHORITATIVE, NEVER CACHED) ---

@router.get("/me", response_model=StudentResultsSummary)
def get_my_released_results(
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student),
):
    """
    Returns the student's own released, non-withheld results directly from PostgreSQL.
    Never reads marks from cache. Never exposes flags, withheld reasons, missing counts, or peers.
    """
    memberships = db.query(GroupMembership).filter(GroupMembership.user_id == current_student.id).all()
    group_ids = [m.group_id for m in memberships]

    enrolled_wsg = (
        db.query(WorkspaceGroup)
        .options(joinedload(WorkspaceGroup.workspace))
        .filter(WorkspaceGroup.group_id.in_(group_ids))
        .all()
    ) if group_ids else []

    projects = (
        db.query(Project).filter(Project.group_id.in_(group_ids)).all()
    ) if group_ids else []
    proj_by_ws = {p.workspace_id: p for p in projects}

    ws_map = {}
    for wg in enrolled_wsg:
        ws = wg.workspace
        if not ws:
            continue
        p = proj_by_ws.get(ws.id)
        ws_map[ws.id] = {
            "workspace_id": ws.id,
            "workspace_name": ws.name,
            "workspace_term": ws.term,
            "project_id": p.id if p else None,
            "project_name": p.name if p else None,
            "results": [],
        }

    released_entries = (
        db.query(ResultEntry)
        .options(
            joinedload(ResultEntry.round).joinedload(ReviewRound.workspace),
            joinedload(ResultEntry.review).joinedload(Review.reviewer),
            joinedload(ResultEntry.review)
            .joinedload(Review.submission_version)
            .joinedload(SubmissionVersion.submission)
            .joinedload(Submission.project),
        )
        .join(ReviewRound, ResultEntry.round_id == ReviewRound.id)
        .filter(
            ResultEntry.student_id == current_student.id,
            ResultEntry.is_released == True,
            ResultEntry.is_withheld == False,
            ResultEntry.score.isnot(None),
        )
        .order_by(ReviewRound.order_index.asc(), ResultEntry.released_at.asc(), ResultEntry.id.asc())
        .all()
    )

    released_ids = [e.id for e in released_entries]
    corrections_by_entry = {}
    if released_ids:
        corrections = (
            db.query(ResultCorrection)
            .options(joinedload(ResultCorrection.corrected_by))
            .filter(ResultCorrection.result_entry_id.in_(released_ids))
            .order_by(ResultCorrection.created_at.asc(), ResultCorrection.id.asc())
            .all()
        )
        for corr in corrections:
            corrections_by_entry.setdefault(corr.result_entry_id, []).append(corr)

    results_list = []
    total_earned = Decimal("0.00")
    total_possible = Decimal("0.00")
    released_by_round = {}

    for entry in released_entries:
        round_obj = entry.round
        score_val = _dec(entry.score)
        max_val = _dec(round_obj.max_score) if round_obj else Decimal("100.00")
        weight_val = _dec(round_obj.weight, Decimal("20.00")) if round_obj else Decimal("20.00")
        contrib_val = compute_weighted_contribution_decimal(score_val, max_val, weight_val)
        pct = compute_percentage_decimal(score_val, max_val)

        total_earned += score_val
        total_possible += max_val

        ws = round_obj.workspace if round_obj else None
        ws_id = ws.id if ws else "UNKNOWN"
        ws_name = ws.name if ws else "Workspace"
        fb = entry.feedback or (entry.review.feedback if entry.review else None)
        rev_name = entry.review.reviewer.full_name if (entry.review and entry.review.reviewer) else None
        hist = _build_result_history(entry, corrections_by_entry)

        proj = None
        if entry.review and entry.review.submission_version and entry.review.submission_version.submission:
            proj = entry.review.submission_version.submission.project
        if not proj and ws_id in proj_by_ws:
            proj = proj_by_ws[ws_id]

        if ws_id not in ws_map:
            ws_map[ws_id] = {
                "workspace_id": ws_id,
                "workspace_name": ws_name,
                "workspace_term": ws.term if ws else None,
                "project_id": proj.id if proj else None,
                "project_name": proj.name if proj else None,
                "results": [],
            }

        res_item = StudentResultResponse(
            id=entry.id,
            round_id=entry.round_id,
            round_title=round_obj.title if round_obj else f"Round #{entry.round_id}",
            round_order=round_obj.order_index if round_obj else 1,
            workspace_id=ws_id,
            workspace_name=ws_name,
            project_id=proj.id if proj else None,
            project_name=proj.name if proj else None,
            score=score_val,
            max_score=max_val,
            weight=weight_val,
            weighted_contribution=contrib_val,
            criteria=round_obj.description if round_obj else None,
            percentage=pct,
            feedback=fb,
            status="PUBLISHED",
            reviewer_name=rev_name,
            released_at=entry.released_at,
            history=hist,
        )
        results_list.append(res_item)
        released_by_round[(ws_id, entry.round_id)] = res_item
        ws_map[ws_id]["results"].append(res_item)

    all_ws_ids = list(ws_map.keys())
    rounds_by_ws = {}
    if all_ws_ids:
        all_rounds = (
            db.query(ReviewRound)
            .filter(ReviewRound.workspace_id.in_(all_ws_ids))
            .order_by(ReviewRound.order_index.asc(), ReviewRound.id.asc())
            .all()
        )
        for r in all_rounds:
            rounds_by_ws.setdefault(r.workspace_id, []).append(r)

    workspace_groups = []
    for wid, wdata in ws_map.items():
        w_results = wdata["results"]
        ws_rounds = rounds_by_ws.get(wid, [])

        w_earned = sum((r.score for r in w_results), Decimal("0.00"))
        w_possible = sum((r.max_score for r in w_results), Decimal("0.00"))
        w_weighted_earned = sum((r.weighted_contribution for r in w_results), Decimal("0.00"))
        w_weighted_pub_max = sum((r.weight for r in w_results), Decimal("0.00"))
        w_weighted_configured = (
            sum((_dec(r.weight, Decimal("20.00")) for r in ws_rounds), Decimal("0.00"))
            if ws_rounds else w_weighted_pub_max
        )
        w_pct = compute_percentage_decimal(w_weighted_earned, w_weighted_pub_max)

        round_overviews: List[StudentRoundOverviewItem] = []
        if ws_rounds:
            for r in ws_rounds:
                pub = released_by_round.get((wid, r.id))
                r_weight = _dec(r.weight, Decimal("20.00"))
                if pub:
                    round_overviews.append(
                        StudentRoundOverviewItem(
                            round_id=r.id,
                            round_title=r.title,
                            round_order=r.order_index,
                            max_score=_dec(r.max_score),
                            weight=r_weight,
                            criteria=r.description,
                            publication_status="PUBLISHED",
                            score=pub.score,
                            percentage=pub.percentage,
                            weighted_contribution=pub.weighted_contribution,
                            feedback=pub.feedback,
                            reviewer_name=pub.reviewer_name,
                            released_at=pub.released_at,
                            history=pub.history,
                        )
                    )
                else:
                    round_overviews.append(
                        StudentRoundOverviewItem(
                            round_id=r.id,
                            round_title=r.title,
                            round_order=r.order_index,
                            max_score=_dec(r.max_score),
                            weight=r_weight,
                            criteria=r.description,
                            publication_status="NOT_YET_PUBLISHED",
                            score=None,
                            percentage=None,
                            weighted_contribution=None,
                            feedback=None,
                            reviewer_name=None,
                            released_at=None,
                            history=[],
                        )
                    )
        else:
            for pub in w_results:
                round_overviews.append(
                    StudentRoundOverviewItem(
                        round_id=pub.round_id,
                        round_title=pub.round_title,
                        round_order=pub.round_order,
                        max_score=pub.max_score,
                        weight=pub.weight,
                        criteria=pub.criteria,
                        publication_status="PUBLISHED",
                        score=pub.score,
                        percentage=pub.percentage,
                        weighted_contribution=pub.weighted_contribution,
                        feedback=pub.feedback,
                        reviewer_name=pub.reviewer_name,
                        released_at=pub.released_at,
                        history=pub.history,
                    )
                )

        total_rounds_cnt = len(round_overviews)
        pub_rounds_cnt = len(w_results)
        has_pending = total_rounds_cnt > pub_rounds_cnt
        if pub_rounds_cnt == 0:
            total_label = "Pending Publication"
        elif has_pending:
            total_label = "Partial Total (Published Rounds Only)"
        else:
            total_label = "Final Weighted Total"

        workspace_groups.append(
            StudentWorkspaceResultGroup(
                workspace_id=wdata["workspace_id"],
                workspace_name=wdata["workspace_name"],
                workspace_term=wdata["workspace_term"],
                project_id=wdata["project_id"],
                project_name=wdata["project_name"],
                total_earned=w_earned.quantize(QUANT_2DP),
                total_possible=w_possible.quantize(QUANT_2DP),
                weighted_earned=w_weighted_earned.quantize(QUANT_2DP),
                weighted_published_max=w_weighted_pub_max.quantize(QUANT_2DP),
                weighted_total_configured=w_weighted_configured.quantize(QUANT_2DP),
                percentage=w_pct,
                has_pending_rounds=has_pending,
                total_label=total_label,
                published_rounds_count=pub_rounds_cnt,
                total_rounds_count=total_rounds_cnt,
                rounds=round_overviews,
                results=w_results,
            )
        )

    workspace_groups.sort(key=lambda wg: (wg.workspace_name, wg.workspace_id))
    cumulative_pct = compute_percentage_decimal(total_earned, total_possible)

    return StudentResultsSummary(
        total_earned=total_earned.quantize(QUANT_2DP),
        total_possible=total_possible.quantize(QUANT_2DP),
        cumulative_percentage=cumulative_pct,
        results=results_list,
        workspaces=workspace_groups,
    )


# --- CORRECTION ENDPOINT (PUBLISHED / CORRECTED ONLY) ---

@router.patch("/{entry_id}/correct", response_model=ResultCorrectionResponse)
def correct_result_score(
    entry_id: int,
    payload: ResultCorrectionCreate,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    if not can_correct_result(db, current_staff.id, entry_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Result entry not found or access denied.",
        )

    correction = correct_result_entry(
        db,
        entry_id,
        current_staff.id,
        new_score=payload.new_score,
        component_scores=payload.component_scores,
        reason=payload.reason,
        expected_version=payload.expected_version,
    )
    entry = db.query(ResultEntry).filter(ResultEntry.id == entry_id).first()
    return ResultCorrectionResponse(
        id=correction.id,
        result_entry_id=correction.result_entry_id,
        corrected_by_id=correction.corrected_by_id,
        corrected_by_name=current_staff.full_name,
        old_score=_dec(correction.old_score),
        new_score=_dec(correction.new_score),
        reason=correction.reason,
        version=int(entry.version or 1) if entry else 1,
        created_at=correction.created_at,
    )


# --- ATOMIC, CONFIRMED, IDEMPOTENT, RATE-LIMITED PUBLISH ENDPOINTS ---

@router.post("/workspace/{workspace_id}/rounds/{round_id}/publish", response_model=PublishRoundResultsResponse)
@limiter.limit(settings.RATE_LIMIT_PUBLISH)
def publish_round_results(
    request: Request,
    workspace_id: str,
    round_id: int,
    payload: Optional[PublishRoundRequest] = None,
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    confirm_flag = bool(payload.confirm) if payload is not None else False
    idem_key = (idempotency_key_header or (payload.idempotency_key if payload else None) or "").strip() or None
    return publish_round_atomic(
        db,
        workspace_id,
        round_id,
        current_staff.id,
        confirm=confirm_flag,
        idempotency_key=idem_key,
    )


@router.post("/workspace/{workspace_id}/publish", response_model=PublishRoundResultsResponse)
@limiter.limit(settings.RATE_LIMIT_PUBLISH)
def publish_all_workspace_results(
    request: Request,
    workspace_id: str,
    payload: Optional[PublishRoundRequest] = None,
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    """Publishes all APPROVED rounds in a workspace atomically (explicit confirmation required)."""
    if not can_access_workspace(db, current_staff.id, workspace_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or access denied.",
        )
    if not (payload and payload.confirm):
        raise ResultsDomainError(
            400,
            "CONFIRMATION_REQUIRED",
            "Explicit confirmation (confirm=true) is required to publish workspace results.",
        )

    rounds = (
        db.query(ReviewRound)
        .filter(ReviewRound.workspace_id == workspace_id)
        .order_by(ReviewRound.order_index.asc(), ReviewRound.id.asc())
        .all()
    )
    if not rounds:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No review rounds found in workspace.")

    approved_or_published = [
        r for r in rounds if r.result_status in (RoundStatus.APPROVED.value, RoundStatus.PUBLISHED.value, RoundStatus.CORRECTED.value)
    ]
    if not approved_or_published:
        raise ResultsDomainError(
            409,
            "NO_APPROVED_ROUNDS",
            "No APPROVED rounds are ready for publication. Submit and approve rounds before publishing.",
        )

    idem_base = (idempotency_key_header or (payload.idempotency_key if payload else None) or "").strip() or None
    total_published = 0
    all_already = True
    for r in approved_or_published:
        r_key = f"{idem_base}:r{r.id}" if idem_base else None
        res = publish_round_atomic(
            db, workspace_id, r.id, current_staff.id, confirm=True, idempotency_key=r_key, commit=False
        )
        total_published += res.published_count
        if not res.already_published:
            all_already = False
    db.commit()
    invalidate_results()
    invalidate_workspace(workspace_id)
    cache.invalidate_prefix("project:progress:")

    return PublishRoundResultsResponse(
        workspace_id=workspace_id,
        round_id=None,
        round_title="All Approved Rounds",
        published_count=total_published,
        already_published=all_already,
        message=(
            f"All {total_published} approved workspace results are already published."
            if all_already
            else f"Successfully published {total_published} results across {len(approved_or_published)} approved round(s)."
        ),
    )


# --- STAFF RESULTS OVERVIEW, GROUP-WISE HIERARCHY, MARKS ENTRY, SOFT CLEAR & LIFECYCLE ---

@router.get("/staff/overview", response_model=StaffResultsOverviewResponse)
def get_staff_results_overview_endpoint(
    academic_year: Optional[str] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    search: Optional[str] = Query(default=None),
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    overview = get_staff_results_overview(db, current_staff.id, academic_year, status_filter, search)
    total = len(overview.records)
    meta = build_offset_meta(total, limit, offset)
    return overview.model_copy(
        update={
            "records": overview.records[offset : offset + limit],
            **meta,
        }
    )


@router.get("/workspace/{workspace_id}/rounds/{round_id}/groups", response_model=RoundGroupResultsResponse)
def get_round_group_results_endpoint(
    workspace_id: str,
    round_id: int,
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    resp = get_round_group_results(db, workspace_id, round_id, current_staff.id)
    total = len(resp.groups)
    meta = build_offset_meta(total, limit, offset)
    return resp.model_copy(
        update={
            "groups": resp.groups[offset : offset + limit],
            **meta,
        }
    )


@router.put("/workspace/{workspace_id}/rounds/{round_id}/components", response_model=List[AssessmentComponentSchema])
def configure_round_components_endpoint(
    workspace_id: str,
    round_id: int,
    payload: AssessmentComponentsUpdateRequest,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    return configure_round_components(
        db, workspace_id, round_id, current_staff.id, payload.components, expected_version=payload.expected_version
    )


@router.put("/workspace/{workspace_id}/rounds/{round_id}/marks", response_model=RoundMarksBulkSaveResponse)
def save_round_marks_endpoint(
    workspace_id: str,
    round_id: int,
    payload: RoundMarksBulkSaveRequest,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    return save_round_marks(
        db,
        workspace_id,
        round_id,
        current_staff.id,
        payload.entries,
        source=payload.source,
        expected_round_version=payload.expected_round_version,
    )


@router.post("/workspace/{workspace_id}/rounds/{round_id}/import-csv", response_model=RoundMarksBulkSaveResponse)
@limiter.limit(settings.RATE_LIMIT_IMPORT)
async def import_round_marks_csv_endpoint(
    request: Request,
    workspace_id: str,
    round_id: int,
    file: UploadFile = File(...),
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    if file.filename and not file.filename.lower().endswith(".csv"):
        raise ResultsDomainError(400, "INVALID_FILE_TYPE", "Only .csv files are accepted for marks import.")
    max_csv_bytes = 2 * 1024 * 1024
    raw_bytes = await file.read(max_csv_bytes + 1)
    if len(raw_bytes) > max_csv_bytes:
        raise ResultsDomainError(400, "FILE_TOO_LARGE", "CSV file exceeds maximum allowed size of 2 MB.")
    try:
        csv_text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        csv_text = raw_bytes.decode("latin-1")
    idem_key = (idempotency_key_header or "").strip() or None
    return import_round_marks_csv(db, workspace_id, round_id, current_staff.id, csv_text, idempotency_key=idem_key)


@router.post("/workspace/{workspace_id}/rounds/{round_id}/students/{student_id}/clear-marks")
def clear_student_marks_endpoint(
    workspace_id: str,
    round_id: int,
    student_id: int,
    payload: ClearStudentMarksRequest,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    return clear_student_marks(
        db,
        workspace_id,
        round_id,
        student_id,
        current_staff.id,
        reason=payload.reason,
        component_id=payload.component_id,
        expected_version=payload.expected_version,
    )


@router.patch("/workspace/{workspace_id}/rounds/{round_id}/students/{student_id}/row-meta")
def update_student_row_meta_endpoint(
    workspace_id: str,
    round_id: int,
    student_id: int,
    payload: RowMetaUpdateRequest,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    return update_student_row_meta(
        db,
        workspace_id,
        round_id,
        student_id,
        current_staff.id,
        is_absent=payload.is_absent,
        absent_reason=payload.absent_reason,
        is_flagged=payload.is_flagged,
        flagged_reason=payload.flagged_reason,
        is_withheld=payload.is_withheld,
        withheld_reason=payload.withheld_reason,
        expected_version=payload.expected_version,
    )


@router.post("/workspace/{workspace_id}/rounds/{round_id}/submit-review", response_model=RoundLifecycleResponse)
def submit_round_for_review_endpoint(
    workspace_id: str,
    round_id: int,
    payload: Optional[RoundLifecycleActionRequest] = None,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    return transition_round_lifecycle(
        db,
        workspace_id,
        round_id,
        current_staff.id,
        RoundAction.SUBMIT_REVIEW.value,
        payload.notes if payload else None,
        expected_version=payload.expected_version if payload else None,
    )


@router.post("/workspace/{workspace_id}/rounds/{round_id}/return-revision", response_model=RoundLifecycleResponse)
def return_round_for_revision_endpoint(
    workspace_id: str,
    round_id: int,
    payload: Optional[RoundLifecycleActionRequest] = None,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    return transition_round_lifecycle(
        db,
        workspace_id,
        round_id,
        current_staff.id,
        RoundAction.RETURN_REVISION.value,
        payload.notes if payload else None,
        expected_version=payload.expected_version if payload else None,
    )


@router.post("/workspace/{workspace_id}/rounds/{round_id}/revoke-approval", response_model=RoundLifecycleResponse)
def revoke_round_approval_endpoint(
    workspace_id: str,
    round_id: int,
    payload: RoundLifecycleActionRequest,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    return transition_round_lifecycle(
        db,
        workspace_id,
        round_id,
        current_staff.id,
        RoundAction.REVOKE_APPROVAL.value,
        payload.notes,
        expected_version=payload.expected_version,
    )


@router.post("/workspace/{workspace_id}/rounds/{round_id}/approve", response_model=RoundLifecycleResponse)
def approve_round_results_endpoint(
    workspace_id: str,
    round_id: int,
    payload: Optional[RoundLifecycleActionRequest] = None,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    return transition_round_lifecycle(
        db,
        workspace_id,
        round_id,
        current_staff.id,
        RoundAction.APPROVE.value,
        payload.notes if payload else None,
        expected_version=payload.expected_version if payload else None,
    )


@router.get("/workspace/{workspace_id}/rounds/{round_id}/history", response_model=MarkHistoryCursorResponse)
def get_round_mark_history_endpoint(
    workspace_id: str,
    round_id: int,
    student_id: Optional[int] = Query(default=None),
    cursor: Optional[str] = Query(default=None),
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    return list_round_mark_history(db, workspace_id, round_id, current_staff.id, student_id=student_id, cursor=cursor, limit=limit)


@router.get(
    "/workspace/{workspace_id}/rounds/{round_id}/lifecycle-events",
    response_model=CursorPaginatedResponse[RoundLifecycleEventResponse],
)
def get_round_lifecycle_events_endpoint(
    workspace_id: str,
    round_id: int,
    cursor: Optional[str] = Query(default=None),
    limit: int = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    return list_round_lifecycle_events(db, workspace_id, round_id, current_staff.id, cursor=cursor, limit=limit)


@router.get("/workspace/{workspace_id}/rounds/{round_id}/snapshot", response_model=PublicationSnapshotResponse)
def get_round_snapshot_endpoint(
    workspace_id: str,
    round_id: int,
    db: Session = Depends(get_db),
    current_staff: User = Depends(get_current_staff),
):
    return get_round_publication_snapshot(db, workspace_id, round_id, current_staff.id)


# --- STUDENT GROUP-WISE RESULTS & INDIVIDUAL DETAILS ---

@router.get("/me/group-results", response_model=StudentGroupResultsResponse)
def get_my_group_results_endpoint(
    academic_year: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student),
):
    return get_student_group_results(db, current_student.id, academic_year)


@router.get("/me/entry/{entry_id}", response_model=StudentResultDetailResponse)
def get_my_result_detail_endpoint(
    entry_id: int,
    db: Session = Depends(get_db),
    current_student: User = Depends(get_current_student),
):
    return get_student_result_detail(db, entry_id, current_student.id)
