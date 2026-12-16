#!/usr/bin/env python3
"""
Non-Destructive MongoDB Phone Audit & Safe E.164 Normalisation Script for LUNA ABAYAS.

- READ-ONLY by default: scans `customers` (including nested `addresses`) and `orders`
  (`customer_snapshot.phone`) in MongoDB `abaya_store` to report malformed numbers
  such as duplicated Bahrain prefixes (`+973 97337755046` -> `+97337755046`).
- NEVER deletes records or modifies unrelated customer fields.
- Applies safe corrections ONLY when run explicitly with `--apply` (and optional `--email`).

Usage (run inside your local MacBook virtual environment):
    cd django_project
    # 1. Dry-run audit (read-only):
    python scripts/audit_and_fix_phones.py
    # 2. Apply safe E.164 normalisation after reviewing the audit output:
    python scripts/audit_and_fix_phones.py --apply
    # Or limit to a single customer email:
    python scripts/audit_and_fix_phones.py --email a202403099@gmail.com --apply
"""

from __future__ import annotations

import argparse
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

from apps.core.mongo import get_db  # noqa: E402
from apps.core.phone_validation import inspect_malformed_phone  # noqa: E402


def audit_and_optionally_fix(*, apply_changes: bool, email_filter: str = "") -> None:
    db = get_db()
    now = datetime.now(timezone.utc)
    query = {"email": email_filter.strip().lower()} if email_filter.strip() else {}

    print(f"=== LUNA ABAYAS MongoDB Phone Audit ({'APPLY MODE' if apply_changes else 'READ-ONLY DRY RUN'}) ===")
    cust_issues = 0
    cust_fixed = 0

    for cust in db.customers.find(query, {"password_hash": 0}):
        raw_phone = cust.get("phone", "")
        report = inspect_malformed_phone(raw_phone)
        updates: dict = {}

        if report["status"] not in ("canonical", "empty"):
            cust_issues += 1
            print(
                f"[CUSTOMER] {cust.get('full_name')} <{cust.get('email')}> | "
                f"stored={raw_phone!r} | status={report['status']} | "
                f"suggested={report.get('suggested_e164')!r} | reason={report.get('reason')}"
            )
            if apply_changes and report.get("suggested_e164"):
                updates["phone"] = report["suggested_e164"]
                updates["phone_digits"] = report["suggested_e164"].lstrip("+")
                if report.get("country_iso"):
                    updates["phone_country"] = report["country_iso"]

        # Check saved addresses
        raw_addresses = cust.get("addresses") or []
        addr_changed = False
        new_addresses = []
        for idx, addr in enumerate(raw_addresses):
            addr_copy = dict(addr)
            a_rep = inspect_malformed_phone(addr_copy.get("phone", ""))
            if a_rep["status"] not in ("canonical", "empty"):
                cust_issues += 1
                print(
                    f"  [ADDRESS #{idx}] label={addr_copy.get('label')!r} | "
                    f"stored={addr_copy.get('phone')!r} | status={a_rep['status']} | "
                    f"suggested={a_rep.get('suggested_e164')!r}"
                )
                if apply_changes and a_rep.get("suggested_e164"):
                    addr_copy["phone"] = a_rep["suggested_e164"]
                    if a_rep.get("country_iso"):
                        addr_copy["phone_country"] = a_rep["country_iso"]
                    addr_changed = True
            new_addresses.append(addr_copy)

        if addr_changed:
            updates["addresses"] = new_addresses

        if updates and apply_changes:
            updates["updated_at"] = now
            db.customers.update_one({"_id": cust["_id"]}, {"$set": updates})
            cust_fixed += 1

    order_query = (
        {"$or": [{"customer_snapshot.email": email_filter.strip().lower()}, {"customer_info.email": email_filter.strip().lower()}]}
        if email_filter.strip()
        else {}
    )
    order_issues = 0
    order_fixed = 0
    for ord_doc in db.orders.find(order_query):
        snap = ord_doc.get("customer_snapshot") or ord_doc.get("customer_info") or {}
        raw_phone = snap.get("phone", "")
        report = inspect_malformed_phone(raw_phone)
        if report["status"] not in ("canonical", "empty"):
            order_issues += 1
            print(
                f"[ORDER {ord_doc.get('order_number')}] stored={raw_phone!r} | "
                f"status={report['status']} | suggested={report.get('suggested_e164')!r}"
            )
            if apply_changes and report.get("suggested_e164"):
                db.orders.update_one(
                    {"_id": ord_doc["_id"]},
                    {
                        "$set": {
                            "customer_snapshot.phone": report["suggested_e164"],
                            "customer_info.phone": report["suggested_e164"],
                            "updated_at": now,
                        }
                    },
                )
                order_fixed += 1

    print(
        f"\nSummary: customer/address issues={cust_issues}, order issues={order_issues}. "
        + (f"Updated {cust_fixed} customer doc(s) and {order_fixed} order doc(s)." if apply_changes else "No changes made (dry run).")
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit and safely normalise GCC phone numbers in MongoDB.")
    parser.add_argument("--apply", action="store_true", help="Apply verified E.164 normalisations to MongoDB.")
    parser.add_argument("--email", default="", help="Optional customer email filter.")
    args = parser.parse_args()
    audit_and_optionally_fix(apply_changes=args.apply, email_filter=args.email)


if __name__ == "__main__":
    main()
