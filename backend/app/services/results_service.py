"""
Results Service Module.

Implements group-wise results retrieval (Workspace -> Evaluation Round -> Group ID ASC -> Roll Number ASC),
staff overview metrics, assessment component configuration (Individual vs Group-Shared),
bulk marks entry & CSV import, and the Draft -> Under Review -> Approved -> Published / Corrected lifecycle.
"""

import io
import csv
from datetime import datetime, timezone
from typing import List, Optional, Dict, Tuple
from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.models.user import User
from app.models.workspace import Workspace, WorkspaceGroup, WorkspaceStaff
from app.models.group import Group, GroupMembership
from app.models.project import Project
from app.models.review import (
    ReviewRound,
    Submission,
    SubmissionVersion,
    Review,
    ResultEntry,
    ResultCorrection,
    AssessmentComponent,
    ComponentScore,
)
from app.schemas.result import (
    AssessmentComponentSchema,
    ComponentScoreDetail,
    StaffResultsOverviewKPI,
    StaffWorkspaceRoundRecord,
    StaffResultsOverviewResponse,
    GroupStudentResultRow,
    WorkspaceGroupResultSection,
    RoundGroupResultsResponse,
    StudentMarkInput,
    RoundMarksBulkSaveResponse,
    RoundLifecycleResponse,
    StudentGroupMemberResultRow,
    StudentGroupRoundSection,
    StudentGroupWorkspaceSection,
    StudentGroupResultsResponse,
    StudentResultDetailResponse,
    ResultHistoryItem,
)
from app.core.permissions import (
    can_access_workspace,
    get_user_active_groups,
    get_user_workspace_group,
)
from app.services.audit_service import log_audit
from app.core.cache import cache, invalidate_results, invalidate_workspace


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _derive_round_status(round_obj: ReviewRound, entries: List[ResultEntry]) -> str:
    """Derive effective lifecycle status while honoring explicit lifecycle states."""
    explicit = (round_obj.result_status or "DRAFT").upper()
    if explicit in ("CORRECTED", "PUBLISHED", "APPROVED", "UNDER_REVIEW"):
        return explicit
    # Backward-compatible check: if all graded entries were released via legacy endpoint
    graded = [e for e in entries if e.score is not None]
    if graded and all(e.is_released for e in graded):
        return "PUBLISHED"
    return "DRAFT"


def _build_entry_history(entry: ResultEntry, corrections: List[ResultCorrection]) -> List[ResultHistoryItem]:
    items: List[ResultHistoryItem] = []
    if entry.is_released and entry.released_at:
        items.append(
            ResultHistoryItem(
                event_type="PUBLISHED",
                timestamp=_ensure_utc(entry.released_at),
                actor_name=entry.review.reviewer.full_name if (entry.review and entry.review.reviewer) else None,
                new_score=float(entry.score) if entry.score is not None else None,
                reason="Published to student",
            )
        )
    for corr in corrections:
        items.append(
            ResultHistoryItem(
                event_type="CORRECTED",
                timestamp=_ensure_utc(corr.created_at),
                actor_name=corr.corrected_by.full_name if corr.corrected_by else None,
                old_score=float(corr.old_score),
                new_score=float(corr.new_score),
                reason=corr.reason,
            )
        )
    items.sort(key=lambda x: x.timestamp or datetime.min.replace(tzinfo=timezone.utc))
    return items


def get_staff_results_overview(
    db: Session,
    staff_id: int,
    academic_year: Optional[str] = None,
    status_filter: Optional[str] = None,
    search: Optional[str] = None,
) -> StaffResultsOverviewResponse:
    """Returns staff-scoped Results Overview KPIs and Workspace -> Round records."""
    staff_ws_ids = [
        ws_id
        for (ws_id,) in db.query(WorkspaceStaff.workspace_id)
        .filter(WorkspaceStaff.user_id == staff_id)
        .all()
    ]
    workspaces = (
        db.query(Workspace)
        .filter(
            (Workspace.owner_id == staff_id) | (Workspace.id.in_(staff_ws_ids) if staff_ws_ids else False)
        )
        .order_by(Workspace.term.desc(), Workspace.id.asc())
        .all()
    )

    academic_years = sorted({ws.term for ws in workspaces if ws.term}, reverse=True)
    if academic_year and academic_year != "ALL":
        workspaces = [ws for ws in workspaces if ws.term == academic_year]

    if search and search.strip():
        q = search.strip().lower()
        workspaces_filtered_ids = set()
        for ws in workspaces:
            if q in ws.id.lower() or q in ws.name.lower() or q in (ws.term or "").lower():
                workspaces_filtered_ids.add(ws.id)
    else:
        workspaces_filtered_ids = None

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

    # Batch query enrolled groups and student counts per workspace
    wg_rows = (
        db.query(WorkspaceGroup.workspace_id, WorkspaceGroup.group_id)
        .join(Group, WorkspaceGroup.group_id == Group.id)
        .filter(WorkspaceGroup.workspace_id.in_(ws_ids), Group.is_deleted == False)
        .all()
    )
    groups_by_ws: Dict[str, List[int]] = {}
    all_group_ids = set()
    for ws_id, gid in wg_rows:
        groups_by_ws.setdefault(ws_id, []).append(gid)
        all_group_ids.add(gid)

    student_count_by_group: Dict[int, int] = {}
    if all_group_ids:
        counts = (
            db.query(GroupMembership.group_id, func.count(GroupMembership.id))
            .filter(
                GroupMembership.group_id.in_(list(all_group_ids)),
                GroupMembership.status == "ACTIVE",
            )
            .group_by(GroupMembership.group_id)
            .all()
        )
        student_count_by_group = {gid: cnt for gid, cnt in counts}

    entries_by_round: Dict[int, List[ResultEntry]] = {}
    if round_ids:
        all_entries = db.query(ResultEntry).filter(ResultEntry.round_id.in_(round_ids)).all()
        for entry in all_entries:
            entries_by_round.setdefault(entry.round_id, []).append(entry)

    records: List[StaffWorkspaceRoundRecord] = []
    active_rounds = 0
    pending_evaluations = 0
    approved_results = 0
    published_results = 0

    for r in rounds:
        ws = ws_by_id.get(r.workspace_id)
        if not ws:
            continue
        r_entries = entries_by_round.get(r.id, [])
        effective_status = _derive_round_status(r, r_entries)

        if r.is_open:
            active_rounds += 1
        if effective_status in ("DRAFT", "UNDER_REVIEW"):
            pending_evaluations += 1
        elif effective_status == "APPROVED":
            approved_results += 1
        elif effective_status in ("PUBLISHED", "CORRECTED"):
            published_results += 1

        if workspaces_filtered_ids is not None:
            q = search.strip().lower()
            if ws.id not in workspaces_filtered_ids and q not in r.title.lower():
                continue

        if status_filter and status_filter != "ALL":
            if effective_status != status_filter.upper():
                continue

        gids = groups_by_ws.get(ws.id, [])
        students_count = sum(student_count_by_group.get(gid, 0) for gid in gids)
        evaluated_count = len([e for e in r_entries if e.score is not None])
        eval_progress = round((evaluated_count / students_count) * 100.0, 1) if students_count > 0 else 0.0
        last_updated = _ensure_utc(r.updated_at or r.created_at)

        records.append(
            StaffWorkspaceRoundRecord(
                workspace_id=ws.id,
                workspace_name=ws.name,
                term=ws.term,
                round_id=r.id,
                round_title=r.title,
                round_order=r.order_index,
                max_score=float(r.max_score),
                groups_count=len(gids),
                students_count=students_count,
                evaluated_count=evaluated_count,
                evaluation_progress=min(100.0, eval_progress),
                result_status=effective_status,
                last_updated=last_updated,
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
    """
    Retrieves Workspace -> Evaluation Round -> Group ID ASC -> Roll Number ASC hierarchy
    using database-level ordering and batched queries (no N+1).
    """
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

    components = (
        db.query(AssessmentComponent)
        .filter(AssessmentComponent.round_id == round_id)
        .order_by(AssessmentComponent.order_index.asc(), AssessmentComponent.id.asc())
        .all()
    )

    # DB-ordered groups: ascending Group.id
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

    # DB-ordered memberships: Group.id ASC, then Roll Number ASC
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
        .filter(ResultEntry.round_id == round_id)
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
            .order_by(ResultCorrection.created_at.asc())
            .all()
        )
        for c in corrections:
            corrections_by_entry.setdefault(c.result_entry_id, []).append(c)

    effective_status = _derive_round_status(round_obj, entries)
    max_score = float(round_obj.max_score)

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
                score_by_comp = {cs.component_id: float(cs.score) for cs in entry.component_scores} if entry else {}
                for comp in components:
                    comp_details.append(
                        ComponentScoreDetail(
                            component_id=comp.id,
                            component_name=comp.name,
                            assessment_type=comp.assessment_type,
                            max_score=float(comp.max_score),
                            score=score_by_comp.get(comp.id),
                        )
                    )

            if entry and entry.score is not None:
                score_val = float(entry.score)
                pct = round((score_val / max_score) * 100.0, 2) if max_score > 0 else 0.0
                corr_list = corrections_by_entry.get(entry.id, [])
                if entry.is_released:
                    row_status = "CORRECTED" if corr_list else "PUBLISHED"
                else:
                    row_status = effective_status if effective_status in ("UNDER_REVIEW", "APPROVED") else "DRAFT"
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
                        status=row_status,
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
                        result_entry_id=entry.id if entry else None,
                        score=None,
                        max_score=max_score,
                        percentage=None,
                        feedback=entry.feedback if entry else None,
                        status="MISSING",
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
        review_notes=round_obj.review_notes,
        approved_by_name=round_obj.approved_by.full_name if round_obj.approved_by else None,
        approved_at=_ensure_utc(round_obj.approved_at),
        components=[
            AssessmentComponentSchema(
                id=c.id,
                name=c.name,
                max_score=float(c.max_score),
                assessment_type=c.assessment_type,
                order_index=c.order_index,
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
) -> List[AssessmentComponentSchema]:
    """Configures assessment components (Individual vs Group-Shared) for a review round."""
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    round_obj = (
        db.query(ReviewRound)
        .filter(ReviewRound.id == round_id, ReviewRound.workspace_id == workspace_id)
        .first()
    )
    if not round_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation round not found.")

    if round_obj.result_status in ("PUBLISHED", "CORRECTED"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot reconfigure assessment components after results are published.",
        )

    if not components_input:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one component is required.")

    total_max = 0.0
    for idx, comp in enumerate(components_input, 1):
        if not comp.name or not comp.name.strip():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Component #{idx} name is required.")
        if comp.max_score <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Component '{comp.name}' max score must be greater than 0.",
            )
        if comp.assessment_type not in ("INDIVIDUAL", "GROUP_SHARED"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid assessment type '{comp.assessment_type}'. Must be INDIVIDUAL or GROUP_SHARED.",
            )
        total_max += float(comp.max_score)

    existing = {
        c.id: c
        for c in db.query(AssessmentComponent).filter(AssessmentComponent.round_id == round_id).all()
    }
    kept_ids = set()
    saved_components: List[AssessmentComponent] = []

    for idx, comp in enumerate(components_input, 1):
        if comp.id and comp.id in existing:
            obj = existing[comp.id]
            obj.name = comp.name.strip()
            obj.max_score = comp.max_score
            obj.assessment_type = comp.assessment_type
            obj.order_index = idx
            kept_ids.add(obj.id)
        else:
            obj = AssessmentComponent(
                round_id=round_id,
                name=comp.name.strip(),
                max_score=comp.max_score,
                assessment_type=comp.assessment_type,
                order_index=idx,
            )
            db.add(obj)
        saved_components.append(obj)

    for cid, old_obj in existing.items():
        if cid not in kept_ids:
            db.delete(old_obj)

    round_obj.max_score = round(total_max, 2)
    round_obj.updated_at = datetime.now(timezone.utc)

    log_audit(
        db=db,
        actor_id=staff_id,
        action_type="assessment_components_configured",
        category="ASSESSMENT",
        status="SUCCESS",
        entity_type="review_round",
        entity_id=round_id,
        workspace_id=workspace_id,
        new_value={"components": [c.model_dump() for c in components_input], "max_score": float(round_obj.max_score)},
    )

    db.commit()
    for obj in saved_components:
        db.refresh(obj)

    invalidate_workspace(workspace_id)
    return [
        AssessmentComponentSchema(
            id=c.id,
            name=c.name,
            max_score=float(c.max_score),
            assessment_type=c.assessment_type,
            order_index=c.order_index,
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
    """Ensures a Project -> Submission -> SubmissionVersion -> Review chain exists for marks entry."""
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
) -> RoundMarksBulkSaveResponse:
    """
    Validates and saves individual & group-shared marks for students in a review round.
    Auto-calculates totals when assessment components are configured.
    """
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    round_obj = (
        db.query(ReviewRound)
        .filter(ReviewRound.id == round_id, ReviewRound.workspace_id == workspace_id)
        .first()
    )
    if not round_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation round not found.")

    if round_obj.result_status in ("PUBLISHED", "CORRECTED"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Published results cannot be bulk-edited directly. Use the Correction workflow to revise published marks.",
        )

    components = (
        db.query(AssessmentComponent)
        .filter(AssessmentComponent.round_id == round_id)
        .order_by(AssessmentComponent.order_index.asc(), AssessmentComponent.id.asc())
        .all()
    )
    comp_by_id = {c.id: c for c in components}

    # Map enrolled students -> group_id (ACTIVE memberships in this workspace)
    enrolled_members = (
        db.query(GroupMembership.user_id, GroupMembership.group_id)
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
    group_by_student = {uid: gid for uid, gid in enrolled_members}
    members_by_group: Dict[int, List[int]] = {}
    for uid, gid in enrolled_members:
        members_by_group.setdefault(gid, []).append(uid)

    # Validate inputs first
    errors: List[str] = []
    max_score = float(round_obj.max_score)
    input_by_student: Dict[int, StudentMarkInput] = {item.student_id: item for item in entries_input}

    # Sync GROUP_SHARED component scores across group members if provided for any member
    if components:
        group_shared_comp_ids = {c.id for c in components if c.assessment_type == "GROUP_SHARED"}
        group_shared_values: Dict[Tuple[int, int], float] = {}
        for item in entries_input:
            gid = group_by_student.get(item.student_id)
            if not gid or not item.component_scores:
                continue
            for cid, val in item.component_scores.items():
                if int(cid) in group_shared_comp_ids and val is not None:
                    group_shared_values[(gid, int(cid))] = float(val)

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

    for sid, item in input_by_student.items():
        if sid not in group_by_student:
            errors.append(f"Student #{sid} is not enrolled in workspace {workspace_id}.")
            continue

        if components and item.component_scores is not None:
            for cid_raw, c_val in item.component_scores.items():
                cid = int(cid_raw)
                comp = comp_by_id.get(cid)
                if not comp:
                    errors.append(f"Invalid component #{cid} for round #{round_id}.")
                    continue
                if c_val is not None and (c_val < 0 or c_val > float(comp.max_score)):
                    errors.append(
                        f"Student #{sid} score {c_val} for '{comp.name}' exceeds bounds (0 - {float(comp.max_score)})."
                    )
        elif item.score is not None:
            if item.score < 0 or item.score > max_score:
                errors.append(f"Student #{sid} score {item.score} exceeds round maximum (0 - {max_score}).")

    if errors:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=" ".join(errors[:5]))

    existing_entries = {
        e.student_id: e
        for e in db.query(ResultEntry)
        .options(joinedload(ResultEntry.component_scores))
        .filter(ResultEntry.round_id == round_id)
        .all()
    }

    review_by_group: Dict[int, Review] = {}
    saved_count = 0

    for sid, item in input_by_student.items():
        gid = group_by_student[sid]

        # Determine final total score
        computed_total: Optional[float] = None
        if components and item.component_scores is not None:
            valid_scores = [float(v) for v in item.component_scores.values() if v is not None]
            if valid_scores:
                computed_total = round(sum(valid_scores), 2)
        elif item.score is not None:
            computed_total = round(float(item.score), 2)

        if computed_total is None and item.feedback is None:
            continue

        entry = existing_entries.get(sid)
        if not entry:
            if computed_total is None:
                continue
            if gid not in review_by_group:
                review_by_group[gid] = _get_or_create_review_for_student(
                    db, workspace_id, round_obj, gid, sid, staff_id
                )
            entry = ResultEntry(
                review_id=review_by_group[gid].id,
                student_id=sid,
                round_id=round_id,
                score=computed_total,
                feedback=item.feedback,
                is_released=False,
            )
            db.add(entry)
            db.flush()
            existing_entries[sid] = entry
        else:
            if computed_total is not None:
                entry.score = computed_total
            if item.feedback is not None:
                entry.feedback = item.feedback

        if components and item.component_scores is not None:
            existing_cs = {cs.component_id: cs for cs in entry.component_scores}
            for cid_raw, c_val in item.component_scores.items():
                cid = int(cid_raw)
                if c_val is None:
                    if cid in existing_cs:
                        db.delete(existing_cs[cid])
                    continue
                if cid in existing_cs:
                    existing_cs[cid].score = round(float(c_val), 2)
                else:
                    db.add(
                        ComponentScore(
                            result_entry_id=entry.id,
                            component_id=cid,
                            score=round(float(c_val), 2),
                        )
                    )
        saved_count += 1

    round_obj.updated_at = datetime.now(timezone.utc)
    if round_obj.result_status not in ("DRAFT", "UNDER_REVIEW", "APPROVED"):
        round_obj.result_status = "DRAFT"

    log_audit(
        db=db,
        actor_id=staff_id,
        action_type="marks_saved",
        category="ASSESSMENT",
        status="SUCCESS",
        entity_type="review_round",
        entity_id=round_id,
        workspace_id=workspace_id,
        description=f"Saved marks for {saved_count} student(s) in round '{round_obj.title}'",
    )

    db.commit()
    invalidate_workspace(workspace_id)
    invalidate_results()

    total_students = len(group_by_student)
    graded_now = db.query(ResultEntry).filter(ResultEntry.round_id == round_id, ResultEntry.score.isnot(None)).count()
    missing_count = max(0, total_students - graded_now)

    return RoundMarksBulkSaveResponse(
        saved_count=saved_count,
        missing_count=missing_count,
        errors=[],
        message=f"Saved marks for {saved_count} student(s). {missing_count} student(s) remaining.",
    )


def import_round_marks_csv(
    db: Session,
    workspace_id: str,
    round_id: int,
    staff_id: int,
    csv_text: str,
) -> RoundMarksBulkSaveResponse:
    """Imports marks from a CSV string matching roll_number or student_email."""
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    if not reader.fieldnames:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="CSV file is empty or missing headers.")

    components = (
        db.query(AssessmentComponent)
        .filter(AssessmentComponent.round_id == round_id)
        .order_by(AssessmentComponent.order_index.asc())
        .all()
    )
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

    for row_idx, row in enumerate(reader, 2):
        norm_row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        roll = norm_row.get("roll_number") or norm_row.get("roll number") or ""
        email = norm_row.get("student_email") or norm_row.get("email") or ""

        user = user_by_roll.get(roll.lower()) or user_by_email.get(email.lower())
        if not user:
            row_errors.append(f"Row {row_idx}: Unknown or unenrolled student ({roll or email}).")
            continue

        feedback = norm_row.get("feedback") or None
        comp_scores: Dict[int, Optional[float]] = {}
        total_score: Optional[float] = None

        if components:
            for cname_lower, comp in comp_by_name.items():
                if cname_lower in norm_row and norm_row[cname_lower] != "":
                    try:
                        val = float(norm_row[cname_lower])
                        if val < 0 or val > float(comp.max_score):
                            row_errors.append(
                                f"Row {row_idx} ({roll or email}): '{comp.name}' score {val} out of range (0-{float(comp.max_score)})."
                            )
                        else:
                            comp_scores[comp.id] = val
                    except ValueError:
                        row_errors.append(f"Row {row_idx} ({roll or email}): Invalid numeric value for '{comp.name}'.")
        if not comp_scores:
            raw_score = norm_row.get("score") or norm_row.get("marks") or ""
            if raw_score != "":
                try:
                    total_score = float(raw_score)
                except ValueError:
                    row_errors.append(f"Row {row_idx} ({roll or email}): Invalid numeric score '{raw_score}'.")
                    continue

        entries_input.append(
            StudentMarkInput(
                student_id=user.id,
                score=total_score,
                feedback=feedback,
                component_scores=comp_scores if comp_scores else None,
            )
        )

    if row_errors:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=" ".join(row_errors[:5]))

    if not entries_input:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No valid student rows found in CSV.")

    return save_round_marks(db, workspace_id, round_id, staff_id, entries_input)


def transition_round_lifecycle(
    db: Session,
    workspace_id: str,
    round_id: int,
    staff_id: int,
    action: str,  # "SUBMIT_REVIEW" | "RETURN_REVISION" | "APPROVE"
    notes: Optional[str] = None,
) -> RoundLifecycleResponse:
    """Handles Draft -> Under Review -> Approved (without auto-publishing) and Return for Revision."""
    if not can_access_workspace(db, staff_id, workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found or access denied.")

    round_obj = (
        db.query(ReviewRound)
        .filter(ReviewRound.id == round_id, ReviewRound.workspace_id == workspace_id)
        .first()
    )
    if not round_obj:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation round not found.")

    entries = (
        db.query(ResultEntry)
        .options(joinedload(ResultEntry.component_scores))
        .filter(ResultEntry.round_id == round_id)
        .all()
    )
    current_status = _derive_round_status(round_obj, entries)

    if current_status in ("PUBLISHED", "CORRECTED"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Results are already published. Use the Correction workflow for revisions.",
        )

    now = datetime.now(timezone.utc)

    if action == "SUBMIT_REVIEW":
        # Validate every actively enrolled student has valid, complete marks
        enrolled_students = (
            db.query(User.id, User.full_name, User.roll_number, User.email)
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
        if not enrolled_students:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No enrolled students found in workspace.")

        entry_by_sid = {e.student_id: e for e in entries}
        components = db.query(AssessmentComponent).filter(AssessmentComponent.round_id == round_id).all()
        max_score = float(round_obj.max_score)
        missing_names = []
        for sid, name, roll, email in enrolled_students:
            e = entry_by_sid.get(sid)
            if not e or e.score is None or float(e.score) < 0 or float(e.score) > max_score:
                missing_names.append(roll or name)
                continue
            if components:
                scored_cids = {cs.component_id for cs in e.component_scores}
                if any(c.id not in scored_cids for c in components):
                    missing_names.append(roll or name)

        if missing_names:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot submit for review: missing or incomplete marks for {', '.join(missing_names[:5])}.",
            )

        round_obj.result_status = "UNDER_REVIEW"
        round_obj.submitted_for_review_at = now
        round_obj.review_notes = notes
        round_obj.updated_at = now
        audit_action = "results_submitted_for_review"
        msg = f"Round '{round_obj.title}' submitted for review."

    elif action == "RETURN_REVISION":
        if current_status not in ("UNDER_REVIEW", "APPROVED"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only evaluations Under Review or Approved can be returned for revision.",
            )
        round_obj.result_status = "DRAFT"
        round_obj.approved_at = None
        round_obj.approved_by_id = None
        round_obj.review_notes = notes or "Returned for revision."
        round_obj.updated_at = now
        audit_action = "results_returned_for_revision"
        msg = f"Round '{round_obj.title}' returned to Draft for revision."

    elif action == "APPROVE":
        if current_status != "UNDER_REVIEW":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Evaluations must be submitted Under Review before approval.",
            )
        # Approval NEVER auto-publishes
        round_obj.result_status = "APPROVED"
        round_obj.approved_at = now
        round_obj.approved_by_id = staff_id
        if notes:
            round_obj.review_notes = notes
        round_obj.updated_at = now
        audit_action = "results_approved"
        msg = f"Round '{round_obj.title}' approved. Publish explicitly when ready to release to students."

    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid lifecycle action.")

    log_audit(
        db=db,
        actor_id=staff_id,
        action_type=audit_action,
        category="ASSESSMENT",
        status="SUCCESS",
        entity_type="review_round",
        entity_id=round_id,
        workspace_id=workspace_id,
        description=msg,
        details=notes,
    )
    db.commit()
    invalidate_workspace(workspace_id)

    return RoundLifecycleResponse(
        workspace_id=workspace_id,
        round_id=round_id,
        result_status=round_obj.result_status,
        message=msg,
    )


def get_student_group_results(
    db: Session,
    student_id: int,
    academic_year: Optional[str] = None,
) -> StudentGroupResultsResponse:
    """
    Returns published Workspace -> Evaluation Round -> Group -> Members -> Marks
    across ALL workspaces where the student has an active group.
    Never exposes unpublished marks or other groups.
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

    # Active members per group ordered by ascending Roll Number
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

    # Strictly filter is_released == True for privacy!
    released_entries = []
    if round_ids and member_user_ids:
        released_entries = (
            db.query(ResultEntry)
            .filter(
                ResultEntry.round_id.in_(round_ids),
                ResultEntry.student_id.in_(member_user_ids),
                ResultEntry.is_released == True,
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
            # Only expose rounds that have at least one released result for this group
            has_released = any((r.id, uid) in entry_map for uid in ws_member_ids)
            if not has_released:
                continue

            max_score = float(r.max_score)
            member_rows: List[StudentGroupMemberResultRow] = []
            latest_rel_at = None

            for m in ws_members:
                u = m.user
                if not u:
                    continue
                entry = entry_map.get((r.id, u.id))
                if not entry:
                    continue
                score_val = float(entry.score)
                pct = round((score_val / max_score) * 100.0, 2) if max_score > 0 else 0.0
                rel_at = _ensure_utc(entry.released_at)
                if rel_at and (latest_rel_at is None or rel_at > latest_rel_at):
                    latest_rel_at = rel_at

                member_rows.append(
                    StudentGroupMemberResultRow(
                        student_id=u.id,
                        roll_number=u.roll_number or u.email.split("@")[0],
                        student_name=u.full_name,
                        result_entry_id=entry.id,
                        score=score_val,
                        max_score=max_score,
                        percentage=pct,
                        status="CORRECTED" if entry.id in corrected_entry_ids else "PUBLISHED",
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
    """
    Returns detailed published evaluation breakdown for the authenticated student's own result entry.
    Blocks unpublished entries and other students' private records.
    """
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
    if not entry or not entry.is_released or entry.student_id != student_id:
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
            .filter(
                GroupMembership.workspace_id == ws.id,
                GroupMembership.user_id == student_id,
            )
            .order_by(GroupMembership.joined_at.desc(), GroupMembership.id.desc())
            .first()
        )
        active_group = hist_gm.group if hist_gm else None
    if not active_group:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Workspace group membership required.")
    user = entry.student
    max_score = float(round_obj.max_score)
    score_val = float(entry.score)
    pct = round((score_val / max_score) * 100.0, 2) if max_score > 0 else 0.0

    components = (
        db.query(AssessmentComponent)
        .filter(AssessmentComponent.round_id == round_obj.id)
        .order_by(AssessmentComponent.order_index.asc(), AssessmentComponent.id.asc())
        .all()
    )
    cs_by_cid = {cs.component_id: float(cs.score) for cs in entry.component_scores}
    comp_details = [
        ComponentScoreDetail(
            component_id=c.id,
            component_name=c.name,
            assessment_type=c.assessment_type,
            max_score=float(c.max_score),
            score=cs_by_cid.get(c.id),
        )
        for c in components
    ]

    corrections = (
        db.query(ResultCorrection)
        .options(joinedload(ResultCorrection.corrected_by))
        .filter(ResultCorrection.result_entry_id == entry.id)
        .order_by(ResultCorrection.created_at.asc())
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
        status="CORRECTED" if corrections else "PUBLISHED",
        published_at=_ensure_utc(entry.released_at),
        feedback=entry.feedback or (entry.review.feedback if entry.review else None),
        reviewer_name=entry.review.reviewer.full_name if (entry.review and entry.review.reviewer) else None,
        components=comp_details,
        history=_build_entry_history(entry, corrections),
    )
