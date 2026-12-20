from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, ConfigDict

# --- EXISTING SCHEMAS (STUDENT / CORRECTION) ---

class ResultHistoryItem(BaseModel):
    event_type: str  # "PUBLISHED" | "CORRECTED"
    timestamp: Optional[datetime] = None
    actor_name: Optional[str] = None
    old_score: Optional[float] = None
    new_score: Optional[float] = None
    reason: Optional[str] = None


class StudentRoundOverviewItem(BaseModel):
    round_id: int
    round_title: str
    round_order: int
    max_score: float
    weight: float
    criteria: Optional[str] = None
    publication_status: str  # "PUBLISHED" | "NOT_YET_PUBLISHED"
    score: Optional[float] = None
    percentage: Optional[float] = None
    weighted_contribution: Optional[float] = None
    feedback: Optional[str] = None
    reviewer_name: Optional[str] = None
    released_at: Optional[datetime] = None
    history: List[ResultHistoryItem] = []


class StudentResultResponse(BaseModel):
    id: int
    round_id: int
    round_title: str
    round_order: int
    workspace_id: str
    workspace_name: str
    project_id: Optional[int] = None
    project_name: Optional[str] = None
    score: float
    max_score: float
    weight: float = 20.0
    weighted_contribution: float = 0.0
    criteria: Optional[str] = None
    percentage: float
    feedback: Optional[str] = None
    status: str = "PUBLISHED"
    reviewer_name: Optional[str] = None
    released_at: Optional[datetime] = None
    history: List[ResultHistoryItem] = []

    model_config = ConfigDict(from_attributes=True)

class StudentWorkspaceResultGroup(BaseModel):
    workspace_id: str
    workspace_name: str
    workspace_term: Optional[str] = None
    project_id: Optional[int] = None
    project_name: Optional[str] = None
    total_earned: float = 0.0
    total_possible: float = 0.0
    weighted_earned: float = 0.0
    weighted_published_max: float = 0.0
    weighted_total_configured: float = 0.0
    percentage: float = 0.0
    has_pending_rounds: bool = False
    total_label: str = "Final Weighted Total"
    published_rounds_count: int = 0
    total_rounds_count: int = 0
    rounds: List[StudentRoundOverviewItem] = []
    results: List[StudentResultResponse] = []

    model_config = ConfigDict(from_attributes=True)

class StudentResultsSummary(BaseModel):
    total_earned: float
    total_possible: float
    cumulative_percentage: float
    results: list[StudentResultResponse] = []
    workspaces: list[StudentWorkspaceResultGroup] = []

class ResultCorrectionCreate(BaseModel):
    new_score: float
    reason: str

class ResultCorrectionResponse(BaseModel):
    id: int
    result_entry_id: int
    corrected_by_id: int
    corrected_by_name: Optional[str] = None
    old_score: float
    new_score: float
    reason: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)

# --- DEDICATED RESULTS SECTION SCHEMAS ---

class RoundColumnHeader(BaseModel):
    id: int
    title: str
    order_index: int
    max_score: float
    is_open: bool
    weight: Optional[float] = 20.0
    description: Optional[str] = None
    is_released: bool = False
    released_count: int = 0
    graded_count: int = 0
    total_count: int = 0
    result_status: str = "DRAFT"

class StudentRoundScoreDetail(BaseModel):
    round_id: int
    round_title: str
    score: Optional[float] = None
    max_score: float
    weight: float = 20.0
    weighted_contribution: Optional[float] = None
    criteria: Optional[str] = None
    percentage: Optional[float] = None
    feedback: Optional[str] = None
    reviewer_id: Optional[int] = None
    reviewer_name: Optional[str] = None
    review_date: Optional[datetime] = None
    status: str  # "PUBLISHED", "GRADED", "SUBMITTED", "IN_REVIEW", "REVISION_REQUESTED", "MISSING", "NOT_SUBMITTED"
    is_released: bool = False
    released_at: Optional[datetime] = None
    result_entry_id: Optional[int] = None
    history: List[ResultHistoryItem] = []

class PublishRoundResultsResponse(BaseModel):
    workspace_id: str
    round_id: Optional[int] = None
    round_title: Optional[str] = None
    published_count: int
    already_published: bool = False
    message: str

class WorkspaceStudentResultItem(BaseModel):
    student_id: int
    student_name: str
    student_email: str
    roll_number: str
    group_id: int
    group_number: Optional[int] = None
    group_name: str
    group_code: str
    project_id: Optional[int] = None
    project_topic: str
    rounds: Dict[str, StudentRoundScoreDetail] = {}
    total_marks: float
    max_marks: float
    weighted_total: float = 0.0
    weighted_max_possible: float = 0.0
    percentage: float
    review_completion_status: str  # "COMPLETED", "IN_PROGRESS", "PENDING"
    final_result_status: str  # "PASSED", "FAILED", "INCOMPLETE", "PENDING"

class WorkspaceResultsSummaryStats(BaseModel):
    total_students: int
    total_groups: int
    completed_students: int
    average_percentage: float
    pass_rate: float
    total_weight_configured: float = 0.0
    weight_warning: Optional[str] = None

class WorkspaceResultsResponse(BaseModel):
    workspace_id: str
    workspace_name: str
    total_weight_configured: float = 0.0
    weight_warning: Optional[str] = None
    rounds: List[RoundColumnHeader]
    students: List[WorkspaceStudentResultItem]
    summary: WorkspaceResultsSummaryStats


# --- COMPLETE RESULTS MODULE SCHEMAS (STAFF & STUDENT) ---

class AssessmentComponentSchema(BaseModel):
    id: Optional[int] = None
    name: str
    max_score: float
    assessment_type: str = "INDIVIDUAL"  # "INDIVIDUAL" | "GROUP_SHARED"
    order_index: int = 1

    model_config = ConfigDict(from_attributes=True)


class AssessmentComponentsUpdateRequest(BaseModel):
    components: List[AssessmentComponentSchema]


class ComponentScoreDetail(BaseModel):
    component_id: int
    component_name: str
    assessment_type: str  # "INDIVIDUAL" | "GROUP_SHARED"
    max_score: float
    score: Optional[float] = None


class StaffResultsOverviewKPI(BaseModel):
    active_rounds: int
    pending_evaluations: int
    approved_results: int
    published_results: int


class StaffWorkspaceRoundRecord(BaseModel):
    workspace_id: str
    workspace_name: str
    term: str
    round_id: int
    round_title: str
    round_order: int
    max_score: float
    groups_count: int
    students_count: int
    evaluated_count: int
    evaluation_progress: float
    result_status: str  # "DRAFT" | "UNDER_REVIEW" | "APPROVED" | "PUBLISHED" | "CORRECTED"
    last_updated: Optional[datetime] = None


class StaffResultsOverviewResponse(BaseModel):
    academic_years: List[str] = []
    kpis: StaffResultsOverviewKPI
    records: List[StaffWorkspaceRoundRecord] = []


class GroupStudentResultRow(BaseModel):
    student_id: int
    roll_number: str
    student_name: str
    student_email: str
    result_entry_id: Optional[int] = None
    score: Optional[float] = None
    max_score: float
    percentage: Optional[float] = None
    feedback: Optional[str] = None
    status: str  # "DRAFT" | "UNDER_REVIEW" | "APPROVED" | "PUBLISHED" | "CORRECTED" | "MISSING"
    is_released: bool = False
    released_at: Optional[datetime] = None
    component_scores: List[ComponentScoreDetail] = []
    history: List[ResultHistoryItem] = []


class WorkspaceGroupResultSection(BaseModel):
    group_id: int
    group_code: str
    group_name: str
    project_id: Optional[int] = None
    project_title: str
    member_count: int
    students: List[GroupStudentResultRow] = []


class RoundGroupResultsResponse(BaseModel):
    workspace_id: str
    workspace_name: str
    term: str
    round_id: int
    round_title: str
    max_score: float
    result_status: str
    review_notes: Optional[str] = None
    approved_by_name: Optional[str] = None
    approved_at: Optional[datetime] = None
    components: List[AssessmentComponentSchema] = []
    groups: List[WorkspaceGroupResultSection] = []


class StudentMarkInput(BaseModel):
    student_id: int
    score: Optional[float] = None
    feedback: Optional[str] = None
    component_scores: Optional[Dict[int, Optional[float]]] = None


class RoundMarksBulkSaveRequest(BaseModel):
    entries: List[StudentMarkInput]


class RoundMarksBulkSaveResponse(BaseModel):
    saved_count: int
    missing_count: int
    errors: List[str] = []
    message: str


class RoundLifecycleActionRequest(BaseModel):
    notes: Optional[str] = None


class RoundLifecycleResponse(BaseModel):
    workspace_id: str
    round_id: int
    result_status: str
    message: str


class StudentGroupMemberResultRow(BaseModel):
    student_id: int
    roll_number: str
    student_name: str
    result_entry_id: Optional[int] = None
    score: Optional[float] = None
    max_score: float
    percentage: Optional[float] = None
    status: str
    is_self: bool = False


class StudentGroupRoundSection(BaseModel):
    round_id: int
    round_title: str
    round_order: int
    max_score: float
    released_at: Optional[datetime] = None
    group_id: int
    group_code: str
    group_name: str
    project_title: str
    members: List[StudentGroupMemberResultRow] = []


class StudentGroupWorkspaceSection(BaseModel):
    workspace_id: str
    workspace_name: str
    term: str
    rounds: List[StudentGroupRoundSection] = []


class StudentGroupResultsResponse(BaseModel):
    academic_years: List[str] = []
    workspaces: List[StudentGroupWorkspaceSection] = []


class StudentResultDetailResponse(BaseModel):
    result_entry_id: int
    workspace_id: str
    workspace_name: str
    term: str
    round_id: int
    round_title: str
    group_id: int
    group_code: str
    group_name: str
    student_id: int
    roll_number: str
    student_name: str
    score: float
    max_score: float
    percentage: float
    status: str
    published_at: Optional[datetime] = None
    feedback: Optional[str] = None
    reviewer_name: Optional[str] = None
    components: List[ComponentScoreDetail] = []
    history: List[ResultHistoryItem] = []
