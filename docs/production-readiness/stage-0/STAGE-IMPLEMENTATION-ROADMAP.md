# NexaVault — Stage 0: Stage Implementation Roadmap (Stages 1–8)

**Assessment Date:** 2026-12-20 (Finalized in Stage 0.5)  
**Guiding Principle:** Preserve NexaVault's single-institution modular monolith with **Workspaces** as the primary organizational and data-access boundary (`ADR-003`). Do **not** introduce department tables, institution identifiers, or multi-tenant SaaS infrastructure.

---

## Stage 1 — Operational Foundation
- **Objectives:** Establish CI/CD, observability, backups, staging separation, and clean baseline test health.
- **Required Changes:**
  - Add `.github/workflows/ci.yml` running backend `pytest`, frontend `vitest` + `vite build`, and dependency security scanning (`pip-audit`, `npm audit`).
  - Add structured JSON logging middleware with request correlation IDs (`X-Request-ID`) and global exception handler in `backend/app/main.py`.
  - Integrate Sentry error tracking and health/readiness checks (`/health`, `/health/ready`).
  - Configure PostgreSQL automated backups and execute **one verified restore test** on a dedicated **staging environment**.
  - Fix the 4 pre-existing failing/erroring backend tests (`test_staff_domain.py`, `test_complete_application_e2e.py`, `test_results_section.py`, `test_student_domain.py`).
- **Dependencies:** Stage 0.5 approval.
- **Affected Modules:** `backend/app/main.py`, `frontend/nginx.conf`, `vercel.json`, `.github/workflows/`, `backend/tests/`.
- **Testing Requirements:** Full backend + frontend CI green; verified backup restore drill; verified Sentry event capture.
- **Acceptance Criteria:** Automated CI gates on every PR; structured JSON logs with correlation IDs; staging DB restore verified.
- **Risks:** Staging DB provisioning and test isolation from local dev data.
- **Completion Evidence:** Passing GitHub Actions run, sample JSON logs, and signed restore test log.

## Stage 2 — Security and Authorization
- **Objectives:** Harden authentication, rate limiting, and explicit workspace-level authorization across all endpoints.
- **Required Changes:**
  - Authentication & token lifecycle: short-lived access tokens + `HttpOnly` refresh token rotation and `/logout` revocation using existing `RefreshToken` (`models/user.py`).
  - Wire `slowapi` rate limiting on `/api/v1/auth/login`, `/register`, and `/search`.
  - Explicit workspace-level authorization audit across all endpoints; update `can_access_project` (`permissions.py`) to re-verify active `WorkspaceGroup` enrollment.
  - Platform Administrator permission correction: remove legacy `department` string-matching dependency from `is_admin_for_workspace` and `admin.py`.
  - Input & export sanitization: CSV formula-injection protection in `export_workspace_results_csv` (`results.py`), `%`/`_` escaping in `search.py`, and tightened CORS/CSP headers.
- **Dependencies:** Stage 1.
- **Affected Modules:** `auth.py`, `security.py`, `deps.py`, `permissions.py`, `admin.py`, `results.py`, `search.py`, `main.py`, `frontend/src/api/client.js`.
- **Testing Requirements:** Workspace isolation & IDOR tests, rate-limit `429` tests, token refresh/revocation tests, CSV sanitization tests.
- **Acceptance Criteria:** Zero cross-workspace leakage; revoked tokens rejected (`401`); brute-force attempts throttled (`429`).
- **Risks:** Frontend concurrent token-refresh race conditions.
- **Completion Evidence:** Security & workspace-isolation test suite passing.

## Stage 3 — Data Integrity and Workspace Model
- **Objectives:** Implement the approved `ADR-003` workspace-scoped group model, enforce Results lifecycle, and eliminate unbounded queries.
- **Required Changes:**
  - Separate `workspace_memberships` from `group_memberships` (`ADR-003`).
  - Implement workspace-scoped group assignments (`groups.workspace_id`, composite FKs, partial unique index `(workspace_id, user_id) WHERE status = 'ACTIVE'`), removing the global `uq_user_single_active_group` constraint.
  - Execute safe, non-destructive data migration of existing `Group`, `GroupMembership`, and `WorkspaceGroup` records (including multi-workspace group cloning and orphan quarantine).
  - Enforce Results lifecycle (`Draft → Under Review → Approved → Published / Corrected`), audit trail completeness, transactions, optimistic locking, and pagination (`limit`/`offset`).
- **Dependencies:** Stage 2 + Stage 0.5 outstanding policy confirmations.
- **Affected Modules:** `models/workspace.py`, `models/group.py`, `models/review.py`, `alembic/versions/`, `services/results_service.py`, `core/permissions.py`.
- **Testing Requirements:** Migration dry-run + post-migration integrity checks, multi-workspace different-group tests, concurrency tests, pagination tests.
- **Acceptance Criteria:** Students can belong to different groups in different workspaces; zero orphaned/cross-workspace group memberships; zero unbounded list queries.
- **Risks:** Legacy multi-workspace group splitting during migration (mitigated by pre-migration diagnostic + `pg_dump` snapshot).
- **Completion Evidence:** Alembic migration verified + Stage 3 integration suite passing.

## Stage 4 — Performance Baseline and Measurement-Driven Optimization
- **Objectives:** Run Scenario A/B/C load tests (`locust`/`k6`), tune `session.py` connection pooling, and add targeted indexes (`pg_trgm` if needed by measurement).
- **Dependencies:** Stage 3.

## Stage 5 — Background Processing and Object Storage
- **Objectives:** Migrate notice image uploads (`storage_service.py`) to S3-compatible object storage and add a worker process to drain `OutboxEvent` and run `sync_github_link_commits` asynchronously.
- **Dependencies:** Stage 4.

## Stage 6 — Frontend Optimization
- **Objectives:** Optimize bundle chunks, route/tab prefetching, and add Playwright E2E smoke tests in Light & Dark modes.
- **Dependencies:** Stage 3.

## Stage 7 — Production Delivery, Rollback, Feature Flags & Runbooks
- **Objectives:** Production rollout discipline, feature-flag controls (`BUILDING_MODE` / rollouts), rollback procedures, and operational runbooks.
- **Dependencies:** Stages 1–6.

## Stage 8 — Horizontal Scaling and Disaster Recovery
- **Objectives:** Swap `InMemoryCache` (`cache.py`) to Redis for multi-replica cache coherency, multi-instance load balancing, and DR failover drills (only when justified by traffic).
- **Dependencies:** Stage 5 & Stage 7.
