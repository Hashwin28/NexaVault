# ADR-004: Results State Machine, Append-Only Audit Trail & Data Integrity Foundation

**Status:** Approved & Implemented (Stage 4)  
**Date:** 2026-12-21  
**Builds On:** [ADR-003](ADR-003-WORKSPACE-SCOPED-GROUP-MEMBERSHIP.md) (Workspace-Scoped Group Membership), `ADR-REVISION-2.0.md`  
**Scope:** Single-institution modular monolith (`Workspaces` remain the sole organizational and data-access boundary).

---

## 1. Context

Stages 1–3 established operational observability, security/RBAC hardening, and workspace-scoped group memberships (`workspace_memberships`, `groups.workspace_id`, composite FKs, and partial unique active membership). However, inspection of the academic evaluation pipeline revealed integrity gaps:

1. **Conflated & loosely enforced results lifecycle:** `publish_round_results`, `publish_all_workspace_results`, and legacy `release_results` could publish directly from `DRAFT` without review or approval; `save_round_marks` and `evaluate_submission` permitted silent overwrites in non-`DRAFT` states; `SUBMIT_REVIEW` did not require `DRAFT`.
2. **Missing row-level evaluation model:** Row states mixed round-level labels (`APPROVED`, `PUBLISHED`, `CORRECTED`) with student-level states (`MISSING`, `DRAFT`). Absence, flagging, and withholding were unrepresented.
3. **Float arithmetic & hard deletes:** `results_service.py` computed totals in Python `float` and hard-deleted `ComponentScore` rows when cleared and `AssessmentComponent` rows when removed.
4. **No optimistic locking or atomic publication snapshot:** Concurrent edits could overwrite each other silently; concurrent publishes lacked row locks, confirmation flags, idempotency keys, and an immutable publication snapshot.
5. **Audit trail gaps:** `audit_logs.request_id` was never populated from `request_id_ctx`, there was no dedicated `mark_change_history` table, and database-level immutability (`UPDATE`/`DELETE`/`TRUNCATE` protection) was absent on `audit_logs` and `result_corrections`.
6. **Legacy drift in `nexavault_db`:** Pre-flight inspection found 748 `DRAFT` rounds whose entries were all `is_released = true`, 11 ambiguous rounds with mixed released/unreleased entries, and 9 `result_entries` referencing students missing a `workspace_memberships` row.

---

## 2. Decision

### 2.1 Two Strictly Separate State Models

#### A. Round Status (`review_rounds.result_status`)
Canonical uppercase values backed by `CHECK (result_status IN ('DRAFT', 'UNDER_REVIEW', 'APPROVED', 'PUBLISHED', 'CORRECTED'))`:

| From Status | Action | To Status | Mandatory Preconditions |
|---|---|---|---|
| `DRAFT` | `SUBMIT_REVIEW` | `UNDER_REVIEW` | At least one active student enrolled; every active student is `entered` (complete exact marks for all active components or round score) or `absent` with non-empty `absent_reason`. Returns structured `blocking_reasons` on failure. |
| `UNDER_REVIEW` | `RETURN_REVISION` | `DRAFT` | Non-empty comment (`notes`) mandatory. Clears approval metadata. |
| `UNDER_REVIEW` | `APPROVE` | `APPROVED` | If `workspace.require_separate_approver = true` (default `false`), approver must differ from `last_edited_by_id`. Never auto-publishes. |
| `APPROVED` | `REVOKE_APPROVAL` (alias `RETURN_REVISION`) | `DRAFT` | Non-empty reason (`notes`) mandatory. Clears approval metadata. |
| `APPROVED` | `PUBLISH` | `PUBLISHED` | Explicit `confirm: true` flag required; single transaction with `SELECT ... FOR UPDATE` on `review_rounds`; idempotent via `Idempotency-Key` and `UNIQUE(round_id)` snapshot constraint; creates immutable `result_publication_snapshots` row. |
| `PUBLISHED` | `CORRECT` | `CORRECTED` | Triggered only by the correction workflow with mandatory reason, old/new exact `Decimal` values, actor, and timestamp. |
| `CORRECTED` | `CORRECT` | `CORRECTED` | Subsequent corrections append new `result_corrections` and `mark_change_history` rows; history is never overwritten. |

All other transitions are rejected with HTTP `409 Conflict` and machine-readable `error_code = "INVALID_ROUND_TRANSITION"`. Direct `result_status` assignment is blocked both in the ORM (`@validates` + transaction-local context guard) and in PostgreSQL (`BEFORE UPDATE` trigger `trg_guard_review_round_status`).

**Out of scope / known limitation:** Unpublish / rollback from `PUBLISHED` or `CORRECTED` to `DRAFT` is intentionally forbidden. Corrections must be used for post-publication adjustments.

#### B. Row Status (`result_entries.row_status`)
Canonical lowercase values backed by `CHECK (row_status IN ('not_started', 'missing', 'entered', 'absent'))`:
- `not_started`: no marks entered (or soft-cleared).
- `missing`: partial/incomplete component marks or explicitly marked missing.
- `entered`: complete valid exact numeric marks saved (`0.00` is distinct from `NULL`).
- `absent`: student absent with mandatory non-empty `absent_reason` (`CHECK`).

Independent attributes (never folded into `row_status`):
- `is_flagged` + `flagged_reason` (mandatory when `is_flagged = true`).
- `is_withheld` + `withheld_reason` (mandatory when `is_withheld = true`).

`Error` is never persisted. Out-of-range values are rejected before write and by PostgreSQL triggers/constraints. Round-level values (`PUBLISHED`, `APPROVED`, etc.) are never stored in `row_status`. Student response schemas never expose `row_status` internals (`not_started`/`missing`/`flagged`/`withheld`), graded/missing counts, flags, withheld reasons, audit records, or peer private details.

### 2.2 Marks Rules, Exact Numerics & Concurrency
- All scores, component maxima, round maxima, weights, and server totals use `NUMERIC` in PostgreSQL and `Decimal` in Python (never `float`).
- `NULL` (empty/unentered) is strictly distinct from `0.00`.
- When assessment components exist, totals are strictly server-calculated as the sum of active non-cleared component scores; client-supplied totals are ignored.
- Range checks `0 <= value <= max_score` are enforced in the domain layer and in PostgreSQL (`CHECK` constraints + `BEFORE INSERT OR UPDATE` triggers comparing against parent `assessment_components.max_score` / `review_rounds.max_score`).
- No hard deletes: clearing marks sets `is_cleared = true`, `score = NULL`, `cleared_at`, `cleared_by_id`, `clear_reason`, and appends `mark_change_history` + `audit_logs`. Removing a component with scores sets `is_active = false`, `deactivated_at = now()`.
- Optimistic locking via `version INTEGER NOT NULL DEFAULT 1` on `review_rounds`, `result_entries`, and `component_scores`. Stale `expected_version` returns HTTP `409 Conflict` (`OPTIMISTIC_LOCK_CONFLICT`) with current version, score, and timestamp.
- Edits to marks, components, and evaluation verdicts are restricted to `DRAFT` rounds. Published/Corrected marks change only via the correction workflow.
- Workspace setting `require_separate_approver` defaults to `false` to preserve existing single-staff behavior until explicitly opted in.

### 2.3 Audit Trail & Tamper Resistance
- Reuses Stage 2 `audit_logs` / `audit_service.py` (automatically populating `request_id` from `request_id_ctx`).
- Adds append-only domain ledgers: `mark_change_history` (source: `manual` | `import` | `correction` | `review_eval` | `clear` | `flag` | `withhold` | `absence` | `migration`), `round_lifecycle_events`, and `result_publication_snapshots`.
- All append-only tables (`audit_logs`, `mark_change_history`, `round_lifecycle_events`, `result_publication_snapshots`, `result_corrections`) are protected by PostgreSQL `BEFORE UPDATE OR DELETE` and `BEFORE TRUNCATE` triggers raising exceptions.
- Every audit/history write executes inside the same database transaction as the mutation it records.
- **Privilege separation note:** Local development runs as the `postgres` superuser, which can disable triggers. Stage 4 verifies trigger + least-privilege `GRANT SELECT, INSERT` / `REVOKE UPDATE, DELETE, TRUNCATE` enforcement using a dedicated non-superuser role (`nexavault_stage4_app`). Production deployments must use a non-superuser application role.

### 2.4 Workspace-Scoped Constraints, FK Delete Policy & Transactions
- Adds `review_rounds` `UNIQUE (workspace_id, id)` and `result_entries.workspace_id NOT NULL` with composite FKs `(workspace_id, round_id) -> review_rounds(workspace_id, id)` and `(workspace_id, student_id) -> workspace_memberships(workspace_id, user_id)` (using `NOT VALID` + `VALIDATE CONSTRAINT` where legacy violations are quarantined).
- Adds `UNIQUE (round_id, student_id)` on `result_entries` and `UNIQUE (round_id)` on `result_publication_snapshots`.
- Sets `ON DELETE RESTRICT` on critical academic history FKs (`result_entries`, `result_corrections`, `component_scores`, `mark_change_history`, `round_lifecycle_events`, `result_publication_snapshots`).
- Uses `READ COMMITTED` with explicit `SELECT ... FOR UPDATE` row locks on check-then-write paths (publish, approve/transition, group enrollment/assign, submission creation/versioning, marks import confirmation).
- Adds `idempotency_keys` (`UNIQUE (scope, workspace_id, idempotency_key)`) storing request SHA-256 hash and cached response metadata for safe retries on publish and CSV import confirmation (never as a cache source of truth for marks).

### 2.5 Caching & Security
- Marks and results endpoints (`/results/me`, `/results/me/group-results`, `/results/me/entry/{id}`, staff overview/groups/ledger) never read marks from `InMemoryCache`.
- Publish and CSV import endpoints are rate-limited using Stage 2 `slowapi`.
- Student schemas remain strictly isolated from staff operational metadata.

---

## 3. Alternatives Considered

1. **Single combined status column (`DRAFT`, `ENTERED`, `APPROVED`, `PUBLISHED`):** Rejected because it conflates round publication governance with per-student grading completeness and leaks internal states.
2. **Application-only state enforcement:** Rejected because raw SQL, concurrent workers, or future endpoints can bypass service checks. Database triggers and `CHECK` constraints provide defense in depth.
3. **Hard-deleting cleared marks or unused components:** Rejected because it destroys forensic evidence of who cleared marks and when.
4. **Separate parallel audit system for results:** Rejected to keep a single Stage 2 `audit_logs` spine correlated by `request_id`, paired with typed domain history tables for exact numeric diffs and snapshots.

---

## 4. Consequences & Trade-Offs

- **Breaking API contract:** Publishing directly from `DRAFT`/`UNDER_REVIEW` or without `confirm: true` now returns `409`/`400`. Returning/revoking without a comment/reason returns `400`/`422`.
- **Slight write overhead:** Triggers perform indexed PK lookups on parent rows for bounds checking; minimal impact relative to strong correctness guarantees.
- **Quarantine requirement for legacy DB:** 9 `result_entries` missing `workspace_memberships` and 11 ambiguous partial-release rounds are recorded in `migration_stage4_quarantine` without silent deletion or auto-fixing. The `fk_result_entries_workspace_membership` constraint stays `NOT VALID` on such legacy DBs until reconciled, while enforcing integrity on all new/updated rows.
