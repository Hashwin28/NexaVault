from typing import Dict, Any, List
from sqlalchemy.orm import Session
from app.models.review import ReviewRound, Submission, SubmissionVersion
from app.models.project import Project
from app.core.cache import cache, key_project_progress

def get_project_progress_details(db: Session, project_id: int) -> Dict[str, Any]:
    """
    Returns full derived progress details including approved marks, total possible marks,
    calculated percentage, staff custom progress (if any), and breakdown of approved rounds.
    """
    c_key = key_project_progress(project_id)
    cached_val = cache.get(c_key)
    if isinstance(cached_val, dict):
        return cached_val

    project = db.query(Project).filter(Project.id == project_id).first()
    if not project:
        empty = {
            "project_id": project_id,
            "workspace_id": "",
            "approved_marks": 0.0,
            "total_round_marks": 0.0,
            "progress_percentage": 0.0,
            "calculated_progress_percentage": 0.0,
            "staff_custom_progress": None,
            "is_staff_override": False,
            "progress_updated_at": None,
            "progress_updated_by_name": None,
            "approved_rounds": [],
        }
        return empty

    workspace_rounds = (
        db.query(ReviewRound)
        .filter(ReviewRound.workspace_id == project.workspace_id)
        .order_by(ReviewRound.order_index.asc())
        .all()
    )
    
    total_possible = sum(float(r.max_score) for r in workspace_rounds) if workspace_rounds else 0.0

    # Approved rounds for this project
    approved_submissions = (
        db.query(Submission)
        .join(SubmissionVersion, SubmissionVersion.submission_id == Submission.id)
        .filter(Submission.project_id == project_id, SubmissionVersion.status == "APPROVED")
        .all()
    )
    approved_round_ids = {s.round_id for s in approved_submissions}
    approved_total = sum(float(r.max_score) for r in workspace_rounds if r.id in approved_round_ids) if workspace_rounds else 0.0
    
    calc_pct = round((approved_total / total_possible) * 100.0, 2) if total_possible > 0 else 0.0

    approved_rounds_info = [
        {
            "round_id": r.id,
            "round_title": r.title,
            "order_index": r.order_index,
            "max_score": float(r.max_score),
        }
        for r in workspace_rounds
        if r.id in approved_round_ids
    ] if workspace_rounds else []

    is_override = project.custom_progress is not None
    authoritative_pct = round(float(project.custom_progress), 2) if is_override else calc_pct
    updater_name = project.progress_updater.full_name if (project.progress_updater and is_override) else None

    res = {
        "project_id": project_id,
        "workspace_id": project.workspace_id,
        "approved_marks": round(approved_total, 2),
        "total_round_marks": round(total_possible, 2),
        "progress_percentage": authoritative_pct,
        "calculated_progress_percentage": calc_pct,
        "staff_custom_progress": round(float(project.custom_progress), 2) if is_override else None,
        "is_staff_override": is_override,
        "progress_updated_at": project.progress_updated_at.isoformat() if (is_override and project.progress_updated_at) else None,
        "progress_updated_by_name": updater_name,
        "approved_rounds": approved_rounds_info,
    }

    cache.set(c_key, res, ttl=120, tags=[f"project:{project_id}", f"workspace:{project.workspace_id}"])
    return res

def calculate_project_progress(db: Session, project_id: int) -> float:
    """
    Returns authoritative project progress:
    - If staff set custom_progress, returns staff progress.
    - Otherwise returns derived milestone progress:
      sum(max_score of approved rounds for this project) / sum(max_score of all rounds in workspace) * 100.0
    """
    details = get_project_progress_details(db, project_id)
    return float(details.get("progress_percentage", 0.0))


def calculate_projects_progress_batch(db: Session, projects: List[Project]) -> Dict[int, float]:
    """
    Batched progress calculation for many projects in 2 SQL queries (zero N+1).
    Returns {project_id: progress_percentage}.
    """
    if not projects:
        return {}
    result: Dict[int, float] = {}
    pending: List[Project] = []
    for p in projects:
        if p.custom_progress is not None:
            result[p.id] = round(float(p.custom_progress), 2)
        else:
            pending.append(p)
    if not pending:
        return result

    ws_ids = sorted({p.workspace_id for p in pending})
    proj_ids = [p.id for p in pending]

    rounds = (
        db.query(ReviewRound.id, ReviewRound.workspace_id, ReviewRound.max_score)
        .filter(ReviewRound.workspace_id.in_(ws_ids))
        .all()
    )
    round_max_by_id: Dict[int, float] = {}
    total_possible_by_ws: Dict[str, float] = {}
    for rid, wid, max_sc in rounds:
        m = float(max_sc or 0.0)
        round_max_by_id[rid] = m
        total_possible_by_ws[wid] = total_possible_by_ws.get(wid, 0.0) + m

    approved_rows = (
        db.query(Submission.project_id, Submission.round_id)
        .join(SubmissionVersion, SubmissionVersion.submission_id == Submission.id)
        .filter(Submission.project_id.in_(proj_ids), SubmissionVersion.status == "APPROVED")
        .distinct()
        .all()
    )
    approved_by_proj: Dict[int, set] = {}
    for pid, rid in approved_rows:
        approved_by_proj.setdefault(pid, set()).add(rid)

    for p in pending:
        total_possible = total_possible_by_ws.get(p.workspace_id, 0.0)
        approved_total = sum(round_max_by_id.get(rid, 0.0) for rid in approved_by_proj.get(p.id, set()))
        result[p.id] = round((approved_total / total_possible) * 100.0, 2) if total_possible > 0 else 0.0
    return result
