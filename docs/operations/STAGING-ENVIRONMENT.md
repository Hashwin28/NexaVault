# NexaVault — Staging Environment

**Configuration Files:**
- `docker-compose.staging.yml`
- `.env.staging.example`

---

## 1. Environment Isolation

Staging is strictly separated from both local development and production:
- **Database:** Separate `nexavault_staging` PostgreSQL 16 database (`db_staging` on port `5433`, separate `postgres_staging_data` volume).
- **Secrets:** Mandatory separate `STAGING_JWT_SECRET` (>= 32 chars, enforced by `Settings.model_post_init` when `ENVIRONMENT=staging`).
- **Observability:** `ENVIRONMENT=staging`, `RELEASE_VERSION=staging`, separate `STAGING_SENTRY_DSN`.
- **CORS & API URL:** `STAGING_CORS_ORIGINS` and `VITE_API_BASE_URL` configured independently from production.

---

## 2. Running Staging Locally via Docker Compose

```bash
cp .env.staging.example .env.staging
# Edit .env.staging with unique staging passwords, JWT_SECRET, and optional Sentry DSN
docker compose -f docker-compose.staging.yml --env-file .env.staging up -d --build
```

- Staging Backend: `http://localhost:8001` (`GET /health/live`, `GET /health/ready`)
- Staging Frontend: `http://localhost:3001`
- Migrations: `backend/entrypoint.sh` automatically runs `alembic upgrade head` on container startup before launching `uvicorn`.

---

## 3. Cloud Staging Setup (Manual Configuration Required)

Because live cloud staging credentials (Render/Vercel) are not present in the repository:
1. Create a separate **Render** Web Service (`ENVIRONMENT=staging`, `BUILDING_MODE=false`, separate staging PostgreSQL DB, unique `JWT_SECRET`, `STAGING_SENTRY_DSN`, health check path `/health/ready`).
2. Create a separate **Vercel** preview/staging project or branch environment pointing `VITE_API_BASE_URL` (or `vercel.json` rewrite) to the staging Render backend.
3. Verify `/health/live` (`200`) and `/health/ready` (`200`) after deployment.
