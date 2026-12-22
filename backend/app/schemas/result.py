from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer


ExactNumber = Annotated[
    Decimal,
    PlainSerializer(lambda v: float(v) if v is not None else None, return_type=float, when_used="json"),
]
OptionalExactNumber = Annotated[
    Optional[Decimal],
    PlainSerializer(lambda v: float(v) if v is not None else None, return_type=Optional[float], when_used="json"),
]


# --- STUDENT SCHEMAS (STRICTLY ISOLATED FROM STAFF OPERATIONAL METADATA) ---

class ResultHistoryItem(BaseModel):
    event_type: str  # "PUBLISHED" | "CORRECTED"
    timestamp: Optional[datetime] = None
    actor_name: Optional[str] = None
    old_score: OptionalExactNumber = None
    new_score: OptionalExactNumber = None
    reason: Optional[str] = None


class StudentRoundOverviewItem(BaseModel):
    round_id: int
    round_title: str
    round_order: int
    max_score: ExactNumber
    weight: ExactNumber
    criteria: Optional[str] = None
    publication_status: str  # "PUBLISHED" | "NOT_YET_PUBLISHED"
    score: OptionalExactNumber = None
    percentage: OptionalExactNumber = None
    weighted_contribution: OptionalExactNumber = None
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
    score: ExactNumber
    max_score: ExactNumber
    weight: ExactNumber = Decimal("20.00")
    weighted_contribution: ExactNumber = Decimal("0.00")
    criteria: Optional[str] = None
    percentage: ExactNumber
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
    total_earned: ExactNumber = Decimal("0.00")
    total_possible: ExactNumber = Decimal("0.00")
    weighted_earned: ExactNumber = Decimal("0.00")
    weighted_published_max: ExactNumber = Decimal("0.00")
    weighted_total_configured: ExactNumber = Decimal("0.00")
    percentage: ExactNumber = Decimal("0.00")
    has_pending_rounds: bool = False
    total_label: str = "Final Weighted Total"
    published_rounds_count: int = 0
    total_rounds_count: int = 0
    rounds: List[StudentRoundOverviewItem] = []
    results: List[StudentResultResponse] = []

    model_config = ConfigDict(from_attributes=True)


class StudentResultsSummary(BaseModel):
    total_earned: ExactNumber
    total_possible: ExactNumber
    cumulative_percentage: ExactNumber
    results: list[StudentResultResponse] = []
    workspaces: list[StudentWorkspaceResultGroup] = []


class ResultCorrectionCreate(BaseModel):
    new_score: Optional[Decimal] = None
    component_scores: Optional[Dict[int, Decimal]] = None
    reason: str = Field(..., min_length=1)
    expected_version: Optional[int] = Field(default=None, ge=1)


class ResultCorrectionResponse(BaseModel):
    id: int
    result_entry_id: int
    corrected_by_id: int
    corrected_by_name: Optional[str] = None
    old_score: ExactNumber
    new_score: ExactNumber
    reason: str
    version: int = 1
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# --- STAFF RESULTS SCHEMAS ---

class RoundColumnHeader(BaseModel):
    id: int
    title: str
    order_index: int
    max_score: ExactNumber
    is_open: bool
    weight: OptionalExactNumber = Decimal("20.00")
    description: Optional[str] = None
    is_released: bool = False
    released_count: int = 0
    graded_count: int = 0
    total_count: int = 0
    result_status: str = "DRAFT"
    version: int = 1


class StudentRoundScoreDetail(BaseModel):
    round_id: int
    round_title: str
    score: OptionalExactNumber = None
    max_score: ExactNumber
    weight: ExactNumber = Decimal("20.00")
    weighted_contribution: OptionalExactNumber = None
    criteria: Optional[str] = None
    percentage: OptionalExactNumber = None
    feedback: Optional[str] = None
    reviewer_id: Optional[int] = None
    reviewer_name: Optional[str] = None
    review_date: Optional[datetime] = None
    status: str  # Legacy display label ("PUBLISHED", "GRADED", "SUBMITTED", "IN_REVIEW", "REVISION_REQUESTED", "MISSING", "NOT_SUBMITTED")
    row_status: Optional[str] = None  # Stage 4 persisted row status ("not_started" | "missing" | "entered" | "absent")
    is_flagged: bool = False
    flagged_reason: Optional[str] = None
    is_withheld: bool = False
    withheld_reason: Optional[str] = None
    is_released: bool = False
    released_at: Optional[datetime] = None
    result_entry_id: Optional[int] = None
    version: Optional[int] = None
    history: List[ResultHistoryItem] = []


class PublishRoundRequest(BaseModel):
    confirm: bool = False
    idempotency_key: Optional[str] = Field(default=None, max_length=128)


class PublishRoundResultsResponse(BaseModel):
    workspace_id: str
    round_id: Optional[int] = None
    round_title: Optional[str] = None
    published_count: int
    already_published: bool = False
    snapshot_id: Optional[int] = None
    content_hash: Optional[str] = None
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
    total_marks: ExactNumber
    max_marks: ExactNumber
    weighted_total: ExactNumber = Decimal("0.00")
    weighted_max_possible: ExactNumber = Decimal("0.00")
    percentage: ExactNumber
    review_completion_status: str
    final_result_status: str


class WorkspaceResultsSummaryStats(BaseModel):
    total_students: int
    total_groups: int
    completed_students: int
    average_percentage: ExactNumber
    pass_rate: ExactNumber
    total_weight_configured: ExactNumber = Decimal("0.00")
    weight_warning: Optional[str] = None


class WorkspaceResultsResponse(BaseModel):
    workspace_id: str
    workspace_name: str
    total_weight_configured: ExactNumber = Decimal("0.00")
    weight_warning: Optional[str] = None
    rounds: List[RoundColumnHeader]
    students: List[WorkspaceStudentResultItem]
    summary: WorkspaceResultsSummaryStats
    total: int = 0
    limit: int = 25
    offset: int = 0
    page: int = 1
    total_pages: int = 1


# --- COMPLETE RESULTS MODULE SCHEMAS (STAFF & STUDENT) ---

class AssessmentComponentSchema(BaseModel):
    id: Optional[int] = None
    name: str
    max_score: ExactNumber
    assessment_type: str = "INDIVIDUAL"
    order_index: int = 1
    is_active: bool = True

    model_config = ConfigDict(from_attributes=True)


class AssessmentComponentsUpdateRequest(BaseModel):
    components: List[AssessmentComponentSchema]
    expected_version: Optional[int] = Field(default=None, ge=1)


class ComponentScoreDetail(BaseModel):
    component_id: int
    component_name: str
    assessment_type: str
    max_score: ExactNumber
    score: OptionalExactNumber = None
    is_cleared: bool = False
    version: Optional[int] = None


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
    max_score: ExactNumber
    groups_count: int
    students_count: int
    evaluated_count: int
    evaluation_progress: ExactNumber
    result_status: str
    version: int = 1
    last_updated: Optional[datetime] = None


class StaffResultsOverviewResponse(BaseModel):
    academic_years: List[str] = []
    kpis: StaffResultsOverviewKPI
    records: List[StaffWorkspaceRoundRecord] = []
    total: int = 0
    limit: int = 25
    offset: int = 0
    page: int = 1
    total_pages: int = 1


class GroupStudentResultRow(BaseModel):
    student_id: int
    roll_number: str
    student_name: str
    student_email: str
    result_entry_id: Optional[int] = None
    score: OptionalExactNumber = None
    max_score: ExactNumber
    percentage: OptionalExactNumber = None
    feedback: Optional[str] = None
    status: str  # Legacy display label for UI compatibility
    row_status: str = "not_started"  # Stage 4 strict row status: not_started | missing | entered | absent
    absent_reason: Optional[str] = None
    is_flagged: bool = False
    flagged_reason: Optional[str] = None
    is_withheld: bool = False
    withheld_reason: Optional[str] = None
    version: Optional[int] = None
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
    max_score: ExactNumber
    result_status: str
    round_version: int = 1
    require_separate_approver: bool = False
    last_edited_by_id: Optional[int] = None
    review_notes: Optional[str] = None
    approved_by_name: Optional[str] = None
    approved_at: Optional[datetime] = None
    components: List[AssessmentComponentSchema] = []
    groups: List[WorkspaceGroupResultSection] = []
    total: int = 0
    limit: int = 25
    offset: int = 0
    page: int = 1
    total_pages: int = 1


class StudentMarkInput(BaseModel):
    student_id: int
    # When components are configured, client-supplied `score` / total is IGNORED by the server.
    score: Optional[Decimal] = None
    feedback: Optional[str] = None
    component_scores: Optional[Dict[int, Optional[Decimal]]] = None
    expected_version: Optional[int] = Field(default=None, ge=1)
    is_absent: Optional[bool] = None
    absent_reason: Optional[str] = None


class RoundMarksBulkSaveRequest(BaseModel):
    entries: List[StudentMarkInput]
    expected_round_version: Optional[int] = Field(default=None, ge=1)
    source: str = "manual"


class RoundMarksBulkSaveResponse(BaseModel):
    saved_count: int
    missing_count: int
    round_version: int = 1
    errors: List[str] = []
    message: str


class ClearStudentMarksRequest(BaseModel):
    reason: str = Field(..., min_length=1)
    component_id: Optional[int] = None
    expected_version: Optional[int] = Field(default=None, ge=1)


class RowMetaUpdateRequest(BaseModel):
    is_absent: Optional[bool] = None
    absent_reason: Optional[str] = None
    is_flagged: Optional[bool] = None
    flagged_reason: Optional[str] = None
    is_withheld: Optional[bool] = None
    withheld_reason: Optional[str] = None
    expected_version: Optional[int] = Field(default=None, ge=1)


class RoundLifecycleActionRequest(BaseModel):
    notes: Optional[str] = None
    expected_version: Optional[int] = Field(default=None, ge=1)


class RoundLifecycleResponse(BaseModel):
    workspace_id: str
    round_id: int
    result_status: str
    version: int = 1
    message: str


class MarkHistoryItemResponse(BaseModel):
    id: int
    workspace_id: str
    round_id: int
    result_entry_id: Optional[int] = None
    component_id: Optional[int] = None
    student_id: int
    actor_id: Optional[int] = None
    actor_name: Optional[str] = None
    source: str
    action: str
    old_value: Optional[str] = None
    new_value: Optional[str] = None
    old_row_status: Optional[str] = None
    new_row_status: Optional[str] = None
    reason: Optional[str] = None
    request_id: Optional[str] = None
    created_at: datetime


class MarkHistoryCursorResponse(BaseModel):
    items: List[MarkHistoryItemResponse] = []
    next_cursor: Optional[str] = None
    has_more: bool = False
    limit: int


class RoundLifecycleEventResponse(BaseModel):
    id: int
    workspace_id: str
    round_id: int
    from_status: str
    to_status: str
    action: str
    actor_id: Optional[int] = None
    actor_name: Optional[str] = None
    comment: Optional[str] = None
    request_id: Optional[str] = None
    created_at: datetime


class PublicationSnapshotResponse(BaseModel):
    id: int
    workspace_id: str
    round_id: int
    published_by_id: int
    published_at: datetime
    idempotency_key: Optional[str] = None
    entry_count: int
    content_hash: str
    snapshot_payload: Dict[str, Any]


# --- STUDENT GROUP-WISE RESULTS & INDIVIDUAL DETAILS (ZERO STAFF METADATA) ---

class StudentGroupMemberResultRow(BaseModel):
    student_id: int
    roll_number: str
    student_name: str
    result_entry_id: Optional[int] = None
    score: OptionalExactNumber = None
    max_score: ExactNumber
    percentage: OptionalExactNumber = None
    status: str
    is_self: bool = False


class StudentGroupRoundSection(BaseModel):
    round_id: int
    round_title: str
    round_order: int
    max_score: ExactNumber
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
    score: ExactNumber
    max_score: ExactNumber
    percentage: ExactNumber
    status: str
    published_at: Optional[datetime] = None
    feedback: Optional[str] = None
    reviewer_name: Optional[str] = None
    components: List[ComponentScoreDetail] = []
    history: List[ResultHistoryItem] = []
