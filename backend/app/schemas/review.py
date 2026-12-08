from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, ConfigDict

class QueueItemResponse(BaseModel):
    version_id: int
    submission_id: int
    project_id: int
    project_name: str
    workspace_id: str
    workspace_name: str
    group_id: Optional[int] = None
    group_name: Optional[str] = None
    group_code: Optional[str] = None
    round_id: int
    round_title: str
    round_due_date: datetime
    round_max_score: Optional[float] = 100.0
    version_number: int
    status: str
    submitted_by: int
    submitter_name: Optional[str] = None
    submitted_at: Optional[datetime] = None
    claimed_by_id: Optional[int] = None
    claimed_by_name: Optional[str] = None
    is_late: bool
    results_released: bool = False
    github_commit_sha: Optional[str] = None
    submission_notes: Optional[str] = None
    deliverable_link: Optional[str] = None
    changelog: Optional[str] = None
    has_previous_version: bool = False
    evaluation_verdict: Optional[str] = None
    evaluation_feedback: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    roster_snapshot: List[Dict[str, Any]] = []
    scores: Optional[List[Dict[str, Any]]] = None

    model_config = ConfigDict(from_attributes=True)

class StudentScoreInput(BaseModel):
    user_id: int
    score: float = Field(..., ge=0.0)
    feedback: Optional[str] = None

class ReviewEvaluationInput(BaseModel):
    verdict: str = Field(..., description="'APPROVED' or 'REVISION_REQUESTED'")
    feedback: str = Field(..., min_length=1)
    student_scores: Optional[List[StudentScoreInput]] = None

class ReviewEvaluationResponse(BaseModel):
    version_id: int
    status: str
    verdict: str
    feedback: Optional[str] = None
    scores: List[Dict[str, Any]] = []
