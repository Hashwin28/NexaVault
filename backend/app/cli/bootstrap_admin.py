"""
NexaVault Explicit Administrator Bootstrap CLI Tool.

Provides an explicit, one-time, idempotent mechanism to provision department
administrators without storing hardcoded credentials in source code or automatically
resetting accounts on application startup.

Usage:
    python -m app.cli.bootstrap_admin --email admin.cs@nexavault.edu --name "CS Department Admin" --dept CS
"""

import os
import sys
import argparse
import getpass
from typing import Optional
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.user import User
from app.core.security import hash_password
from app.services.audit_service import log_audit


def bootstrap_administrator(
    email: str,
    full_name: str,
    department: Optional[str] = None,
    password: Optional[str] = None,
    db_session: Optional[Session] = None,
) -> bool:
    """
    Provisions a department administrator explicitly and securely.
    Ensures idempotency without resetting passwords, changing roles, or reactivating disabled accounts.
    """
    clean_email = email.strip().lower() if email else ""
    clean_name = full_name.strip() if full_name else ""
    clean_dept = department.strip().upper() if department else None

    if not clean_email or "@" not in clean_email:
        print("[!] Validation Error: A valid email address is required.", file=sys.stderr)
        return False

    if not clean_name:
        print("[!] Validation Error: Full name cannot be empty.", file=sys.stderr)
        return False

    if not clean_dept:
        print(
            "[!] Validation Error: A valid department is required. NexaVault administrators must be department-scoped (ADR-002).",
            file=sys.stderr,
        )
        return False

    # Check environment variable first if password not passed directly
    if not password:
        password = os.getenv("ADMIN_INITIAL_PASSWORD")

    # Prompt securely if still absent
    if not password:
        try:
            pwd_first = getpass.getpass("Enter administrator password: ")
            pwd_confirm = getpass.getpass("Confirm administrator password: ")
            if pwd_first != pwd_confirm:
                print("[!] Error: Passwords do not match. Aborting.", file=sys.stderr)
                return False
            password = pwd_first
        except (KeyboardInterrupt, EOFError):
            print("\n[!] Aborted by user.", file=sys.stderr)
            return False

    if len(password) < 8:
        print("[!] Error: Password must be at least 8 characters long.", file=sys.stderr)
        return False

    if len(password) > 128:
        print("[!] Error: Password cannot exceed 128 characters.", file=sys.stderr)
        return False

    owns_session = False
    if db_session is not None:
        db = db_session
    else:
        db = SessionLocal()
        owns_session = True

    try:
        # Check if email is already registered
        existing_user = db.query(User).filter(User.email == clean_email).first()
        if existing_user:
            if existing_user.role.lower() == "administrator":
                if not existing_user.is_active:
                    print(
                        f"[!] Security Error: Administrator account '{clean_email}' exists but is deactivated. "
                        "Reactivation must occur via explicit administrative operations, not bootstrap provisioning.",
                        file=sys.stderr,
                    )
                    return False
                print(
                    f"[+] Idempotency Notice: Administrator account '{clean_email}' already exists and is active. "
                    "Existing password and credentials remain intact."
                )
                return True
            else:
                print(
                    f"[!] Security Error: An account with email '{clean_email}' already exists with role '{existing_user.role}'. "
                    "Administrator provisioning cannot alter existing user roles.",
                    file=sys.stderr,
                )
                return False

        # Create new department administrator
        new_admin = User(
            email=clean_email,
            full_name=clean_name,
            hashed_password=hash_password(password),
            role="administrator",
            department=clean_dept,
            is_active=True,
        )
        db.add(new_admin)
        db.flush()

        log_audit(
            db=db,
            actor_id=new_admin.id,
            action_type="admin_account_provisioned",
            category="ADMIN",
            entity_type="USER",
            entity_id=new_admin.id,
            description=f"Administrator '{clean_email}' provisioned via CLI bootstrap tool",
            new_value={"email": clean_email, "role": "administrator", "department": clean_dept},
        )
        db.commit()
        print(f"[+] Success: Administrator account '{clean_email}' (Department: {clean_dept}) provisioned successfully.")
        return True
    except Exception as exc:
        db.rollback()
        print(f"[!] Critical Error during administrator provisioning: {exc}", file=sys.stderr)
        return False
    finally:
        if owns_session:
            db.close()


def main():
    parser = argparse.ArgumentParser(description="NexaVault Administrator Bootstrap Tool")
    parser.add_argument("--email", required=True, help="Administrator email address")
    parser.add_argument("--name", required=True, help="Administrator full name")
    parser.add_argument("--dept", required=True, help="Assigned department code (e.g. CS, AI, ECE)")
    parser.add_argument("--password", default=None, help="Password (optional; if omitted, prompt or ADMIN_INITIAL_PASSWORD env var used)")

    args = parser.parse_args()
    success = bootstrap_administrator(
        email=args.email,
        full_name=args.name,
        department=args.dept,
        password=args.password,
    )
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
