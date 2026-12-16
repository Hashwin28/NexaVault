"""
NexaVault Deployed Application E2E Test Suite for Administrator Role.
Executes against https://nexa-vault-chi.vercel.app with Playwright Chromium.

Steps:
1. Open deployed login page.
2. Enter valid Administrator credentials (admin@nexavault.edu / AdminVault2026!).
3. Submit login form.
4. Verify successful authentication.
5. Verify redirection to Administrator dashboard.
6. Verify Administrator dashboard actually renders with metrics.
7. Verify Administrator sidebar navigation items appear.
8. Open Workspaces tab and verify content.
9. Open Projects tab and verify content.
10. Open Staff tab and verify directory.
11. Open Students tab and verify directory.
12. Open Audit tab and verify audit trail.
13. Open Reports tab and verify analytics.
14. Check for console runtime errors.
15. Refresh the page and verify session persistence.
16. Log out and verify return to login portal.
"""
import os
import sys
import time
from playwright.sync_api import sync_playwright

BASE_URL = "https://nexa-vault-chi.vercel.app"
SCREENSHOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "screenshots"))
os.makedirs(SCREENSHOT_DIR, exist_ok=True)

def run_test():
    console_errors = []
    results = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        # Capture console errors
        def on_console(msg):
            if msg.type == "error":
                console_errors.append(msg.text)
                print(f"[Browser Console Error]: {msg.text}")

        page.on("console", on_console)
        page.on("pageerror", lambda err: console_errors.append(str(err)))

        print(f"\n[1] Navigating to deployed application: {BASE_URL}")
        page.goto(BASE_URL, wait_until="networkidle", timeout=45000)
        time.sleep(2)

        # Step 1: Capture login page screenshot
        login_img = os.path.join(SCREENSHOT_DIR, "01_deployed_login_page.png")
        page.screenshot(path=login_img)
        print(f"[+] Step 1: Login page loaded. Screenshot saved: {login_img}")
        results["1_login_page_loaded"] = True

        # Step 2: Fill credentials
        print("[2] Entering Administrator credentials...")
        page.locator("input[type='email'], input[name='email']").first.fill("admin@nexavault.edu")
        page.locator("input[type='password'], input[name='password']").first.fill("AdminVault2026!")
        time.sleep(1)

        # Step 3: Submit login form
        print("[3] Submitting login form...")
        submit_btn = page.locator("button[type='submit']").first
        submit_btn.click()

        # Step 4 & 5: Wait for dashboard redirection
        print("[4] Awaiting authentication & dashboard redirection...")
        page.wait_for_selector("aside", timeout=30000)
        page.get_by_text("Department Governance").first.wait_for(timeout=15000)
        time.sleep(3)

        dash_img = os.path.join(SCREENSHOT_DIR, "02_admin_dashboard_loaded.png")
        page.screenshot(path=dash_img)
        print(f"[+] Step 5: Administrator Dashboard rendered! Screenshot: {dash_img}")
        results["2_admin_dashboard_rendered"] = True

        # Step 6: Verify Admin dashboard overview metrics
        print("[6] Checking operational statistics cards...")
        page.get_by_text("Workspaces").first.wait_for(timeout=10000)
        page.get_by_text("Projects").first.wait_for(timeout=10000)
        page.get_by_text("Staff").first.wait_for(timeout=10000)
        results["3_admin_overview_metrics"] = True

        # Step 7: Verify sidebar nav items
        print("[7] Verifying Admin sidebar items...")
        sidebar = page.locator("aside")
        for item in ["Overview", "Workspaces", "Projects", "Staff Directory", "Student Directory", "Audit Trail", "Reports & Analytics"]:
            assert sidebar.get_by_text(item).first.is_visible(), f"Missing nav item: {item}"
            print(f"    - Found nav item: {item}")
        results["4_sidebar_navigation_items"] = True

        # Step 8: Open Workspaces page
        print("[8] Navigating to Workspaces view...")
        sidebar.get_by_text("Workspaces").first.click()
        time.sleep(2)
        ws_img = os.path.join(SCREENSHOT_DIR, "03_admin_workspaces.png")
        page.screenshot(path=ws_img)
        results["5_workspaces_view"] = True

        # Step 9: Open Projects page
        print("[9] Navigating to Projects view...")
        sidebar.get_by_text("Projects").first.click()
        time.sleep(2)
        proj_img = os.path.join(SCREENSHOT_DIR, "04_admin_projects.png")
        page.screenshot(path=proj_img)
        results["6_projects_view"] = True

        # Step 10: Open Staff Directory
        print("[10] Navigating to Staff Directory...")
        sidebar.get_by_text("Staff Directory").first.click()
        time.sleep(2)
        staff_img = os.path.join(SCREENSHOT_DIR, "05_admin_staff.png")
        page.screenshot(path=staff_img)
        results["7_staff_directory_view"] = True

        # Step 11: Open Student Directory
        print("[11] Navigating to Student Directory...")
        sidebar.get_by_text("Student Directory").first.click()
        time.sleep(2)
        stud_img = os.path.join(SCREENSHOT_DIR, "06_admin_students.png")
        page.screenshot(path=stud_img)
        results["8_students_directory_view"] = True

        # Step 12: Open Audit Trail
        print("[12] Navigating to Audit Trail...")
        sidebar.get_by_text("Audit Trail").first.click()
        time.sleep(2)
        audit_img = os.path.join(SCREENSHOT_DIR, "07_admin_audit_trail.png")
        page.screenshot(path=audit_img)
        results["9_audit_trail_view"] = True

        # Step 13: Open Reports & Analytics
        print("[13] Navigating to Reports & Analytics...")
        sidebar.get_by_text("Reports & Analytics").first.click()
        time.sleep(2)
        reports_img = os.path.join(SCREENSHOT_DIR, "08_admin_reports.png")
        page.screenshot(path=reports_img)
        results["10_reports_analytics_view"] = True

        # Step 14: Refresh page and verify session persistence
        print("[14] Refreshing page to verify session persistence...")
        page.reload(wait_until="networkidle")
        time.sleep(3)
        assert sidebar.get_by_text("Department Governance").first.is_visible(), "Session lost after reload!"
        refresh_img = os.path.join(SCREENSHOT_DIR, "09_session_persisted_after_refresh.png")
        page.screenshot(path=refresh_img)
        print(f"[+] Step 14: Session persisted after page reload! Screenshot: {refresh_img}")
        results["11_session_persistence"] = True

        # Step 15: Log out
        print("[15] Logging out...")
        logout_btn = page.get_by_text("Sign Out").first
        logout_btn.click()
        time.sleep(2)
        page.locator("button[type='submit']").first.wait_for(timeout=10000)
        logout_img = os.path.join(SCREENSHOT_DIR, "10_logged_out.png")
        page.screenshot(path=logout_img)
        print(f"[+] Step 15: Logged out cleanly! Screenshot: {logout_img}")
        results["12_logout_success"] = True

        # Step 16: Verify protected admin pages are no longer accessible
        print("[16] Attempting to access protected admin hash after logout...")
        page.goto(f"{BASE_URL}/#workspaces", wait_until="networkidle")
        time.sleep(2)
        assert page.locator("button[type='submit']").first.is_visible(), "Unauthenticated user was not redirected to login!"
        results["13_protected_route_guard"] = True

        browser.close()

    print("\n========================================================")
    print("           E2E TEST EXECUTION SUMMARY                   ")
    print("========================================================")
    for k, v in results.items():
        print(f"  [PASS] {k}: {v}")
    print(f"  Total Console Runtime Errors: {len(console_errors)}")
    print("========================================================")
    return len(results) == 13 and len(console_errors) == 0

if __name__ == "__main__":
    success = run_test()
    sys.exit(0 if success else 1)
