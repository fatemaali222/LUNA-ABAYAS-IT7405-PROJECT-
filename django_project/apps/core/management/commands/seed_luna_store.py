"""
Management command wrapping scripts/seed_abaya_store.py for convenient VSCodium usage.

Usage:
    python manage.py seed_luna_store
"""

from __future__ import annotations

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Create MongoDB indexes and seed collections, 30 LUNA abayas, sample customer, admin, and demo order."

    def handle(self, *args, **options):
        from scripts.seed_abaya_store import seed

        seed()
        self.stdout.write(self.style.SUCCESS("LUNA Abayas MongoDB store seeded successfully."))
