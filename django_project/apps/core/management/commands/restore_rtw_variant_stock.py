"""
Narrowly scoped Ready-to-Wear variant inventory restoration command.

Sets every existing colour × Gulf-size variant in MongoDB (`abaya_store.products`)
to exactly 10 pieces, backs up affected inventory fields to JSON BEFORE writing,
preserves all existing colours/sizes/variant identities (never invents new ones),
preserves all existing stock thresholds, low-stock thresholds, reorder levels, and
other inventory settings completely untouched, syncs parent `stock_quantity` totals
and `is_available`, and prints a post-update verification report read directly from
MongoDB.

Usage (inside activated .venv in django_project/):
    # 1. Preview first (read-only):
    python manage.py restore_rtw_variant_stock --dry-run

    # 2. Run live restoration (creates automatic timestamped JSON backup first):
    python manage.py restore_rtw_variant_stock
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.core.inventory_repository import InventoryRepository


class Command(BaseCommand):
    help = (
        "Back up RTW inventory fields, set every existing Ready-to-Wear colour × Gulf-size "
        "variant to exactly 10 pieces without inventing combinations or altering any "
        "thresholds/reorder levels, sync parent stock totals and availability, and verify "
        "consistency directly against MongoDB."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--quantity",
            type=int,
            default=10,
            help="Exact stock quantity to set on every existing RTW variant (default: 10).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Inspect existing MongoDB records and preview changes without writing.",
        )
        parser.add_argument(
            "--backup-path",
            default="",
            help="Optional custom path for the pre-update JSON backup file.",
        )

    def handle(self, *args, **options):
        qty = max(1, int(options.get("quantity") or 10))
        dry_run = bool(options.get("dry_run", False))
        custom_backup = str(options.get("backup_path") or "").strip()

        if dry_run:
            backup_path = None
        elif custom_backup:
            backup_path = custom_backup
        else:
            ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            backup_path = str(Path(settings.BASE_DIR) / "backups" / f"rtw_inventory_backup_{ts}.json")

        mode_label = "DRY RUN (READ-ONLY)" if dry_run else "LIVE RESTORATION"
        self.stdout.write(f"=== LUNA ABAYAS — STAGE 2: RTW Variant Stock Restoration ({mode_label}) ===")

        report = InventoryRepository.restore_existing_rtw_variants_to_exact_stock(
            target_quantity=qty,
            dry_run=dry_run,
            backup_path=backup_path,
            actor="CLI (restore_rtw_variant_stock)",
            record_audit_log=True,
        )

        self.stdout.write(f"Connected MongoDB database            : {report['database_name']}")
        if report["backup_file"]:
            self.stdout.write(self.style.SUCCESS(f"Pre-update backup saved to: {report['backup_file']}"))

        for row in report["products_summary"]:
            if row["missing_variants"]:
                tag = "MISSING VARIANTS"
                self.stdout.write(
                    self.style.WARNING(
                        f"  [{tag}] {row['name']} ({row['slug']}): no existing colour-size variant records (untouched)"
                    )
                )
            else:
                tag = "WOULD UPDATE" if (dry_run and row["updated"]) else ("UPDATED" if row["updated"] else "UNCHANGED")
                self.stdout.write(
                    f"  [{tag}] {row['name']} ({row['slug']}): "
                    f"{row['previous_total']} -> {row['new_total']} pcs across {row['variant_count']} existing variant(s) "
                    f"(variants_updated={row['variants_updated']})"
                )

        self.stdout.write("\n=== STAGE 2 POST-UPDATE MONGODB VERIFICATION REPORT ===")
        self.stdout.write(f"0. Target MongoDB database            : {report['database_name']}")
        self.stdout.write(f"1. Products inspected                 : {report['products_inspected']}")
        self.stdout.write(
            f"2. Products {'eligible for update' if dry_run else 'updated':<25}: {report['products_updated']}"
        )
        self.stdout.write(
            f"3. Existing variants {'to update' if dry_run else 'updated':<16}: {report['variants_updated']}"
        )
        self.stdout.write(
            f"4. Variants with exactly {qty} units     : "
            f"{report['variants_with_exact_target']} / {report['total_existing_variants']}"
        )
        if report["unverified_variants_remaining"] == 0:
            self.stdout.write(self.style.SUCCESS("5. Unverified variants remaining      : 0 (None)"))
        else:
            self.stdout.write(
                self.style.WARNING(
                    f"5. Unverified variants remaining      : {report['unverified_variants_remaining']}"
                )
            )
        if report["duplicate_variant_count"] == 0:
            self.stdout.write(self.style.SUCCESS("6. Duplicate variants found           : 0 (None)"))
        else:
            self.stdout.write(
                self.style.ERROR(
                    f"6. Duplicate variants found           : {report['duplicate_variant_count']} "
                    f"({report['duplicate_variant_slugs']})"
                )
            )
        if report["all_colour_size_combinations_covered"]:
            self.stdout.write(self.style.SUCCESS("7. Every colour × size has a variant  : YES"))
        else:
            self.stdout.write(
                self.style.WARNING(
                    f"7. Every colour × size has a variant  : NO ({len(report['incomplete_coverage_slugs'])} incomplete)"
                )
            )
        if report["all_thresholds_preserved"]:
            self.stdout.write(self.style.SUCCESS("8. All thresholds preserved untouched : YES"))
        else:
            self.stdout.write(
                self.style.ERROR(
                    f"8. All thresholds preserved untouched : NO ({report['threshold_mismatch_slugs']})"
                )
            )
        self.stdout.write(f"9. Audit logs appended (inventory_logs): {report['audit_logs_recorded']}")

        missing = report["products_missing_variants"]
        if missing:
            self.stdout.write(
                self.style.WARNING(
                    f"10. Products missing variant records  : {len(missing)} -> "
                    + ", ".join(f"{m['name']} ({m['slug']})" for m in missing)
                )
            )
        else:
            self.stdout.write(self.style.SUCCESS("10. Products missing variant records  : 0 (None)"))

        if report["all_totals_match_variant_sums"]:
            self.stdout.write(self.style.SUCCESS("11. Product totals == sum of variants : YES"))
        else:
            self.stdout.write(
                self.style.ERROR(
                    f"11. Product totals == sum of variants : NO ({report['total_mismatch_slugs']})"
                )
            )

        if report["storefront_and_admin_consistent"]:
            self.stdout.write(self.style.SUCCESS("12. Storefront & Admin consistent     : YES"))
        else:
            self.stdout.write(
                self.style.ERROR(
                    "12. Storefront & Admin consistent     : NO -> "
                    + "; ".join(report["consistency_mismatches"])
                )
            )
