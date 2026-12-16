"""
Non-destructive management command to ensure every existing Ready-to-Wear abaya
variant in MongoDB (`abaya_store.products`) has verified positive stock strictly
above its low-stock alert threshold for storefront testing.

Usage:
    python manage.py set_rtw_stock_available
    python manage.py set_rtw_stock_available --buffer 5
    python manage.py set_rtw_stock_available --dry-run

Guarantees:
  - Never deletes or recreates products, collections, categories, Shila records, or orders.
  - Never alters prices, descriptions, images, colours, sizes, or low-stock thresholds.
  - Preserves any existing variant stock that is already strictly above its threshold.
  - Updates top-level `stock_quantity` to the exact sum of verified variants and aligns
    `is_available` so Inventory Listing, Edit Form, Dashboard, and Storefront all agree.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.core.inventory_repository import InventoryRepository


class Command(BaseCommand):
    help = "Set all existing Ready-to-Wear abaya colour × Gulf size variants to available stock strictly above their low-stock alert thresholds."

    def add_arguments(self, parser):
        parser.add_argument(
            "--buffer",
            type=int,
            default=5,
            help="Units above each variant's low-stock alert threshold to assign when below/at threshold (default: 5; e.g. threshold 5 -> 10 pcs).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview what would be updated without modifying MongoDB.",
        )

    def handle(self, *args, **options):
        buffer_above = max(1, int(options.get("buffer") or 5))
        dry_run = bool(options.get("dry_run", False))

        mode_label = "DRY RUN" if dry_run else "LIVE UPDATE"
        self.stdout.write(
            f"=== LUNA ABAYAS — Set All RTW Variants In Stock Above Threshold ({mode_label}) ==="
        )

        report = InventoryRepository.set_all_rtw_variants_in_stock_above_threshold(
            buffer_above_threshold=buffer_above,
            dry_run=dry_run,
            actor="CLI (set_rtw_stock_available)",
        )

        for row in report["products_summary"]:
            status_tag = "UPDATED" if row["updated"] else "OK"
            self.stdout.write(
                f"  [{status_tag}] {row['name']} ({row['slug']}): "
                f"{row['previous_total']} -> {row['new_total']} pcs across {row['variant_count']} variant(s) "
                f"(min variant={row['min_variant_stock']} pcs, max threshold={row['max_threshold']}, "
                f"variants_updated={row['variants_updated']})"
            )

        summary_line = (
            f"Scanned {report['products_scanned']} RTW product(s) ({report['variants_total']} variant(s)); "
            f"updated {report['products_updated']} product(s) and {report['variants_updated']} variant(s)."
        )
        if dry_run:
            self.stdout.write(self.style.WARNING(f"[DRY RUN] {summary_line}"))
        else:
            self.stdout.write(self.style.SUCCESS(summary_line))
