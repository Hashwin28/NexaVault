# NexaVault — Stage 0.5: Architecture Decision Finalization & Implementation Readiness

**Date:** 2026-12-20  
**Status:** Architecture Finalized (Ready for Stage 1 upon User Approval)  
**Reference ADR:** `docs/architecture/ADR-003-WORKSPACE-SCOPED-GROUP-MEMBERSHIP.md`

---

## 1. Confirmed Architectural Decisions

1. **Single-Institution, Workspace-Centric Model:** Workspaces are NexaVault's primary organizational, collaboration, and data-access boundary (`User → Workspace Membership → Workspace → Groups / Projects / Submissions / Evaluations / Results`).
2. **No Department / Multi-Tenant Abstractions:** Departments are not part of the current core architecture; no `institution_id` or `departments` tables will be introduced.
3. **Separate Workspace & Group Memberships (Approved for Stage 3):**
   - `Workspace Membership` governs participation and access within a workspace (a student can join a workspace before being assigned to a group).
   - `Group Membership` governs team assignment **within a specific workspace**, allowing a student to belong to different groups in different workspaces.
   - Global `uq_user_single_active_group` will be retired in Stage 3.

---

## 2. Proposed Database Relationships (Target Stage 3 Schema — Not Yet Implemented)

### Proposed Core Tables & Constraints
1. **`workspace_memberships`**
   - `id` (PK), `workspace_id` (FK → `workspaces.id` ON DELETE CASCADE), `user_id` (FK → `users.id` ON DELETE CASCADE)
   - `role` (`STUDENT` | `STAFF` | `WORKSPACE_AUTHORITY`), `status` (`INVITED` | `ACTIVE` | `SUSPENDED` | `REMOVED` | `LEFT`)
   - `joined_at`, `updated_at`, `revoked_at`
   - **Constraints:** `UniqueConstraint("workspace_id", "user_id")`, `UniqueConstraint("workspace_id", "id")` (or composite `(workspace_id, user_id)` target for composite FK).
2. **`groups` (Workspace-Owned)**
   - Add `workspace_id` (NOT NULL FK → `workspaces.id` ON DELETE CASCADE).
   - **Constraints:** `UniqueConstraint("workspace_id", "code")`, `UniqueConstraint("workspace_id", "id")` (for composite FK enforcement).
3. **`group_memberships` (Workspace-Scoped + Historical Retention)**
   - `id` (PK), `workspace_id` (NOT NULL), `group_id` (NOT NULL), `user_id` (NOT NULL)
   - `status` (`ACTIVE` | `INACTIVE` | `REMOVED`), `joined_at`, `left_at`
   - **Constraints:**
     - Composite FK `(workspace_id, group_id)` → `groups(workspace_id, id)` (prevents assigning a student to a group from an unrelated workspace).
     - Composite FK `(workspace_id, user_id)` → `workspace_memberships(workspace_id, user_id)` (prevents orphaned group memberships without workspace membership).
     - Partial unique index on `(workspace_id, user_id) WHERE status = 'ACTIVE'` (prevents duplicate active group assignments in the same workspace while retaining historical `INACTIVE`/`REMOVED` rows).

---

## 3. Student Membership Lifecycle

`Workspace Invitation/Enrollment → Workspace Membership (ACTIVE) → Group Assignment (Optional/Pending) → Group Participation → Group Reassignment / Removal → Workspace Departure (LEFT / REMOVED)`

- **Optional / Temporary No-Group State:** A student with `ACTIVE` workspace membership may temporarily have no `ACTIVE` group assignment (can view workspace notices/rounds, cannot create group projects/submissions until assigned).
- **Group Reassignment Preserves History:** Reassigning a student marks their prior `group_memberships` row `INACTIVE` with `left_at = now()` (never hard-deleted) and inserts a new `ACTIVE` row. Historical `SubmissionVersion.submitted_by`, `roster_snapshot`, `ResultEntry`, and `ResultCorrection` records remain intact and attributed.
- **Leaving / Revocation with Active Submissions:**
  - Leaving or removing a student from a workspace transitions `workspace_memberships.status` to `LEFT` / `REMOVED` and **atomically** (in the same DB transaction) transitions any `ACTIVE` `group_memberships` row in that workspace to `INACTIVE` / `REMOVED`.
  - Historical submissions and published/draft `ResultEntry` rows are retained for academic auditability, while live access to the workspace, project, and new submissions is immediately revoked.

---

## 4. Finalized Authorization Model & Permission Matrix

### Role Definitions
- **Platform Administrator:** Platform-wide user and workspace oversight/administration. **Must NOT depend on legacy `department` string matching.**
- **Workspace Authority (Owner / Lead Staff):** Full management of assigned workspace(s), workspace members, groups, group assignments, review rounds, and result publication.
- **Staff:** Access to assigned workspaces (`WorkspaceStaff`); performs evaluations, marks entry, and authorized academic operations.
- **Student:** Access strictly to workspaces where they hold `ACTIVE` workspace membership, and to groups/projects/submissions/results authorized by their active membership (plus their own historical published results).

### Permission Matrix (Target State)

| Resource / Action | Platform Admin | Workspace Authority | Assigned Staff | Student (Active Member) |
|---|---|---|---|---|
| Platform User / Workspace Oversight | **Allow** | Deny | Deny | Deny |
| Manage Workspace Settings & Members | **Allow** | **Allow** | Deny (unless granted) | Deny |
| Create/Manage Groups & Assign Students | **Allow** | **Allow** | View / Assigned | Create/Join (per WS policy) |
| View Workspace Notices & Rounds | **Allow** | **Allow** | **Allow** | **Allow** |
| Create/Edit Project & Submit Deliverables | Deny | View | View | **Allow** (Active Group Member) |
| Evaluate Submissions & Enter Marks | Deny | **Allow** | **Allow** | Deny |
| Approve & Publish Round Results | **Allow** (oversight) | **Allow** | Per WS Policy | Deny |
| View Own Published Results & Group Table | N/A | **Allow** (all) | **Allow** (all) | **Allow** (Published Only, Own Group) |

### Required Stage 2 Authorization Fixes (Before Stage 3 Schema Migration)
1. **`can_access_project` (`permissions.py` L114–L133):** Currently checks `is_user_group_member(db, user_id, project.group_id)` for students without verifying `WorkspaceGroup` enrollment. Stage 2 must re-verify active workspace-group enrollment.
2. **Platform Administrator Permissions (`permissions.py` L78–L108, `admin.py`):** Remove fail-closed `User.department == Workspace.department` gating so Platform Administrators have platform-wide authority.
3. **Comprehensive Route Audit:** Verify every endpoint in `workspaces.py`, `groups.py`, `projects.py`, `submissions.py`, `reviews.py`, `results.py`, and `github_analytics.py` checks workspace access server-side before returning or mutating any child resource.

---

## 5. Existing Data Migration Strategy (Stage 3 Execution Plan)

Local PostgreSQL snapshot (non-destructive inspection on 2026-12-20): `users: 5387`, `workspaces: 1695`, `workspace_staff: 1439`, `groups: 1220`, `group_memberships: 2201`, `workspace_groups: 1218`, `projects: 1044`, `result_entries: 1781` (includes test-generated records in local dev DB).

### Migration Rules (Zero Silent Data Loss)
1. **Audit & Conflict Report Pre-Check:** Before migrating, run a read-only SQL diagnostic identifying:
   - Legacy `groups` enrolled in **>1 workspace** (`COUNT(workspace_groups) > 1`).
   - Legacy `groups` with **0 workspace enrollments** (`orphaned_groups`).
   - `group_memberships` pointing to soft-deleted groups (`Group.is_deleted == True`).
2. **Workspace Membership Backfill:**
   - For every `(workspace_id, group_id)` in `workspace_groups` and every member `user_id` in `group_memberships`, create an `ACTIVE` `workspace_memberships` row (`INSERT ... ON CONFLICT DO NOTHING`).
   - Backfill `Workspace.owner_id` and `WorkspaceStaff` into `workspace_memberships` (or keep `WorkspaceStaff` synchronized).
3. **Group & Membership Reconciliation:**
   - **1-Workspace Groups:** Set `groups.workspace_id` directly and copy `group_memberships` with `workspace_id` + `status='ACTIVE'`.
   - **Multi-Workspace Groups (`>1` workspace):** Clone the `Group` per workspace (`(workspace_id, new_group_id)`), re-point each workspace's `Project.group_id` to its cloned `group_id`, and create `group_memberships` per `(workspace_id, new_group_id, user_id)` so historical `Projects`, `Submissions`, and `ResultEntries` remain intact.
   - **Orphaned Groups (`0` workspaces):** Quarantine/flag in a migration report table (`_migration_orphan_groups`) for manual reconciliation rather than deleting or guessing a workspace.
4. **Rollback & Verification:**
   - Execute inside a transactional Alembic migration (with pre-migration `pg_dump` snapshot).
   - Post-migration verification queries must confirm: zero `NULL` `workspace_id` on `groups`, zero cross-workspace `group_memberships`, row count parity for all `projects`, `submissions`, and `result_entries`.

---

## 6. Stage Prerequisites & Outstanding Decisions

### Stage 1 Prerequisites (Ready to Start Upon Approval)
- Confirm whether local dev DB test records should be cleaned/separated from a fresh staging PostgreSQL database.
- Approve Stage 1 scope (CI/CD, structured JSON logging, correlation IDs, Sentry, health/readiness probes, automated PostgreSQL backups + restore test, staging env, and fixing the 4 failing/erroring legacy backend tests).

### Outstanding Decisions Requiring Approval Before Stage 3
1. **Student Self-Departure Policy:** Can a student leave a workspace (`LEFT`) while their group has `SUBMITTED`/`IN_REVIEW` submissions, or must departure be blocked/approved by a Workspace Authority?
2. **Workspace Authority Role Granularity:** Should `WorkspaceStaff.role = "owner"` remain the sole Workspace Authority, or can co-staff be delegated Workspace Authority?
