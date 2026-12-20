# NexaVault — Stage 0: Production Readiness Matrix

**Assessment Date:** 2026-12-20 (Revised for Workspace-Centric Architecture)  
**Classification Legend:** `Implemented and verified` | `Implemented but untested` | `Partially implemented` | `Missing` | `Not currently necessary`

| Area | Status | Evidence (File Paths) | Risk | Priority | Target Stage |
|---|---|---|---|---|---|
| **Authentication** | **Partially implemented** | `backend/app/api/v1/endpoints/auth.py`, `core/security.py`, `models/user.py` (bcrypt + 24h HS256 JWT work; `RefreshToken`/`EmailToken` unused; no logout revocation) | High | P1 | Stage 2 |
| **Authorization** | **Partially implemented** | `backend/app/core/permissions.py`, `api/deps.py` (workspace-level checks implemented for Staff/Students; `can_access_project` lacks `WorkspaceGroup` re-check; Admin endpoints still gate on `department`) | Medium | P1 | Stage 2 |
| **Workspace Membership Model** | **Partially implemented** | `backend/app/models/workspace.py`, `models/group.py`, `ADR-003` (Staff multi-workspace via `WorkspaceStaff`; Students coupled to single global `Group` via `uq_user_single_active_group` — Stage 3 redesign approved) | Medium | P2 | Stage 3 |
| **Validation** | **Partially implemented** | `backend/app/schemas/*.py`, `services/results_service.py`, `services/storage_service.py` (Pydantic schemas + Pillow image checks; CSV formula escaping unverified) | Medium | P1 | Stage 2 |
| **Database** | **Partially implemented** | `backend/app/db/session.py`, `models/*.py` (FKs, unique constraints, indexes, PgBouncer pooling; some unbounded list queries, no pagination on all endpoints) | Medium | P1 | Stage 3 / 4 |
| **Error handling** | **Partially implemented** | `backend/app/api/v1/endpoints/*.py` (HTTPException used consistently; no global unhandled-exception JSON sanitizer or correlation ID) | Medium | P1 | Stage 1 |
| **Logging** | **Missing** | Only `backend/app/core/cache.py` uses `logging.getLogger`; no structured JSON request/error logging middleware | High | P1 | Stage 1 |
| **Monitoring** | **Missing** | No Sentry, OpenTelemetry, or Prometheus `/metrics` endpoint | High | P1 | Stage 1 / 7 |
| **Rate limiting** | **Missing** | `slowapi>=0.1.10` in `backend/requirements.txt`, not wired in `main.py` or `auth.py` | High | P1 | Stage 2 |
| **Caching** | **Implemented and verified** | `backend/app/core/cache.py` (`InMemoryCache` LRU + tag invalidation + stampede locks; single-process only) | Medium | P2 | Stage 4 / 8 |
| **Idempotency** | **Partially implemented** | `publish_round_results` (`results.py`) & webhook `X-GitHub-Delivery` (`github_analytics.py`) are idempotent; general POST endpoints lack idempotency keys | Low | P3 | Stage 3 |
| **Background jobs** | **Partially implemented** | `backend/app/models/outbox.py` exists (`i9j0k1l2m3n4`); no worker process in `docker-compose.yml` or `entrypoint.sh` | Medium | P2 | Stage 5 |
| **File storage** | **Partially implemented** | `backend/app/services/storage_service.py` writes to local `UPLOAD_DIR/notices` (ephemeral on Render/Docker without persistent volume) | Medium | P2 | Stage 5 |
| **Migrations** | **Implemented and verified** | `backend/alembic/versions/` (`18` migrations up to `p6q7r8s9t0u1`, verified with `alembic upgrade head` & `alembic current`) | Low | P3 | Stage 3 |
| **Backups** | **Missing** | `docker-compose.yml` uses `postgres_data` volume only; no automated `pg_dump`/PITR backup or restore runbook in repo | High | P1 | Stage 7 |
| **Testing** | **Partially implemented** | `backend/tests/` (`197 passed, 3 failed, 1 error`), `frontend/src/**/__tests__/` (`10` files, `38/38` pass) | Medium | P1 | Stage 1 / 3 |
| **CI/CD** | **Missing** | No `.github/workflows/` directory; tests & builds are manual | High | P1 | Stage 1 |
| **Health checks** | **Implemented and verified** | `backend/app/main.py` (`GET /`, `GET /health`, `GET /api/v1/health` with throttled DB check) | Low | P2 | Stage 1 |
| **Deployment** | **Partially implemented** | `vercel.json`, `docker-compose.yml`, `backend/Dockerfile`, `frontend/Dockerfile` (no formal staging environment separation) | Medium | P2 | Stage 7 |
| **Scalability** | **Partially implemented** | Stateless JWT auth, but `InMemoryCache` and local `UPLOAD_DIR` bind state to a single backend instance | Medium | P2 | Stage 8 |
| **Multi-Institution / Dept Tenancy** | **Not currently necessary** | Single-institution, workspace-centric scope confirmed; do not add institution/department tables | — | — | Out of Scope |
