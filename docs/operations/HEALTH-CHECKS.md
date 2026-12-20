# NexaVault — Health & Readiness Checks

**Implementation:** `backend/app/main.py`, `docker-compose.yml`, `docker-compose.staging.yml`

---

## 1. Endpoints

| Endpoint | Purpose | Dependency Checks | Success | Failure |
|---|---|---|---|---|
| `GET /health/live` (and `/api/v1/health/live`) | **Liveness Probe** — verifies FastAPI process responsiveness | None (does **not** touch PostgreSQL) | `200 {"status":"alive","environment":"..."}` | Process unreachable |
| `GET /health/ready` (and `/api/v1/health/ready`) | **Readiness Probe** — verifies service can handle traffic | PostgreSQL `SELECT 1` + `UPLOAD_DIR` directory check | `200 {"status":"ready","database":"ok","storage":"ok"}` | `503 {"status":"not_ready","database":"...","storage":"..."}` |
| `GET /health` (and `/api/v1/health`) | Legacy platform health / throttled Neon wake endpoint | Optional (`?wake_db=true` throttled to 1/60s) | `200` | `200` (`database: "waking"`) |

---

## 2. Security & Operations Notes

- Readiness failures never expose database URLs, credentials, or raw exception tracebacks.
- All health endpoints are listed in `BuildingModeMiddleware.ALLOWED_PATHS`.
- `docker-compose.yml` and `docker-compose.staging.yml` configure the backend container `healthcheck` against `http://localhost:8000/health/ready`.
