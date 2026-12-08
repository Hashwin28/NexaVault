from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field, ConfigDict, field_validator

MAX_CHANGELOG_LENGTH = 1500
MAX_SUBMISSION_LINK_LENGTH = 500


def _validate_optional_url(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    cleaned = v.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_SUBMISSION_LINK_LENGTH:
        raise ValueError(f"Link cannot exceed {MAX_SUBMISSION_LINK_LENGTH} characters.")
    lowered = cleaned.lower()
    if not (lowered.startswith("http://") or lowered.startswith("https://")):
        raise ValueError("Link must start with http:// or https://.")
    return cleaned


class ReadinessChecklistInput(BaseModel):
    addressed_feedback: bool = False
    links_accessible: bool = False
    commit_up_to_date: bool = False
    changes_summarized: bool = False

    def is_complete(self) -> bool:
        return bool(
            self.addressed_feedback
            and self.links_accessible
            and self.commit_up_to_date
            and self.changes_summarized
        )


class SubmissionVersionCreate(BaseModel):
    notes: Optional[str] = Field(None, description="Deliverable notes or execution summary")
    link: Optional[str] = Field(None, description="Optional deliverable or artifact link")
    github_commit_sha: Optional[str] = Field(None, max_length=100, description="Optional GitHub commit SHA")
    changelog: Optional[str] = Field(None, max_length=MAX_CHANGELOG_LENGTH, description="Summary of changes for resubmission")
    readiness_checklist: Optional[ReadinessChecklistInput] = None
    is_draft: bool = Field(False, description="Set True to save as draft, False to submit immediately")

    @field_validator("link")
    @classmethod
    def check_link(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_url(v)

    @field_validator("changelog")
    @classmethod
    def check_changelog(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        if len(cleaned) > MAX_CHANGELOG_LENGTH:
            raise ValueError(f"Changelog cannot exceed {MAX_CHANGELOG_LENGTH} characters.")
        return cleaned or None


class SubmissionDraftUpdate(BaseModel):
    notes: Optional[str] = None
    link: Optional[str] = None
    github_commit_sha: Optional[str] = None
    changelog: Optional[str] = Field(None, max_length=MAX_CHANGELOG_LENGTH)
    readiness_checklist: Optional[ReadinessChecklistInput] = None

    @field_validator("link")
    @classmethod
    def check_link(cls, v: Optional[str]) -> Optional[str]:
        return _validate_optional_url(v)

    @field_validator("changelog")
    @classmethod
    def check_changelog(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        if len(cleaned) > MAX_CHANGELOG_LENGTH:
            raise ValueError(f"Changelog cannot exceed {MAX_CHANGELOG_LENGTH} characters.")
        return cleaned or None


class SubmissionVersionResponse(BaseModel):
    id: int
    submission_id: int
    version_number: int
    submitted_by: int
    submitter_name: Optional[str] = None
    status: str
    notes: Optional[str] = None
    link: Optional[str] = None
    github_commit_sha: Optional[str] = None
    changelog: Optional[str] = None
    readiness_checklist: Optional[Dict[str, Any]] = None
    is_late: bool
    submitted_at: Optional[datetime] = None
    roster_snapshot: List[Dict[str, Any]] = []
    feedback: Optional[str] = None
    reviewer_name: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class SubmissionResponse(BaseModel):
    id: int
    project_id: int
    round_id: int
    round_title: str
    max_score: float
    is_round_open: bool
    versions: List[SubmissionVersionResponse] = []
    latest_version: Optional[SubmissionVersionResponse] = None

    model_config = ConfigDict(from_attributes=True)


class RevisionFieldDiff(BaseModel):
    field: str
    label: str
    previous: Optional[str] = None
    current: Optional[str] = None
    changed: bool
    missing: bool


class RevisionComparisonVersionSummary(BaseModel):
    id: int
    version_number: int
    status: str
    submitted_at: Optional[datetime] = None
    submitter_name: Optional[str] = None
    notes: Optional[str] = None
    link: Optional[str] = None
    github_commit_sha: Optional[str] = None
    changelog: Optional[str] = None
    feedback: Optional[str] = None
    reviewer_name: Optional[str] = None


class SubmissionComparisonResponse(BaseModel):
    submission_id: int
    project_id: int
    round_id: int
    round_title: str
    has_previous: bool
    available_versions: List[int] = []
    base_version: Optional[RevisionComparisonVersionSummary] = None
    target_version: Optional[RevisionComparisonVersionSummary] = None
    diffs: List[RevisionFieldDiff] = []
    status_trail: List[str] = []
