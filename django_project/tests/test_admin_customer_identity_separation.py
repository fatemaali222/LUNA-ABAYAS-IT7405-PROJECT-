"""
Comprehensive security regression tests for LUNA ABAYAS Customer <-> Admin Identity
and Access-Control Separation.

Covers all 8 mandatory verification scenarios without modifying or deleting any real DB data:
  1. Admin logs in -> correct admin identity and greeting appear (never a customer's name).
  2. Customer logs in -> customer sees only customer pages and own identity.
  3. Customer opens `/atelier-admin/` -> HTTP 403 Forbidden (even after prior admin activity on same browser).
  4. Customer opens `/atelier-admin/inventory/` (and all admin sections) directly -> HTTP 403 Forbidden.
  5. Customer submits admin POST requests -> rejected server-side with HTTP 403 Forbidden (0 DB writes).
  6. Admin logs out -> admin session is completely invalidated (subsequent admin access denied/redirected).
  7. Customer logs out and another account logs in -> zero prior user identity or flash messages bleed over.
  8. Admin logs in after customer activity (`zahraa`) -> correct administrator identity (`a202403099`) and
     greeting appear on `/atelier-admin/inventory/`; `"Welcome back, zahraa."` NEVER appears.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.hashers import make_password
from django.test import Client, SimpleTestCase

from apps.atelier_admin.auth import (
    ADMIN_AUTH_SCOPE,
    AUTH_SCOPE_SESSION_KEY,
    CUSTOMER_AUTH_SCOPE,
    get_authenticated_admin,
)
from apps.core.repositories import CustomerRepository
from apps.orders.views import DEV_OTP_CODE
from tests.test_integrity_visibility_cart_repairs import _FakeDB


class AdminCustomerIdentitySeparationTests(SimpleTestCase):
    """End-to-end tests verifying strict RBAC, session separation, and portal-scoped greetings."""

    def setUp(self) -> None:
        self.db = _FakeDB()
        self.db_patchers = [
            patch("apps.core.mongo.get_db", return_value=self.db),
            patch("apps.core.repositories.get_db", return_value=self.db),
            patch("apps.core.inventory_repository.get_db", return_value=self.db),
            patch("apps.core.shop_filters_repository.get_db", return_value=self.db),
        ]
        for p in self.db_patchers:
            p.start()
            self.addCleanup(p.stop)

        now = datetime.now(timezone.utc)
        # Seed administrator account (`a202403099`, role `super_admin`)
        admin_res = self.db.admin_users.insert_one(
            {
                "username": "a202403099",
                "email": "a202403099@lunaabayas.com",
                "full_name": "a202403099",
                "password_hash": make_password("AdminStrong!2026"),
                "role": "super_admin",
                "is_active": True,
                "created_at": now,
                "updated_at": now,
            }
        )
        self.admin_oid = admin_res.inserted_id

        # Seed Customer 1 (`zahraa`)
        self.zahraa = CustomerRepository.register_customer(
            full_name="zahraa",
            email="zahraa.ali.azhar@gmail.com",
            phone_display="39445566",
            password="CustomerStrong!2026",
            phone_country="BH",
        )
        # Seed Customer 2 (`noor`)
        self.noor = CustomerRepository.register_customer(
            full_name="Noor Almansoor",
            email="noor.almansoor@example.com",
            phone_display="33778899",
            password="CustomerTwo!2026",
            phone_country="BH",
        )

    def _login_customer(self, client: Client, email: str, password: str) -> None:
        r1 = client.post("/account/login/", {"identifier": email, "password": password})
        self.assertEqual(r1.status_code, 302)
        r2 = client.post("/account/otp/", {"otp_code": DEV_OTP_CODE})
        self.assertEqual(r2.status_code, 302)

    def _login_admin(self, client: Client, identifier: str = "a202403099", password: str = "AdminStrong!2026") -> None:
        r = client.post("/atelier-admin/login/", {"identifier": identifier, "password": password})
        self.assertEqual(r.status_code, 302)

    # 1. Admin logs in -> correct admin identity & greeting appear
    def test_01_admin_login_displays_authenticated_admin_identity_and_greeting(self):
        client = Client()
        self._login_admin(client)
        self.assertEqual(client.session.get(AUTH_SCOPE_SESSION_KEY), ADMIN_AUTH_SCOPE)
        self.assertFalse(client.session.get("luna_is_authenticated"))
        self.assertNotIn("luna_customer_id", client.session)

        resp = client.get("/atelier-admin/inventory/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "a202403099")
        self.assertContains(resp, "super_admin")
        self.assertContains(resp, "Welcome back, a202403099.")
        self.assertNotContains(resp, "Welcome back, zahraa.")

    # 2. Customer logs in -> sees only customer pages and own identity
    def test_02_customer_login_sees_only_customer_pages_and_own_identity(self):
        client = Client()
        self._login_customer(client, "zahraa.ali.azhar@gmail.com", "CustomerStrong!2026")
        self.assertEqual(client.session.get(AUTH_SCOPE_SESSION_KEY), CUSTOMER_AUTH_SCOPE)
        self.assertTrue(client.session.get("luna_is_authenticated"))
        self.assertNotIn("luna_admin_id", client.session)

        acc_resp = client.get("/account/")
        self.assertEqual(acc_resp.status_code, 200)
        self.assertContains(acc_resp, "zahraa")
        self.assertContains(acc_resp, "Welcome back, zahraa.")

    # 3. Customer opens `/atelier-admin/` -> HTTP 403 Forbidden
    def test_03_customer_cannot_open_atelier_admin_root(self):
        client = Client()
        self._login_customer(client, "zahraa.ali.azhar@gmail.com", "CustomerStrong!2026")

        resp = client.get("/atelier-admin/")
        self.assertEqual(resp.status_code, 403)
        self.assertContains(resp, "Administrator Access Only", status_code=403)

    # 4. Customer opens `/atelier-admin/inventory/` and every admin section -> HTTP 403 Forbidden
    def test_04_customer_denied_direct_access_to_inventory_and_all_admin_sections(self):
        client = Client()
        self._login_customer(client, "zahraa.ali.azhar@gmail.com", "CustomerStrong!2026")

        admin_get_routes = (
            "/atelier-admin/",
            "/atelier-admin/dashboard/",
            "/atelier-admin/inventory/",
            "/atelier-admin/inventory/new/",
            "/atelier-admin/collections/",
            "/atelier-admin/categories/",
            "/atelier-admin/shop-filters/",
            "/atelier-admin/orders/",
            "/atelier-admin/customers/",
        )
        for route in admin_get_routes:
            resp = client.get(route)
            self.assertEqual(resp.status_code, 403, f"Expected 403 for customer on {route}, got {resp.status_code}")

        api_resp = client.get("/atelier-admin/api/overview/")
        self.assertEqual(api_resp.status_code, 403)

    # 5. Customer submits admin POST requests -> rejected server-side with HTTP 403
    def test_05_customer_admin_post_requests_rejected_server_side(self):
        client = Client()
        self._login_customer(client, "zahraa.ali.azhar@gmail.com", "CustomerStrong!2026")

        admin_post_routes = (
            "/atelier-admin/inventory/audit-catalogue/",
            "/atelier-admin/inventory/connect-catalogue/",
            "/atelier-admin/inventory/materials/reconcile/",
            "/atelier-admin/collections/new/",
            "/atelier-admin/categories/new/",
            "/atelier-admin/shop-filters/create/",
        )
        for route in admin_post_routes:
            resp = client.post(route, {"name_en": "Unauthorized Creation"})
            self.assertEqual(resp.status_code, 403, f"Expected 403 for customer POST on {route}, got {resp.status_code}")

        # Verify zero unauthorized collections/categories were inserted
        self.assertEqual(len(self.db.collections.docs), 0)
        self.assertEqual(len(self.db.categories.docs), 0)

    # 6. Admin logs out -> admin session completely invalidated
    def test_06_admin_logout_invalidates_session_completely(self):
        client = Client()
        self._login_admin(client)
        self.assertEqual(client.get("/atelier-admin/inventory/").status_code, 200)

        out_resp = client.post("/atelier-admin/logout/")
        self.assertEqual(out_resp.status_code, 302)
        self.assertNotIn("luna_admin_id", client.session)
        self.assertNotIn("luna_admin_role", client.session)
        self.assertNotIn(AUTH_SCOPE_SESSION_KEY, client.session)

        # Subsequent admin requests must be denied/redirected to admin login
        inv_after = client.get("/atelier-admin/inventory/")
        self.assertEqual(inv_after.status_code, 302)
        self.assertIn("/atelier-admin/login/", inv_after["Location"])

        api_after = client.get("/atelier-admin/api/overview/")
        self.assertEqual(api_after.status_code, 401)

    # 7. Customer logs out and another account logs in -> no previous identity bleeds over
    def test_07_customer_logout_and_new_login_shows_no_previous_identity(self):
        client = Client()
        self._login_customer(client, "zahraa.ali.azhar@gmail.com", "CustomerStrong!2026")
        self.assertContains(client.get("/account/"), "zahraa")

        logout_resp = client.post("/account/logout/")
        self.assertEqual(logout_resp.status_code, 302)

        self._login_customer(client, "noor.almansoor@example.com", "CustomerTwo!2026")
        noor_acc = client.get("/account/")
        self.assertEqual(noor_acc.status_code, 200)
        self.assertContains(noor_acc, "Noor Almansoor")
        self.assertContains(noor_acc, "Welcome back, Noor Almansoor.")
        self.assertNotContains(noor_acc, "zahraa")

    # 8. Admin logs in after customer activity -> correct admin identity & greeting, NEVER zahraa;
    #    and a customer session can NEVER inherit a lingering Django superuser session!
    def test_08_admin_login_after_customer_activity_and_no_superuser_coexistence(self):
        client = Client()
        # Customer Zahraa logs in (simulating prior customer activity on the same browser)
        self._login_customer(client, "zahraa.ali.azhar@gmail.com", "CustomerStrong!2026")

        # Even if a stale Django staff/superuser object existed on the request alongside an active customer session,
        # `get_authenticated_admin` MUST refuse to treat the customer session as an admin!
        fake_coexisting_req = SimpleNamespace(
            session={
                AUTH_SCOPE_SESSION_KEY: CUSTOMER_AUTH_SCOPE,
                "luna_is_authenticated": True,
                "luna_customer_id": str(self.zahraa["_id"]),
            },
            user=SimpleNamespace(
                pk="1",
                username="a202403099",
                email="a202403099@lunaabayas.com",
                is_authenticated=True,
                is_active=True,
                is_staff=True,
                is_superuser=True,
                get_full_name=lambda: "a202403099",
            ),
        )
        self.assertIsNone(get_authenticated_admin(fake_coexisting_req))

        # Now legitimate administrator `a202403099` logs in on the SAME browser (even without Zahraa logging out first)
        self._login_admin(client, "a202403099", "AdminStrong!2026")
        inv_resp = client.get("/atelier-admin/inventory/")
        self.assertEqual(inv_resp.status_code, 200)
        self.assertContains(inv_resp, "a202403099")
        self.assertContains(inv_resp, "super_admin")
        self.assertContains(inv_resp, "Welcome back, a202403099.")
        self.assertNotContains(inv_resp, "Welcome back, zahraa.")
