"""
STAGE 1 — Non-destructive Ready-to-Wear variant structure repair command.

Repairs existing finished abaya products in MongoDB (`abaya_store.products`) that are
missing colour × Gulf-size `variant_stock` records by generating one variant record per
existing `available_colours × available_sizes` combination:
  - Creates a complete timestamped pre-update JSON backup BEFORE any database write.
  - Preserves all existing product IDs, colours, sizes, names, prices, images,
    descriptions, categories, collections, SKUs, and `low_stock_threshold` values.
  - Never creates new products, new colours, new sizes, or duplicate variants.
  - Leaves newly added variant slots unverified (`stock_quantity: None`,
    `stock_unverified: True`) so Stage 1 never invents stock; Stage 2 sets every
    existing variant to exactly 10 units.
  - Safe to retry: idempotent with `submission_token` protection on `inventory_logs`.

Usage (inside activated .venv in django_project/):
    # 1. Preview Stage 1 (read-only):
    python manage.py connect_missing_rtw_variants --dry-run

    # 2. Run Stage 1 live (creates automatic timestamped JSON backup first):
    python manage.py connect_missing_rtw_variants
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.core.inventory_repository import InventoryRepository


class Command(BaseCommand):
    help = (
        "Stage 1: Back up product inventory fields and create missing colour × Gulf-size "
        "variant_stock records from each product's own existing available_colours × "
        "available_sizes without creating duplicate variants or inventing stock."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Inspect existing MongoDB products and preview Stage 1 repairs without writing.",
        )
        parser.add_argument(
            "--backup-path",
            default="",
            help="Optional custom path for the pre-update Stage 1 JSON backup file.",
        )

    def handle(self, *args, **options):
        dry_run = bool(options.get("dry_run", False))
        custom_backup = str(options.get("backup_path") or "").strip()

        if dry_run:
            backup_path = None
        elif custom_backup:
            backup_path = custom_backup
        else:
            ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            backup_path = str(
                Path(settings.BASE_DIR) / "backups" / f"rtw_stage1_variant_structure_backup_{ts}.json"
            )

        mode_label = "DRY RUN (READ-ONLY)" if dry_run else "LIVE REPAIR"
        self.stdout.write(f"=== LUNA ABAYAS — STAGE 1: Repair Missing RTW Variant Structures ({mode_label}) ===")

        report = InventoryRepository.repair_missing_rtw_variant_structures(
            dry_run=dry_run,
            backup_path=backup_path,
            actor="CLI (connect_missing_rtw_variants)",
            record_audit_log=True,
        )

        self.stdout.write(f"Connected MongoDB database            : {report['database_name']}")
        if report["backup_file"]:
            self.stdout.write(self.style.SUCCESS(f"Pre-update backup saved to: {report['backup_file']}"))

        for row in report["products_summary"]:
            if row["missing_metadata"]:
                self.stdout.write(
                    self.style.WARNING(
                        f"  [MISSING METADATA] {row['name']} ({row['slug']}): "
                        f"colours={row['colour_count']}, sizes={row['size_count']} (untouched)"
                    )
                )
            elif row["repaired"]:
                action_word = "WOULD ADD" if dry_run else "ADDED"
                self.stdout.write(
                    f"  [REPAIR] {row['name']} ({row['slug']}): "
                    f"{row['existing_variants']} existing -> {row['total_variants_after']} total "
                    f"({action_word} {row['variants_added']} variant(s) across "
                    f"{row['colour_count']} colour(s) × {row['size_count']} size(s))"
                )
            else:
                self.stdout.write(
                    f"  [COMPLETE] {row['name']} ({row['slug']}): "
                    f"{row['existing_variants']} existing variant(s) (untouched)"
                )

        self.stdout.write("\n=== STAGE 1 VERIFICATION REPORT ===")
        self.stdout.write(f"0. Target MongoDB database            : {report['database_name']}")
        self.stdout.write(f"1. Existing products inspected        : {report['products_inspected']}")
        self.stdout.write(
            f"2. Products {'eligible for repair' if dry_run else 'repaired':<22}: {report['products_repaired']}"
        )
        self.stdout.write(f"3. Products already complete          : {report['products_already_complete']}")
        self.stdout.write(
            f"4. Variant records {'to be created' if dry_run else 'created':<18}: {report['variants_added']}"
        )
        self.stdout.write(f"5. Existing variants currently in DB  : {report['existing_variants_in_db']}")
        self.stdout.write(f"6. Total variants after Stage 1       : {report['projected_total_variants_after']}")

        if report["duplicate_variant_count"] == 0:
            self.stdout.write(self.style.SUCCESS("7. Duplicate variants found           : 0 (None)"))
        else:
            self.stdout.write(
                self.style.ERROR(
                    f"7. Duplicate variants found           : {report['duplicate_variant_count']} "
                    f"({report['duplicate_variant_slugs']})"
                )
            )

        if dry_run:
            if report["projected_all_combinations_covered"]:
                self.stdout.write(
                    self.style.SUCCESS("8. All colour × size covered (proj.)  : YES")
                )
            else:
                self.stdout.write(
                    self.style.WARNING(
                        f"8. All colour × size covered (proj.)  : NO ({report['products_missing_metadata']})"
                    )
                )
        else:
            if report["all_colour_size_combinations_covered"]:
                self.stdout.write(self.style.SUCCESS("8. All colour × size covered (live)   : YES"))
            else:
                self.stdout.write(
                    self.style.ERROR(
                        f"8. All colour × size covered (live)   : NO ({report['incomplete_coverage_slugs']})"
                    )
                )

        if report["all_thresholds_preserved"]:
            self.stdout.write(self.style.SUCCESS("9. All thresholds preserved untouched : YES"))
        else:
            self.stdout.write(
                self.style.ERROR(
                    f"9. All thresholds preserved untouched : NO ({report['threshold_mismatch_slugs']})"
                )
            )
        self.stdout.write(f"10. Audit logs appended (inventory_logs): {report['audit_logs_recorded']}")
