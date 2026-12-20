# NexaVault — Stage 0: Executive Summary

**Assessment Date:** 2026-12-20 (Revised for Workspace-Centric Architecture)  
**Scope:** Pre-production readiness and scalability assessment across architecture, security, workspace-centric isolation, workload, database integrity, infrastructure, and test health.

---

## 1. Overall Production Readiness Assessment

NexaVault is a **single-institution modular monolith** (FastAPI + SQLAlchemy + PostgreSQL + React/Vite) centered around **Workspaces** as its primary organizational, collaboration, and data-access boundary (`User → Workspace Membership → Workspace → Groups / Projects / Submissions / Evaluations / Results`).

Core domain workflows—including workspace governance, group isolation, submission versioning, GitHub contribution analytics, audit logging, and the group-wise Results lifecycle (`Draft → Under Review → Approved → Published / Corrected`)—are functional. However, NexaVault is **not yet production-ready** due to critical operational and security gaps:
- **Zero rate limiting** on authentication and search endpoints (`slowapi` is installed in `requirements.txt` but unused).
- **No structured logging, error tracking, or monitoring** (no request correlation IDs, JSON logs, Sentry, or metrics).
- **No CI/CD pipeline** (`.github/workflows/` absent) and **no documented/automated PostgreSQL backup & restore drill**.
- **Stateless 24-hour JWTs in `localStorage`** without refresh rotation or server-side logout revocation (`RefreshToken` table exists but is unused).
- **Single-node state coupling** via `InMemoryCache` and local filesystem notice image storage (`UPLOAD_DIR`).

---

## 2. Architectural Strengths

1. **Workspace-Scoped Domain & Cache Boundaries (`permissions.py`, `cache.py`):** Staff (`WorkspaceStaff` / `owner_id`) and student (`WorkspaceGroup`) access checks, project/submission relationships, and cache invalidation tags (`workspace:{id}`) already center on `workspace_id`.
2. **Database Integrity & Migration Discipline (`backend/alembic/versions/`):** 18 sequential Alembic migrations (`p6q7r8s9t0u1` at head), proper foreign keys, unique constraints, and PgBouncer-compatible pooling (`session.py`).
3. **Results Lifecycle & Auditability (`results_service.py`, `audit_service.py`):** Enforces DB-level `Group.id ASC` and `Roll Number ASC` ordering, Individual vs. Group-Shared assessment components, `Approved` ≠ `Published` separation, and immutable `ResultCorrection` history.
4. **Stampede-Protected Caching (`cache.py`):** Clean `InMemoryCache` abstraction with tag/prefix invalidation and key locks, ready for future Redis replacement without rewriting call sites.

---

## 3. Most Critical Risks & Major Missing Capabilities

1. **Brute-Force & API Abuse (High):** No rate limiting on `/api/v1/auth/login`, `/register`, or `/search`.
2. **Long-Lived Unrevocable Tokens (High):** 24-hour JWTs in `localStorage` cannot be invalidated on logout or compromise.
3. **Observability Blind Spot (High):** No structured logging, error tracking, or automated alerting.
4. **Missing Backups & CI/CD (High):** No automated `pg_dump`/PITR verification and no automated PR test/security gates.
5. **Workspace Authorization & Membership Gaps (Medium):**
   - `is_admin_for_workspace` (`permissions.py`) still gates platform administrators on `department` string matching rather than platform-level authority.
   - `can_access_project` for students checks `GroupMembership` without re-verifying active `WorkspaceGroup` enrollment.
   - `uq_user_single_active_group` (`GroupMembership`) limits students to one global group across all workspaces.
6. **Ephemeral Uploads & Blocking GitHub Sync (Medium):** Notice images on local disk and synchronous up-to-200-page GitHub API calls inside web request threads.

---

## 4. Architecture & Scope Decision (Finalized in Stage 0.5)

- **Single-Institution, Workspace-Centric Model:** Confirmed. Multi-institution SaaS and department-driven organization are **out of scope**. Do **not** introduce `departments` tables, `institution_id`, or multi-tenant identifiers.
- **Workspace-Scoped Group Membership (`ADR-003` Approved):** Students must be able to belong to different groups in different workspaces. `Workspace Membership` and `Group Membership` will be separated in **Stage 3**, retiring `uq_user_single_active_group` (see `docs/architecture/ADR-003-WORKSPACE-SCOPED-GROUP-MEMBERSHIP.md` and `STAGE-0.5-IMPLEMENTATION-READINESS.md`).

---

## 5. Workload Assumptions & Verification Baseline

- **Workload Assumptions (Unmeasured):** Single institution with ~1,000–3,000 students, ~50–150 staff, ~200–600 groups, ~20–60 workspaces; bursty traffic around `ReviewRound.due_date` and `publish_round_results`.
- **Verified Checks Executed in Stage 0:**
  - **Backend `pytest -q`:** `197 passed, 3 failed, 1 error` in `145.02s` (3 legacy failures in `test_staff_domain.py`, `test_complete_application_e2e.py`, `test_results_section.py`; 1 setup error in `test_student_domain.py`; Results module tests `5/5` passed).
  - **Frontend `vitest run`:** `10` test files, `38/38 passed`.
  - **Frontend `vite build`:** Succeeded cleanly in `9.37s`.
  - **Alembic:** `alembic current` and `alembic heads` both verified at `p6q7r8s9t0u1 (head)`.

---

## 6. Immediate Priorities & Recommended Sequence

1. **Stage 1 (Operational Foundation):** Structured JSON logging, global error handler, `.github/workflows/ci.yml`, fix the 4 failing/erroring legacy backend tests, and add HTTP security headers.
2. **Stage 2 (Security & Workspace-Level Authorization):** Audit/enforce explicit workspace-level permissions on all routes, align admin authority away from legacy department-gating, wire `slowapi` rate limiting, implement short-lived access + `HttpOnly` refresh token revocation, and sanitize CSV exports.
3. **Stage 3 (Data Integrity & Workspace Membership):** Resolve per-workspace vs. global student group membership, paginate unbounded list endpoints, and add optimistic concurrency guards on marks/reviews.
4. **Stages 4–8:** Load-test baselines → Object storage & background worker for GitHub/Outbox → Frontend E2E & bundle optimization → Staging/Prod separation & backups → Redis cache swap for horizontal scaling.
