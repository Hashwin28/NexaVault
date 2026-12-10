"""
Project Pydantic Schemas Module.

Validates payload structures for project creation, progress updates,
collaborative commentary, and aggregated project status representations.
"""

from datetime import datetime
from typing import Optional, List, Literal
from pydantic import BaseModel, Field, ConfigDict, field_validator

MAX_THREAD_MESSAGE_LENGTH = 2000
MAX_LINK_LENGTH = 500
ABSTRACT_MIN_WORDS = 300
ABSTRACT_MAX_WORDS = 500
MilestoneStatusType = Literal["BLOCKED", "IN_PROGRESS", "READY_FOR_REVIEW"]
ResearchFlagType = Literal["CONFERENCE_PAPER", "JOURNAL_PAPER", "PATENT"]
VALID_RESEARCH_FLAGS = {"CONFERENCE_PAPER", "JOURNAL_PAPER", "PATENT"}


def _validate_non_empty_message(v: str, max_len: int = MAX_THREAD_MESSAGE_LENGTH) -> str:
    if not isinstance(v, str):
        raise ValueError("Message must be text.")
    cleaned = v.strip()
    if not cleaned:
        raise ValueError("Message cannot be empty or whitespace only.")
    if len(cleaned) > max_len:
        raise ValueError(f"Message cannot exceed {max_len} characters.")
    return cleaned


def _validate_optional_http_link(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    cleaned = v.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_LINK_LENGTH:
        raise ValueError(f"Link cannot exceed {MAX_LINK_LENGTH} characters.")
    lowered = cleaned.lower()
    if not (lowered.startswith("http://") or lowered.startswith("https://")):
        raise ValueError("Link must start with http:// or https://.")
    return cleaned


class UpdateCommentCreate(BaseModel):
    """Payload schema for submitting a discussion comment on a project update."""
    content: str = Field(..., min_length=1, max_length=MAX_THREAD_MESSAGE_LENGTH, description="Comment content")

    @field_validator("content")
    @classmethod
    def check_content(cls, v: str) -> str:
        return _validate_non_empty_message(v, MAX_THREAD_MESSAGE_LENGTH)

class UpdateCommentResponse(BaseModel):
    id: int
    update_id: int
    author_id: int
    author_name: str
    author_role: str
    content: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)

class ProjectUpdateCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=MAX_THREAD_MESSAGE_LENGTH, description="Update note content")
    link: Optional[str] = Field(None, max_length=MAX_LINK_LENGTH, description="Optional external link or reference")

    @field_validator("content")
    @classmethod
    def check_content(cls, v: str) -> str:
        return _validate_non_empty_message(v, MAX_THREAD_MESSAGE_LENGTH)

    @field_validator("link")
    @classmethod
    def check_link(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_http_link(v)

class ProjectUpdateResponse(BaseModel):
    id: int
    project_id: int
    author_id: int
    author_name: str
    author_role: str = "student"
    content: str
    link: Optional[str] = None
    entry_type: str = "UPDATE"
    status_from: Optional[str] = None
    status_to: Optional[str] = None
    created_at: datetime
    comments: List[UpdateCommentResponse] = []

    model_config = ConfigDict(from_attributes=True)


class ProjectMilestoneStatusUpdate(BaseModel):
    milestone_status: MilestoneStatusType
    note: Optional[str] = Field(None, max_length=500, description="Optional reason or context for status change")

    @field_validator("note")
    @classmethod
    def check_note(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            return None
        if len(cleaned) > 500:
            raise ValueError("Status note cannot exceed 500 characters.")
        return cleaned


class ProjectThreadResponse(BaseModel):
    project_id: int
    milestone_status: str = "IN_PROGRESS"
    items: List[ProjectUpdateResponse] = []
    total: int = 0
    limit: int = 20
    offset: int = 0
    has_more: bool = False

class ProjectCreate(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100, description="Workspace ID")
    name: str = Field(..., min_length=1, max_length=255, description="Project title")
    description: Optional[str] = Field(None, description="Project description")
    abstract: str = Field(..., description="Project abstract (300 to 500 words)")

    @field_validator("abstract")
    @classmethod
    def validate_abstract_word_count(cls, v: str) -> str:
        if not isinstance(v, str):
            raise ValueError("Project abstract must be text.")
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Project abstract is required (300 to 500 words).")
        word_count = len(cleaned.split())
        if word_count < ABSTRACT_MIN_WORDS or word_count > ABSTRACT_MAX_WORDS:
            raise ValueError(
                f"Project abstract must be between {ABSTRACT_MIN_WORDS} and {ABSTRACT_MAX_WORDS} words "
                f"(currently {word_count} words)."
            )
        return cleaned

class ProjectMemberInfo(BaseModel):
    id: int
    full_name: str
    email: str

    model_config = ConfigDict(from_attributes=True)

class ProjectResponse(BaseModel):
    id: int
    workspace_id: str
    workspace_name: str
    group_id: int
    group_name: str
    name: str
    description: Optional[str] = None
    abstract: Optional[str] = None
    created_at: datetime
    members: List[ProjectMemberInfo] = []
    github_repo_url: Optional[str] = None
    progress_percentage: Optional[float] = 0.0
    milestone_status: str = "IN_PROGRESS"
    research_flag: Optional[str] = None
    research_flagged_at: Optional[datetime] = None
    research_flagged_by_name: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class ProjectResearchFlagUpdate(BaseModel):
    """Payload schema for faculty to flag or unflag a project for research output."""
    research_flag: Optional[ResearchFlagType] = Field(
        None,
        description="Research output classification (CONFERENCE_PAPER, JOURNAL_PAPER, PATENT) or null to clear.",
    )

    @field_validator("research_flag", mode="before")
    @classmethod
    def normalize_research_flag(cls, v):
        if v is None:
            return None
        if isinstance(v, str):
            cleaned = v.strip().upper()
            return cleaned if cleaned else None
        return v

class ApprovedRoundInfo(BaseModel):
    round_id: int
    round_title: str
    order_index: int
    max_score: float

    model_config = ConfigDict(from_attributes=True)

class ProjectProgressResponse(BaseModel):
    project_id: int
    workspace_id: str
    approved_marks: float
    total_round_marks: float
    progress_percentage: float
    calculated_progress_percentage: float = 0.0
    staff_custom_progress: Optional[float] = None
    is_staff_override: bool = False
    progress_updated_at: Optional[datetime] = None
    progress_updated_by_name: Optional[str] = None
    approved_rounds: List[ApprovedRoundInfo] = []

    model_config = ConfigDict(from_attributes=True)

class ProjectProgressUpdate(BaseModel):
    progress_percentage: Optional[float] = Field(None, ge=0.0, le=100.0, description="Staff-set progress percentage (0-100)")
    reset_to_calculated: bool = Field(False, description="Whether to clear staff override and revert to calculated progress")

class ProjectReviewItem(BaseModel):
    submission_id: int
    round_id: int
    round_title: str
    version_number: int
    status: str
    feedback: str
    reviewer_name: Optional[str] = None
    reviewed_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

class ProjectReviewsResponse(BaseModel):
    project_id: int
    reviews: List[ProjectReviewItem] = []

    model_config = ConfigDict(from_attributes=True)

# --- STAFF PROJECTS OVERSIGHT SCHEMAS ---

class StaffProjectOversightItem(BaseModel):
    project_id: int
    name: str
    description: Optional[str] = None
    abstract: Optional[str] = None
    created_at: datetime
    progress_percentage: float = 0.0
    github_repo_url: Optional[str] = None
    workspace_id: str
    workspace_name: str
    group_id: Optional[int] = None
    group_name: Optional[str] = None
    group_code: Optional[str] = None
    members: List[ProjectMemberInfo] = []
    submission_count: int = 0
    latest_round_title: Optional[str] = None
    latest_version_number: Optional[int] = None
    latest_submission_status: Optional[str] = None
    grading_status: str  # "APPROVED", "IN_REVIEW", "REVISION_REQUESTED", "SUBMITTED", "PENDING"
    results_status: str  # "PUBLISHED", "DRAFT", "PENDING"
    research_flag: Optional[str] = None
    research_flagged_at: Optional[datetime] = None
    research_flagged_by_name: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

class StaffProjectSubmissionItem(BaseModel):
    id: int
    version_id: int
    version_number: int
    round_id: int
    round_name: str
    round_number: int
    max_score: float
    due_date: Optional[datetime] = None
    status: str
    submitted_by: int
    submitter_name: Optional[str] = None
    submitted_at: Optional[datetime] = None
    commit_hash: Optional[str] = None
    submission_notes: Optional[str] = None
    repo_url: Optional[str] = None
    feedback: Optional[str] = None
    reviewer_name: Optional[str] = None
    is_evaluated: bool = False
    is_released: bool = False

    model_config = ConfigDict(from_attributes=True)

class StaffProjectResultItem(BaseModel):
    id: int
    student_id: int
    student_name: str
    student_email: str
    roll_number: Optional[str] = None
    round_id: int
    round_name: str
    score: float
    max_score: float
    percentage: float
    feedback: Optional[str] = None
    reviewer_name: Optional[str] = None
    is_released: bool = False
    released_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

class StaffProjectDetailResponse(BaseModel):
    project: ProjectResponse
    submissions: List[StaffProjectSubmissionItem] = []
    results: List[StaffProjectResultItem] = []
    rounds: List[ApprovedRoundInfo] = []
