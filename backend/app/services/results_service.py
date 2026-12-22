"""
Results Service Module (Stage 4 Hardened — ADR-004).

Implements:
- Exact Decimal arithmetic across marks, components, totals, weights, and percentages.
- Strictly separated Round Status (state machine) and Row Status (`not_started` | `missing` | `entered` | `absent`).
- Independent `is_flagged` and `is_withheld` attributes with mandatory reasons.
- Soft-clear marks and soft-deactivate components (zero hard deletes).
- Optimistic locking via `version` returning 409 OPTIMISTIC_LOCK_CONFLICT.
- Draft-only edits; mandatory comments/reasons on return/revoke/correction.
- Optional `require_separate_approver` workspace setting (default False).
- Atomic publish with SELECT ... FOR UPDATE, explicit confirmation flag, idempotency keys,
  and immutable `ResultPublicationSnapshot` with SHA-256 content hash.
- Append-only `MarkChangeHistory` & `RoundLifecycleEvent` written in the same transaction.
- Strict student schema isolation (never exposes flags, withheld reasons, missing/graded counts, or audit data).
- Zero cache-as-source-of-truth for marks/results.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.cache import cache, invalidate_results, invalidate_workspace
from app.core.config import settings
from app.core.pagination import CursorPaginatedResponse, DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT, decode_cursor, encode_cursor
from app.core.permissions import (
    can_access_workspace,
    get_user_active_groups,
    get_user_workspace_group,
)
from app.domain.results_state_machine import (
    MarkAction,
    MarkSource,
    QUANT_2DP,
    ResultsDomainError,
    RoundAction,
    RoundStatus,
    RowStatus,
    apply_round_status_transition,
    compute_percentage_decimal,
    compute_server_total,
    compute_weighted_contribution_decimal,
    require_draft_for_edit,
    resolve_row_status,
    to_exact_decimal,
    to_optional_decimal,
    validate_score_bounds,
)
from app.models.group import Group, GroupMembership
from app.models.project import Project
from app.models.review import (
    AssessmentComponent,
    ComponentScore,
    MarkChangeHistory,
    ResultCorrection,
    ResultEntry,
    ResultPublicationSnapshot,
    Review,
    ReviewRound,
    RoundLifecycleEvent,
    Submission,
    SubmissionVersion,
)
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceGroup, WorkspaceStaff
from app.schemas.result import (
    AssessmentComponentSchema,
    ComponentScoreDetail,
    GroupStudentResultRow,
    MarkHistoryCursorResponse,
    MarkHistoryItemResponse,
    PublicationSnapshotResponse,
    PublishRoundResultsResponse,
    ResultHistoryItem,
    RoundGroupResultsResponse,
    RoundLifecycleEventResponse,
    RoundLifecycleResponse,
    RoundMarksBulkSaveResponse,
    StaffResultsOverviewKPI,
    StaffResultsOverviewResponse,
    StaffWorkspaceRoundRecord,
    StudentGroupMemberResultRow,
    StudentGroupResultsResponse,
    StudentGroupRoundSection,
    StudentGroupWorkspaceSection,
    StudentMarkInput,
    StudentResultDetailResponse,
    WorkspaceGroupResultSection,
)
from app.services.audit_service import (
    append_mark_history,
    append_round_lifecycle_event,
    compute_request_hash,
    log_audit,
    lookup_idempotency_key,
    store_idempotency_key,
)


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _dec(val: Any, default: Decimal = Decimal("0.00")) -> Decimal:
    if val is None:
        return default
    return (val if isinstance(val, Decimal) else Decimal(str(val))).quantize(QUANT_2DP)


def _is_pg(db: Session) -> bool:
    try:
        bind = db.get_bind()
        return bind is not None and bind.dialect.name == "postgresql"
    except Exception:
        return False


def _lock_round(db: Session, workspace_id: str, round_id: int) -> ReviewRound:
    q = db.query(ReviewRound).filter(
        ReviewRound.id == round_id,
        ReviewRound.workspace_id == workspace_id,
    )
    if _is_pg(db):
        q = q.with_for_update()
    round_obj = q.first()
    if not round_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation round not found.")
    return round_obj


def _build_entry_history(entry: ResultEntry, corrections: List[ResultCorrection]) -> List[ResultHistoryItem]:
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
    for corr in corrections:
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


def _check_optimistic_version(
    entity_name: str,
    entity_id: int,
    expected_version: Optional[int],
    current_version: int,
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    if expected_version is not None and int(expected_version) != int(current_version):
        payload = {
            "entity": entity_name,
            "entity_id": entity_id,
            "expected_version": int(expected_version),
            "current_version": int(current_version),
        }
        if extra:
            payload.update(extra)
        raise ResultsDomainError(
            409,
            "OPTIMISTIC_LOCK_CONFLICT",
            f"Version conflict on {entity_name} #{entity_id}: expected v{expected_version}, found v{current_version}. Refresh and retry.",
            extra=payload,
        )


def _active_enrolled_students(db: Session, workspace_id: str) -> List[Tuple[int, int, str, Optional[str], str]]:
    """Returns (user_id, group_id, full_name, roll_number, email) for ACTIVE members in workspace."""
    return (
        db.query(
            GroupMembership.user_id,
            GroupMembership.group_id,
            User.full_name,
            User.roll_number,
            User.email,
        )
        .join(Group, GroupMembership.group_id == Group.id)
        .join(WorkspaceGroup, WorkspaceGroup.group_id == Group.id)
        .join(User, User.id == GroupMembership.user_id)
        .filter(
            WorkspaceGroup.workspace_id == workspace_id,
            GroupMembership.workspace_id == workspace_id,
            GroupMembership.status == "ACTIVE",
            Group.is_deleted == False,
        )
        .order_by(Group.id.asc(), func.lower(func.coalesce(User.roll_number, User.email)).asc(), User.id.asc())
        .all()
    )


def _active_components(db: Session, round_id: int) -> List[AssessmentComponent]:
    return (
        db.query(AssessmentComponent)
        .filter(AssessmentComponent.round_id == round_id, AssessmentComponent.is_active == True)
        .order_by(AssessmentComponent.order_index.asc(), AssessmentComponent.id.asc())
        .all()
    )


def get_staff_results_overview(
    db: Session,
    staff_id: int,
    academic_year: Optional[str] = None,
    status_filter: Optional[str] = None,
    search: Optional[str] = None,
) -> StaffResultsOverviewResponse:
    """Returns staff-scoped Results Overview KPIs and Workspace -> Round records using SQL counts."""
    staff_ws_ids = [
        ws_id
        for (ws_id,) in db.query(WorkspaceStaff.workspace_id)
        .filter(WorkspaceStaff.user_id == staff_id)
        .all()
    ]
    workspaces = (
        db.query(Workspace)
        .filter((Workspace.owner_id == staff_id) | (Workspace.id.in_(staff_ws_ids) if staff_ws_ids else False))
        .order_by(Workspace.term.desc(), Workspace.id.asc())
        .all()
    )

    academic_years = sorted({ws.term for ws in workspaces if ws.term}, reverse=True)
    if academic_year and academic_year != "ALL":
        workspaces = [ws for ws in workspaces if ws.term == academic_year]

    workspaces_filtered_ids = None
    if search and search.strip():
        q = search.strip().lower()
        workspaces_filtered_ids = {
            ws.id for ws in workspaces if q in ws.id.lower() or q in ws.name.lower() or q in (ws.term or "").lower()
        }

    ws_ids = [ws.id for ws in workspaces]
    if not ws_ids:
        return StaffResultsOverviewResponse(
            academic_years=academic_years,
            kpis=StaffResultsOverviewKPI(
                active_rounds=0, pending_evaluations=0, approved_results=0, published_results=0
            ),
            records=[],
        )

    ws_by_id = {ws.id: ws for ws in workspaces}
    rounds = (
        db.query(ReviewRound)
        .filter(ReviewRound.workspace_id.in_(ws_ids))
        .order_by(ReviewRound.workspace_id.asc(), ReviewRound.order_index.asc(), ReviewRound.id.asc())
        .all()
    )
    round_ids = [r.id for r in rounds]

    groups_count_rows = (
        db.query(WorkspaceGroup.workspace_id, func.count(func.distinct(WorkspaceGroup.group_id)))
        .join(Group, WorkspaceGroup.group_id == Group.id)
        .filter(WorkspaceGroup.workspace_id.in_(ws_ids), Group.is_deleted == False)
        .group_by(WorkspaceGroup.workspace_id)
        .all()
    )
    groups_count_by_ws = {wid: int(cnt) for wid, cnt in groups_count_rows}

    students_count_rows = (
        db.query(GroupMembership.workspace_id, func.count(func.distinct(GroupMembership.user_id)))
        .join(Group, GroupMembership.group_id == Group.id)
        .join(WorkspaceGroup, and_(WorkspaceGroup.workspace_id == GroupMembership.workspace_id, WorkspaceGroup.group_id == Group.id))
        .filter(
            GroupMembership.workspace_id.in_(ws_ids),
            GroupMembership.status == "ACTIVE",
            Group.is_deleted == False,
        )
        .group_by(GroupMembership.workspace_id)
        .all()
    )
    students_count_by_ws = {wid: int(cnt) for wid, cnt in students_count_rows}

    evaluated_by_round: Dict[int, int] = {}
    if round_ids:
        eval_rows = (
            db.query(ResultEntry.round_id, func.count(ResultEntry.id))
            .filter(
                ResultEntry.round_id.in_(round_ids),
                or_(ResultEntry.row_status == RowStatus.ENTERED.value, ResultEntry.row_status == RowStatus.ABSENT.value, ResultEntry.score.isnot(None)),
            )
            .group_by(ResultEntry.round_id)
            .all()
        )
        evaluated_by_round = {rid: int(cnt) for rid, cnt in eval_rows}

    records: List[StaffWorkspaceRoundRecord] = []
    active_rounds = 0
    pending_evaluations = 0
    approved_results = 0
    published_results = 0

    for r in rounds:
        ws = ws_by_id.get(r.workspace_id)
        if not ws:
            continue
        effective_status = (r.result_status or RoundStatus.DRAFT.value).upper()

        if r.is_open:
            active_rounds += 1
        if effective_status in (RoundStatus.DRAFT.value, RoundStatus.UNDER_REVIEW.value):
            pending_evaluations += 1
        elif effective_status == RoundStatus.APPROVED.value:
            approved_results += 1
        elif effective_status in (RoundStatus.PUBLISHED.value, RoundStatus.CORRECTED.value):
            published_results += 1

        if workspaces_filtered_ids is not None:
            q = search.strip().lower()
            if ws.id not in workspaces_filtered_ids and q not in r.title.lower():
                continue

        if status_filter and status_filter != "ALL":
            if effective_status != status_filter.upper():
                continue

        g_cnt = groups_count_by_ws.get(ws.id, 0)
        s_cnt = students_count_by_ws.get(ws.id, 0)
        ev_cnt = evaluated_by_round.get(r.id, 0)
        progress = Decimal("0.00")
        if s_cnt > 0:
            raw_pct = (Decimal(ev_cnt) / Decimal(s_cnt)) * Decimal("100")
            progress = min(Decimal("100.00"), raw_pct.quantize(Decimal("0.1")))

        records.append(
            StaffWorkspaceRoundRecord(
                workspace_id=ws.id,
                workspace_name=ws.name,
                term=ws.term,
                round_id=r.id,
                round_title=r.title,
                round_order=r.order_index,
                max_score=_dec(r.max_score),
                groups_count=g_cnt,
                students_count=s_cnt,
                evaluated_count=ev_cnt,
                evaluation_progress=progress,
                result_status=effective_status,
                version=int(r.version or 1),
                last_updated=_ensure_utc(r.updated_at or r.created_at),
            )
        )

    return StaffResultsOverviewResponse(
        academic_years=academic_years,
        kpis=StaffResultsOverviewKPI(
            active_rounds=active_rounds,
            pending_evaluations=pending_evaluations,
            approved_results=approved_results,
            published_results=published_results,
        ),
        records=records,
    )


def get_round_group_results(
    db: Session,
    workspace_id: str,
    round_id: int,
    staff_id: int,
) -> RoundGroupResultsResponse:
    """Retrieves Workspace -> Evaluation Round -> Group ID ASC -> Roll Number ASC (exact Decimal, zero N+1)."""
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    if not ws:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found.")

    round_obj = (
        db.query(ReviewRound)
        .options(joinedload(ReviewRound.approved_by))
        .filter(ReviewRound.id == round_id, ReviewRound.workspace_id == workspace_id)
        .first()
    )
    if not round_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation round not found.")

    components = _active_components(db, round_id)

    enrolled_groups = (
        db.query(Group)
        .join(WorkspaceGroup, WorkspaceGroup.group_id == Group.id)
        .filter(WorkspaceGroup.workspace_id == workspace_id, Group.is_deleted == False)
        .order_by(Group.id.asc())
        .all()
    )
    group_ids = [g.id for g in enrolled_groups]

    projects_by_group: Dict[int, Project] = {}
    if group_ids:
        projects = (
            db.query(Project)
            .filter(Project.workspace_id == workspace_id, Project.group_id.in_(group_ids))
            .all()
        )
        projects_by_group = {p.group_id: p for p in projects}

    memberships_by_group: Dict[int, List[GroupMembership]] = {}
    if group_ids:
        memberships = (
            db.query(GroupMembership)
            .join(User, GroupMembership.user_id == User.id)
            .options(joinedload(GroupMembership.user))
            .filter(
                GroupMembership.group_id.in_(group_ids),
                GroupMembership.workspace_id == workspace_id,
                GroupMembership.status == "ACTIVE",
            )
            .order_by(
                GroupMembership.group_id.asc(),
                func.lower(func.coalesce(User.roll_number, User.email)).asc(),
                User.id.asc(),
            )
            .all()
        )
        for m in memberships:
            memberships_by_group.setdefault(m.group_id, []).append(m)

    entries = (
        db.query(ResultEntry)
        .options(
            joinedload(ResultEntry.review).joinedload(Review.reviewer),
            joinedload(ResultEntry.component_scores),
        )
        .filter(ResultEntry.round_id == round_id, ResultEntry.workspace_id == workspace_id)
        .all()
    )
    entry_by_student = {e.student_id: e for e in entries}
    entry_ids = [e.id for e in entries]

    corrections_by_entry: Dict[int, List[ResultCorrection]] = {}
    if entry_ids:
        corrections = (
            db.query(ResultCorrection)
            .options(joinedload(ResultCorrection.corrected_by))
            .filter(ResultCorrection.result_entry_id.in_(entry_ids))
            .order_by(ResultCorrection.created_at.asc(), ResultCorrection.id.asc())
            .all()
        )
        for c in corrections:
            corrections_by_entry.setdefault(c.result_entry_id, []).append(c)

    effective_status = (round_obj.result_status or RoundStatus.DRAFT.value).upper()
    max_score = _dec(round_obj.max_score)

    group_sections: List[WorkspaceGroupResultSection] = []
    for g in enrolled_groups:
        proj = projects_by_group.get(g.id)
        members = memberships_by_group.get(g.id, [])
        student_rows: List[GroupStudentResultRow] = []

        for m in members:
            u = m.user
            if not u:
                continue
            roll_num = u.roll_number or u.email.split("@")[0]
            entry = entry_by_student.get(u.id)

            comp_details: List[ComponentScoreDetail] = []
            if components:
                cs_map = {cs.component_id: cs for cs in entry.component_scores} if entry else {}
                for comp in components:
                    cs = cs_map.get(comp.id)
                    c_val = None if (cs is None or cs.is_cleared) else _dec(cs.score)
                    comp_details.append(
                        ComponentScoreDetail(
                            component_id=comp.id,
                            component_name=comp.name,
                            assessment_type=comp.assessment_type,
                            max_score=_dec(comp.max_score),
                            score=c_val,
                            is_cleared=bool(cs.is_cleared) if cs else False,
                            version=int(cs.version) if cs else None,
                        )
                    )

            if entry:
                row_st = entry.row_status or (RowStatus.ENTERED.value if entry.score is not None else RowStatus.NOT_STARTED.value)
                score_val = _dec(entry.score) if entry.score is not None else None
                pct = compute_percentage_decimal(score_val, max_score) if score_val is not None else None
                corr_list = corrections_by_entry.get(entry.id, [])
                if entry.is_released:
                    display_status = "CORRECTED" if corr_list else "PUBLISHED"
                elif score_val is not None:
                    display_status = effective_status if effective_status in ("UNDER_REVIEW", "APPROVED") else "DRAFT"
                elif row_st == RowStatus.ABSENT.value:
                    display_status = "ABSENT"
                else:
                    display_status = "MISSING"

                student_rows.append(
                    GroupStudentResultRow(
                        student_id=u.id,
                        roll_number=roll_num,
                        student_name=u.full_name,
                        student_email=u.email,
                        result_entry_id=entry.id,
                        score=score_val,
                        max_score=max_score,
                        percentage=pct,
                        feedback=entry.feedback,
                        status=display_status,
                        row_status=row_st,
                        absent_reason=entry.absent_reason,
                        is_flagged=bool(entry.is_flagged),
                        flagged_reason=entry.flagged_reason,
                        is_withheld=bool(entry.is_withheld),
                        withheld_reason=entry.withheld_reason,
                        version=int(entry.version or 1),
                        is_released=bool(entry.is_released),
                        released_at=_ensure_utc(entry.released_at),
                        component_scores=comp_details,
                        history=_build_entry_history(entry, corr_list),
                    )
                )
            else:
                student_rows.append(
                    GroupStudentResultRow(
                        student_id=u.id,
                        roll_number=roll_num,
                        student_name=u.full_name,
                        student_email=u.email,
                        result_entry_id=None,
                        score=None,
                        max_score=max_score,
                        percentage=None,
                        feedback=None,
                        status="MISSING",
                        row_status=RowStatus.NOT_STARTED.value,
                        absent_reason=None,
                        is_flagged=False,
                        flagged_reason=None,
                        is_withheld=False,
                        withheld_reason=None,
                        version=None,
                        is_released=False,
                        released_at=None,
                        component_scores=comp_details,
                        history=[],
                    )
                )

        group_sections.append(
            WorkspaceGroupResultSection(
                group_id=g.id,
                group_code=g.code,
                group_name=g.name,
                project_id=proj.id if proj else None,
                project_title=proj.name if proj else "No Project Initialized",
                member_count=len(student_rows),
                students=student_rows,
            )
        )

    return RoundGroupResultsResponse(
        workspace_id=ws.id,
        workspace_name=ws.name,
        term=ws.term,
        round_id=round_obj.id,
        round_title=round_obj.title,
        max_score=max_score,
        result_status=effective_status,
        round_version=int(round_obj.version or 1),
        require_separate_approver=bool(ws.require_separate_approver),
        last_edited_by_id=round_obj.last_edited_by_id,
        review_notes=round_obj.review_notes,
        approved_by_name=round_obj.approved_by.full_name if round_obj.approved_by else None,
        approved_at=_ensure_utc(round_obj.approved_at),
        components=[
            AssessmentComponentSchema(
                id=c.id,
                name=c.name,
                max_score=_dec(c.max_score),
                assessment_type=c.assessment_type,
                order_index=c.order_index,
                is_active=bool(c.is_active),
            )
            for c in components
        ],
        groups=group_sections,
    )


def configure_round_components(
    db: Session,
    workspace_id: str,
    round_id: int,
    staff_id: int,
    components_input: List[AssessmentComponentSchema],
    expected_version: Optional[int] = None,
) -> List[AssessmentComponentSchema]:
    """Configures assessment components strictly in DRAFT, soft-deactivating removed components."""
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    round_obj = _lock_round(db, workspace_id, round_id)
    require_draft_for_edit(round_obj.result_status, operation="reconfigure assessment components")
    _check_optimistic_version("review_round", round_obj.id, expected_version, int(round_obj.version or 1))

    if not components_input:
        raise ResultsDomainError(400, "COMPONENT_REQUIRED", "At least one assessment component is required.")

    total_max = Decimal("0.00")
    normalized_inputs = []
    for idx, comp in enumerate(components_input, 1):
        name = (comp.name or "").strip()
        if not name:
            raise ResultsDomainError(400, "INVALID_COMPONENT", f"Component #{idx} name is required.")
        max_dec = to_exact_decimal(comp.max_score, field_name=f"components[{idx}].max_score")
        if max_dec <= Decimal("0.00"):
            raise ResultsDomainError(400, "INVALID_COMPONENT_MAX", f"Component '{name}' max score must be greater than 0.")
        atype = (comp.assessment_type or "INDIVIDUAL").strip().upper()
        if atype not in ("INDIVIDUAL", "GROUP_SHARED"):
            raise ResultsDomainError(
                400,
                "INVALID_ASSESSMENT_TYPE",
                f"Invalid assessment type '{atype}'. Must be INDIVIDUAL or GROUP_SHARED.",
            )
        total_max += max_dec
        normalized_inputs.append((comp.id, name, max_dec, atype, idx))

    existing = {
        c.id: c
        for c in db.query(AssessmentComponent).filter(AssessmentComponent.round_id == round_id).all()
    }
    kept_ids = set()
    saved_components: List[AssessmentComponent] = []
    now = datetime.now(timezone.utc)

    for cid, name, max_dec, atype, idx in normalized_inputs:
        if cid and cid in existing:
            obj = existing[cid]
            obj.name = name
            obj.max_score = max_dec
            obj.assessment_type = atype
            obj.order_index = idx
            obj.is_active = True
            obj.deactivated_at = None
            kept_ids.add(obj.id)
        else:
            obj = AssessmentComponent(
                round_id=round_id,
                name=name,
                max_score=max_dec,
                assessment_type=atype,
                order_index=idx,
                is_active=True,
            )
            db.add(obj)
        saved_components.append(obj)

    for cid, old_obj in existing.items():
        if cid not in kept_ids and old_obj.is_active:
            # Soft-deactivate instead of hard-deleting to preserve history and satisfy RESTRICT FKs
            old_obj.is_active = False
            old_obj.deactivated_at = now

    round_obj.max_score = total_max.quantize(QUANT_2DP)
    round_obj.last_edited_by_id = staff_id
    round_obj.version = int(round_obj.version or 1) + 1
    round_obj.updated_at = now

    log_audit(
        db=db,
        actor_id=staff_id,
        action_type="assessment_components_configured",
        category="ASSESSMENT",
        status="SUCCESS",
        entity_type="review_round",
        entity_id=round_id,
        workspace_id=workspace_id,
        new_value={
            "components": [
                {"name": n, "max_score": str(m), "assessment_type": a, "order_index": i}
                for _, n, m, a, i in normalized_inputs
            ],
            "max_score": str(round_obj.max_score),
            "round_version": round_obj.version,
        },
    )

    db.commit()
    for obj in saved_components:
        db.refresh(obj)

    invalidate_workspace(workspace_id)
    return [
        AssessmentComponentSchema(
            id=c.id,
            name=c.name,
            max_score=_dec(c.max_score),
            assessment_type=c.assessment_type,
            order_index=c.order_index,
            is_active=bool(c.is_active),
        )
        for c in saved_components
    ]


def _get_or_create_review_for_student(
    db: Session,
    workspace_id: str,
    round_obj: ReviewRound,
    group_id: int,
    student_id: int,
    staff_id: int,
) -> Review:
    """Ensures a Project -> Submission -> SubmissionVersion -> Review chain exists inside the active tx."""
    proj = (
        db.query(Project)
        .filter(Project.workspace_id == workspace_id, Project.group_id == group_id)
        .first()
    )
    if not proj:
        group = db.query(Group).filter(Group.id == group_id).first()
        proj = Project(
            name=f"{group.name if group else f'Group {group_id}'} Project",
            workspace_id=workspace_id,
            group_id=group_id,
            created_by=student_id,
        )
        db.add(proj)
        db.flush()

    sub = (
        db.query(Submission)
        .filter(Submission.project_id == proj.id, Submission.round_id == round_obj.id)
        .first()
    )
    if not sub:
        sub = Submission(project_id=proj.id, round_id=round_obj.id)
        db.add(sub)
        db.flush()

    latest_v = (
        db.query(SubmissionVersion)
        .filter(SubmissionVersion.submission_id == sub.id)
        .order_by(SubmissionVersion.version_number.desc())
        .first()
    )
    if not latest_v:
        latest_v = SubmissionVersion(
            submission_id=sub.id,
            version_number=1,
            submitted_by=student_id,
            status="APPROVED",
            submitted_at=datetime.now(timezone.utc),
        )
        db.add(latest_v)
        db.flush()

    review = db.query(Review).filter(Review.submission_version_id == latest_v.id).first()
    if not review:
        review = Review(
            submission_version_id=latest_v.id,
            reviewer_id=staff_id,
            status="COMPLETED",
            completed_at=datetime.now(timezone.utc),
        )
        db.add(review)
        db.flush()

    return review


def save_round_marks(
    db: Session,
    workspace_id: str,
    round_id: int,
    staff_id: int,
    entries_input: List[StudentMarkInput],
    *,
    source: str = MarkSource.MANUAL.value,
    expected_round_version: Optional[int] = None,
    commit: bool = True,
) -> RoundMarksBulkSaveResponse:
    """
    Validates and saves marks strictly in DRAFT using exact Decimal math, server-calculated totals,
    optimistic locking, soft-clear (no hard delete), and append-only mark_change_history.
    """
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    round_obj = _lock_round(db, workspace_id, round_id)
    require_draft_for_edit(round_obj.result_status, operation="save marks")
    _check_optimistic_version("review_round", round_obj.id, expected_round_version, int(round_obj.version or 1))

    norm_source = source if source in (MarkSource.MANUAL.value, MarkSource.IMPORT.value) else MarkSource.MANUAL.value
    components = _active_components(db, round_id)
    comp_by_id = {c.id: c for c in components}

    enrolled = _active_enrolled_students(db, workspace_id)
    group_by_student = {uid: gid for uid, gid, _, _, _ in enrolled}
    members_by_group: Dict[int, List[int]] = {}
    for uid, gid, _, _, _ in enrolled:
        members_by_group.setdefault(gid, []).append(uid)

    max_score = _dec(round_obj.max_score)
    input_by_student: Dict[int, StudentMarkInput] = {item.student_id: item for item in entries_input}

    # Sync GROUP_SHARED component scores across active members of each group
    if components:
        group_shared_comp_ids = {c.id for c in components if c.assessment_type == "GROUP_SHARED"}
        group_shared_values: Dict[Tuple[int, int], Optional[Decimal]] = {}
        for item in entries_input:
            gid = group_by_student.get(item.student_id)
            if not gid or not item.component_scores:
                continue
            for cid_raw, val in item.component_scores.items():
                cid = int(cid_raw)
                if cid in group_shared_comp_ids:
                    parsed_val = to_optional_decimal(val, field_name=f"component_{cid}")
                    if parsed_val is not None:
                        group_shared_values[(gid, cid)] = parsed_val

        for gid, member_ids in members_by_group.items():
            for cid in group_shared_comp_ids:
                if (gid, cid) in group_shared_values:
                    shared_val = group_shared_values[(gid, cid)]
                    for uid in member_ids:
                        if uid not in input_by_student:
                            input_by_student[uid] = StudentMarkInput(student_id=uid, component_scores={})
                        if input_by_student[uid].component_scores is None:
                            input_by_student[uid].component_scores = {}
                        input_by_student[uid].component_scores[cid] = shared_val

    # Validate all inputs strictly with exact Decimal before mutating any row
    parsed_comp_by_student: Dict[int, Dict[int, Optional[Decimal]]] = {}
    parsed_direct_by_student: Dict[int, Optional[Decimal]] = {}

    for sid, item in input_by_student.items():
        if sid not in group_by_student:
            raise ResultsDomainError(
                400,
                "STUDENT_NOT_ENROLLED",
                f"Student #{sid} is not actively enrolled in workspace '{workspace_id}'.",
            )
        if item.is_absent is True and not (item.absent_reason and item.absent_reason.strip()):
            raise ResultsDomainError(
                400,
                "ABSENT_REASON_REQUIRED",
                f"Student #{sid}: absent_reason is required when marking absent.",
            )
        if components and item.component_scores is not None:
            comp_vals: Dict[int, Optional[Decimal]] = {}
            for cid_raw, c_raw in item.component_scores.items():
                cid = int(cid_raw)
                comp = comp_by_id.get(cid)
                if not comp:
                    raise ResultsDomainError(
                        400,
                        "INVALID_COMPONENT",
                        f"Component #{cid} is not active for round #{round_id}.",
                    )
                dec_val = to_optional_decimal(c_raw, field_name=comp.name)
                if dec_val is not None:
                    validate_score_bounds(dec_val, _dec(comp.max_score), label=f"Student #{sid} '{comp.name}'")
                comp_vals[cid] = dec_val
            parsed_comp_by_student[sid] = comp_vals
        elif not components:
            dec_val = to_optional_decimal(item.score, field_name="score")
            if dec_val is not None:
                validate_score_bounds(dec_val, max_score, label=f"Student #{sid} score")
            parsed_direct_by_student[sid] = dec_val
        else:
            # Components exist, client supplied direct total `score` without components -> IGNORED per ADR-004.
            parsed_direct_by_student[sid] = None

    existing_entries_q = (
        db.query(ResultEntry)
        .options(selectinload(ResultEntry.component_scores))
        .filter(ResultEntry.round_id == round_id, ResultEntry.workspace_id == workspace_id)
    )
    if _is_pg(db):
        existing_entries_q = existing_entries_q.with_for_update(of=ResultEntry)
    existing_entries = {e.student_id: e for e in existing_entries_q.all()}

    now = datetime.now(timezone.utc)
    review_by_group: Dict[int, Review] = {}
    saved_count = 0

    for sid, item in input_by_student.items():
        gid = group_by_student[sid]
        entry = existing_entries.get(sid)

        if entry is not None and item.expected_version is not None:
            _check_optimistic_version(
                "result_entry",
                entry.id,
                item.expected_version,
                int(entry.version or 1),
                extra={
                    "current_score": str(_dec(entry.score)) if entry.score is not None else None,
                    "updated_at": _ensure_utc(entry.updated_at).isoformat() if entry.updated_at else None,
                },
            )

        has_comp_update = components and sid in parsed_comp_by_student
        has_direct_update = (not components) and sid in parsed_direct_by_student
        has_feedback = item.feedback is not None
        has_absence_update = item.is_absent is not None

        if not has_comp_update and not has_direct_update and not has_feedback and not has_absence_update:
            continue

        if not entry:
            if gid not in review_by_group:
                review_by_group[gid] = _get_or_create_review_for_student(
                    db, workspace_id, round_obj, gid, sid, staff_id
                )
            entry = ResultEntry(
                workspace_id=workspace_id,
                review_id=review_by_group[gid].id,
                student_id=sid,
                round_id=round_id,
                score=None,
                row_status=RowStatus.NOT_STARTED.value,
                feedback=item.feedback,
                is_released=False,
                version=1,
            )
            db.add(entry)
            db.flush()
            existing_entries[sid] = entry
            old_score: Optional[Decimal] = None
            old_row_status = RowStatus.NOT_STARTED.value
            was_new = True
        else:
            old_score = _dec(entry.score) if entry.score is not None else None
            old_row_status = entry.row_status or RowStatus.NOT_STARTED.value
            was_new = False

        if has_feedback:
            entry.feedback = item.feedback

        if has_absence_update:
            if item.is_absent:
                entry.absent_reason = item.absent_reason.strip()
            else:
                entry.absent_reason = None

        is_absent_now = bool(item.is_absent) if has_absence_update else (old_row_status == RowStatus.ABSENT.value)

        if has_comp_update:
            existing_cs = {cs.component_id: cs for cs in entry.component_scores}
            for cid, c_dec in parsed_comp_by_student[sid].items():
                cs_obj = existing_cs.get(cid)
                if c_dec is None:
                    # Soft clear — NEVER hard delete!
                    if cs_obj and not cs_obj.is_cleared:
                        prev_c = _dec(cs_obj.score)
                        cs_obj.score = None
                        cs_obj.is_cleared = True
                        cs_obj.cleared_at = now
                        cs_obj.cleared_by_id = staff_id
                        cs_obj.clear_reason = "Cleared during marks update"
                        cs_obj.version = int(cs_obj.version or 1) + 1
                        append_mark_history(
                            db,
                            workspace_id=workspace_id,
                            round_id=round_id,
                            result_entry_id=entry.id,
                            component_id=cid,
                            student_id=sid,
                            actor_id=staff_id,
                            source=MarkSource.CLEAR.value,
                            action=MarkAction.CLEAR.value,
                            old_value=prev_c,
                            new_value=None,
                            reason="Cleared during marks update",
                        )
                    continue

                if cs_obj:
                    prev_c = None if cs_obj.is_cleared else _dec(cs_obj.score)
                    if cs_obj.is_cleared or prev_c != c_dec:
                        cs_obj.score = c_dec
                        cs_obj.is_cleared = False
                        cs_obj.cleared_at = None
                        cs_obj.cleared_by_id = None
                        cs_obj.clear_reason = None
                        cs_obj.version = int(cs_obj.version or 1) + 1
                        append_mark_history(
                            db,
                            workspace_id=workspace_id,
                            round_id=round_id,
                            result_entry_id=entry.id,
                            component_id=cid,
                            student_id=sid,
                            actor_id=staff_id,
                            source=norm_source,
                            action=MarkAction.SET.value if prev_c is None else MarkAction.UPDATE.value,
                            old_value=prev_c,
                            new_value=c_dec,
                        )
                else:
                    cs_obj = ComponentScore(
                        result_entry_id=entry.id,
                        component_id=cid,
                        score=c_dec,
                        is_cleared=False,
                        version=1,
                    )
                    db.add(cs_obj)
                    entry.component_scores.append(cs_obj)
                    append_mark_history(
                        db,
                        workspace_id=workspace_id,
                        round_id=round_id,
                        result_entry_id=entry.id,
                        component_id=cid,
                        student_id=sid,
                        actor_id=staff_id,
                        source=norm_source,
                        action=MarkAction.SET.value,
                        old_value=None,
                        new_value=c_dec,
                    )

            # Recompute server-side total strictly from active non-cleared component scores
            active_cids = {c.id for c in components}
            active_vals: List[Optional[Decimal]] = []
            for cs_item in entry.component_scores:
                if cs_item.component_id in active_cids and not cs_item.is_cleared and cs_item.score is not None:
                    active_vals.append(_dec(cs_item.score))
            server_total = compute_server_total(active_vals)
            entry.score = None if is_absent_now else server_total
            entry.row_status = resolve_row_status(
                is_absent=is_absent_now,
                has_components=True,
                total_active_components=len(active_cids),
                entered_component_count=len(active_vals),
                direct_score=entry.score,
            )
        elif has_direct_update:
            d_val = parsed_direct_by_student[sid]
            entry.score = None if is_absent_now else d_val
            entry.row_status = resolve_row_status(
                is_absent=is_absent_now,
                has_components=False,
                total_active_components=0,
                entered_component_count=0,
                direct_score=entry.score,
            )
        elif has_absence_update:
            entry.row_status = (
                RowStatus.ABSENT.value
                if is_absent_now
                else (RowStatus.ENTERED.value if entry.score is not None else RowStatus.NOT_STARTED.value)
            )
            if is_absent_now:
                entry.score = None

        new_score = _dec(entry.score) if entry.score is not None else None
        if not was_new:
            entry.version = int(entry.version or 1) + 1
        entry.updated_at = now

        if not has_comp_update and (was_new or old_score != new_score or old_row_status != entry.row_status):
            if is_absent_now:
                action = MarkAction.MARK_ABSENT.value
                h_src = MarkSource.ABSENCE.value
                h_reason = entry.absent_reason
            elif new_score is None and old_score is not None:
                action = MarkAction.CLEAR.value
                h_src = MarkSource.CLEAR.value
                h_reason = "Cleared to null"
            else:
                action = MarkAction.SET.value if old_score is None else MarkAction.UPDATE.value
                h_src = norm_source
                h_reason = None
            append_mark_history(
                db,
                workspace_id=workspace_id,
                round_id=round_id,
                result_entry_id=entry.id,
                component_id=None,
                student_id=sid,
                actor_id=staff_id,
                source=h_src,
                action=action,
                old_value=old_score,
                new_value=new_score,
                old_row_status=old_row_status,
                new_row_status=entry.row_status,
                reason=h_reason,
            )

        saved_count += 1

    round_obj.last_edited_by_id = staff_id
    round_obj.version = int(round_obj.version or 1) + 1
    round_obj.updated_at = now

    log_audit(
        db=db,
        actor_id=staff_id,
        action_type="marks_imported_csv" if norm_source == MarkSource.IMPORT.value else "marks_saved",
        category="ASSESSMENT",
        status="SUCCESS",
        entity_type="review_round",
        entity_id=round_id,
        workspace_id=workspace_id,
        description=f"Saved marks for {saved_count} student(s) in round '{round_obj.title}' (source={norm_source})",
        new_value={"saved_count": saved_count, "source": norm_source, "round_version": round_obj.version},
    )

    if commit:
        db.commit()
    else:
        db.flush()

    invalidate_workspace(workspace_id)
    invalidate_results()

    total_students = len(group_by_student)
    completed_now = (
        db.query(ResultEntry)
        .filter(
            ResultEntry.round_id == round_id,
            ResultEntry.workspace_id == workspace_id,
            ResultEntry.row_status.in_([RowStatus.ENTERED.value, RowStatus.ABSENT.value]),
        )
        .count()
    )
    missing_count = max(0, total_students - completed_now)

    return RoundMarksBulkSaveResponse(
        saved_count=saved_count,
        missing_count=missing_count,
        round_version=int(round_obj.version or 1),
        errors=[],
        message=f"Saved marks for {saved_count} student(s). {missing_count} student(s) remaining.",
    )


def clear_student_marks(
    db: Session,
    workspace_id: str,
    round_id: int,
    student_id: int,
    staff_id: int,
    reason: str,
    component_id: Optional[int] = None,
    expected_version: Optional[int] = None,
) -> Dict[str, Any]:
    """Soft-clears a student's marks (or single component score) strictly in DRAFT with audit trail."""
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ResultsDomainError(400, "REASON_REQUIRED", "A non-empty reason is required to clear marks.")

    round_obj = _lock_round(db, workspace_id, round_id)
    require_draft_for_edit(round_obj.result_status, operation="clear marks")

    q = (
        db.query(ResultEntry)
        .options(selectinload(ResultEntry.component_scores))
        .filter(
            ResultEntry.round_id == round_id,
            ResultEntry.workspace_id == workspace_id,
            ResultEntry.student_id == student_id,
        )
    )
    if _is_pg(db):
        q = q.with_for_update(of=ResultEntry)
    entry = q.first()
    if not entry:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Result entry not found for student.")

    _check_optimistic_version("result_entry", entry.id, expected_version, int(entry.version or 1))
    now = datetime.now(timezone.utc)
    old_row_status = entry.row_status
    old_total = _dec(entry.score) if entry.score is not None else None
    components = _active_components(db, round_id)
    active_cids = {c.id for c in components}

    if component_id is not None:
        cs = next((x for x in entry.component_scores if x.component_id == component_id), None)
        if not cs or cs.is_cleared:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active component score not found.")
        prev_c = _dec(cs.score)
        cs.score = None
        cs.is_cleared = True
        cs.cleared_at = now
        cs.cleared_by_id = staff_id
        cs.clear_reason = clean_reason
        cs.version = int(cs.version or 1) + 1
        append_mark_history(
            db,
            workspace_id=workspace_id,
            round_id=round_id,
            result_entry_id=entry.id,
            component_id=component_id,
            student_id=student_id,
            actor_id=staff_id,
            source=MarkSource.CLEAR.value,
            action=MarkAction.CLEAR.value,
            old_value=prev_c,
            new_value=None,
            reason=clean_reason,
        )
        remaining = [
            _dec(x.score)
            for x in entry.component_scores
            if x.component_id in active_cids and not x.is_cleared and x.score is not None
        ]
        entry.score = compute_server_total(remaining)
        entry.row_status = resolve_row_status(
            is_absent=False,
            has_components=True,
            total_active_components=len(active_cids),
            entered_component_count=len(remaining),
            direct_score=entry.score,
        )
    else:
        for cs in entry.component_scores:
            if not cs.is_cleared:
                prev_c = _dec(cs.score)
                cs.score = None
                cs.is_cleared = True
                cs.cleared_at = now
                cs.cleared_by_id = staff_id
                cs.clear_reason = clean_reason
                cs.version = int(cs.version or 1) + 1
                append_mark_history(
                    db,
                    workspace_id=workspace_id,
                    round_id=round_id,
                    result_entry_id=entry.id,
                    component_id=cs.component_id,
                    student_id=student_id,
                    actor_id=staff_id,
                    source=MarkSource.CLEAR.value,
                    action=MarkAction.CLEAR.value,
                    old_value=prev_c,
                    new_value=None,
                    reason=clean_reason,
                )
        entry.score = None
        entry.absent_reason = None
        entry.row_status = RowStatus.NOT_STARTED.value
        append_mark_history(
            db,
            workspace_id=workspace_id,
            round_id=round_id,
            result_entry_id=entry.id,
            student_id=student_id,
            actor_id=staff_id,
            source=MarkSource.CLEAR.value,
            action=MarkAction.CLEAR.value,
            old_value=old_total,
            new_value=None,
            old_row_status=old_row_status,
            new_row_status=entry.row_status,
            reason=clean_reason,
        )

    entry.version = int(entry.version or 1) + 1
    entry.updated_at = now
    round_obj.last_edited_by_id = staff_id
    round_obj.version = int(round_obj.version or 1) + 1
    round_obj.updated_at = now

    log_audit(
        db=db,
        actor_id=staff_id,
        action_type="marks_cleared",
        category="ASSESSMENT",
        status="SUCCESS",
        entity_type="result_entry",
        entity_id=entry.id,
        workspace_id=workspace_id,
        old_value={"score": str(old_total) if old_total is not None else None, "row_status": old_row_status},
        new_value={"score": str(entry.score) if entry.score is not None else None, "row_status": entry.row_status, "reason": clean_reason},
    )
    db.commit()
    invalidate_workspace(workspace_id)
    invalidate_results(student_id)
    return {
        "result_entry_id": entry.id,
        "row_status": entry.row_status,
        "score": float(entry.score) if entry.score is not None else None,
        "version": int(entry.version),
        "message": "Marks soft-cleared successfully.",
    }


def update_student_row_meta(
    db: Session,
    workspace_id: str,
    round_id: int,
    student_id: int,
    staff_id: int,
    *,
    is_absent: Optional[bool] = None,
    absent_reason: Optional[str] = None,
    is_flagged: Optional[bool] = None,
    flagged_reason: Optional[str] = None,
    is_withheld: Optional[bool] = None,
    withheld_reason: Optional[str] = None,
    expected_version: Optional[int] = None,
) -> Dict[str, Any]:
    """Updates absent (DRAFT only), flag, or withhold attributes with mandatory reasons and audit entries."""
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    round_obj = _lock_round(db, workspace_id, round_id)
    if is_absent is not None:
        require_draft_for_edit(round_obj.result_status, operation="update absence status")

    enrolled = {uid: gid for uid, gid, _, _, _ in _active_enrolled_students(db, workspace_id)}
    if student_id not in enrolled:
        raise ResultsDomainError(400, "STUDENT_NOT_ENROLLED", f"Student #{student_id} is not enrolled in workspace '{workspace_id}'.")

    q = db.query(ResultEntry).filter(
        ResultEntry.round_id == round_id,
        ResultEntry.workspace_id == workspace_id,
        ResultEntry.student_id == student_id,
    )
    if _is_pg(db):
        q = q.with_for_update()
    entry = q.first()
    if entry is None:
        rev = _get_or_create_review_for_student(db, workspace_id, round_obj, enrolled[student_id], student_id, staff_id)
        entry = ResultEntry(
            workspace_id=workspace_id,
            review_id=rev.id,
            student_id=student_id,
            round_id=round_id,
            score=None,
            row_status=RowStatus.NOT_STARTED.value,
            is_released=False,
            version=1,
        )
        db.add(entry)
        db.flush()
    else:
        _check_optimistic_version("result_entry", entry.id, expected_version, int(entry.version or 1))

    now = datetime.now(timezone.utc)
    if is_absent is not None:
        old_st = entry.row_status
        old_sc = _dec(entry.score) if entry.score is not None else None
        if is_absent:
            clean = (absent_reason or "").strip()
            if not clean:
                raise ResultsDomainError(400, "ABSENT_REASON_REQUIRED", "A non-empty absent_reason is required.")
            entry.row_status = RowStatus.ABSENT.value
            entry.absent_reason = clean
            entry.score = None
            append_mark_history(
                db, workspace_id=workspace_id, round_id=round_id, result_entry_id=entry.id,
                student_id=student_id, actor_id=staff_id, source=MarkSource.ABSENCE.value,
                action=MarkAction.MARK_ABSENT.value, old_value=old_sc, new_value=None,
                old_row_status=old_st, new_row_status=entry.row_status, reason=clean,
            )
            log_audit(
                db=db, actor_id=staff_id, action_type="row_absence_updated", category="ASSESSMENT",
                entity_type="result_entry", entity_id=entry.id, workspace_id=workspace_id,
                new_value={"student_id": student_id, "row_status": entry.row_status, "reason": clean},
            )
        else:
            entry.absent_reason = None
            entry.row_status = RowStatus.ENTERED.value if entry.score is not None else RowStatus.NOT_STARTED.value
            append_mark_history(
                db, workspace_id=workspace_id, round_id=round_id, result_entry_id=entry.id,
                student_id=student_id, actor_id=staff_id, source=MarkSource.ABSENCE.value,
                action=MarkAction.UPDATE.value, old_row_status=old_st, new_row_status=entry.row_status,
                reason="Absence cleared",
            )

    if is_flagged is not None:
        if is_flagged:
            clean = (flagged_reason or "").strip()
            if not clean:
                raise ResultsDomainError(400, "FLAG_REASON_REQUIRED", "A non-empty flagged_reason is required.")
            entry.is_flagged = True
            entry.flagged_reason = clean
            act = MarkAction.FLAG.value
        else:
            entry.is_flagged = False
            entry.flagged_reason = None
            clean = "Flag removed"
            act = MarkAction.UNFLAG.value
        append_mark_history(
            db, workspace_id=workspace_id, round_id=round_id, result_entry_id=entry.id,
            student_id=student_id, actor_id=staff_id, source=MarkSource.FLAG.value, action=act, reason=clean,
        )
        log_audit(
            db=db, actor_id=staff_id, action_type="row_flag_updated", category="ASSESSMENT",
            entity_type="result_entry", entity_id=entry.id, workspace_id=workspace_id,
            new_value={"student_id": student_id, "is_flagged": entry.is_flagged, "reason": clean},
        )

    if is_withheld is not None:
        if is_withheld:
            clean = (withheld_reason or "").strip()
            if not clean:
                raise ResultsDomainError(400, "WITHHOLD_REASON_REQUIRED", "A non-empty withheld_reason is required.")
            entry.is_withheld = True
            entry.withheld_reason = clean
            act = MarkAction.WITHHOLD.value
        else:
            entry.is_withheld = False
            entry.withheld_reason = None
            clean = "Withhold lifted"
            act = MarkAction.UNWITHHOLD.value
        append_mark_history(
            db, workspace_id=workspace_id, round_id=round_id, result_entry_id=entry.id,
            student_id=student_id, actor_id=staff_id, source=MarkSource.WITHHOLD.value, action=act, reason=clean,
        )
        log_audit(
            db=db, actor_id=staff_id, action_type="row_withhold_updated", category="ASSESSMENT",
            entity_type="result_entry", entity_id=entry.id, workspace_id=workspace_id,
            new_value={"student_id": student_id, "is_withheld": entry.is_withheld, "reason": clean},
        )

    entry.version = int(entry.version or 1) + 1
    entry.updated_at = now
    db.commit()
    invalidate_results(student_id)
    invalidate_workspace(workspace_id)
    return {
        "result_entry_id": entry.id,
        "row_status": entry.row_status,
        "absent_reason": entry.absent_reason,
        "is_flagged": bool(entry.is_flagged),
        "flagged_reason": entry.flagged_reason,
        "is_withheld": bool(entry.is_withheld),
        "withheld_reason": entry.withheld_reason,
        "version": int(entry.version),
    }


def import_round_marks_csv(
    db: Session,
    workspace_id: str,
    round_id: int,
    staff_id: int,
    csv_text: str,
    idempotency_key: Optional[str] = None,
) -> RoundMarksBulkSaveResponse:
    """Imports marks from a bounded CSV string with optional Idempotency-Key support."""
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    req_hash = compute_request_hash({"round_id": round_id, "csv_sha256": hashlib.sha256(csv_text.encode("utf-8")).hexdigest()})
    if idempotency_key:
        try:
            cached_resp = lookup_idempotency_key(
                db, scope="marks_import", workspace_id=workspace_id, idempotency_key=idempotency_key, request_hash=req_hash
            )
        except ValueError:
            raise ResultsDomainError(
                409,
                "IDEMPOTENCY_KEY_CONFLICT",
                "Idempotency-Key was already used with a different CSV payload.",
            )
        if cached_resp is not None:
            return RoundMarksBulkSaveResponse(**cached_resp[1])

    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    if not reader.fieldnames:
        raise ResultsDomainError(400, "INVALID_CSV", "CSV file is empty or missing headers.")

    components = _active_components(db, round_id)
    comp_by_name = {c.name.strip().lower(): c for c in components}

    enrolled_users = (
        db.query(User)
        .join(GroupMembership, GroupMembership.user_id == User.id)
        .join(Group, GroupMembership.group_id == Group.id)
        .join(WorkspaceGroup, WorkspaceGroup.group_id == Group.id)
        .filter(
            WorkspaceGroup.workspace_id == workspace_id,
            GroupMembership.workspace_id == workspace_id,
            GroupMembership.status == "ACTIVE",
            Group.is_deleted == False,
        )
        .all()
    )
    user_by_roll = {(u.roll_number or "").strip().lower(): u for u in enrolled_users if u.roll_number}
    user_by_email = {u.email.strip().lower(): u for u in enrolled_users}

    entries_input: List[StudentMarkInput] = []
    row_errors: List[str] = []
    row_count = 0

    for row_idx, row in enumerate(reader, 2):
        row_count += 1
        if row_count > settings.CSV_IMPORT_MAX_ROWS:
            raise ResultsDomainError(
                400,
                "CSV_ROW_LIMIT_EXCEEDED",
                f"CSV exceeds maximum allowed row count of {settings.CSV_IMPORT_MAX_ROWS}.",
            )
        norm_row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        roll = norm_row.get("roll_number") or norm_row.get("roll number") or ""
        email = norm_row.get("student_email") or norm_row.get("email") or ""

        user = user_by_roll.get(roll.lower()) or user_by_email.get(email.lower())
        if not user:
            row_errors.append(f"Row {row_idx}: Unknown or unenrolled student ({roll or email}).")
            continue

        feedback = norm_row.get("feedback") or None
        comp_scores: Dict[int, Optional[Decimal]] = {}
        total_score: Optional[Decimal] = None

        if components:
            for cname_lower, comp in comp_by_name.items():
                if cname_lower in norm_row:
                    raw_c = norm_row[cname_lower]
                    if raw_c == "":
                        comp_scores[comp.id] = None
                    else:
                        try:
                            val = to_exact_decimal(raw_c, field_name=comp.name)
                            validate_score_bounds(val, _dec(comp.max_score), label=comp.name)
                            comp_scores[comp.id] = val
                        except ResultsDomainError as err:
                            row_errors.append(f"Row {row_idx} ({roll or email}): {err.message}")
        if not components:
            raw_score = norm_row.get("score") or norm_row.get("marks") or ""
            if raw_score != "":
                try:
                    total_score = to_exact_decimal(raw_score, field_name="score")
                except ResultsDomainError:
                    row_errors.append(f"Row {row_idx} ({roll or email}): Invalid numeric score '{raw_score}'.")
                    continue

        entries_input.append(
            StudentMarkInput(
                student_id=user.id,
                score=total_score,
                feedback=feedback,
                component_scores=comp_scores if components else None,
            )
        )

    if row_errors:
        raise ResultsDomainError(400, "CSV_VALIDATION_FAILED", " ".join(row_errors[:5]), extra={"errors": row_errors[:25]})
    if not entries_input:
        raise ResultsDomainError(400, "CSV_EMPTY", "No valid student rows found in CSV.")

    resp = save_round_marks(
        db,
        workspace_id,
        round_id,
        staff_id,
        entries_input,
        source=MarkSource.IMPORT.value,
        commit=(idempotency_key is None),
    )
    if idempotency_key:
        store_idempotency_key(
            db,
            scope="marks_import",
            workspace_id=workspace_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status_code=200,
            response_payload=resp.model_dump(mode="json"),
            actor_id=staff_id,
        )
        db.commit()
    return resp


def transition_round_lifecycle(
    db: Session,
    workspace_id: str,
    round_id: int,
    staff_id: int,
    action: str,  # "SUBMIT_REVIEW" | "RETURN_REVISION" | "APPROVE" | "REVOKE_APPROVAL"
    notes: Optional[str] = None,
    expected_version: Optional[int] = None,
) -> RoundLifecycleResponse:
    """Strict state-machine transition inside a single locked transaction."""
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    ws = db.query(Workspace).filter(Workspace.id == workspace_id).first()
    round_obj = _lock_round(db, workspace_id, round_id)
    _check_optimistic_version("review_round", round_obj.id, expected_version, int(round_obj.version or 1))

    current_status = (round_obj.result_status or RoundStatus.DRAFT.value).upper()
    norm_action = (action or "").upper()
    clean_notes = (notes or "").strip() or None
    now = datetime.now(timezone.utc)

    # First check state-machine edge validity
    from_status, to_status = (current_status, None)
    if norm_action == RoundAction.SUBMIT_REVIEW.value:
        if current_status != RoundStatus.DRAFT.value:
            raise ResultsDomainError(
                409,
                "INVALID_ROUND_TRANSITION",
                f"Cannot submit for review from status '{current_status}'. Only DRAFT rounds can be submitted.",
                extra={"from_status": current_status, "action": norm_action},
            )
        enrolled = _active_enrolled_students(db, workspace_id)
        if not enrolled:
            raise ResultsDomainError(400, "NO_ENROLLED_STUDENTS", "No actively enrolled students found in workspace.")

        entries = (
            db.query(ResultEntry)
            .options(joinedload(ResultEntry.component_scores))
            .filter(ResultEntry.round_id == round_id, ResultEntry.workspace_id == workspace_id)
            .all()
        )
        entry_by_sid = {e.student_id: e for e in entries}
        components = _active_components(db, round_id)
        max_score = _dec(round_obj.max_score)
        blocking_reasons: List[Dict[str, Any]] = []

        for sid, _gid, name, roll, email in enrolled:
            e = entry_by_sid.get(sid)
            if not e:
                blocking_reasons.append({"student_id": sid, "roll_number": roll or email, "row_status": RowStatus.NOT_STARTED.value, "reason": "No marks entered."})
                continue
            if e.row_status == RowStatus.ABSENT.value:
                if not (e.absent_reason and e.absent_reason.strip()):
                    blocking_reasons.append({"student_id": sid, "roll_number": roll or email, "row_status": RowStatus.ABSENT.value, "reason": "Absent reason missing."})
                continue
            if e.row_status in (RowStatus.NOT_STARTED.value, RowStatus.MISSING.value):
                blocking_reasons.append({"student_id": sid, "roll_number": roll or email, "row_status": e.row_status, "reason": f"Student row status is '{e.row_status}'."})
                continue
            if e.score is None or _dec(e.score) < Decimal("0.00") or _dec(e.score) > max_score:
                blocking_reasons.append({"student_id": sid, "roll_number": roll or email, "row_status": e.row_status, "reason": "Score missing or out of round bounds."})
                continue
            if components:
                active_scored = {
                    cs.component_id for cs in e.component_scores if not cs.is_cleared and cs.score is not None
                }
                missing_comps = [c.name for c in components if c.id not in active_scored]
                if missing_comps:
                    blocking_reasons.append({
                        "student_id": sid,
                        "roll_number": roll or email,
                        "row_status": RowStatus.MISSING.value,
                        "reason": f"Missing component marks: {', '.join(missing_comps)}",
                    })

        if blocking_reasons:
            sample = ", ".join(b["roll_number"] for b in blocking_reasons[:5])
            raise ResultsDomainError(
                400,
                "SUBMIT_BLOCKED_INCOMPLETE_ROWS",
                f"Cannot submit for review: {len(blocking_reasons)} student(s) incomplete ({sample}).",
                extra={"blocking_reasons": blocking_reasons},
            )

        from_status, to_status = apply_round_status_transition(db, round_obj, norm_action)
        round_obj.submitted_for_review_at = now
        round_obj.review_notes = clean_notes
        audit_action = "results_submitted_for_review"
        msg = f"Round '{round_obj.title}' submitted for review."

    elif norm_action == RoundAction.RETURN_REVISION.value:
        if current_status == RoundStatus.APPROVED.value:
            # Treat RETURN_REVISION from APPROVED as revocation -> reason mandatory
            if not clean_notes:
                raise ResultsDomainError(400, "REASON_REQUIRED", "A mandatory reason is required to revoke approval and return to Draft.")
            audit_action = "results_approval_revoked"
            msg = f"Approval revoked for round '{round_obj.title}'. Returned to Draft."
        elif current_status == RoundStatus.UNDER_REVIEW.value:
            if not clean_notes:
                raise ResultsDomainError(400, "COMMENT_REQUIRED", "A mandatory comment is required when returning results for revision.")
            audit_action = "results_returned_for_revision"
            msg = f"Round '{round_obj.title}' returned to Draft for revision."
        else:
            raise ResultsDomainError(
                409,
                "INVALID_ROUND_TRANSITION",
                f"Cannot return for revision from status '{current_status}'.",
                extra={"from_status": current_status, "action": norm_action},
            )
        from_status, to_status = apply_round_status_transition(db, round_obj, norm_action)
        round_obj.approved_at = None
        round_obj.approved_by_id = None
        round_obj.review_notes = clean_notes

    elif norm_action == RoundAction.REVOKE_APPROVAL.value:
        if current_status != RoundStatus.APPROVED.value:
            raise ResultsDomainError(
                409,
                "INVALID_ROUND_TRANSITION",
                f"Cannot revoke approval from status '{current_status}'. Only APPROVED rounds can be revoked.",
                extra={"from_status": current_status, "action": norm_action},
            )
        if not clean_notes:
            raise ResultsDomainError(400, "REASON_REQUIRED", "A mandatory reason is required to revoke approval.")
        from_status, to_status = apply_round_status_transition(db, round_obj, norm_action)
        round_obj.approved_at = None
        round_obj.approved_by_id = None
        round_obj.review_notes = clean_notes
        audit_action = "results_approval_revoked"
        msg = f"Approval revoked for round '{round_obj.title}'. Returned to Draft."

    elif norm_action == RoundAction.APPROVE.value:
        if current_status != RoundStatus.UNDER_REVIEW.value:
            raise ResultsDomainError(
                409,
                "INVALID_ROUND_TRANSITION",
                f"Cannot approve from status '{current_status}'. Round must be UNDER_REVIEW.",
                extra={"from_status": current_status, "action": norm_action},
            )
        if ws and ws.require_separate_approver and round_obj.last_edited_by_id == staff_id:
            raise ResultsDomainError(
                403,
                "SEPARATE_APPROVER_REQUIRED",
                "Workspace policy requires an approver different from the last editor.",
                extra={"last_edited_by_id": round_obj.last_edited_by_id},
            )
        from_status, to_status = apply_round_status_transition(db, round_obj, norm_action)
        round_obj.approved_at = now
        round_obj.approved_by_id = staff_id
        if clean_notes:
            round_obj.review_notes = clean_notes
        audit_action = "results_approved"
        msg = f"Round '{round_obj.title}' approved. Publish explicitly when ready to release to students."

    else:
        raise ResultsDomainError(400, "INVALID_LIFECYCLE_ACTION", f"Invalid lifecycle action '{action}'.")

    round_obj.version = int(round_obj.version or 1) + 1
    round_obj.updated_at = now

    append_round_lifecycle_event(
        db,
        workspace_id=workspace_id,
        round_id=round_id,
        from_status=from_status,
        to_status=to_status,
        action=norm_action,
        actor_id=staff_id,
        comment=clean_notes,
    )
    log_audit(
        db=db,
        actor_id=staff_id,
        action_type=audit_action,
        category="ASSESSMENT",
        status="SUCCESS",
        entity_type="review_round",
        entity_id=round_id,
        workspace_id=workspace_id,
        old_value={"result_status": from_status},
        new_value={"result_status": to_status, "comment": clean_notes, "round_version": round_obj.version},
        description=msg,
        details=clean_notes,
    )
    db.commit()
    invalidate_workspace(workspace_id)
    invalidate_results()

    return RoundLifecycleResponse(
        workspace_id=workspace_id,
        round_id=round_id,
        result_status=to_status,
        version=int(round_obj.version),
        message=msg,
    )


def publish_round_atomic(
    db: Session,
    workspace_id: str,
    round_id: int,
    staff_id: int,
    *,
    confirm: bool = False,
    idempotency_key: Optional[str] = None,
    commit: bool = True,
) -> PublishRoundResultsResponse:
    """
    Atomic, idempotent publication:
    - Requires explicit `confirm=True`.
    - Acquires `SELECT ... FOR UPDATE` on `review_rounds`.
    - Allows publish ONLY from `APPROVED` (or idempotent retry if already `PUBLISHED`/`CORRECTED`).
    - Writes immutable `ResultPublicationSnapshot` (UNIQUE per round) + releases all entries in ONE tx.
    """
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    if not confirm:
        raise ResultsDomainError(
            400,
            "CONFIRMATION_REQUIRED",
            "Explicit confirmation (confirm=true) is required to publish results.",
        )

    req_hash = compute_request_hash({"workspace_id": workspace_id, "round_id": round_id, "confirm": True})
    if idempotency_key:
        try:
            existing_idem = lookup_idempotency_key(
                db, scope="round_publish", workspace_id=workspace_id, idempotency_key=idempotency_key, request_hash=req_hash
            )
        except ValueError:
            raise ResultsDomainError(
                409,
                "IDEMPOTENCY_KEY_CONFLICT",
                "Idempotency-Key was already used with a different publish request.",
            )
        if existing_idem is not None:
            return PublishRoundResultsResponse(**existing_idem[1])

    round_obj = _lock_round(db, workspace_id, round_id)
    current_status = (round_obj.result_status or RoundStatus.DRAFT.value).upper()

    # Idempotent retry when round is already PUBLISHED/CORRECTED
    if current_status in (RoundStatus.PUBLISHED.value, RoundStatus.CORRECTED.value):
        snap = db.query(ResultPublicationSnapshot).filter(ResultPublicationSnapshot.round_id == round_id).first()
        released_cnt = (
            db.query(ResultEntry)
            .filter(ResultEntry.round_id == round_id, ResultEntry.workspace_id == workspace_id, ResultEntry.is_released == True)
            .count()
        )
        resp = PublishRoundResultsResponse(
            workspace_id=workspace_id,
            round_id=round_id,
            round_title=round_obj.title,
            published_count=released_cnt,
            already_published=True,
            snapshot_id=snap.id if snap else None,
            content_hash=snap.content_hash if snap else None,
            message=f"All {released_cnt} results for round '{round_obj.title}' are already published.",
        )
        if idempotency_key:
            store_idempotency_key(
                db,
                scope="round_publish",
                workspace_id=workspace_id,
                idempotency_key=idempotency_key,
                request_hash=req_hash,
                status_code=200,
                response_payload=resp.model_dump(mode="json"),
                actor_id=staff_id,
            )
            if commit:
                db.commit()
        return resp

    if current_status != RoundStatus.APPROVED.value:
        raise ResultsDomainError(
            409,
            "INVALID_ROUND_TRANSITION",
            f"Cannot publish round in status '{current_status}'. Round must be APPROVED before publishing.",
            extra={"from_status": current_status, "action": RoundAction.PUBLISH.value},
        )

    entries_q = (
        db.query(ResultEntry)
        .options(selectinload(ResultEntry.component_scores))
        .filter(ResultEntry.round_id == round_id, ResultEntry.workspace_id == workspace_id)
        .order_by(ResultEntry.student_id.asc(), ResultEntry.id.asc())
    )
    if _is_pg(db):
        entries_q = entries_q.with_for_update(of=ResultEntry)
    entries = entries_q.all()
    if not entries:
        raise ResultsDomainError(
            400,
            "NO_EVALUATED_GRADES",
            "No evaluated grades exist for this review round yet. Evaluate submissions before publishing.",
        )

    max_score = _dec(round_obj.max_score)
    now = datetime.now(timezone.utc)
    snapshot_entries: List[Dict[str, Any]] = []

    for entry in entries:
        if entry.row_status == RowStatus.ABSENT.value:
            if not (entry.absent_reason and entry.absent_reason.strip()):
                raise ResultsDomainError(400, "ABSENT_REASON_REQUIRED", f"Student #{entry.student_id} is absent without reason.")
        else:
            if entry.score is None:
                raise ResultsDomainError(
                    400,
                    "INCOMPLETE_GRADING",
                    f"Incomplete grading detected: Student #{entry.student_id} has a null score.",
                )
            validate_score_bounds(_dec(entry.score), max_score, label=f"Student #{entry.student_id}")
        entry.is_released = True
        entry.released_at = now
        entry.version = int(entry.version or 1) + 1
        entry.updated_at = now
        snapshot_entries.append(
            {
                "result_entry_id": entry.id,
                "student_id": entry.student_id,
                "score": str(_dec(entry.score)) if entry.score is not None else None,
                "row_status": entry.row_status,
                "absent_reason": entry.absent_reason,
                "is_withheld": bool(entry.is_withheld),
                "feedback": entry.feedback,
                "released_at": now.isoformat(),
                "component_scores": [
                    {
                        "component_id": cs.component_id,
                        "score": None if cs.is_cleared else str(_dec(cs.score)),
                        "is_cleared": bool(cs.is_cleared),
                    }
                    for cs in sorted(entry.component_scores, key=lambda c: c.component_id)
                ],
            }
        )

    from_status, to_status = apply_round_status_transition(db, round_obj, RoundAction.PUBLISH.value)
    round_obj.version = int(round_obj.version or 1) + 1
    round_obj.updated_at = now

    snap_payload = {
        "workspace_id": workspace_id,
        "round_id": round_id,
        "round_title": round_obj.title,
        "round_max_score": str(max_score),
        "round_weight": str(_dec(round_obj.weight)) if round_obj.weight is not None else None,
        "published_by_id": staff_id,
        "published_at": now.isoformat(),
        "entries": snapshot_entries,
    }
    canonical = json.dumps(snap_payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    snap = ResultPublicationSnapshot(
        workspace_id=workspace_id,
        round_id=round_id,
        published_by_id=staff_id,
        published_at=now,
        idempotency_key=idempotency_key,
        entry_count=len(entries),
        snapshot_payload=snap_payload,
        content_hash=digest,
    )
    db.add(snap)
    db.flush()

    append_round_lifecycle_event(
        db,
        workspace_id=workspace_id,
        round_id=round_id,
        from_status=from_status,
        to_status=to_status,
        action=RoundAction.PUBLISH.value,
        actor_id=staff_id,
        comment=f"Published {len(entries)} entries (snapshot #{snap.id}, sha256={digest[:12]})",
    )
    log_audit(
        db=db,
        actor_id=staff_id,
        action_type="results_published",
        category="ASSESSMENT",
        status="SUCCESS",
        entity_type="review_round",
        entity_id=round_id,
        workspace_id=workspace_id,
        resource_name=f"Round Results: {round_obj.title}",
        old_value={"result_status": from_status},
        new_value={
            "result_status": to_status,
            "published_count": len(entries),
            "snapshot_id": snap.id,
            "content_hash": digest,
        },
        description=f"Published {len(entries)} results for round '{round_obj.title}' with immutable snapshot #{snap.id}",
    )

    resp = PublishRoundResultsResponse(
        workspace_id=workspace_id,
        round_id=round_id,
        round_title=round_obj.title,
        published_count=len(entries),
        already_published=False,
        snapshot_id=snap.id,
        content_hash=digest,
        message=f"Successfully published {len(entries)} results for round '{round_obj.title}'.",
    )
    if idempotency_key:
        store_idempotency_key(
            db,
            scope="round_publish",
            workspace_id=workspace_id,
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            status_code=200,
            response_payload=resp.model_dump(mode="json"),
            actor_id=staff_id,
        )

    try:
        if commit:
            db.commit()
        else:
            db.flush()
    except IntegrityError:
        db.rollback()
        # Concurrent winner already created the snapshot; return idempotent state.
        snap_existing = db.query(ResultPublicationSnapshot).filter(ResultPublicationSnapshot.round_id == round_id).first()
        released_cnt = (
            db.query(ResultEntry)
            .filter(ResultEntry.round_id == round_id, ResultEntry.workspace_id == workspace_id, ResultEntry.is_released == True)
            .count()
        )
        return PublishRoundResultsResponse(
            workspace_id=workspace_id,
            round_id=round_id,
            round_title=round_obj.title,
            published_count=released_cnt,
            already_published=True,
            snapshot_id=snap_existing.id if snap_existing else None,
            content_hash=snap_existing.content_hash if snap_existing else None,
            message=f"Round '{round_obj.title}' was already published concurrently.",
        )

    invalidate_results()
    invalidate_workspace(workspace_id)
    cache.invalidate_prefix("project:progress:")
    return resp


def correct_result_entry(
    db: Session,
    entry_id: int,
    staff_id: int,
    *,
    new_score: Optional[Decimal] = None,
    component_scores: Optional[Dict[int, Decimal]] = None,
    reason: str,
    expected_version: Optional[int] = None,
) -> ResultCorrection:
    """
    Corrects a PUBLISHED or CORRECTED round result entry:
    - Mandatory reason.
    - Exact Decimal bounds checks (supports per-component corrections with server-calculated total).
    - Transitions round PUBLISHED -> CORRECTED (or CORRECTED -> CORRECTED).
    - Appends immutable ResultCorrection, MarkChangeHistory, RoundLifecycleEvent, and AuditLog.
    """
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ResultsDomainError(400, "REASON_REQUIRED", "A mandatory reason is required for score correction.")

    entry_meta = (
        db.query(ResultEntry.id, ResultEntry.workspace_id, ResultEntry.round_id)
        .filter(ResultEntry.id == entry_id)
        .first()
    )
    if not entry_meta:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Result entry not found.")

    # Strict lock ordering: ReviewRound -> ResultEntry to prevent deadlocks.
    round_obj = _lock_round(db, entry_meta.workspace_id, entry_meta.round_id)

    entry_q = (
        db.query(ResultEntry)
        .options(selectinload(ResultEntry.component_scores))
        .filter(ResultEntry.id == entry_id)
    )
    if _is_pg(db):
        entry_q = entry_q.with_for_update(of=ResultEntry)
    entry = entry_q.first()
    if not entry:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Result entry not found.")
    current_status = (round_obj.result_status or RoundStatus.DRAFT.value).upper()
    if current_status not in (RoundStatus.PUBLISHED.value, RoundStatus.CORRECTED.value):
        raise ResultsDomainError(
            409,
            "CORRECTION_ONLY_FOR_PUBLISHED",
            f"Corrections apply only to PUBLISHED or CORRECTED rounds (current: '{current_status}'). Edit marks in DRAFT instead.",
            extra={"round_status": current_status},
        )

    _check_optimistic_version(
        "result_entry",
        entry.id,
        expected_version,
        int(entry.version or 1),
        extra={"current_score": str(_dec(entry.score)) if entry.score is not None else None},
    )

    max_score = _dec(round_obj.max_score)
    old_score_dec = _dec(entry.score) if entry.score is not None else Decimal("0.00")
    components = _active_components(db, round_obj.id)
    now = datetime.now(timezone.utc)

    if component_scores:
        comp_by_id = {c.id: c for c in components}
        cs_map = {cs.component_id: cs for cs in entry.component_scores}
        for cid_raw, c_raw in component_scores.items():
            cid = int(cid_raw)
            comp = comp_by_id.get(cid)
            if not comp:
                raise ResultsDomainError(400, "INVALID_COMPONENT", f"Component #{cid} is not active for this round.")
            c_dec = to_exact_decimal(c_raw, field_name=comp.name)
            validate_score_bounds(c_dec, _dec(comp.max_score), label=comp.name)
            cs_obj = cs_map.get(cid)
            prev_c = None if (cs_obj is None or cs_obj.is_cleared) else _dec(cs_obj.score)
            if cs_obj:
                cs_obj.score = c_dec
                cs_obj.is_cleared = False
                cs_obj.cleared_at = None
                cs_obj.cleared_by_id = None
                cs_obj.clear_reason = None
                cs_obj.version = int(cs_obj.version or 1) + 1
            else:
                cs_obj = ComponentScore(result_entry_id=entry.id, component_id=cid, score=c_dec, is_cleared=False, version=1)
                db.add(cs_obj)
                entry.component_scores.append(cs_obj)
            append_mark_history(
                db, workspace_id=entry.workspace_id, round_id=round_obj.id, result_entry_id=entry.id,
                component_id=cid, student_id=entry.student_id, actor_id=staff_id,
                source=MarkSource.CORRECTION.value, action=MarkAction.CORRECT.value,
                old_value=prev_c, new_value=c_dec, reason=clean_reason,
            )
        active_cids = {c.id for c in components}
        final_dec = compute_server_total(
            _dec(x.score) for x in entry.component_scores if x.component_id in active_cids and not x.is_cleared and x.score is not None
        )
        if final_dec is None:
            raise ResultsDomainError(400, "SCORE_REQUIRED", "Corrected component scores must yield a valid total.")
    else:
        if new_score is None:
            raise ResultsDomainError(400, "SCORE_REQUIRED", "Provide new_score or component_scores.")
        final_dec = to_exact_decimal(new_score, field_name="new_score")
        validate_score_bounds(final_dec, max_score, label="new_score")

    correction = ResultCorrection(
        result_entry_id=entry.id,
        corrected_by_id=staff_id,
        old_score=old_score_dec,
        new_score=final_dec,
        reason=clean_reason,
        created_at=now,
    )
    db.add(correction)
    db.flush()

    old_row_status = entry.row_status
    entry.score = final_dec
    entry.row_status = RowStatus.ENTERED.value
    entry.version = int(entry.version or 1) + 1
    entry.updated_at = now

    from_status, to_status = apply_round_status_transition(db, round_obj, RoundAction.CORRECT.value)
    round_obj.version = int(round_obj.version or 1) + 1
    round_obj.updated_at = now

    append_mark_history(
        db, workspace_id=entry.workspace_id, round_id=round_obj.id, result_entry_id=entry.id,
        student_id=entry.student_id, actor_id=staff_id, source=MarkSource.CORRECTION.value,
        action=MarkAction.CORRECT.value, old_value=old_score_dec, new_value=final_dec,
        old_row_status=old_row_status, new_row_status=entry.row_status, reason=clean_reason,
    )
    append_round_lifecycle_event(
        db, workspace_id=entry.workspace_id, round_id=round_obj.id,
        from_status=from_status, to_status=to_status, action=RoundAction.CORRECT.value,
        actor_id=staff_id, comment=clean_reason,
    )
    log_audit(
        db=db,
        actor_id=staff_id,
        action_type="score_corrected",
        category="ASSESSMENT",
        status="SUCCESS",
        entity_type="result_entry",
        entity_id=entry.id,
        workspace_id=entry.workspace_id,
        old_value={"score": str(old_score_dec), "round_status": from_status},
        new_value={"score": str(final_dec), "reason": clean_reason, "round_status": to_status, "entry_version": entry.version},
    )

    db.commit()
    db.refresh(correction)
    invalidate_results(entry.student_id)
    invalidate_workspace(entry.workspace_id)
    cache.invalidate_prefix("project:progress:")
    return correction


def list_round_mark_history(
    db: Session,
    workspace_id: str,
    round_id: int,
    staff_id: int,
    *,
    student_id: Optional[int] = None,
    cursor: Optional[str] = None,
    limit: int = DEFAULT_PAGE_LIMIT,
) -> MarkHistoryCursorResponse:
    """Keyset-paginated append-only mark change history (created_at DESC, id DESC)."""
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    safe_limit = max(1, min(int(limit), MAX_PAGE_LIMIT))
    q = (
        db.query(MarkChangeHistory)
        .options(joinedload(MarkChangeHistory.actor))
        .filter(
            MarkChangeHistory.workspace_id == workspace_id,
            MarkChangeHistory.round_id == round_id,
        )
    )
    if student_id is not None:
        q = q.filter(MarkChangeHistory.student_id == student_id)
    if cursor:
        try:
            cur_ts, cur_id = decode_cursor(cursor)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        if cur_ts is not None:
            q = q.filter(
                or_(
                    MarkChangeHistory.created_at < cur_ts,
                    and_(MarkChangeHistory.created_at == cur_ts, MarkChangeHistory.id < cur_id),
                )
            )
        else:
            q = q.filter(MarkChangeHistory.id < cur_id)

    rows = q.order_by(MarkChangeHistory.created_at.desc(), MarkChangeHistory.id.desc()).limit(safe_limit + 1).all()
    has_more = len(rows) > safe_limit
    page_rows = rows[:safe_limit]
    next_cursor = encode_cursor(page_rows[-1].created_at, page_rows[-1].id) if (has_more and page_rows) else None

    return MarkHistoryCursorResponse(
        items=[
            MarkHistoryItemResponse(
                id=r.id,
                workspace_id=r.workspace_id,
                round_id=r.round_id,
                result_entry_id=r.result_entry_id,
                component_id=r.component_id,
                student_id=r.student_id,
                actor_id=r.actor_id,
                actor_name=r.actor.full_name if r.actor else None,
                source=r.source,
                action=r.action,
                old_value=str(_dec(r.old_value)) if r.old_value is not None else None,
                new_value=str(_dec(r.new_value)) if r.new_value is not None else None,
                old_row_status=r.old_row_status,
                new_row_status=r.new_row_status,
                reason=r.reason,
                request_id=r.request_id,
                created_at=_ensure_utc(r.created_at),
            )
            for r in page_rows
        ],
        next_cursor=next_cursor,
        has_more=has_more,
        limit=safe_limit,
    )


def list_round_lifecycle_events(
    db: Session,
    workspace_id: str,
    round_id: int,
    staff_id: int,
    cursor: Optional[str] = None,
    limit: int = DEFAULT_PAGE_LIMIT,
) -> CursorPaginatedResponse[RoundLifecycleEventResponse]:
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")
    safe_limit = max(1, min(int(limit), MAX_PAGE_LIMIT))
    q = (
        db.query(RoundLifecycleEvent)
        .options(joinedload(RoundLifecycleEvent.actor))
        .filter(RoundLifecycleEvent.workspace_id == workspace_id, RoundLifecycleEvent.round_id == round_id)
    )
    if cursor is not None:
        try:
            _c_ts, c_id = decode_cursor(cursor)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        q = q.filter(RoundLifecycleEvent.id < c_id)
    rows = q.order_by(RoundLifecycleEvent.id.desc()).limit(safe_limit + 1).all()
    has_more = len(rows) > safe_limit
    page_rows = rows[:safe_limit]
    next_cursor = encode_cursor(page_rows[-1].created_at, page_rows[-1].id) if (has_more and page_rows) else None
    items = [
        RoundLifecycleEventResponse(
            id=r.id,
            workspace_id=r.workspace_id,
            round_id=r.round_id,
            from_status=r.from_status,
            to_status=r.to_status,
            action=r.action,
            actor_id=r.actor_id,
            actor_name=r.actor.full_name if r.actor else None,
            comment=r.comment,
            request_id=r.request_id,
            created_at=_ensure_utc(r.created_at),
        )
        for r in page_rows
    ]
    return CursorPaginatedResponse(items=items, next_cursor=next_cursor, has_more=has_more, limit=safe_limit)


def get_round_publication_snapshot(
    db: Session,
    workspace_id: str,
    round_id: int,
    staff_id: int,
) -> PublicationSnapshotResponse:
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")
    snap = (
        db.query(ResultPublicationSnapshot)
        .filter(ResultPublicationSnapshot.workspace_id == workspace_id, ResultPublicationSnapshot.round_id == round_id)
        .first()
    )
    if not snap:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No publication snapshot exists for this round.")
    payload = json.loads(snap.snapshot_payload) if isinstance(snap.snapshot_payload, str) else snap.snapshot_payload
    return PublicationSnapshotResponse(
        id=snap.id,
        workspace_id=snap.workspace_id,
        round_id=snap.round_id,
        published_by_id=snap.published_by_id,
        published_at=_ensure_utc(snap.published_at),
        idempotency_key=snap.idempotency_key,
        entry_count=snap.entry_count,
        content_hash=snap.content_hash,
        snapshot_payload=payload,
    )


def get_student_group_results(
    db: Session,
    student_id: int,
    academic_year: Optional[str] = None,
) -> StudentGroupResultsResponse:
    """
    Returns published Workspace -> Evaluation Round -> Group -> Members -> Marks directly from DB.
    Strictly hides unpublished and withheld rows, flags, missing/graded counts, and audit internals.
    """
    active_groups = get_user_active_groups(db, student_id)
    if not active_groups:
        return StudentGroupResultsResponse(academic_years=[], workspaces=[])

    group_by_ws = {g.workspace_id: g for g in active_groups}
    all_ws_ids = list(group_by_ws.keys())

    enrolled_ws = (
        db.query(Workspace)
        .filter(Workspace.id.in_(all_ws_ids))
        .order_by(Workspace.term.desc(), Workspace.id.asc())
        .all()
    )
    academic_years = sorted({ws.term for ws in enrolled_ws if ws.term}, reverse=True)
    if academic_year and academic_year != "ALL":
        enrolled_ws = [ws for ws in enrolled_ws if ws.term == academic_year]
    if not enrolled_ws:
        return StudentGroupResultsResponse(academic_years=academic_years, workspaces=[])

    ws_ids = [ws.id for ws in enrolled_ws]
    group_ids = [group_by_ws[ws.id].id for ws in enrolled_ws if ws.id in group_by_ws]

    members = (
        db.query(GroupMembership)
        .join(User, GroupMembership.user_id == User.id)
        .options(joinedload(GroupMembership.user))
        .filter(
            GroupMembership.group_id.in_(group_ids),
            GroupMembership.workspace_id.in_(ws_ids),
            GroupMembership.status == "ACTIVE",
        )
        .order_by(func.lower(func.coalesce(User.roll_number, User.email)).asc(), User.id.asc())
        .all()
    )
    members_by_group: Dict[int, List[GroupMembership]] = {}
    member_user_ids_set = set()
    for m in members:
        members_by_group.setdefault(m.group_id, []).append(m)
        member_user_ids_set.add(m.user_id)
    member_user_ids = list(member_user_ids_set)

    projects = (
        db.query(Project)
        .filter(Project.workspace_id.in_(ws_ids), Project.group_id.in_(group_ids))
        .all()
    )
    project_by_ws = {}
    for p in projects:
        grp = group_by_ws.get(p.workspace_id)
        if grp and grp.id == p.group_id:
            project_by_ws[p.workspace_id] = p

    rounds = (
        db.query(ReviewRound)
        .filter(ReviewRound.workspace_id.in_(ws_ids))
        .order_by(ReviewRound.workspace_id.asc(), ReviewRound.order_index.asc(), ReviewRound.id.asc())
        .all()
    )
    round_ids = [r.id for r in rounds]

    released_entries = []
    if round_ids and member_user_ids:
        released_entries = (
            db.query(ResultEntry)
            .filter(
                ResultEntry.round_id.in_(round_ids),
                ResultEntry.student_id.in_(member_user_ids),
                ResultEntry.is_released == True,
                ResultEntry.is_withheld == False,
            )
            .all()
        )

    entry_map = {(e.round_id, e.student_id): e for e in released_entries}
    entry_ids = [e.id for e in released_entries]
    corrected_entry_ids = set()
    if entry_ids:
        corr_rows = (
            db.query(ResultCorrection.result_entry_id)
            .filter(ResultCorrection.result_entry_id.in_(entry_ids))
            .distinct()
            .all()
        )
        corrected_entry_ids = {cid for (cid,) in corr_rows}

    rounds_by_ws: Dict[str, List[ReviewRound]] = {}
    for r in rounds:
        rounds_by_ws.setdefault(r.workspace_id, []).append(r)

    ws_sections: List[StudentGroupWorkspaceSection] = []
    for ws in enrolled_ws:
        ws_group = group_by_ws.get(ws.id)
        if not ws_group:
            continue
        ws_members = members_by_group.get(ws_group.id, [])
        ws_member_ids = [m.user_id for m in ws_members]
        proj = project_by_ws.get(ws.id)
        proj_title = proj.name if proj else "Group Project"
        round_sections: List[StudentGroupRoundSection] = []

        for r in rounds_by_ws.get(ws.id, []):
            has_released = any((r.id, uid) in entry_map for uid in ws_member_ids)
            if not has_released:
                continue

            max_score = _dec(r.max_score)
            member_rows: List[StudentGroupMemberResultRow] = []
            latest_rel_at = None

            for m in ws_members:
                u = m.user
                if not u:
                    continue
                entry = entry_map.get((r.id, u.id))
                if not entry:
                    continue
                score_val = _dec(entry.score) if entry.score is not None else None
                pct = compute_percentage_decimal(score_val, max_score) if score_val is not None else None
                rel_at = _ensure_utc(entry.released_at)
                if rel_at and (latest_rel_at is None or rel_at > latest_rel_at):
                    latest_rel_at = rel_at

                if entry.row_status == RowStatus.ABSENT.value:
                    disp_status = "ABSENT"
                else:
                    disp_status = "CORRECTED" if entry.id in corrected_entry_ids else "PUBLISHED"

                member_rows.append(
                    StudentGroupMemberResultRow(
                        student_id=u.id,
                        roll_number=u.roll_number or u.email.split("@")[0],
                        student_name=u.full_name,
                        result_entry_id=entry.id,
                        score=score_val,
                        max_score=max_score,
                        percentage=pct,
                        status=disp_status,
                        is_self=(u.id == student_id),
                    )
                )

            if member_rows:
                round_sections.append(
                    StudentGroupRoundSection(
                        round_id=r.id,
                        round_title=r.title,
                        round_order=r.order_index,
                        max_score=max_score,
                        released_at=latest_rel_at,
                        group_id=ws_group.id,
                        group_code=ws_group.code,
                        group_name=ws_group.name,
                        project_title=proj_title,
                        members=member_rows,
                    )
                )

        if round_sections:
            ws_sections.append(
                StudentGroupWorkspaceSection(
                    workspace_id=ws.id,
                    workspace_name=ws.name,
                    term=ws.term,
                    rounds=round_sections,
                )
            )

    return StudentGroupResultsResponse(academic_years=academic_years, workspaces=ws_sections)


def get_student_result_detail(
    db: Session,
    entry_id: int,
    student_id: int,
) -> StudentResultDetailResponse:
    """Returns detailed published, non-withheld evaluation breakdown strictly for the owning student."""
    entry = (
        db.query(ResultEntry)
        .options(
            joinedload(ResultEntry.round).joinedload(ReviewRound.workspace),
            joinedload(ResultEntry.review).joinedload(Review.reviewer),
            joinedload(ResultEntry.student),
            joinedload(ResultEntry.component_scores).joinedload(ComponentScore.component),
        )
        .filter(ResultEntry.id == entry_id)
        .first()
    )
    if not entry or not entry.is_released or entry.is_withheld or entry.student_id != student_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Published result not found or access denied.",
        )

    round_obj = entry.round
    ws = round_obj.workspace
    active_group = get_user_workspace_group(db, student_id, ws.id)
    if not active_group:
        hist_gm = (
            db.query(GroupMembership)
            .options(joinedload(GroupMembership.group))
            .filter(GroupMembership.workspace_id == ws.id, GroupMembership.user_id == student_id)
            .order_by(GroupMembership.joined_at.desc(), GroupMembership.id.desc())
            .first()
        )
        active_group = hist_gm.group if hist_gm else None
    if not active_group:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Workspace group membership required.")

    user = entry.student
    max_score = _dec(round_obj.max_score)
    score_val = _dec(entry.score) if entry.score is not None else Decimal("0.00")
    pct = compute_percentage_decimal(score_val, max_score)

    components = _active_components(db, round_obj.id)
    cs_by_cid = {cs.component_id: _dec(cs.score) for cs in entry.component_scores if not cs.is_cleared and cs.score is not None}
    comp_details = [
        ComponentScoreDetail(
            component_id=c.id,
            component_name=c.name,
            assessment_type=c.assessment_type,
            max_score=_dec(c.max_score),
            score=cs_by_cid.get(c.id),
        )
        for c in components
    ]

    corrections = (
        db.query(ResultCorrection)
        .options(joinedload(ResultCorrection.corrected_by))
        .filter(ResultCorrection.result_entry_id == entry.id)
        .order_by(ResultCorrection.created_at.asc(), ResultCorrection.id.asc())
        .all()
    )

    return StudentResultDetailResponse(
        result_entry_id=entry.id,
        workspace_id=ws.id,
        workspace_name=ws.name,
        term=ws.term,
        round_id=round_obj.id,
        round_title=round_obj.title,
        group_id=active_group.id,
        group_code=active_group.code,
        group_name=active_group.name,
        student_id=user.id,
        roll_number=user.roll_number or user.email.split("@")[0],
        student_name=user.full_name,
        score=score_val,
        max_score=max_score,
        percentage=pct,
        status="ABSENT" if entry.row_status == RowStatus.ABSENT.value else ("CORRECTED" if corrections else "PUBLISHED"),
        published_at=_ensure_utc(entry.released_at),
        feedback=entry.feedback or (entry.review.feedback if entry.review else None),
        reviewer_name=entry.review.reviewer.full_name if (entry.review and entry.review.reviewer) else None,
        components=comp_details,
        history=_build_entry_history(entry, corrections),
    )
