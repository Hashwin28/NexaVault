"""
GitHub Repository Integration & Contribution Analytics Service.

Provides:
- Strict GitHub repository URL validation & normalization
- Authenticated GitHub REST API client with full-history pagination
- Incremental synchronization & SHA-based deduplication
- Stable contributor identity aggregation (GitHub numeric ID -> login -> git email -> git name -> anonymous)
- Verified NexaVault team member mapping (never auto-guessed from display names)
- GitHub webhook HMAC-SHA256 signature verification & idempotent push processing
"""

import hashlib
import hmac
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.core.config import settings
from app.core.cache import invalidate_project
from app.models.github import (
    GithubCommit,
    GithubContributorMapping,
    GithubLink,
    GithubWebhookDelivery,
)
from app.models.group import Group, GroupMembership
from app.models.project import Project
from app.models.user import User
from app.schemas.github import (
    ContributorAnalyticsItem,
    GithubContributionAnalyticsResponse,
    RepositoryInfo,
    TeamMemberMappingStatus,
    VerifiedMemberInfo,
)

GITHUB_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")
GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
LINK_NEXT_RE = re.compile(r'<([^>]+)>;\s*rel="next"')

# Consistent repository commit counting rule:
# - Branch scope: repository default branch only (e.g. main/master).
# - Merge commits: included as part of default branch history.
# - Bot accounts: excluded (GitHub author type == "Bot" or login/name ending with "[bot]").
COMMIT_COUNTING_RULE = (
    "Default branch history (includes merge commits; excludes automated [bot] accounts)."
)


class InvalidGithubRepoUrlError(ValueError):
    """Raised when a supplied GitHub repository URL fails format or host validation."""


class GithubSyncError(Exception):
    """Structured error raised during GitHub repository synchronization."""

    def __init__(self, code: str, message: str, http_status: int = 502):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def validate_github_username(username: str) -> str:
    """Validates and normalizes a GitHub username/login."""
    cleaned = (username or "").strip().lstrip("@").strip()
    if not cleaned or not GITHUB_OWNER_RE.match(cleaned):
        raise ValueError(
            "Invalid GitHub username. Usernames may only contain alphanumeric characters "
            "or single hyphens, and cannot begin or end with a hyphen."
        )
    return cleaned


def parse_and_validate_github_url(repo_url: str) -> Tuple[str, str, str]:
    """
    Validates standard GitHub repository URLs and returns (owner, repo, canonical_url).

    Supported formats:
      - https://github.com/owner/repo
      - https://github.com/owner/repo.git
      - https://www.github.com/owner/repo/
      - http://github.com/owner/repo
      - git@github.com:owner/repo.git
      - github.com/owner/repo
      - owner/repo
    """
    if not repo_url or not isinstance(repo_url, str):
        raise InvalidGithubRepoUrlError("GitHub repository URL is required.")

    raw = repo_url.strip()
    if not raw:
        raise InvalidGithubRepoUrlError("GitHub repository URL cannot be empty.")

    # Handle SSH format: git@github.com:owner/repo.git
    ssh_match = re.match(r"^git@github\.com:([^/]+)/([^/]+?)(?:\.git)?/?$", raw, re.IGNORECASE)
    if ssh_match:
        owner, repo = ssh_match.group(1), ssh_match.group(2)
    else:
        candidate = raw
        if "://" not in candidate:
            if candidate.lower().startswith("github.com/") or candidate.lower().startswith("www.github.com/"):
                candidate = f"https://{candidate}"
            elif "/" in candidate and "." not in candidate.split("/")[0]:
                # Shorthand owner/repo
                candidate = f"https://github.com/{candidate}"
            else:
                raise InvalidGithubRepoUrlError(
                    "Invalid repository URL. Please provide a valid GitHub URL such as https://github.com/owner/repo."
                )

        parsed = urlparse(candidate)
        if parsed.scheme.lower() not in ("http", "https"):
            raise InvalidGithubRepoUrlError("GitHub repository URL must use http or https.")

        host = (parsed.hostname or "").lower()
        if host not in ("github.com", "www.github.com"):
            raise InvalidGithubRepoUrlError("Only GitHub repository URLs (github.com) are supported.")

        if parsed.query or parsed.fragment or parsed.port:
            raise InvalidGithubRepoUrlError(
                "Repository URL must point directly to https://github.com/<owner>/<repo> without query parameters or extra segments."
            )

        path = parsed.path.strip("/")
        if path.endswith(".git"):
            path = path[:-4]

        segments = [seg for seg in path.split("/") if seg]
        if len(segments) != 2:
            raise InvalidGithubRepoUrlError(
                "Repository URL must contain exactly owner and repository name (e.g. https://github.com/owner/repo)."
            )
        owner, repo = segments[0], segments[1]

    if not GITHUB_OWNER_RE.match(owner):
        raise InvalidGithubRepoUrlError(f"Invalid GitHub repository owner '{owner}'.")

    if not GITHUB_REPO_RE.match(repo) or repo in (".", ".."):
        raise InvalidGithubRepoUrlError(f"Invalid GitHub repository name '{repo}'.")

    canonical_url = f"https://github.com/{owner}/{repo}"
    return owner, repo, canonical_url


def build_github_headers() -> Dict[str, str]:
    """Builds GitHub REST API request headers using configured environment token if present."""
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "NexaVault-Contribution-Analytics/1.0",
    }
    token = (settings.GITHUB_API_TOKEN or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _parse_rate_limit_message(resp: httpx.Response) -> str:
    reset_hdr = resp.headers.get("X-RateLimit-Reset") or resp.headers.get("x-ratelimit-reset")
    if reset_hdr and reset_hdr.isdigit():
        try:
            reset_dt = datetime.fromtimestamp(int(reset_hdr), tz=timezone.utc)
            return f"GitHub API rate limit reached. Limit resets at {reset_dt.strftime('%Y-%m-%d %H:%M:%S UTC')}."
        except Exception:
            pass
    return "GitHub API rate limit reached. Configure GITHUB_API_TOKEN or retry later."


def _classify_github_http_error(resp: httpx.Response, owner: str, repo: str) -> GithubSyncError:
    status_code = resp.status_code
    body_text = ""
    try:
        data = resp.json()
        if isinstance(data, dict):
            body_text = str(data.get("message") or "")
    except Exception:
        body_text = resp.text[:300] if resp.text else ""

    remaining = resp.headers.get("X-RateLimit-Remaining") or resp.headers.get("x-ratelimit-remaining")
    if status_code == 429 or (status_code == 403 and (remaining == "0" or "rate limit" in body_text.lower())):
        return GithubSyncError("RATE_LIMITED", _parse_rate_limit_message(resp), http_status=429)

    if status_code == 401:
        return GithubSyncError(
            "AUTH_FAILED",
            "GitHub API authentication failed. Verify server GITHUB_API_TOKEN credentials.",
            http_status=502,
        )

    if status_code == 403:
        return GithubSyncError(
            "ACCESS_DENIED",
            f"Access to repository '{owner}/{repo}' was denied by GitHub. Ensure the repository is accessible.",
            http_status=403,
        )

    if status_code == 404:
        return GithubSyncError(
            "REPO_NOT_FOUND",
            f"GitHub repository '{owner}/{repo}' was not found or is private without valid access credentials.",
            http_status=404,
        )

    return GithubSyncError(
        "UPSTREAM_ERROR",
        f"GitHub API returned unexpected status {status_code} for '{owner}/{repo}'.",
        http_status=502,
    )


def _extract_next_link(link_header: Optional[str]) -> Optional[str]:
    if not link_header:
        return None
    match = LINK_NEXT_RE.search(link_header)
    return match.group(1) if match else None


def extract_commit_identity(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Normalizes a GitHub commit payload into persisted fields and a stable contributor_key.

    Stable identity resolution priority:
      1. gh_id:<numeric GitHub user id>  (immutable across username renames)
      2. gh_login:<lowercase login>      (when numeric ID is absent)
      3. git_email:<lowercase email>     (when GitHub account link is unavailable)
      4. git_name:<lowercase name>       (when neither GitHub account nor email is available)
      5. unknown:anonymous               (fallback when all author metadata is absent)
    """
    sha = (item.get("sha") or "").strip()
    if not sha:
        return None

    commit_info = item.get("commit") if isinstance(item.get("commit"), dict) else {}
    commit_author = commit_info.get("author") if isinstance(commit_info.get("author"), dict) else {}
    gh_author = item.get("author") if isinstance(item.get("author"), dict) else {}

    raw_gh_id = gh_author.get("id")
    gh_author_id: Optional[int] = int(raw_gh_id) if isinstance(raw_gh_id, int) else None
    gh_login: Optional[str] = (gh_author.get("login") or "").strip() or None
    gh_type: str = (gh_author.get("type") or "").strip()
    avatar_url: Optional[str] = (gh_author.get("avatar_url") or "").strip() or None

    raw_name = (commit_author.get("name") or "").strip()
    raw_email = (commit_author.get("email") or "").strip()

    # Exclude automated bot commits consistently from contributor counts
    if (
        gh_type.lower() == "bot"
        or (gh_login and gh_login.lower().endswith("[bot]"))
        or raw_name.lower().endswith("[bot]")
        or ("[bot]" in raw_email.lower())
    ):
        return None

    author_name = raw_name or gh_login or "Unknown Contributor"
    author_email = raw_email or None

    if gh_author_id is not None:
        contributor_key = f"gh_id:{gh_author_id}"
    elif gh_login:
        contributor_key = f"gh_login:{gh_login.lower()}"
    elif raw_email:
        contributor_key = f"git_email:{raw_email.lower()}"
    elif raw_name:
        contributor_key = f"git_name:{raw_name.lower()}"
    else:
        contributor_key = "unknown:anonymous"

    date_str = commit_author.get("date")
    if date_str:
        try:
            committed_at = datetime.fromisoformat(str(date_str).replace("Z", "+00:00"))
            if committed_at.tzinfo is None:
                committed_at = committed_at.replace(tzinfo=timezone.utc)
        except Exception:
            committed_at = datetime.now(timezone.utc)
    else:
        committed_at = datetime.now(timezone.utc)

    msg = str(commit_info.get("message") or "Commit")

    return {
        "commit_sha": sha[:100],
        "commit_message": msg[:2000],
        "author_name": author_name[:255],
        "author_email": author_email[:255] if author_email else None,
        "github_author_id": gh_author_id,
        "github_author_login": gh_login[:100] if gh_login else None,
        "author_avatar_url": avatar_url[:512] if avatar_url else None,
        "contributor_key": contributor_key[:255],
        "committed_at": committed_at,
    }


def _persist_sync_failure(link_obj: GithubLink, db: Session, err: GithubSyncError) -> None:
    """Records sync failure metadata without discarding previously synced commit history."""
    status_map = {
        "RATE_LIMITED": "RATE_LIMITED",
        "ACCESS_DENIED": "ACCESS_DENIED",
        "REPO_NOT_FOUND": "NOT_FOUND",
        "AUTH_FAILED": "FAILED",
        "NETWORK_ERROR": "FAILED",
        "INCOMPLETE_PAGINATION": "FAILED",
        "UPSTREAM_ERROR": "FAILED",
    }
    link_obj.sync_status = status_map.get(err.code, "FAILED")
    link_obj.sync_error = err.message
    link_obj.sync_error_code = err.code
    link_obj.last_sync_attempt_at = datetime.now(timezone.utc)
    db.commit()


def sync_github_link_commits(
    link_obj: GithubLink,
    db: Session,
    *,
    incremental: bool = True,
    raise_on_error: bool = True,
    http_client: Optional[httpx.Client] = None,
) -> Dict[str, Any]:
    """
    Synchronizes commits from the GitHub REST API for a linked repository.

    - Initial sync (or `incremental=False`) fetches the entire commit history across all pages.
    - Incremental sync fetches pages from newest until `last_synced_commit_sha` is reached,
      deduplicating by `commit_sha` so commits are never double-counted.
    - Never silently persists incomplete history if pagination or upstream API fails.
    """
    try:
        owner, repo, canonical_url = parse_and_validate_github_url(link_obj.repo_url)
    except InvalidGithubRepoUrlError as exc:
        err = GithubSyncError("INVALID_REPO_URL", str(exc), http_status=400)
        _persist_sync_failure(link_obj, db, err)
        if raise_on_error:
            raise err
        return {"status": link_obj.sync_status, "new_commits_added": 0, "total_commits": link_obj.total_commits_count, "incremental": False}

    base_url = settings.GITHUB_API_BASE_URL
    headers = build_github_headers()
    max_pages = max(1, settings.GITHUB_SYNC_MAX_PAGES)
    now = datetime.now(timezone.utc)

    # Determine whether incremental fast-path is eligible
    existing_count = (
        db.query(func.count(GithubCommit.id))
        .filter(GithubCommit.github_link_id == link_obj.id)
        .scalar()
        or 0
    )
    use_incremental = (
        incremental
        and link_obj.sync_status == "SYNCED"
        and bool(link_obj.last_synced_commit_sha)
        and existing_count > 0
    )

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=httpx.Timeout(15.0, connect=8.0))

    try:
        # 1. Fetch repository metadata
        try:
            repo_resp = client.get(f"{base_url}/repos/{owner}/{repo}", headers=headers)
        except httpx.RequestError as exc:
            raise GithubSyncError(
                "NETWORK_ERROR",
                f"Network error while contacting GitHub for '{owner}/{repo}': {exc.__class__.__name__}",
                http_status=502,
            )

        if repo_resp.status_code != 200:
            raise _classify_github_http_error(repo_resp, owner, repo)

        repo_meta = repo_resp.json()
        if not isinstance(repo_meta, dict):
            raise GithubSyncError("UPSTREAM_ERROR", "Malformed repository metadata from GitHub API.", http_status=502)

        default_branch = repo_meta.get("default_branch") or link_obj.default_branch
        github_repo_id = repo_meta.get("id")
        is_private = bool(repo_meta.get("private", False))

        # Normalize owner/repo from canonical GitHub full_name if available
        full_name = repo_meta.get("full_name")
        if isinstance(full_name, str) and "/" in full_name:
            parts = full_name.split("/", 1)
            owner, repo = parts[0], parts[1]
            canonical_url = f"https://github.com/{owner}/{repo}"

        # 2. Paginate commits across default branch
        collected_by_sha: Dict[str, Dict[str, Any]] = {}
        head_sha: Optional[str] = None
        reached_marker = False
        is_empty_repo = False

        next_url: Optional[str] = f"{base_url}/repos/{owner}/{repo}/commits"
        next_params: Optional[Dict[str, Any]] = {"per_page": 100, "page": 1}
        if default_branch:
            next_params["sha"] = default_branch

        page_count = 0
        while next_url:
            page_count += 1
            if page_count > max_pages:
                raise GithubSyncError(
                    "INCOMPLETE_PAGINATION",
                    f"Repository commit history exceeded maximum sync page limit ({max_pages} pages).",
                    http_status=502,
                )

            try:
                resp = client.get(next_url, headers=headers, params=next_params)
            except httpx.RequestError as exc:
                raise GithubSyncError(
                    "NETWORK_ERROR",
                    f"Network error while retrieving commit history page {page_count}: {exc.__class__.__name__}",
                    http_status=502,
                )

            # GitHub returns 409 Conflict for empty repositories with zero commits
            if resp.status_code == 409:
                is_empty_repo = True
                break

            if resp.status_code != 200:
                raise _classify_github_http_error(resp, owner, repo)

            page_items = resp.json()
            if not isinstance(page_items, list):
                raise GithubSyncError("UPSTREAM_ERROR", "Malformed commit list received from GitHub API.", http_status=502)

            if not page_items:
                break

            for raw_item in page_items:
                if not isinstance(raw_item, dict):
                    continue
                raw_sha = (raw_item.get("sha") or "").strip()[:100]
                if raw_sha:
                    if head_sha is None:
                        head_sha = raw_sha
                    if use_incremental and raw_sha == link_obj.last_synced_commit_sha:
                        reached_marker = True
                        break

                parsed_commit = extract_commit_identity(raw_item)
                if not parsed_commit:
                    continue

                sha = parsed_commit["commit_sha"]
                if sha not in collected_by_sha:
                    collected_by_sha[sha] = parsed_commit

            if reached_marker:
                break

            # Follow Link rel="next" when present; otherwise paginate while full page returned
            link_hdr = resp.headers.get("Link") or resp.headers.get("link")
            if link_hdr is not None:
                parsed_next = _extract_next_link(link_hdr)
                if parsed_next:
                    next_url = parsed_next
                    next_params = None  # Query params are already embedded in GitHub's Link URL
                else:
                    next_url = None
            else:
                if len(page_items) >= 100:
                    next_url = f"{base_url}/repos/{owner}/{repo}/commits"
                    next_params = {"per_page": 100, "page": page_count + 1}
                    if default_branch:
                        next_params["sha"] = default_branch
                else:
                    next_url = None

        # 3. Persist atomically
        link_obj.repo_url = canonical_url
        link_obj.repo_owner = owner
        link_obj.repo_name = repo
        link_obj.github_repo_id = github_repo_id
        link_obj.default_branch = default_branch
        link_obj.is_private = is_private
        link_obj.last_sync_attempt_at = now

        new_commits_added = 0

        if is_empty_repo:
            db.query(GithubCommit).filter(GithubCommit.github_link_id == link_obj.id).delete(synchronize_session=False)
            link_obj.total_commits_count = 0
            link_obj.last_synced_commit_sha = None
            link_obj.sync_status = "EMPTY_REPO"
            link_obj.sync_error = None
            link_obj.sync_error_code = None
            link_obj.last_synced_at = now
            db.commit()
            invalidate_project(link_obj.project_id)
            return {
                "status": "EMPTY_REPO",
                "new_commits_added": 0,
                "total_commits": 0,
                "incremental": use_incremental,
            }

        # Did incremental mode actually reach the previous marker?
        # If not (e.g. force-push/rebased branch), we fetched the entire current history, so reconcile fully.
        full_reconcile = not (use_incremental and reached_marker)

        if full_reconcile:
            fetched_shas = set(collected_by_sha.keys())
            existing_rows = (
                db.query(GithubCommit)
                .filter(GithubCommit.github_link_id == link_obj.id)
                .all()
            )
            existing_by_sha = {row.commit_sha: row for row in existing_rows}

            # Remove commits no longer in branch history (force-push / repo change)
            stale_shas = [sha for sha in existing_by_sha if sha not in fetched_shas]
            if stale_shas:
                db.query(GithubCommit).filter(
                    GithubCommit.github_link_id == link_obj.id,
                    GithubCommit.commit_sha.in_(stale_shas),
                ).delete(synchronize_session=False)

            # Update existing rows' identity fields if enriched & insert missing SHAs
            for sha, data in collected_by_sha.items():
                existing = existing_by_sha.get(sha)
                if existing:
                    existing.commit_message = data["commit_message"]
                    existing.author_name = data["author_name"]
                    existing.author_email = data["author_email"]
                    existing.github_author_id = data["github_author_id"]
                    existing.github_author_login = data["github_author_login"]
                    existing.author_avatar_url = data["author_avatar_url"]
                    existing.contributor_key = data["contributor_key"]
                    existing.committed_at = data["committed_at"]
                else:
                    db.add(GithubCommit(github_link_id=link_obj.id, **data))
                    new_commits_added += 1
        else:
            # Incremental insert: only add SHAs not already persisted
            if collected_by_sha:
                candidate_shas = list(collected_by_sha.keys())
                already_present = {
                    row[0]
                    for row in db.query(GithubCommit.commit_sha)
                    .filter(
                        GithubCommit.github_link_id == link_obj.id,
                        GithubCommit.commit_sha.in_(candidate_shas),
                    )
                    .all()
                }
                for sha, data in collected_by_sha.items():
                    if sha not in already_present:
                        db.add(GithubCommit(github_link_id=link_obj.id, **data))
                        new_commits_added += 1

        db.flush()

        total_commits = (
            db.query(func.count(GithubCommit.id))
            .filter(GithubCommit.github_link_id == link_obj.id)
            .scalar()
            or 0
        )

        link_obj.total_commits_count = total_commits
        if head_sha:
            link_obj.last_synced_commit_sha = head_sha
        link_obj.sync_status = "SYNCED" if total_commits > 0 else "EMPTY_REPO"
        link_obj.sync_error = None
        link_obj.sync_error_code = None
        link_obj.last_synced_at = now
        db.commit()

        invalidate_project(link_obj.project_id)

        return {
            "status": link_obj.sync_status,
            "new_commits_added": new_commits_added,
            "total_commits": total_commits,
            "incremental": use_incremental and reached_marker,
        }

    except GithubSyncError as err:
        db.rollback()
        # Re-query link_obj cleanly after rollback to persist error state
        fresh_link = db.query(GithubLink).filter(GithubLink.id == link_obj.id).first()
        if fresh_link:
            _persist_sync_failure(fresh_link, db, err)
            invalidate_project(fresh_link.project_id)
        if raise_on_error:
            raise
        return {
            "status": fresh_link.sync_status if fresh_link else "FAILED",
            "new_commits_added": 0,
            "total_commits": fresh_link.total_commits_count if fresh_link else 0,
            "incremental": False,
        }
    finally:
        if owns_client:
            client.close()


def _resolve_project_team_members(db: Session, project: Project) -> List[User]:
    memberships = (
        db.query(GroupMembership)
        .options(joinedload(GroupMembership.user))
        .filter(
            GroupMembership.group_id == project.group_id,
            GroupMembership.workspace_id == project.workspace_id,
            GroupMembership.status == "ACTIVE",
        )
        .order_by(GroupMembership.joined_at.asc())
        .all()
    )
    return [m.user for m in memberships if m.user]


def build_contribution_analytics(
    project: Project,
    db: Session,
) -> GithubContributionAnalyticsResponse:
    """
    Aggregates persisted GitHub commits by contributor and maps verified NexaVault team members.
    Does NOT perform external GitHub API calls on read.
    """
    team_users = _resolve_project_team_members(db, project)
    team_user_ids = {u.id for u in team_users}

    # Explicit project-level verified mappings take precedence, then User.github_username / User.github_user_id
    explicit_mappings = (
        db.query(GithubContributorMapping)
        .filter(GithubContributorMapping.project_id == project.id)
        .all()
    )
    mapping_by_user_id: Dict[int, GithubContributorMapping] = {
        m.user_id: m for m in explicit_mappings if m.user_id in team_user_ids
    }

    verified_by_gh_id: Dict[int, Tuple[User, str, Optional[str]]] = {}
    verified_by_gh_login: Dict[str, Tuple[User, str, Optional[str]]] = {}
    member_identity_meta: Dict[int, Tuple[Optional[str], Optional[int], bool, Optional[str]]] = {}

    for member in team_users:
        explicit = mapping_by_user_id.get(member.id)
        if explicit:
            login_norm = explicit.github_login.strip().lower()
            verified_by_gh_login[login_norm] = (member, "project_mapping", explicit.github_login)
            if explicit.github_user_id is not None:
                verified_by_gh_id[explicit.github_user_id] = (member, "project_mapping", explicit.github_login)
            member_identity_meta[member.id] = (explicit.github_login, explicit.github_user_id, True, "project_mapping")
        elif member.github_username or member.github_user_id is not None:
            gh_uname = member.github_username.strip() if member.github_username else None
            if gh_uname:
                verified_by_gh_login[gh_uname.lower()] = (member, "user_profile", gh_uname)
            if member.github_user_id is not None:
                verified_by_gh_id[member.github_user_id] = (member, "user_profile", gh_uname)
            member_identity_meta[member.id] = (gh_uname, member.github_user_id, True, "user_profile")
        else:
            member_identity_meta[member.id] = (None, None, False, None)

    link: Optional[GithubLink] = (
        db.query(GithubLink)
        .filter(GithubLink.project_id == project.id)
        .first()
    )

    if not link:
        team_status = [
            TeamMemberMappingStatus(
                user_id=u.id,
                full_name=u.full_name,
                email=u.email,
                roll_number=u.roll_number,
                github_username=member_identity_meta[u.id][0],
                github_user_id=member_identity_meta[u.id][1],
                is_verified_mapping=member_identity_meta[u.id][2],
                mapping_source=member_identity_meta[u.id][3],
                commit_count=0,
            )
            for u in team_users
        ]
        return GithubContributionAnalyticsResponse(
            project_id=project.id,
            project_name=project.name,
            workspace_id=project.workspace_id,
            has_repository=False,
            repository=None,
            sync_status="NO_REPOSITORY",
            total_commits=0,
            total_contributors=0,
            identified_contributors_count=0,
            unmapped_contributors_count=0,
            counting_rule=COMMIT_COUNTING_RULE,
            contributors=[],
            team_members=team_status,
        )

    commits = (
        db.query(GithubCommit)
        .filter(GithubCommit.github_link_id == link.id)
        .order_by(GithubCommit.committed_at.desc())
        .all()
    )

    # Aggregate commits by stable contributor_key (falling back safely if legacy rows lack contributor_key)
    buckets: Dict[str, Dict[str, Any]] = {}
    for c in commits:
        c_key = (c.contributor_key or "").strip()
        if not c_key:
            if c.github_author_id is not None:
                c_key = f"gh_id:{c.github_author_id}"
            elif c.github_author_login:
                c_key = f"gh_login:{c.github_author_login.lower()}"
            elif c.author_email:
                c_key = f"git_email:{c.author_email.lower()}"
            elif c.author_name:
                c_key = f"git_name:{c.author_name.lower()}"
            else:
                c_key = "unknown:anonymous"

        bucket = buckets.get(c_key)
        if bucket is None:
            bucket = {
                "contributor_key": c_key,
                "github_user_id": c.github_author_id,
                "github_login": c.github_author_login,
                "author_name": c.author_name,
                "author_email": c.author_email,
                "avatar_url": c.author_avatar_url,
                "commit_count": 0,
            }
            buckets[c_key] = bucket
        else:
            if bucket["github_user_id"] is None and c.github_author_id is not None:
                bucket["github_user_id"] = c.github_author_id
            if not bucket["github_login"] and c.github_author_login:
                bucket["github_login"] = c.github_author_login
            if not bucket["avatar_url"] and c.author_avatar_url:
                bucket["avatar_url"] = c.author_avatar_url
            if not bucket["author_email"] and c.author_email:
                bucket["author_email"] = c.author_email

        bucket["commit_count"] += 1

    total_commits = sum(b["commit_count"] for b in buckets.values())
    member_commit_totals: Dict[int, int] = {u.id: 0 for u in team_users}

    contributors_list: List[ContributorAnalyticsItem] = []
    for b in buckets.values():
        matched: Optional[Tuple[User, str, Optional[str]]] = None
        if b["github_user_id"] is not None:
            matched = verified_by_gh_id.get(b["github_user_id"])
        if matched is None and b["github_login"]:
            matched = verified_by_gh_login.get(b["github_login"].strip().lower())

        pct = round((b["commit_count"] / total_commits) * 100.0, 2) if total_commits > 0 else 0.0

        if matched is not None:
            member_user, mapping_source, verified_login = matched
            member_commit_totals[member_user.id] = member_commit_totals.get(member_user.id, 0) + b["commit_count"]
            login_label = b["github_login"] or verified_login
            display_name = member_user.full_name
            contributors_list.append(
                ContributorAnalyticsItem(
                    contributor_key=b["contributor_key"],
                    display_name=display_name,
                    github_login=login_label,
                    github_user_id=b["github_user_id"],
                    author_name=b["author_name"],
                    author_email=b["author_email"],
                    avatar_url=b["avatar_url"],
                    commit_count=b["commit_count"],
                    percentage=pct,
                    is_mapped=True,
                    mapping_source=mapping_source,
                    member=VerifiedMemberInfo(
                        user_id=member_user.id,
                        full_name=member_user.full_name,
                        email=member_user.email,
                        roll_number=member_user.roll_number,
                        github_username=login_label,
                    ),
                )
            )
        else:
            if b["github_login"]:
                display_name = f"@{b['github_login']}"
            elif b["author_name"] and b["author_name"] != "Unknown Contributor":
                display_name = b["author_name"]
            elif b["author_email"]:
                display_name = b["author_email"]
            else:
                display_name = "Anonymous Contributor"

            contributors_list.append(
                ContributorAnalyticsItem(
                    contributor_key=b["contributor_key"],
                    display_name=display_name,
                    github_login=b["github_login"],
                    github_user_id=b["github_user_id"],
                    author_name=b["author_name"],
                    author_email=b["author_email"],
                    avatar_url=b["avatar_url"],
                    commit_count=b["commit_count"],
                    percentage=pct,
                    is_mapped=False,
                    mapping_source=None,
                    member=None,
                )
            )

    contributors_list.sort(key=lambda item: (-item.commit_count, item.display_name.lower()))

    identified_count = sum(1 for c in contributors_list if c.is_mapped)
    unmapped_count = sum(1 for c in contributors_list if not c.is_mapped)

    parsed_owner, parsed_repo = link.repo_owner, link.repo_name
    if not parsed_owner or not parsed_repo:
        try:
            parsed_owner, parsed_repo, _ = parse_and_validate_github_url(link.repo_url)
        except InvalidGithubRepoUrlError:
            parsed_owner, parsed_repo = None, None

    repo_info = RepositoryInfo(
        id=link.id,
        repo_url=link.repo_url,
        owner=parsed_owner,
        name=parsed_repo,
        full_name=f"{parsed_owner}/{parsed_repo}" if (parsed_owner and parsed_repo) else None,
        github_repo_id=link.github_repo_id,
        default_branch=link.default_branch,
        is_private=bool(link.is_private),
    )

    team_status = [
        TeamMemberMappingStatus(
            user_id=u.id,
            full_name=u.full_name,
            email=u.email,
            roll_number=u.roll_number,
            github_username=member_identity_meta[u.id][0],
            github_user_id=member_identity_meta[u.id][1],
            is_verified_mapping=member_identity_meta[u.id][2],
            mapping_source=member_identity_meta[u.id][3],
            commit_count=member_commit_totals.get(u.id, 0),
        )
        for u in team_users
    ]

    return GithubContributionAnalyticsResponse(
        project_id=project.id,
        project_name=project.name,
        workspace_id=project.workspace_id,
        has_repository=True,
        repository=repo_info,
        sync_status=link.sync_status or "NEVER_SYNCED",
        sync_error=link.sync_error,
        sync_error_code=link.sync_error_code,
        last_synced_at=link.last_synced_at,
        last_sync_attempt_at=link.last_sync_attempt_at,
        last_synced_commit_sha=link.last_synced_commit_sha,
        total_commits=total_commits,
        total_contributors=len(contributors_list),
        identified_contributors_count=identified_count,
        unmapped_contributors_count=unmapped_count,
        counting_rule=COMMIT_COUNTING_RULE,
        contributors=contributors_list,
        team_members=team_status,
    )


def verify_github_webhook_signature(raw_body: bytes, signature_header: Optional[str], secret: Optional[str]) -> bool:
    """
    Verifies GitHub X-Hub-Signature-256 header using constant-time HMAC comparison.
    """
    if not secret or not signature_header:
        return False
    if not signature_header.startswith("sha256="):
        return False
    expected_digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    provided_digest = signature_header[len("sha256="):].strip()
    return hmac.compare_digest(expected_digest, provided_digest)


def process_github_webhook_event(
    *,
    delivery_id: Optional[str],
    event_type: str,
    payload: Dict[str, Any],
    db: Session,
    http_client: Optional[httpx.Client] = None,
) -> Dict[str, Any]:
    """
    Processes an authenticated GitHub webhook delivery idempotently.
    """
    if delivery_id:
        existing_delivery = (
            db.query(GithubWebhookDelivery)
            .filter(GithubWebhookDelivery.delivery_id == delivery_id)
            .first()
        )
        if existing_delivery:
            return {
                "status": "duplicate_ignored",
                "delivery_id": delivery_id,
                "event": event_type,
            }

    repo_payload = payload.get("repository") if isinstance(payload.get("repository"), dict) else {}
    repo_full_name = repo_payload.get("full_name")
    repo_id = repo_payload.get("id")

    if event_type == "ping":
        if delivery_id:
            db.add(
                GithubWebhookDelivery(
                    delivery_id=delivery_id,
                    event_type=event_type,
                    repo_full_name=repo_full_name,
                    status="PONG",
                )
            )
            db.commit()
        return {"status": "pong", "delivery_id": delivery_id}

    if event_type != "push":
        if delivery_id:
            db.add(
                GithubWebhookDelivery(
                    delivery_id=delivery_id,
                    event_type=event_type,
                    repo_full_name=repo_full_name,
                    status="IGNORED_EVENT",
                )
            )
            db.commit()
        return {"status": "ignored", "event": event_type, "delivery_id": delivery_id}

    # Locate matching GithubLink record(s)
    matching_links: List[GithubLink] = []
    if isinstance(repo_id, int):
        matching_links = db.query(GithubLink).filter(GithubLink.github_repo_id == repo_id).all()

    if not matching_links and isinstance(repo_full_name, str) and "/" in repo_full_name:
        owner_part, repo_part = repo_full_name.split("/", 1)
        matching_links = (
            db.query(GithubLink)
            .filter(
                func.lower(GithubLink.repo_owner) == owner_part.lower(),
                func.lower(GithubLink.repo_name) == repo_part.lower(),
            )
            .all()
        )
        if not matching_links:
            # Fallback for legacy links where repo_owner/repo_name was not yet backfilled
            all_links = db.query(GithubLink).all()
            for candidate in all_links:
                try:
                    c_owner, c_repo, _ = parse_and_validate_github_url(candidate.repo_url)
                    if c_owner.lower() == owner_part.lower() and c_repo.lower() == repo_part.lower():
                        matching_links.append(candidate)
                except InvalidGithubRepoUrlError:
                    continue

    ref = payload.get("ref") or ""
    repo_default_branch = repo_payload.get("default_branch")

    if not matching_links:
        if delivery_id:
            db.add(
                GithubWebhookDelivery(
                    delivery_id=delivery_id,
                    event_type=event_type,
                    repo_full_name=repo_full_name,
                    status="NO_MATCHING_PROJECT",
                )
            )
            db.commit()
        return {"status": "no_matching_project", "repo": repo_full_name, "delivery_id": delivery_id}

    updated_projects: List[int] = []
    skipped_branches: List[int] = []
    now = datetime.now(timezone.utc)

    for link in matching_links:
        target_branch = link.default_branch or repo_default_branch
        if target_branch and ref and ref != f"refs/heads/{target_branch}":
            skipped_branches.append(link.project_id)
            continue

        link.webhook_last_delivery_id = delivery_id
        link.webhook_last_received_at = now
        sync_github_link_commits(
            link,
            db,
            incremental=True,
            raise_on_error=False,
            http_client=http_client,
        )
        updated_projects.append(link.project_id)

    if delivery_id:
        db.add(
            GithubWebhookDelivery(
                delivery_id=delivery_id,
                event_type=event_type,
                repo_full_name=repo_full_name,
                status="PROCESSED" if updated_projects else "IGNORED_BRANCH",
            )
        )
        db.commit()

    return {
        "status": "processed" if updated_projects else "ignored_branch",
        "delivery_id": delivery_id,
        "updated_projects": updated_projects,
        "skipped_projects": skipped_branches,
    }
