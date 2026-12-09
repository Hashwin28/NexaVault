# NexaVault — Six-Feature Implementation Notes

## Phase 0: Recovery, Baseline & Code Map

### 1. Recovery Decision
- Checked `git status`, `git diff --stat`, and `git log -n 5 --oneline` on `main` (`6cca1b7`).
- No partial or uncommitted changes exist in tracked files.
- Untracked `scratch/` diagnostic scripts/screenshots pre-existed and are left untouched (excluded from feature commits).
- Created dedicated branch `feature/nexavault-six-improvements`.

### 2. Stack & Architecture Map
- **Backend:** FastAPI (`backend/app/main.py`), SQLAlchemy 2.0 ORM (`backend/app/models/`), Pydantic v2 (`backend/app/schemas/`), Alembic (`backend/alembic/`), in-memory LRU/tag cache (`backend/app/core/cache.py`), JWT RBAC (`backend/app/core/security.py`, `backend/app/api/deps.py`, `backend/app/core/permissions.py`).
- **Roles & Scoping:**
  - `student`: single active group (`GroupMembership`), workspace access via `WorkspaceGroup`, project access via `is_user_group_member`.
  - `staff` / `teacher`: workspace access via `Workspace.owner_id` or `WorkspaceStaff`.
  - `administrator`: strictly department-scoped (`User.department` matched case-insensitively against `Workspace.department`, fail-closed when null/empty) via `is_admin_for_workspace` / `get_admin_workspace_ids`.
- **Frontend:** React 18 + Vite (`frontend/src/`), Tailwind CSS (`#080C0E` / `#11181C` / `#1B262E` dark-slate + teal-400/500 design system, `lucide-react` icons), shared UI components in `frontend/src/components/ui/` (`Alert.jsx`, `Button.jsx`, `Checkbox.jsx`, `Input.jsx`), API clients in `frontend/src/api/` (`client.js`, `workspaceApi.js`, `projectApi.js`, `submissionApi.js`, `reviewApi.js`, `resultApi.js`, `adminApi.js`, etc.), hash-based role shells (`StudentDashboard.jsx`, `StaffDashboard.jsx`, `AdminDashboard.jsx`).

### 3. Six-Feature Code Map
- **Feature 1 (Dashboard Deadline & Notice Visibility):**
  - Backend: `backend/app/api/v1/endpoints/workspaces.py`, `backend/app/schemas/workspace.py`, `backend/app/models/workspace.py` (`WorkspaceNotice`), `backend/app/models/review.py` (`ReviewRound`).
  - Frontend: `frontend/src/pages/Student/DashboardView.jsx`, `frontend/src/pages/Student/StudentDashboard.jsx`, `frontend/src/pages/Student/WorkspacesView.jsx`, `frontend/src/pages/Staff/StaffDashboardView.jsx`, `frontend/src/pages/Staff/StaffDashboard.jsx`, `frontend/src/pages/Staff/StaffWorkspacesView.jsx`, `frontend/src/api/workspaceApi.js`.
- **Feature 2 (Mentor–Student Project Feedback Threads):**
  - Backend: `backend/app/models/project.py` (`Project`, `ProjectUpdate`, `UpdateComment`), `backend/app/schemas/project.py`, `backend/app/api/v1/endpoints/projects.py`.
  - Frontend: `frontend/src/pages/Student/ProjectsView.jsx`, `frontend/src/pages/Staff/StaffProjectDetailView.jsx`, `frontend/src/api/projectApi.js`.
- **Feature 3 (Revision Comparison & Resubmission Workflow):**
  - Backend: `backend/app/models/review.py` (`Submission`, `SubmissionVersion`, `Review`), `backend/app/schemas/submission.py`, `backend/app/api/v1/endpoints/submissions.py`, `backend/app/api/v1/endpoints/reviews.py`.
  - Frontend: `frontend/src/pages/Student/SubmissionsView.jsx`, `frontend/src/pages/Staff/StaffReviewQueueView.jsx`, `frontend/src/api/submissionApi.js`.
- **Feature 4 (Workspace-Specific Results with Weighted Scoring):**
  - Backend: `backend/app/models/review.py` (`ReviewRound.weight`, `ResultEntry`), `backend/app/schemas/result.py`, `backend/app/api/v1/endpoints/results.py`.
  - Frontend: `frontend/src/pages/Student/ResultsView.jsx`, `frontend/src/pages/Staff/StaffResultsView.jsx`, `frontend/src/api/resultApi.js`.
- **Feature 5 (Administrator Department Health Analytics):**
  - Backend: `backend/app/api/v1/endpoints/admin.py`, `backend/app/core/permissions.py`.
  - Frontend: `frontend/src/pages/Admin/AdminDashboardView.jsx`, `frontend/src/api/adminApi.js`.
- **Feature 6 (Existing GitHub Contribution Analytics Audit & Polish):**
  - Backend: `backend/app/services/github_analytics_service.py`, `backend/app/api/v1/endpoints/github_analytics.py`, `backend/app/schemas/github.py`.
  - Frontend: `frontend/src/components/staff/GitHubContributionAnalytics.jsx`, `frontend/src/components/staff/CommitDistributionChart.jsx`, `frontend/src/pages/Staff/StaffProjectDetailView.jsx`.

### 4. Baseline (before any changes)
- **Backend (`python -m pytest --tb=short -q`):** `4 failed, 118 passed, 1 warning, 51 errors in 135.81s` (173 collected). All 51 errors and legacy failures stem from live PostgreSQL `Base.metadata.drop_all` failing on dependent DB objects (`result_entry_revisions`, `view_effective_results`, `view_released_results`, `view_round_status_grid`) and legacy root test scripts; all isolated SQLite suites (118 tests) passed.
- **Frontend (`npm test`):** `1 passed (1)` file, `10 passed (10)` tests (`GitHubContributionAnalytics.test.jsx`).
- **Frontend build (`npm run build`):** Passed (`1637 modules transformed`, built in `9.57s`).
- **Frontend lint:** No `lint` script defined in `frontend/package.json`.

---

## Feature 1 Checkpoint — Dashboard Deadline & Notice Visibility

### Files Changed
- `backend/app/schemas/workspace.py` — Added `DashboardDeadlineItem`, `DashboardDeadlinesResponse`, `DashboardNoticeItem`, `DashboardNoticesResponse`.
- `backend/app/api/v1/endpoints/workspaces.py` — Added `_ensure_utc`, `_get_dashboard_workspace_scope`, `GET /api/v1/workspaces/dashboard/deadlines`, and `GET /api/v1/workspaces/dashboard/notices`.
- `backend/tests/test_dashboard_visibility.py` — Added 5 automated backend tests covering Student/Staff scoping, Admin/unauthenticated rejection (`403`/`401`), soonest-first deadlines, overdue detection, expired/archived notice exclusion, pinned-first ordering, and `limit` validation (`422`).
- `frontend/src/api/workspaceApi.js` — Added `getDashboardDeadlines(limit)` and `getDashboardNotices(limit)`.
- `frontend/src/components/common/DashboardVisibilityWidgets.jsx` — Added `DashboardDeadlinesWidget` and `DashboardNoticesWidget` with independent loading/empty/error (+ Retry) states, overdue distinction, pinned-first badges, workspace names, expiry formatting, 5-item cap + "View all", and direct navigation callbacks.
- `frontend/src/components/common/__tests__/DashboardVisibilityWidgets.test.jsx` — Added 4 Vitest + RTL tests covering deadlines, overdue badge, retry recovery, expired notice filtering, pinned badge, and widget failure isolation.
- `frontend/src/pages/Student/DashboardView.jsx`, `StudentDashboard.jsx`, `WorkspacesView.jsx`, `SubmissionsView.jsx` — Integrated widgets and direct deep-linking to workspace detail and submission round.
- `frontend/src/pages/Staff/StaffDashboardView.jsx`, `StaffDashboard.jsx`, `StaffWorkspacesView.jsx` — Integrated widgets and direct deep-linking to workspace `rounds` and `notices` sub-tabs.

### Database Changes
- None. Reused existing `ReviewRound`, `WorkspaceNotice`, `WorkspaceGroup`, `WorkspaceStaff`, `Project`, `Submission`, and `SubmissionVersion` tables.

### Tests Added & Results vs. Baseline
- **Backend:** `tests/test_dashboard_visibility.py` (5/5 passed) + isolated regression suites (`test_admin_auth_and_rbac.py`, `test_administrator_role.py`, `test_github_contribution_analytics.py`, `test_cache_layer.py`, `test_phase1_security_hardening.py`, `test_shared_kernel_and_outbox.py`) = **113 passed, 0 failed** in 53.63s (baseline had 118 passed across all runnable non-Postgres-drop_all tests and 4 failed / 51 errors in legacy live-Postgres tests due to `Base.metadata.drop_all` dependent views).
- **Frontend:** `npm test` (`vitest run`) = **2 test files passed, 14 tests passed** (up from baseline 1 file / 10 tests); `npm run build` passed (`1638 modules transformed` in 9.09s).

### Assumptions & Limitations
- **Deadlines scope:** Shows open (`is_open == True`) review rounds in non-archived workspaces, sorted `due_date ASC`, flagging `due_date < now_utc` as Overdue. Closed rounds (`is_open == False`) are excluded.
- **Unverified in this environment:** Live browser rendering at mobile/tablet/desktop widths against a running backend server was not executed via headless browser here; responsive Tailwind breakpoints (`grid-cols-1 lg:grid-cols-2`, `flex-col sm:flex-row`) were verified via code inspection and `vite build`.

---

## Feature 2 Checkpoint — Mentor–Student Project Feedback Threads

### Files Changed
- `backend/app/models/project.py` — Added `Project.milestone_status` (default `"IN_PROGRESS"`) and `ProjectUpdate.entry_type`, `status_from`, `status_to`.
- `backend/alembic/versions/k1l2m3n4o5p6_add_project_milestone_status_and_thread_events.py` — Backward-compatible Alembic migration revising `j0k1l2m3n4o5`.
- `backend/app/schemas/project.py` — Added whitespace trimming, non-empty check, `2000`-char cap, `http://`/`https://` link validation on `ProjectUpdateCreate` & `UpdateCommentCreate`; added `author_role`, `entry_type`, `status_from`, `status_to` to `ProjectUpdateResponse`, `milestone_status` to `ProjectResponse`, plus `ProjectMilestoneStatusUpdate` and `ProjectThreadResponse`.
- `backend/app/api/v1/endpoints/projects.py` — Added `_require_project_thread_participant` (strict `403` for non-team/non-assigned-staff/admins), `GET /{project_id}/thread` (paginated chronological feed for "load earlier"), `PATCH /{project_id}/milestone-status` (recording `STATUS_CHANGE` events), and enabled both students and assigned staff to post updates/replies.
- `backend/tests/test_project_feedback_threads.py` — Added 3 backend tests covering full Student↔Staff thread + milestone status workflow, full authorization matrix (`401`/`403`), input validation, and pagination.
- `frontend/src/api/projectApi.js` — Added `getThread` and `updateMilestoneStatus`.
- `frontend/src/components/common/ProjectFeedbackThread.jsx` — Shared chronological thread component with role badges (`Student`/`Staff`), milestone status switcher (`Blocked`, `In Progress`, `Ready for Review`), inline `STATUS_CHANGE` events, nested replies, "Load earlier messages" pagination, and loading/empty/error (+ Retry) states.
- `frontend/src/components/common/__tests__/ProjectFeedbackThread.test.jsx` — Added 3 Vitest + RTL tests covering chronological rendering, XSS-safe text rendering, load earlier, posting, inline replies, status changes, and error retry.
- `frontend/src/pages/Student/ProjectsView.jsx` & `frontend/src/pages/Staff/StaffProjectDetailView.jsx` — Integrated milestone status badge and `ProjectFeedbackThread` directly inside the existing Overview tab.

### Database Changes
- Added `projects.milestone_status` (`VARCHAR(32)`, `NOT NULL`, server default `'IN_PROGRESS'`) and `project_updates.entry_type` (`VARCHAR(32)`, `NOT NULL`, server default `'UPDATE'`), `status_from` (`VARCHAR(32)`, nullable), `status_to` (`VARCHAR(32)`, nullable) in `k1l2m3n4o5p6_add_project_milestone_status_and_thread_events.py`.

### Tests Added & Results vs. Baseline
- **Backend:** `tests/test_project_feedback_threads.py` (3/3 passed) + isolated regression suites (`test_dashboard_visibility.py`, `test_admin_auth_and_rbac.py`, `test_administrator_role.py`, `test_github_contribution_analytics.py`, `test_cache_layer.py`, `test_phase1_security_hardening.py`, `test_shared_kernel_and_outbox.py`) = **116 passed, 0 failed** in 45.30s.
- **Frontend:** `npm test` (`vitest run`) = **3 test files passed, 17 tests passed** (3 new tests in `ProjectFeedbackThread.test.jsx`); `npm run build` passed (`1639 modules transformed` in 10.55s).

### Assumptions & Limitations
- **Status update authority:** Both current team members and assigned workspace staff may change `milestone_status` (`BLOCKED`, `IN_PROGRESS`, `READY_FOR_REVIEW`); other teams, other staff, and administrators are blocked (`403`).
- **Migration note:** On a live PostgreSQL database, run `alembic upgrade head` before starting the updated backend so the new columns exist.

---

## Feature 3 Checkpoint — Revision Comparison & Resubmission Workflow

### Files Changed
- `backend/app/models/review.py` — Added `SubmissionVersion.changelog` and `SubmissionVersion.readiness_checklist` (version history already preserved via `SubmissionVersion.version_number`).
- `backend/alembic/versions/l2m3n4o5p6q7_add_submission_changelog_and_checklist.py` — Backward-compatible Alembic migration revising `k1l2m3n4o5p6`.
- `backend/app/schemas/submission.py` & `backend/app/schemas/review.py` — Added `ReadinessChecklistInput`, `RevisionFieldDiff`, `RevisionComparisonVersionSummary`, `SubmissionComparisonResponse`, `MAX_CHANGELOG_LENGTH=1500`, `http://`/`https://` URL validation, and `changelog`/`has_previous_version` on `QueueItemResponse`.
- `backend/app/api/v1/endpoints/submissions.py` & `reviews.py` — Enforced server-side resubmission checklist + changelog validation on `POST /projects/{project_id}/rounds/{round_id}/submissions` and `POST /submissions/{submission_id}/submit`; added `GET /submissions/{submission_id}/compare` with strict team/workspace staff authorization (`403`), status trail, and field diffs; fixed naive-vs-aware `due_date` comparison in `submissions.py`.
- `backend/tests/test_revision_resubmission.py` — Added 2 comprehensive backend tests covering the full submit → revision requested → checklist/changelog validation → resubmit → compare → re-evaluate lifecycle, version preservation, unpublished score privacy, and authorization matrix (`401`/`403`).
- `frontend/src/api/submissionApi.js` — Added `changelog`/`readiness_checklist` payload support and `compareSubmission`.
- `frontend/src/components/common/RevisionComparisonPanel.jsx` — Shared revision comparison & status trail component with collapsed unchanged fields toggle, missing-field labels, version selectors for >2 revisions, and loading/empty/error (+ Retry) states.
- `frontend/src/components/common/__tests__/RevisionComparisonPanel.test.jsx` — Added 3 Vitest + RTL tests.
- `frontend/src/pages/Student/SubmissionsView.jsx` — Added prominent revision feedback banner above the resubmission form, changelog input (1500-char limit), 4-item readiness checklist, and expandable revision comparison per round.
- `frontend/src/pages/Staff/StaffReviewQueueView.jsx` — Embedded `RevisionComparisonPanel` and student changelog inside the staff evaluation modal for resubmissions.

### Database Changes
- Added `submission_versions.changelog` (`TEXT`, nullable) and `submission_versions.readiness_checklist` (`JSON`, nullable) in `l2m3n4o5p6q7_add_submission_changelog_and_checklist.py`.

### Tests Added & Results vs. Baseline
- **Backend:** `tests/test_revision_resubmission.py` (2/2 passed) + isolated regression suites = **118 passed, 0 failed** in 47.65s.
- **Frontend:** `npm test` (`vitest run`) = **4 test files passed, 20 tests passed** (3 new tests in `RevisionComparisonPanel.test.jsx`); `npm run build` passed (`1640 modules transformed` in 8.38s).

### Assumptions & Limitations
- **Resubmission trigger:** Any non-draft submission when at least one prior non-draft `SubmissionVersion` exists for the same `(project_id, round_id)` requires all 4 checklist items and a non-empty changelog; drafts can still be saved freely without completing the checklist.
- **Migration note:** Run `alembic upgrade head` on live PostgreSQL before deploying.

---

## Feature 4 Checkpoint — Workspace-Specific Results with Weighted Scoring

### Files Changed
- `backend/app/schemas/result.py` — Added `ResultHistoryItem`, `StudentRoundOverviewItem`, weighted fields (`weight`, `weighted_contribution`, `criteria`, `history`) on `StudentResultResponse` & `StudentRoundScoreDetail`, weighted workspace totals (`weighted_earned`, `weighted_published_max`, `weighted_total_configured`, `has_pending_rounds`, `total_label`, `rounds`) on `StudentWorkspaceResultGroup`, and `weighted_total`, `weighted_max_possible`, `total_weight_configured`, `weight_warning` on Staff ledger schemas.
- `backend/app/api/v1/endpoints/results.py` — Implemented `_compute_weighted_contribution`, `_build_result_history`, `_ensure_utc`, weighted workspace totals in `build_workspace_results` (with `weight_warning` when weights ≠ 100%), and strict published-only weighted totals + neutral `NOT_YET_PUBLISHED` round entries in `get_my_released_results` (`GET /api/v1/results/me`).
- `backend/tests/test_weighted_results.py` — Added 3 backend tests covering zero `max_score` guard, weighted partial publication, raw API leak verification (`77.77`, `66.66`, `SECRET_UNPUBLISHED_FEEDBACK` absent), score correction history, weights ≠ 100% warning, and authorization matrix (`401`/`403`/`404`).
- `frontend/src/pages/Student/ResultsView.jsx` — Added workspace tab filter inside existing Results view, weighted partial/final totals, per-round weight/max/criteria/feedback/result history, and neutral `"Not yet published"` cards with zero marks/feedback for unreleased rounds.
- `frontend/src/pages/Staff/StaffResultsView.jsx` — Added weight mismatch warning banner, round weight headers, weighted + raw total column, and result history inside the student scorecard modal.
- `frontend/src/pages/Student/__tests__/ResultsView.test.jsx` — Added 2 Vitest + RTL tests covering workspace tabs, weighted partial totals, neutral unpublished state, and error retry.
- `frontend/vite.config.js` — Set `testTimeout: 15000` to avoid JSDOM worker cold-start false timeouts on Windows.

### Database Changes
- None. Reused existing `ReviewRound.weight`, `ReviewRound.description`, `ResultEntry.is_released`, `ResultEntry.released_at`, and `ResultCorrection`.

### Tests Added & Results vs. Baseline
- **Backend:** `tests/test_weighted_results.py` (3/3 passed) + isolated regression suites = **121 passed, 0 failed**.
- **Frontend:** `npm test` (`vitest run`) = **5 test files passed, 22 tests passed** (2 new tests in `ResultsView.test.jsx`); `npm run build` passed (`1640 modules transformed` in 16.74s).

### Assumptions & Limitations
- **Weighted formula:** `weighted_contribution = round((obtained / max_score) * round_weight, 2)` (returns `0.0` when `max_score <= 0` or `score is None`). Student percentage is computed over **published weight only** (`weighted_earned / weighted_published_max * 100`) so unpublished marks cannot be back-calculated from a total.
- **Criteria source:** Uses existing `ReviewRound.description` as the configured evaluation criteria text.


---

## Feature 5 Checkpoint — Administrator Department Health Analytics

- **Files changed:**
  - `backend/app/api/v1/endpoints/admin.py`: Added documented constants `QUEUE_AGEING_BUCKETS` (`0-2 days`, `3-7 days`, `8+ days`), `DELAYED_EVALUATION_DAYS = 3`, `INACTIVITY_THRESHOLD_DAYS = 7`, `_ensure_utc`, and strictly read-only `GET /api/v1/admin/department-health` (`get_admin_department_health`) using batch queries scoped strictly to `current_admin.department`, with no student mark or feedback exposure.
  - `backend/tests/test_department_health.py`: Added 4 tests covering hand-verified seeded metrics & zero student-mark leaks, threshold boundary checks (`2.9d` vs `3.1d` and `6.9d` vs `7.1d`), authorization matrix + `405` on `POST`/`PUT`/`PATCH`/`DELETE`, and empty department / zero-denominator handling.
  - `frontend/src/api/adminApi.js`: Added `getDepartmentHealth(workspaceId = null)`.
  - `frontend/src/components/admin/DepartmentHealthSection.jsx`: Added compact read-only telemetry section (`Needs Attention` navigation links, `Review Queue Ageing`, `Submission & Publication Funnel`, `Teams at Risk`, `Workspace Evaluation Completion`) with loading, empty, and error+retry states.
  - `frontend/src/pages/Admin/AdminDashboardView.jsx`: Embedded `<DepartmentHealthSection onNavigate={onNavigate} />`.
  - `frontend/src/components/admin/__tests__/DepartmentHealthSection.test.jsx`: Added 3 Vitest tests covering loading/loaded/navigation, empty states, and error+retry recovery.
- **Database changes:** None.
- **Assumptions & Thresholds:**
  - `DELAYED_EVALUATION_DAYS = 3`: Pending submissions (`SUBMITTED`, `NEW_SUBMISSION`, `IN_REVIEW`) waiting `>= 3` days are counted as delayed evaluations.
  - `INACTIVITY_THRESHOLD_DAYS = 7`: Active projects whose latest activity (`max(project.created_at, latest non-draft submission, latest ProjectUpdate)`) is `>= 7` days old, or that have missed an open `ReviewRound.due_date` without a non-draft submission, are flagged as at risk.
  - Null-department administrators fail closed with empty/zeroed department health metrics; cross-department `workspace_id` filters return `404`.
- **Remaining limitations:** Legacy live-Postgres tests (such as `tests/test_notice_board.py`) remain dependent on a local PostgreSQL schema matching all recent migrations.


---

## Feature 6 Checkpoint — Existing GitHub Contribution Analytics (Audit & Polish)

- **Audit summary:** Existing implementation (`github_analytics_service.py`, `github_analytics.py`, `GitHubContributionAnalytics.jsx`, `CommitDistributionChart.jsx`) already supported URL validation, full-history pagination (`Link rel="next"` + fallback), incremental sync + SHA deduplication, verified contributor mapping without name-guessing, unmapped contributor separation, `401`/`403`/`404`/`429`/`409` handling, server-only token usage, and StaffProjectDetailView integration.
- **Files changed:**
  - `backend/app/schemas/github.py`: Added `counting_rule` field (with backward-compatible default) to `GithubContributionAnalyticsResponse`.
  - `backend/app/services/github_analytics_service.py`: Documented `COMMIT_COUNTING_RULE` (default branch history, merge commits included, automated `[bot]` accounts excluded), excluded `[bot]` commits in `extract_commit_identity` while preserving `head_sha`/`reached_marker` tracking in `sync_github_link_commits`, and returned `counting_rule` in `build_contribution_analytics`.
  - `backend/tests/test_github_contribution_analytics.py`: Added `test_bot_exclusion_counting_rule_and_token_privacy` (8/8 passed).
  - `frontend/src/components/staff/GitHubContributionAnalytics.jsx`: Added specific `"Repository History Too Large"` banner for `INCOMPLETE_PAGINATION`, displayed `counting_rule` note, and added mobile-friendly percentage progress bars in the contributor breakdown list.
  - `frontend/src/components/staff/__tests__/GitHubContributionAnalytics.test.jsx`: Added test for `INCOMPLETE_PAGINATION` banner and `counting-rule-note` (11/11 passed).
- **Database changes:** None.
