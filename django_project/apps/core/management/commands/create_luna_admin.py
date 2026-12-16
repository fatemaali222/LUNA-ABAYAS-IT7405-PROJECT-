"""
Management command to create or update an RBAC Administrator in MongoDB `admin_users`.

Usage:
    python manage.py create_luna_admin --username admin --email admin@luna-abayas.bh --password YourSecurePassword
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.core.mongo import ensure_indexes
from apps.core.repositories import AdminUserRepository


class Command(BaseCommand):
    help = "Create or update an Atelier Administrator account in MongoDB (abaya_store.admin_users)."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True, help="Unique admin username")
        parser.add_argument("--email", required=True, help="Unique admin email")
        parser.add_argument("--full-name", default="LUNA Atelier Admin", help="Display name")
        parser.add_argument("--password", required=True, help="Password (stored hashed via PBKDF2)")
        parser.add_argument(
            "--role",
            default="super_admin",
            choices=list(AdminUserRepository.ALLOWED_ROLES),
            help="Administrator role",
        )

    def handle(self, *args, **options):
        ensure_indexes()
        doc = AdminUserRepository.create_or_update_admin(
            username=options["username"],
            email=options["email"],
            full_name=options["full_name"],
            password=options["password"],
            role=options["role"],
            is_active=True,
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Administrator '{doc.get('username')}' ({doc.get('role')}) saved in MongoDB `admin_users`."
            )
        )
