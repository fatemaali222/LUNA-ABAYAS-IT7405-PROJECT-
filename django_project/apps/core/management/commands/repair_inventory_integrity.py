"""
Non-destructive MongoDB inventory & catalogue integrity repair command.

Usage:
    python manage.py repair_inventory_integrity
    python manage.py repair_inventory_integrity --connect-catalogue

Actions (all idempotent and non-destructive):
1. Reconciles duplicate Shila & Fabric records in `abaya_store.inventory_materials`
   by canonical identity, re-linking purchase records, stock movements, Studio
   details, and custom-consumption references without discarding stock or history.
   Flags any conflicting non-zero balances for manual admin review rather than guessing.
2. Enforces MongoDB partial unique index on `inventory_materials.canonical_identity`.
3. Optionally connects any unregistered existing storefront abayas into MongoDB
   `abaya_store.products` with `stock_quantity: None` (unverified — never inventing stock).
4. Runs the non-destructive Catalogue Assignment Audit and prints an exact summary.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.core.inventory_repository import InventoryRepository
from apps.core.mongo import ensure_indexes
from apps.core.repositories import CatalogRepository


class Command(BaseCommand):
    help = "Reconcile duplicate Shila/fabric inventory records, enforce unique canonical index, and audit finished abayas non-destructively."

    def add_arguments(self, parser):
        parser.add_argument(
            "--connect-catalogue",
            action="store_true",
            help="Connect any missing existing storefront abayas into MongoDB products (with stock_quantity=None / Unverified, never inventing stock).",
        )

    def handle(self, *args, **options):
        self.stdout.write("=== LUNA ABAYAS — Non-Destructive Inventory & Catalogue Integrity Repair ===")

        reconcile_report = InventoryRepository.reconcile_duplicate_materials(
            actor="CLI (repair_inventory_integrity)"
        )
        InventoryRepository.ensure_initial_inventory_records()
        ensure_indexes()

        self.stdout.write(
            f"[1/3] Material Reconciliation: merged={reconcile_report.get('duplicates_merged', 0)}, "
            f"relinked_purchases={reconcile_report.get('purchases_relinked', 0)}, "
            f"relinked_movements={reconcile_report.get('movements_relinked', 0)}"
        )

        conflicts = reconcile_report.get("conflicts_flagged") or []
        if conflicts:
            self.stdout.write(
                self.style.WARNING(
                    f"      WARNING: {len(conflicts)} conflicting non-zero balance(s) flagged for manual admin review:"
                )
            )
            for conf in conflicts:
                self.stdout.write(f"      - {conf.get('canonical_identity')}: {conf.get('note')}")
        else:
            self.stdout.write(self.style.SUCCESS("      No conflicting non-zero duplicate balances detected."))

        summary = InventoryRepository.get_inventory_summary()
        self.stdout.write(
            f"      Active inventory counts -> Finished Abayas: {summary.get('finished_product_count', 0)}, "
            f"Shila Colours: {summary.get('shila_count', 0)}"
        )

        if options.get("connect_catalogue"):
            connect_report = CatalogRepository.connect_existing_storefront_catalogue(only_if_empty=False)
            self.stdout.write(
                f"[2/3] Catalogue Connection: connected={connect_report.get('connected_count', 0)}, "
                f"already_existing={connect_report.get('already_existing_count', 0)}"
            )
        else:
            connect_report = CatalogRepository.connect_existing_storefront_catalogue(only_if_empty=True)
            self.stdout.write(
                f"[2/3] Catalogue Check (only-if-empty): connected={connect_report.get('connected_count', 0)}, "
                f"already_existing={connect_report.get('already_existing_count', 0)}"
            )

        audit_report = CatalogRepository.audit_and_flag_catalogue()
        self.stdout.write(
            f"[3/3] Catalogue Audit: total_abayas={audit_report.get('total_products', 0)}, "
            f"complete={audit_report.get('complete_count', 0)}, "
            f"flagged_for_review={audit_report.get('flagged_count', 0)}, "
            f"unverified_stock={audit_report.get('unverified_stock_count', 0)}"
        )
        self.stdout.write(self.style.SUCCESS("Repair completed cleanly without deleting or fabricating records."))
