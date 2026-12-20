# NexaVault — Stage 0: Tenancy and Data Isolation Assessment

**Assessment Date:** 2026-12-20 (Revised for Workspace-Centric Architecture)  
**Scope:** Evaluation of the single-institution, workspace-centric isolation model and existing schema/authorization boundaries.

---

## 1. Confirmed Product & Tenancy Decision

- **Institutional Scope:** NexaVault operates under a **single-institution assumption**. Multi-institution SaaS support is **outside the current scope**.
- **Primary Boundary:** **Workspaces** are the primary organizational, collaboration, and data-access boundary.
- **Department Priority:** Department-based organization is **not** a current product priority. The architecture must **not** be designed around departments or introduce `departments` tables, `institution_id`, or multi-tenant identifiers at this stage.
- **Target Conceptual Hierarchy:**
  `User → Workspace Membership → Workspace → Groups / Projects / Submissions / Evaluations / Results`

---

## 2. Existing Implementation vs. Target Workspace-Centric Model

Inspection of `backend/app/models/` and `backend/app/core/permissions.py` shows:

| Relationship / Boundary | Existing Implementation (Verified) | Gap vs. Target Workspace-Centric Model |
|---|---|---|
| **Staff → Workspace** | `Workspace.owner_id` and `WorkspaceStaff(workspace_id, user_id, role)` (`workspace.py`). Staff can participate in multiple workspaces with independent workspace roles. | **Aligned.** Supports multi-workspace staff assignment cleanly. |
| **Student → Workspace** | **Indirect via a single global group:** `User → GroupMembership (uq_user_single_active_group) → Group → WorkspaceGroup → Workspace` (`group.py`, `workspace.py`). | **Schema Gap (Stage 3):** Because `GroupMembership` enforces one global active group per student (`uq_user_single_active_group`), a student can participate in multiple workspaces *only with the same team*, and cannot join a workspace without a group. |
| **Groups, Projects, Submissions, Results** | `Project(workspace_id, group_id)`, `ReviewRound(workspace_id)`, `Submission(project_id, round_id)`, `ResultEntry(review_id, student_id, round_id)` (`project.py`, `review.py`). | **Mostly Aligned.** Resources are properly anchored to `Workspace`. |
| **Platform Administrators** | `is_admin_for_workspace` and `get_admin_workspace_ids` (`permissions.py`) gate admin access on `admin_user.department == workspace.department` (fail-closed if `NULL`). | **Authorization Gap (Stage 2):** Legacy department-gating conflicts with the workspace-centric, non-department-driven model when workspaces/admins lack matching `department` tags. |

---

## 3. Server-Side Workspace Isolation Verification

| Operation / Resource | Enforcement Status (Verified in Code) | Remaining Gap |
|---|---|---|
| **Workspace Access (`can_access_workspace`)** | **Enforced** (`permissions.py` L40–L72) for Staff (`WorkspaceStaff` / `owner_id`) and Students (`WorkspaceGroup` via active group). | Admin path relies on `department` matching instead of platform-level/workspace-level authority. |
| **Project Access (`can_access_project`)** | **Enforced** (`permissions.py` L114–L133) via `can_access_workspace` for staff and `is_user_group_member` for students. | Student check verifies `project.group_id` membership without re-verifying active `WorkspaceGroup` enrollment. |
| **Results & Reviews (`results.py`, `results_service.py`, `reviews.py`)** | **Enforced** via `can_access_workspace` (staff), `can_review_submission`, `can_correct_result`, and `get_user_active_group` + `is_released == True` (students). | Student `/me/entry/{entry_id}` enforces `student_id == current_student.id` and `is_released == True`. |
| **Smart Search (`search.py`)** | **Enforced** per role: Staff scoped to `WorkspaceStaff`/`owner_id`; Students scoped to `WorkspaceGroup` of active group; Admins scoped by `get_admin_workspace_ids`. | Admin search still uses `department` scoping. |

---

## 4. Recommendations (Stage 2 & Stage 3)

1. **Do Not Add Tenant/Department Tables:** Keep the single-institution schema free of `institutions` or `departments` tables.
2. **Stage 2 (Authorization):**
   - Audit every protected endpoint to guarantee explicit workspace-level permission checks before accessing any `Group`, `Project`, `Submission`, `Review`, or `ResultEntry`.
   - Re-verify `WorkspaceGroup` enrollment in `can_access_project` for students.
   - Align Administrator authorization (`is_admin_for_workspace` / `admin.py`) with platform-level authority so admins are not blocked by legacy `department` tags.
3. **Stage 3 (Workspace Membership Evolution — APPROVED in Stage 0.5 via `ADR-003`):**
   - **Approved Decision:** Students **must** be able to belong to different groups in different workspaces. In Stage 3, `workspace_memberships` will be separated from workspace-scoped `group_memberships`, retiring the global `uq_user_single_active_group` constraint (see `docs/architecture/ADR-003-WORKSPACE-SCOPED-GROUP-MEMBERSHIP.md` and `STAGE-0.5-IMPLEMENTATION-READINESS.md`).
