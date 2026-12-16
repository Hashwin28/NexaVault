"""
Verify Administrator Role-Based Access Control Restrictions against the LIVE deployed production backend.
Target: https://nexavault-l5b5.onrender.com/api/v1
"""
import urllib.request
import urllib.error
import json

PROD_URL = "https://nexavault-l5b5.onrender.com/api/v1"

def api_call(endpoint, method="GET", token=None, body=None):
    url = f"{PROD_URL}{endpoint}"
    data = json.dumps(body).encode("utf-8") if body else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            err_data = json.loads(e.read().decode())
        except Exception:
            err_data = {"raw": str(e)}
        return e.code, err_data

print("--- Authenticating as Admin on Deployed Production Backend ---")
status, login_res = api_call("/auth/login", method="POST", body={
    "email": "admin@nexavault.edu",
    "password": "AdminVault2026!"
})
assert status == 200, f"Admin login failed: {login_res}"
admin_token = login_res["access_token"]
print(f"[+] Admin Authenticated: ID={login_res['user']['id']}, Role={login_res['user']['role']}")

print("\n--- Verifying Permissions Admin MUST HAVE ---")
# 1. View Dashboard
code, dash = api_call("/admin/dashboard", token=admin_token)
print(f"1. GET /admin/dashboard: {code} -> Workspaces={dash.get('total_workspaces')}, Projects={dash.get('total_projects')}")
assert code == 200

# 2. View Workspaces
code, ws = api_call("/admin/workspaces", token=admin_token)
print(f"2. GET /admin/workspaces: {code} -> Count={len(ws.get('items', []))}")
assert code == 200

# 3. View Projects
code, proj = api_call("/admin/projects", token=admin_token)
print(f"3. GET /admin/projects: {code} -> Count={len(proj.get('items', []))}")
assert code == 200

# 4. View Staff Directory
code, staff = api_call("/admin/staff", token=admin_token)
print(f"4. GET /admin/staff: {code} -> Count={len(staff.get('items', []))}")
assert code == 200

# 5. View Student Directory
code, students = api_call("/admin/students", token=admin_token)
print(f"5. GET /admin/students: {code} -> Count={len(students.get('items', []))}")
assert code == 200

# 6. View Audit Trail
code, audit = api_call("/admin/audit", token=admin_token)
print(f"6. GET /admin/audit: {code} -> Count={len(audit.get('items', []))}")
assert code == 200

# 7. View Reports & Analytics
code, reports = api_call("/admin/reports/overview", token=admin_token)
print(f"7. GET /admin/reports/overview: {code} -> Workspaces={reports.get('workspace_summary', {}).get('total_workspaces')}")
assert code == 200

print("\n--- Verifying Permissions Admin MUST NOT HAVE (Strict Restrictions) ---")

# Restriction A: Admin cannot create workspaces (Staff only)
code, res = api_call("/workspaces/", method="POST", token=admin_token, body={
    "name": "Admin Workspace",
    "term": "2026",
    "description": "Unauthorized"
})
print(f"A. Create Workspace (/workspaces/): HTTP {code} ({res.get('detail')})")
assert code == 403, f"Expected 403, got {code}"

# Restriction B: Admin cannot evaluate submissions (Staff only)
code, res = api_call("/reviews/1/evaluate", method="POST", token=admin_token, body={
    "verdict": "APPROVED",
    "feedback": "Admin evaluating directly"
})
print(f"B. Evaluate Submission (/reviews/1/evaluate): HTTP {code} ({res.get('detail')})")
assert code == 403, f"Expected 403, got {code}"

# Restriction C: Admin cannot publish results (Staff only)
code, res = api_call("/results/workspace/1/publish", method="POST", token=admin_token)
print(f"C. Publish Results (/results/workspace/1/publish): HTTP {code} ({res.get('detail')})")
assert code == 403, f"Expected 403, got {code}"

# Restriction D: Admin cannot submit student deliverables (Student only)
code, res = api_call("/submissions/1/submit", method="POST", token=admin_token)
print(f"D. Submit Work (/submissions/1/submit): HTTP {code} ({res.get('detail')})")
assert code == 403, f"Expected 403, got {code}"

# Restriction E: Admin cannot delete audit logs (Immutable)
code, res = api_call("/admin/audit", method="DELETE", token=admin_token)
print(f"E. Delete Audit Trail (/admin/audit): HTTP {code} (No DELETE route, method not allowed)")
assert code in [404, 405], f"Expected 404 or 405, got {code}"

print("\n========================================================")
print("  ALL PRODUCTION RBAC RESTRICTIONS VERIFIED SUCCESSFULLY ")
print("========================================================")
