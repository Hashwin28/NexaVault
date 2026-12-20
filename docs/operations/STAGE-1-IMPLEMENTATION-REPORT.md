# NexaVault — Stage 1: Implementation Report

**Completion Date:** 2026-12-20  
**Scope:** Operational Foundation (Clean Test Baseline, CI/CD, Structured JSON Logging, `X-Request-ID`, Sentry, Health/Readiness, PostgreSQL Backup & Restore, Staging Config, Operational Docs).

---

## 1. Verification Results

| Check | Before Stage 1 | After Stage 1 |
|---|---|---|
| **Backend `pytest -q`** | `197 passed, 3 failed, 1 error` | **`205 passed, 0 failed, 0 errors`** (`124.80s`) |
| **Frontend `npm test`** | `10` files, `38/38 passed` | **`10` files, `38/38 passed`** |
| **Frontend `npm run build`** | `vite build` succeeded | **`vite build` succeeded** (`8.98s`) |
| **Alembic Migrations** | `p6q7r8s9t0u1 (head)` | **`p6q7r8s9t0u1 (head)`** |
| **Frontend `npm audit`** | Not run | **`3 vulnerabilities` (`2 moderate`, `1 critical` in devDep `vite <=6.4.5`)** |
| **PostgreSQL Restore Test** | Not run | **Passed** (`839,933 bytes`, `414` TOC lines, `0` orphan results) |

---

## 2. Root Causes Fixed in Phase 1
1. `backend/test_staff_domain.py` & `backend/tests/test_complete_application_e2e.py`: V2 resubmission payloads omitted `changelog` and `readiness_checklist` fields (`addressed_feedback`, `links_accessible`, `commit_up_to_date`, `changes_summarized`) required by `submissions.py`.
2. `backend/tests/test_results_section.py`: `round1` (`max_score=40`) and `round2` (`max_score=60`) defaulted to `weight=20.0`, causing weighted percentage (`95.82%`) to differ from raw (`96.0%`). Explicit `weight=40.0` and `weight=60.0` aligned the fixture.
3. `backend/test_student_domain.py`: Removed destructive `Base.metadata.drop_all(bind=engine)` (blocked by `result_entry_revisions` and SQL views), added `uid` isolation, added required 300+ word `abstract` to project creation, and accepted `403`/`404` on unauthorized project update/comment checks.

---

## 3. Remaining Issues & Manual Configuration Requirements
1. **`npm audit` Critical Alert on `vite <=6.4.5`:** Dev-dependency `vite` has a known advisory; upgrade via `npm audit fix` (or bump `vite`) before enforcing strict CI merge gates on `dependency-security`.
2. **Cloud Staging & Sentry DSN:** `STAGING_SENTRY_DSN` and cloud Render/Vercel staging services require manual dashboard provisioning and secret configuration.
3. **Off-Host Backup Storage:** `backup_postgres.sh` writes to `BACKUP_DIR`; production deployments should sync `BACKUP_DIR` to S3/R2 or use managed PostgreSQL PITR snapshots.
4. **GitHub Actions Execution:** `.github/workflows/ci.yml` and `nightly-backup.yml` are ready locally and will execute on GitHub once pushed.
