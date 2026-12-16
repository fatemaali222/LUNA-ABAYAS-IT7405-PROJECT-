#!/usr/bin/env python3
"""
Safe Administrator Account Inspector & Optional Non-Destructive Email Sync for LUNA ABAYAS.

Connects to your live MongoDB `abaya_store` database via Django's configured settings.
- READ-ONLY by default: inspects `admin_users` and `customers` without modifying or resetting anything.
- NEVER hardcodes, logs, or prints any password or PBKDF2 hash.
- Optional `--link-existing-username lunaadmin --email <email>`: safely updates ONLY the `email`
  field on the existing `lunaadmin` record (preserving its PBKDF2 password_hash, role, and _id,
  and refusing to create duplicates).
- Optional `--verify-login`: prompts securely via `getpass` (hidden terminal input) and tests BOTH
  PBKDF2 verification in MongoDB `admin_users` AND full Django `Client` POST `/api/auth/login/` ->
  `/atelier-admin/dashboard/` redirection.

Usage (run inside your local MacBook virtual environment):
    cd django_project
    python scripts/verify_admin_account.py --email a202403099@gmail.com
    python scripts/verify_admin_account.py --email a202403099@gmail.com --verify-login
    # Only if `lunaadmin` currently has a different email and you explicitly want to link it:
    python scripts/verify_admin_account.py --link-existing-username lunaadmin --email a202403099@gmail.com
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.test import Client  # noqa: E402

from apps.core.mongo import get_db  # noqa: E402
from apps.core.repositories import AdminUserRepository  # noqa: E402


def inspect_admin(email: str) -> tuple[dict | None, dict | None]:
    db = get_db()
    norm_email = email.strip().lower()

    by_email = AdminUserRepository.find_by_identifier(norm_email, include_hash=True)
    by_lunaadmin = AdminUserRepository.find_by_identifier("lunaadmin", include_hash=True)

    print("=== LUNA ABAYAS — MongoDB `admin_users` Inspection ===")
    print(f"Target email: {norm_email}")

    if by_email:
        pw_hash = str(by_email.get("password_hash") or "")
        print(f"Found in `admin_users` by email: YES")
        print(f"  username        : {by_email.get('username')}")
        print(f"  email           : {by_email.get('email')}")
        print(f"  role            : {by_email.get('role')}")
        print(f"  is_active       : {by_email.get('is_active')}")
        print(f"  has_pbkdf2_hash : {pw_hash.startswith('pbkdf2_')}")
        print(f"  matches lunaadmin: {str(by_email.get('username', '')).lower() == 'lunaadmin'}")
    else:
        print(f"Found in `admin_users` by email: NO")

    if by_lunaadmin and (not by_email or by_lunaadmin.get("_id") != by_email.get("_id")):
        pw_hash = str(by_lunaadmin.get("password_hash") or "")
        print("\nExisting `lunaadmin` record in `admin_users`:")
        print(f"  username        : {by_lunaadmin.get('username')}")
        print(f"  email           : {by_lunaadmin.get('email')!r}")
        print(f"  role            : {by_lunaadmin.get('role')}")
        print(f"  is_active       : {by_lunaadmin.get('is_active')}")
        print(f"  has_pbkdf2_hash : {pw_hash.startswith('pbkdf2_')}")
        print(
            "\nMISMATCH DETECTED: `lunaadmin` currently has a different email.\n"
            "To safely attach your email to the existing `lunaadmin` record WITHOUT creating a duplicate\n"
            "or resetting your password, run:\n"
            f"  python scripts/verify_admin_account.py --link-existing-username lunaadmin --email {norm_email}"
        )

    cust_conflict = db.customers.find_one({"email": norm_email}, {"password_hash": 0})
    if cust_conflict:
        print(
            "\nNOTE: A customer document with this email also exists in `customers`.\n"
            "UnifiedAuthRepository is hardened to check `admin_users` first and NEVER fall through to `customers`."
        )

    return by_email, by_lunaadmin


def link_email_to_existing_admin(username: str, new_email: str) -> None:
    db = get_db()
    norm_username = username.strip().lower()
    norm_email = new_email.strip().lower()

    existing_admin = AdminUserRepository.find_by_identifier(norm_username, include_hash=True)
    if not existing_admin:
        print(f"ERROR: No existing admin with username '{norm_username}' found in `admin_users`. Aborted.")
        sys.exit(1)

    other_with_email = AdminUserRepository.find_by_identifier(norm_email)
    if other_with_email and other_with_email.get("_id") != existing_admin.get("_id"):
        print(
            f"ERROR: Email '{norm_email}' is already assigned to another admin record "
            f"(username={other_with_email.get('username')}). Refusing to overwrite or duplicate."
        )
        sys.exit(1)

    db.admin_users.update_one(
        {"_id": existing_admin["_id"]},
        {"$set": {"email": norm_email, "updated_at": datetime.now(timezone.utc)}},
    )
    print(
        f"SUCCESS: Updated email on existing `{existing_admin.get('username')}` record to `{norm_email}`.\n"
        "Password hash, role, is_active, and _id were preserved untouched (zero duplicates created)."
    )


def verify_live_login(email: str) -> None:
    password = getpass.getpass(f"Enter password for {email} (input hidden, not stored): ")
    client = Client()

    res = client.post(
        "/api/auth/login/",
        data=json.dumps({"identifier": email, "password": password}),
        content_type="application/json",
    )
    print(f"\nPOST /api/auth/login/ -> HTTP {res.status_code}")
    payload = res.json()
    print(json.dumps(payload, indent=2))

    if res.status_code != 200 or payload.get("role") != "admin":
        print("FAILED: Account was NOT authenticated as an administrator.")
        sys.exit(1)

    dash = client.get(payload.get("redirect_url", "/atelier-admin/dashboard/"))
    print(f"GET {payload.get('redirect_url')} -> HTTP {dash.status_code}")
    if dash.status_code == 200:
        print("SUCCESS: Unified login authenticated admin via PBKDF2 and accessed /atelier-admin/dashboard/.")
    else:
        print("WARNING: Login succeeded, but dashboard returned non-200 status.")
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect and verify LUNA Abayas MongoDB administrator account.")
    parser.add_argument("--email", required=True, help="Administrator email to inspect/verify.")
    parser.add_argument(
        "--link-existing-username",
        default="",
        help="Safely update ONLY the email field of an existing admin_users username (e.g., lunaadmin).",
    )
    parser.add_argument(
        "--verify-login",
        action="store_true",
        help="Prompt for password securely and test unified login + /atelier-admin/dashboard/ redirect.",
    )
    args = parser.parse_args()

    if args.link_existing_username:
        link_email_to_existing_admin(args.link_existing_username, args.email)

    inspect_admin(args.email)

    if args.verify_login:
        verify_live_login(args.email)


if __name__ == "__main__":
    main()
