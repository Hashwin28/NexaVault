# ADR-003: Workspace-Scoped Group Membership & Separate Workspace Membership

**Status:** Approved (Architecture Finalized in Stage 0.5 — Scheduled for Stage 3 Implementation)  
**Date:** 2026-12-20  
**Supersedes:** Global single-active-group constraint (`uq_user_single_active_group`) introduced in initial foundation (`907ca622fbff`)  
**Related:** `ADR-REVISION-2.0.md`, `docs/production-readiness/stage-0/STAGE-0.5-IMPLEMENTATION-READINESS.md`

---

## 1. Context

NexaVault is confirmed as a **single-institution, workspace-centric** academic collaboration platform where **Workspaces** are the primary organizational, collaboration, and data-access boundary:

`User → Workspace Membership → Workspace → Groups / Projects / Submissions / Evaluations / Results`

A student must be able to participate in multiple workspaces simultaneously and belong to **different groups in different workspaces** (e.g., Group 01 in Workspace A, Group 03 in Workspace B), or belong to a workspace prior to group assignment.

---

## 2. Existing Architecture (Verified)

In the current schema (`backend/app/models/group.py`, `backend/app/models/workspace.py`):
- `Group` is a global entity (`id`, `name`, `code` unique, `created_by`, `is_deleted`).
- `GroupMembership` has `UniqueConstraint("user_id", name="uq_user_single_active_group")`, restricting every student to **at most one active group globally**.
- `WorkspaceGroup` (`workspace_id`, `group_id`) enrolls that single global group into one or more workspaces.
- Students have **no direct `WorkspaceMembership` table**—workspace access is derived solely from `get_user_active_group(user_id)` + `WorkspaceGroup`.
- Staff have direct workspace assignment via `Workspace.owner_id` and `WorkspaceStaff(workspace_id, user_id, role)`.

---

## 3. Architectural Problem

1. **Cross-Workspace Team Lock-In:** `uq_user_single_active_group` prevents a student from having different teammates in Workspace A vs. Workspace B.
2. **Conflated Membership & Grouping:** A student cannot enroll in or access a workspace without first creating/joining a global `Group`.
3. **Stale Project Access Risk:** `can_access_project` (`backend/app/core/permissions.py` L132) checks `is_user_group_member(db, user_id, project.group_id)` without re-verifying active `WorkspaceGroup` / workspace membership.
4. **Revocation Cascade Risk:** Leaving or being removed from a workspace has no clean separation between workspace participation and group assignment.

---

## 4. Approved Decision

Separate **Workspace Membership** from **Workspace-Scoped Group Membership**:

1. **Workspace Membership (`workspace_memberships`):**
   - Establishes a user's participation in a specific `Workspace` (`workspace_id`, `user_id`, `role`, `status`: `INVITED` | `ACTIVE` | `SUSPENDED` | `REMOVED` | `LEFT`).
   - Allows a student to enroll in a workspace before being assigned to a group.
   - Enforces `UniqueConstraint("workspace_id", "user_id")`.
2. **Workspace-Scoped Groups (`groups` or `workspace_groups`):**
   - Every group belongs to a single owning `Workspace` (`workspace_id` NOT NULL FK → `workspaces.id`).
   - Group codes/identifiers are unique within a workspace (`UniqueConstraint("workspace_id", "code")`).
3. **Workspace-Scoped Group Membership (`group_memberships`):**
   - Links a student (`user_id`) to a group (`group_id`) **within a specific `workspace_id`**, with explicit lifecycle state (`ACTIVE` | `INACTIVE` | `REMOVED`) and timestamps (`joined_at`, `left_at`) so historical assignments are preserved for auditability and results attribution.
   - Enforces **at most one `ACTIVE` group assignment per `(workspace_id, user_id)`** (e.g., partial unique index `WHERE status = 'ACTIVE'`), **replacing** the global `uq_user_single_active_group` constraint.
   - Enforces composite referential integrity (`(workspace_id, group_id)` → `groups(workspace_id, id)` and `(workspace_id, user_id)` → `workspace_memberships(workspace_id, user_id)`) so a student can never be assigned to a group from an unrelated workspace, and revoking workspace membership deactivates/blocks group membership.

---

## 5. Alternatives Considered

1. **Keep Global `Group` + Remove `uq_user_single_active_group`:**
   - *Rejected:* Allows a student in multiple groups globally, but still allows a `Group` to span multiple workspaces (`WorkspaceGroup`), risking cross-workspace group leakage and ambiguous project/submission ownership.
2. **Merge Workspace Membership and Group Membership into One Table (`group_id` nullable):**
   - *Rejected:* Conflates workspace authorization with team assignment, complicates lifecycle state transitions, and makes historical group reassignment auditing brittle.

---

## 6. Database, Authorization & Migration Implications

- **Database (Stage 3):** Add `workspace_memberships`, add `workspace_id` to `groups` (splitting multi-workspace groups per workspace during migration), replace `uq_user_single_active_group` with partial unique index `(workspace_id, user_id) WHERE status = 'ACTIVE'`, and add composite FKs preventing cross-workspace assignments.
- **Authorization (Stage 2 & 3):**
  - Stage 2 (pre-migration): Fix `can_access_project` to re-verify `WorkspaceGroup` enrollment and decouple Platform Administrators from legacy `department` string-matching.
  - Stage 3 (post-migration): Authorize workspace routes via `workspace_memberships` (`status == 'ACTIVE'`) and group/project routes via active `(workspace_id, group_id, user_id)` membership.
- **Migration (Stage 3):** Existing `Group`s enrolled in 0 or 1 `Workspace` map 1:1. Any legacy `Group` enrolled in **multiple** workspaces (`WorkspaceGroup` count > 1) must be cloned per workspace during migration so each workspace gets its own independent `Group` + `Project` + `Submission` linkage without losing historical `ResultEntry` or `AuditLog` records.

---

## 7. Risks, Trade-Offs & Consequences

- **Trade-Off:** Slightly more joins (`workspace_memberships` + `group_memberships`), mitigated by composite indexes on `(workspace_id, user_id)` and `(workspace_id, group_id)`.
- **Migration Risk:** Legacy groups enrolled in multiple workspaces or orphaned groups without any `WorkspaceGroup` require deterministic reconciliation and dry-run verification before production cutover.
- **Consequence:** Enables full workspace isolation, per-workspace team formation, preserved submission/result history on group reassignment, and clean removal of the global single-group bottleneck.
