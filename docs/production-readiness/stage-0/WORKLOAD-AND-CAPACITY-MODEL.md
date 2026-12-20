# NexaVault — Stage 0: Workload and Capacity Model

**Assessment Date:** 2026-12-20 (Revised for Workspace-Centric Architecture)  
**Note on Data Availability:** No production telemetry, APM logs, or historical request-rate metrics exist in the repository. All traffic figures below are **clearly labelled workload assumptions** based on single-institution, workspace-centric usage, not measured production facts.

---

## 1. Workload Assumptions (Unmeasured — For Capacity Planning)

- **Institutional Scope (Assumption):** Single institution with ~1,000–3,000 active students, ~50–150 staff/faculty, ~5–10 platform administrators, ~200–600 active project groups, and ~20–60 active workspaces per term.
- **Boundary Pattern:** Every major query and mutation is scoped by `workspace_id` (`User → Workspace Membership → Workspace → Groups / Projects / Submissions / Evaluations / Results`, finalized in `ADR-003`).
- **Traffic Pattern:** Strongly **bursty around workspace evaluation deadlines** (10–30 minutes before `ReviewRound.due_date`, during live grading labs, and immediately after `publish_round_results`).

---

## 2. Operation Classification

### Read-Heavy Operations
| Operation | Endpoint(s) | Current Mitigation | Bottleneck / Risk |
|---|---|---|---|
| Student & Staff Workspace Dashboards | `GET /workspaces/`, `/workspaces/dashboard/deadlines`, `/workspaces/dashboard/notices` | `InMemoryCache` (`cache.py`) | Cache is per-process only; cold-starts/multi-worker misses hit DB. |
| Workspace & Project Browsing | `GET /workspaces/{id}`, `/workspaces/{id}/groups`, `/workspaces/{id}/projects` | `joinedload` + `InMemoryCache` | Unbounded list queries on large workspaces without pagination. |
| Group-wise Results Retrieval | `GET /results/workspace/{id}`, `GET /results/workspace/{id}/rounds/{r_id}/groups`, `GET /results/me/group-results` | Batched `in_` queries + `joinedload` (`results_service.py`) | Large workspaces (500+ students) build full JSON payloads in one request. |
| GitHub Contribution Analytics | `GET /projects/{id}/github/analytics` | `InMemoryCache` + persisted `GithubCommit` rows | First-load / cache-miss triggers synchronous `sync_github_link_commits`. |
| Smart Search | `GET /search/?q=...` | `.limit(50)` per entity | `ILIKE '%term%'` cannot use standard B-tree indexes (seq scan on large tables). |

### Write-Heavy & Concurrent Hotspot Operations
| Operation | Endpoint(s) | Hotspot Risk |
|---|---|---|
| Submission Uploads (Deadline Spike) | `POST /submissions/...` | Concurrent `SubmissionVersion` creation & roster snapshots right before `due_date`. |
| Bulk Marks Entry & Autosave | `PUT /results/workspace/{id}/rounds/{r_id}/marks` | Rapid 1.4s debounced autosave requests from multiple faculty grading in the same workspace; row-level lock contention on `result_entries` / `component_scores`. |
| Results Publication | `POST /results/workspace/{id}/rounds/{r_id}/publish` | Transactional update of all `ResultEntry` rows + workspace cache invalidation (`invalidate_results()`, `invalidate_workspace()`). |
| Notice Image Uploads | `POST /workspaces/{id}/notices` | CPU-bound Pillow WebP resizing + local disk write (`storage_service.py`). |

### Long-Running / External API Operations (Candidates for Background Jobs)
1. **GitHub Commit Sync (`POST /projects/{id}/github/analytics/refresh`):** Up to `GITHUB_SYNC_MAX_PAGES=200` paginated HTTP calls to `api.github.com` synchronously in the request thread.
2. **CSV Export & Import (`export-csv`, `import-csv`):** Synchronous in-memory streaming/parsing; fine for <2,000 rows, but large workspace exports should stream or run asynchronously.
3. **Outbox Event Delivery (`OutboxEvent`):** Model exists (`models/outbox.py`), currently has no worker draining it.

---

## 3. Database Connection & Pool Capacity (Verified)

In `backend/app/db/session.py`:
- PostgreSQL pool: `pool_size=5`, `max_overflow=5` (max **10 concurrent DB connections per Uvicorn worker**), `pool_timeout=30s`, `pool_recycle=300s`, `pool_pre_ping=True`, `prepare_threshold=None` (PgBouncer/Neon compatible).
- **Risk:** Scaling Uvicorn to 4 workers without tuning `pool_size` uses up to 40 connections; on Neon/managed Postgres tiers, connection limits can be exhausted if `max_overflow` isn't coordinated with PgBouncer.

---

## 4. Recommended Baseline Load-Testing Model (Stage 4)

Without inventing arbitrary concurrent-user targets, Stage 4 should benchmark **three workspace-centric scenarios** against a local/staging PostgreSQL instance (using `locust` or `k6`):

1. **Scenario A — Steady-State Workspace Browsing:**
   - Mix: 70% `GET /workspaces/`, `GET /projects/`, `GET /results/me/group-results`; 20% `GET /search/`; 10% `POST /projects/{id}/updates`.
   - Measure: p50/p95/p99 latency, DB connection pool wait time, `InMemoryCache` hit rate.
2. **Scenario B — Workspace Grading & Publication Burst:**
   - Mix: Concurrent `PUT /results/workspace/{id}/rounds/{r_id}/marks` (autosave bursts) + `GET .../groups` + `POST .../publish`.
   - Measure: Lock contention, transaction duration, `4xx/5xx` error rate.
3. **Scenario C — Deadline Submission & Analytics Spike:**
   - Mix: Concurrent `POST /submissions/` + `GET /projects/{id}/github/analytics` + `GET /admin/reports`.
   - Measure: Worker saturation when GitHub sync runs concurrently with student submissions.
