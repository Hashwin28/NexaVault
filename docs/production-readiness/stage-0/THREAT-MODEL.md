# NexaVault — Stage 0: Security Threat Model

**Assessment Date:** 2026-12-20  
**Methodology:** Code-verified threat assessment across authentication, authorization, input handling, storage, integrations, and deployment configuration.

---

## Threat Summary Matrix

| ID | Threat | Severity | Status | Target Stage |
|---|---|---|---|---|
| T-01 | Missing Rate Limiting on Auth & Search Endpoints | **High** | Verified Vulnerability | Stage 2 |
| T-02 | Stateless 24h JWT in `localStorage` Without Revocation/Refresh | **High** | Verified Vulnerability | Stage 2 |
| T-03 | Missing HTTP Security Headers (CSP, HSTS, X-Frame-Options) | **Medium** | Verified Vulnerability | Stage 1 / 2 |
| T-04 | Ephemeral Local File Storage & Unauthenticated/Predictable Image Serving | **Medium** | Verified Risk | Stage 5 |
| T-05 | Overly Permissive CORS Methods/Headers (`*`) | **Low** | Verified Configuration | Stage 2 |
| T-06 | GitHub Webhook Secret Optional / Synchronous API Sync DoS | **Medium** | Verified Risk | Stage 2 / 5 |
| T-07 | Multi-Tenant / Cross-Department Leakage (Future Multi-Institution) | **Medium** | Potential Risk | Stage 3 |
| T-08 | CSV Formula Injection on Results Export | **Medium** | Needs Verification | Stage 2 |
| T-09 | SQL Injection via ORM / `ilike` Wildcards | **Low** | Mitigated (ORM) | Stage 2 |
| T-10 | Missing CI/CD & Dependency Vulnerability Scanning | **Medium** | Verified Gap | Stage 1 |

---

## Detailed Threat Analysis

### T-01: Missing Rate Limiting on Authentication & Search Endpoints
1. **Threat Description:** Brute-force credential stuffing against `/api/v1/auth/login`, mass account creation via `/api/v1/auth/register`, and expensive `ILIKE` query flooding against `/api/v1/search`.
2. **Affected Component:** `backend/app/api/v1/endpoints/auth.py`, `search.py`, `main.py`.
3. **Attack Scenario:** An attacker scripts thousands of login attempts per second against known faculty/student emails or floods `smart_search` with wildcard queries (`q=%`).
4. **Existing Mitigation:** `slowapi>=0.1.10` is listed in `backend/requirements.txt`, and failed logins are logged to `audit_logs`.
5. **Remaining Vulnerability:** `slowapi` is **not** imported or applied anywhere in `backend/app/`. No IP or account-based throttling/lockout exists.
6. **Severity:** **High**
7. **Recommended Remediation Stage:** **Stage 2** (Security & Authorization).

### T-02: Stateless 24-Hour JWT Stored in `localStorage` Without Server-Side Revocation
1. **Threat Description:** Access tokens valid for 24 hours (`ACCESS_TOKEN_EXPIRE_MINUTES = 1440`) are stored in browser `localStorage` (`nexavault_jwt_token`) and cannot be revoked upon logout, password change, or suspected compromise.
2. **Affected Component:** `backend/app/core/security.py`, `auth.py`, `models/user.py`, `frontend/src/api/client.js`.
3. **Attack Scenario:** An XSS vulnerability or shared browser leaves a valid 24h JWT in `localStorage`; clicking "Sign Out" only clears client state, leaving the token valid until expiration.
4. **Existing Mitigation:** `User.is_active` is checked on `get_current_user` (`deps.py`); `RefreshToken` table exists in `models/user.py`.
5. **Remaining Vulnerability:** `RefreshToken` is unused; no `/refresh` or `/logout` revocation endpoint exists; 24h access token window is overly long.
6. **Severity:** **High**
7. **Recommended Remediation Stage:** **Stage 2** (short-lived access tokens + `HttpOnly` refresh token rotation/revocation).

### T-03: Missing HTTP Security Headers
1. **Threat Description:** Neither FastAPI nor `frontend/nginx.conf` sets `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, or `Strict-Transport-Security`.
2. **Affected Component:** `frontend/nginx.conf`, `backend/app/main.py`, `vercel.json`.
3. **Attack Scenario:** Clickjacking via iframe embedding or MIME-sniffing/script injection if user-supplied content is rendered.
4. **Existing Mitigation:** `server_tokens off;` in `nginx.conf`; `NoCacheMiddleware` sets `Cache-Control: no-store` on API responses.
5. **Remaining Vulnerability:** Missing defense-in-depth browser security headers.
6. **Severity:** **Medium**
7. **Recommended Remediation Stage:** **Stage 1 / Stage 2**.

### T-04: Local File Storage & Image Serving Exposure
1. **Threat Description:** Notice images are stored on local disk (`UPLOAD_DIR/notices`) and served via `/api/v1/workspaces/.../notices/images/...`.
2. **Affected Component:** `backend/app/services/storage_service.py`, `backend/app/api/v1/endpoints/workspaces.py`.
3. **Attack Scenario:** On ephemeral containers (Render), local uploads vanish on redeploy; if any image endpoint lacks workspace membership checks or allows path traversal, unauthorized users could read notice attachments.
4. **Existing Mitigation:** `validate_image_file` checks 5MB size, extension (`.jpg`, `.jpeg`, `.png`, `.webp`), MIME type, and Pillow `img.verify()`, re-encoding to WebP with UUID filenames and EXIF stripping (`ImageOps.exif_transpose`).
5. **Remaining Vulnerability:** Ephemeral local storage is unsuitable for production persistence or horizontal scaling.
6. **Severity:** **Medium**
7. **Recommended Remediation Stage:** **Stage 5** (Object Storage migration).

### T-05: Permissive CORS Configuration
1. **Threat Description:** `CORSMiddleware` in `backend/app/main.py` configures `allow_methods=["*"]` and `allow_headers=["*"]` with `allow_credentials=True`.
2. **Affected Component:** `backend/app/main.py`, `backend/app/core/config.py`.
3. **Existing Mitigation:** `allow_origins` is restricted to explicit localhost and `https://nexa-vault-chi.vercel.app` origins.
4. **Remaining Vulnerability:** Wildcard methods/headers are broader than required.
5. **Severity:** **Low**
6. **Recommended Remediation Stage:** **Stage 2**.

### T-06: External GitHub Integration & Webhook Availability
1. **Threat Description:** Synchronous GitHub REST API calls (`sync_github_link_commits`, up to `GITHUB_SYNC_MAX_PAGES=200`) run inside request handlers when staff refresh or view analytics.
2. **Affected Component:** `backend/app/api/v1/endpoints/github_analytics.py`, `services/github_analytics_service.py`.
3. **Attack Scenario:** Repeated analytics refreshes on large repositories exhaust `GITHUB_API_TOKEN` rate limits or block Uvicorn worker threads.
4. **Existing Mitigation:** Webhook endpoint `/github` verifies `X-Hub-Signature-256` HMAC-SHA256 via `GITHUB_WEBHOOK_SECRET` and deduplicates by `X-GitHub-Delivery`; analytics responses are cached in `InMemoryCache`.
5. **Remaining Vulnerability:** Synchronous `200`-page GitHub sync can tie up web workers; if `GITHUB_WEBHOOK_SECRET` is unset, webhook endpoint fails closed with an error.
6. **Severity:** **Medium**
7. **Recommended Remediation Stage:** **Stage 5** (offload sync to background worker).

### T-07: Admin & Cross-Department Boundary Enforcement
1. **Threat Description:** Department-scoped administrators rely on `User.department` and `Workspace.department` matching (`is_admin_for_workspace` in `permissions.py`).
2. **Affected Component:** `backend/app/core/permissions.py`, `admin.py`.
3. **Existing Mitigation:** Fail-closed check: `NULL` or empty `department` grants NO access (`ADR-002`).
4. **Remaining Vulnerability:** No `Institution` entity exists; if multiple institutions share a deployment, same-named departments (e.g., `"AI&DS"`) would collide without an `institution_id` tenant boundary.
5. **Severity:** **Medium** (for multi-institution expansion)
6. **Recommended Remediation Stage:** **Stage 3** (if multi-institution is confirmed).

### T-08: CSV Export Formula Injection
1. **Threat Description:** Student names, group names, or feedback containing leading `=`, `+`, `-`, `@` characters could execute formulas when opened in Excel.
2. **Affected Component:** `backend/app/api/v1/endpoints/results.py` (`export_workspace_results_csv`).
3. **Existing Mitigation:** Standard Python `csv.writer` escaping is tested (`test_csv_export_formatting_and_escaping`).
4. **Remaining Vulnerability:** Needs verification/prefix-sanitization (`'`) for spreadsheet formula characters.
5. **Severity:** **Medium**
6. **Recommended Remediation Stage:** **Stage 2**.

### T-09: SQL Injection & Search Wildcards
1. **Threat Description:** User-supplied search terms in `smart_search` (`search.py`) and filters.
2. **Affected Component:** `backend/app/api/v1/endpoints/search.py`.
3. **Existing Mitigation:** SQLAlchemy parameterized ORM queries are used consistently (`ilike(term)`), preventing SQL injection.
4. **Remaining Vulnerability:** Unescaped `%` / `_` characters in `q` allow wildcard amplification (`LIKE '%%%%'`), though mitigated by `.limit(50)`.
5. **Severity:** **Low**
6. **Recommended Remediation Stage:** **Stage 2**.

### T-10: Missing Automated CI/CD & Dependency Scanning
1. **Threat Description:** No `.github/workflows/` CI pipeline exists to run `pytest`, `vitest`, `pip-audit`, or `npm audit` before merges/deploys.
2. **Affected Component:** Repository root (no `.github/` directory).
3. **Severity:** **Medium**
4. **Recommended Remediation Stage:** **Stage 1**.
