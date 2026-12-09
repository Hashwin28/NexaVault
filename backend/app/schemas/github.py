from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel, ConfigDict, Field


class GithubCommitResponse(BaseModel):
    commit_sha: str
    commit_message: str
    author_name: str
    github_author_login: Optional[str] = None
    github_author_id: Optional[int] = None
    author_email: Optional[str] = None
    author_avatar_url: Optional[str] = None
    committed_at: datetime

    model_config = ConfigDict(from_attributes=True)


class GithubLinkCreate(BaseModel):
    repo_url: str = Field(..., min_length=3, max_length=512)


class GithubLinkResponse(BaseModel):
    id: int
    project_id: int
    repo_url: str
    repo_owner: Optional[str] = None
    repo_name: Optional[str] = None
    default_branch: Optional[str] = None
    sync_status: Optional[str] = None
    sync_error: Optional[str] = None
    last_synced_at: Optional[datetime] = None
    created_at: datetime
    commits: List[GithubCommitResponse] = []

    model_config = ConfigDict(from_attributes=True)


class VerifiedMemberInfo(BaseModel):
    user_id: int
    full_name: str
    email: str
    roll_number: Optional[str] = None
    github_username: Optional[str] = None


class ContributorAnalyticsItem(BaseModel):
    contributor_key: str
    display_name: str
    github_login: Optional[str] = None
    github_user_id: Optional[int] = None
    author_name: Optional[str] = None
    author_email: Optional[str] = None
    avatar_url: Optional[str] = None
    commit_count: int
    percentage: float
    is_mapped: bool
    mapping_source: Optional[str] = None
    member: Optional[VerifiedMemberInfo] = None


class TeamMemberMappingStatus(BaseModel):
    user_id: int
    full_name: str
    email: str
    roll_number: Optional[str] = None
    github_username: Optional[str] = None
    github_user_id: Optional[int] = None
    is_verified_mapping: bool
    mapping_source: Optional[str] = None
    commit_count: int = 0


class RepositoryInfo(BaseModel):
    id: int
    repo_url: str
    owner: Optional[str] = None
    name: Optional[str] = None
    full_name: Optional[str] = None
    github_repo_id: Optional[int] = None
    default_branch: Optional[str] = None
    is_private: bool = False


class GithubContributionAnalyticsResponse(BaseModel):
    project_id: int
    project_name: str
    workspace_id: str
    has_repository: bool
    repository: Optional[RepositoryInfo] = None
    sync_status: str
    sync_error: Optional[str] = None
    sync_error_code: Optional[str] = None
    last_synced_at: Optional[datetime] = None
    last_sync_attempt_at: Optional[datetime] = None
    last_synced_commit_sha: Optional[str] = None
    total_commits: int = 0
    total_contributors: int = 0
    identified_contributors_count: int = 0
    unmapped_contributors_count: int = 0
    counting_rule: str = "Default branch history (includes merge commits; excludes automated [bot] accounts)."
    contributors: List[ContributorAnalyticsItem] = []
    team_members: List[TeamMemberMappingStatus] = []


class ContributorMappingUpsertRequest(BaseModel):
    user_id: int = Field(..., ge=1)
    github_username: str = Field(..., min_length=1, max_length=100)
    github_user_id: Optional[int] = Field(None, ge=1)


class GithubRefreshResponse(BaseModel):
    status: str
    new_commits_added: int
    total_commits: int
    incremental: bool
    analytics: GithubContributionAnalyticsResponse
