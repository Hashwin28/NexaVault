# NexaVault — Stage 0: System & Architecture Audit

**Assessment Date:** 2026-12-20 (Revised for Workspace-Centric Architecture)  
**Repository:** NexaVault (Single-Institution Modular Monolith — FastAPI + React/Vite + PostgreSQL)  
**Scope:** Evidence-based inspection of existing codebase, workspace-centric architecture, data model, integrations, and operational posture.

---

## 1. Technology Stack (Verified)

| Layer | Technology | Evidence / File Path |
|---|---|---|
| Frontend UI | React 18.3.1, Vite 6.0.7, Tailwind CSS 3.4.17, Lucide React | `frontend/package.json` |
| Frontend Testing | Vitest 4.1.12, `@testing-library/react` 16.3.3, `jsdom` | `frontend/package.json`, `frontend/vite.config.js` |
| Backend API | FastAPI >= 0.110.0, Uvicorn >= 0.28.0, Pydantic >= 2.0.0 | `backend/requirements.txt`, `backend/app/main.py` |
| ORM & Migrations | SQLAlchemy >= 2.0.0, Alembic >= 1.13.0 | `backend/requirements.txt`, `backend/alembic/` |
| Database | PostgreSQL 16 (Docker `postgres:16-alpine`; Neon/PgBouncer compatible) | `docker-compose.yml`, `backend/app/db/session.py` |
| Auth & Crypto | PyJWT >= 2.8.0 (HS256), `bcrypt` >= 4.1.2, `passlib` | `backend/app/core/security.py`, `backend/requirements.txt` |
| Image Processing | Pillow >= 10.0.0 (WebP conversion, EXIF stripping, thumbnails) | `backend/app/services/storage_service.py` |
| Rate Limiting (Pkg) | `slowapi >= 0.1.10` listed in `requirements.txt`, **unused in code** | `backend/requirements.txt` |
| Deployment | Vercel (Frontend + `/api/v1/*` rewrite), Render (Backend), Docker Compose + Nginx | `vercel.json`, `docker-compose.yml`, `frontend/nginx.conf` |

---

## 2. Existing Architecture & Workspace-Centric Module Boundaries

NexaVault is a **single-institution modular monolith** organized around **Workspaces** as the primary collaboration and data-access boundary:

### Backend (`backend/app/`)
- **Entrypoint & Middleware (`backend/app/main.py`):**
  - Registers `NoCacheMiddleware`, `GZipMiddleware`, `BuildingModeMiddleware`, and `CORSMiddleware`.
  - Mounts `api_router` under `/api/v1` (`backend/app/api/v1/router.py`).
- **API Endpoints (`backend/app/api/v1/endpoints/`):**
  - `auth.py`, `workspaces.py`, `groups.py`, `projects.py`, `submissions.py`, `reviews.py`, `results.py`, `audit.py`, `search.py`, `admin.py`, `github_analytics.py`.
- **Services (`backend/app/services/`):**
  - `audit_service.py`: Transactional audit logging (`log_audit`).
  - `github_analytics_service.py`: Workspace/project-scoped GitHub REST API sync and HMAC webhook processing.
  - `project_service.py`: Project domain helpers.
  - `results_service.py`: Workspace-scoped staff overview, group-wise results (`Group.id ASC`, `Roll Number ASC`), assessment components, bulk marks, CSV import, lifecycle transitions, and student portal queries.
  - `storage_service.py`: Local filesystem image validation/compression (`UPLOAD_DIR/notices`).
- **Core Infrastructure (`backend/app/core/`):**
  - `config.py`, `security.py`, `permissions.py` (workspace, group, project, review, and legacy department-scoped admin checks), `cache.py` (`InMemoryCache`).

### Frontend (`frontend/src/`)
- **State & Routing (`App.jsx`, `context/AuthContext.jsx`, `context/ThemeContext.jsx`):**
  - Client-side role routing (`student`, `staff`/`teacher`, `administrator`) with `React.lazy` code splitting and `isBuildingMode()` gate (`config/appMode.js`).
- **Role Portals (`pages/`):** `Student/`, `Staff/`, `Admin/` views centered around workspace selection and workspace-scoped workflows.

---

## 3. Evaluation Against Modular Monolith / DDD / Hexagonal / CQRS Direction

| Principle | Assessment | Evidence |
|---|---|---|
| **Workspace-Centric Modular Monolith** | **Partially Implemented.** Endpoints and caches (`key_ws_*`, `invalidate_workspace`) are structured around `workspace_id`, and `results_service.py` / `github_analytics_service.py` isolate domain logic cleanly. | `backend/app/core/cache.py`, `backend/app/services/` |
| **Student Workspace Membership Model** | **Indirect Coupling.** Students join workspaces via a single global `Group` (`uq_user_single_active_group`) rather than direct per-workspace membership, limiting per-workspace team flexibility. | `backend/app/models/group.py`, `workspace.py` |
| **Business Logic vs. Infrastructure** | **Mixed.** Older endpoints (`auth.py`, `workspaces.py`, `submissions.py`, `search.py`, `admin.py`) embed SQLAlchemy queries directly in route handlers. | `backend/app/api/v1/endpoints/search.py`, `auth.py` |
| **Selective CQRS** | **Partially Applied.** Read projections (`build_workspace_results`, `get_staff_results_overview`, `get_project_github_analytics`) are separated from write mutations. | `backend/app/services/results_service.py` |

---

## 4. Architectural Weaknesses & Technical Debt

1. **Global Single-Group Constraint (`uq_user_single_active_group`):** Prevents a student from joining different groups in different workspaces (`backend/app/models/group.py`). *Resolved architecturally in Stage 0.5 (`ADR-003`), scheduled for Stage 3 implementation.*
2. **Legacy Department-Gated Admin Authorization:** `is_admin_for_workspace` (`permissions.py`) and `admin.py` ("Department Health") still rely on `department` string matching rather than platform-level / workspace-centric admin authority.
3. **In-Process Memory Cache (`InMemoryCache`):** Single-process only (`backend/app/core/cache.py`); breaks coherency across multiple Uvicorn workers.
4. **Local Filesystem Uploads (`UPLOAD_DIR`):** Notice images on container disk (`storage_service.py`) are ephemeral on PaaS hosts.
5. **Outbox Without Worker (`OutboxEvent`):** `backend/app/models/outbox.py` exists with no background worker draining it.
6. **Unused Auth Tables (`RefreshToken`, `EmailToken`):** 24-hour stateless JWTs in `localStorage` have no refresh rotation or logout revocation.
7. **Unused Rate Limiting & Missing Observability:** `slowapi` is unused; no structured JSON logging, correlation IDs, or metrics.
8. **Legacy Pre-existing Test Drift:** 3 backend tests fail and 1 errors in full `pytest` run (`test_staff_domain.py`, `test_complete_application_e2e.py`, `test_results_section.py`, `test_student_domain.py`).
