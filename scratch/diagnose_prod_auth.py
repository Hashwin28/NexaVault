import urllib.request
import urllib.error
import json

PROD_URL = "https://nexavault-l5b5.onrender.com/api/v1"

def test_login(email, password):
    url = f"{PROD_URL}/auth/login"
    payload = json.dumps({"email": email, "password": password}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req) as resp:
            print(f"[200 OK] {email} -> {resp.read().decode()}")
            return True
    except urllib.error.HTTPError as e:
        print(f"[{e.code} Error] {email} -> {e.read().decode()}")
        return False
    except Exception as e:
        print(f"[Exception] {email} -> {e}")
        return False

print("--- Testing Deployed Auth ---")
test_login("admin@nexavault.edu", "AdminVault2026!")
test_login("admin.cs@nexavault.edu", "AdminVault2026!")
test_login("admin@nexavault.edu", "password")
test_login("admin@nexavault.com", "AdminVault2026!")

# Let's see if we know any student/staff email from local DB or readme
print("\n--- Testing Existing Known Users ---")
test_login("staff@nexavault.edu", "StaffPass123!")
test_login("student@nexavault.edu", "StudentPass123!")
