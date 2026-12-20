# NexaVault — CI Pipeline

**Workflow Files:**
- `.github/workflows/ci.yml`
- `.github/workflows/nightly-backup.yml`

---

## 1. Triggers & Permissions

- **Triggers:** `push` to `main` and `feature/**`, plus `pull_request` targeting `main`.
- **Permissions:** Least-privilege `contents: read`.
- **Concurrency:** `ci-${{ github.ref }}` with `cancel-in-progress: true`.

---

## 2. Jobs

### `backend` (Backend Tests & Migrations)
- **Service Container:** `postgres:16-alpine` (`POSTGRES_DB=nexavault_test`) with `pg_isready` healthcheck.
- **Python:** `3.12` with `pip` cache keyed on `backend/requirements.txt`.
- **Checks Executed:**
  1. `ruff check --select E9,F63,F7,F82 app/` (syntax, undefined names, critical static checks).
  2. `alembic upgrade head && alembic current` (migration consistency on fresh PostgreSQL).
  3. `pytest -q` (`ENVIRONMENT=test`, `BUILDING_MODE=false`).

### `frontend` (Frontend Tests & Production Build)
- **Node.js:** `20` with `npm` cache keyed on `frontend/package-lock.json`.
- **Checks Executed:**
  1. `npm ci`
  2. `npm test` (`vitest run`)
  3. `npm run build` (`vite build`)

### `dependency-security` (Vulnerability Scanning)
- **Python:** `pip-audit -r backend/requirements.txt` (fails build on known CVEs).
- **Node.js:** `npm audit --audit-level=high` in `frontend/` (fails build on `high` or `critical` vulnerabilities).
