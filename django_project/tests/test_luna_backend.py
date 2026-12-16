"""
Non-Destructive Automated Test Suite for LUNA ABAYAS (Django + MongoDB).

Runs cleanly against the live `abaya_store` MongoDB database WITHOUT modifying
or deleting existing production records or the existing `lunaadmin` super_admin.
All test records use unique `test-luna-*` prefixes and are cleaned up in tearDown.

Run on your local MacBook virtual environment:
    cd django_project
    python manage.py test tests.test_luna_backend --verbosity=2
"""

from __future__ import annotations

import ast
import json
import os
import re
import uuid
from pathlib import Path
from unittest import TestCase

import django
from django.conf import settings

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
if not settings.configured:
    django.setup()

from django.contrib.auth.hashers import check_password  # noqa: E402
from django.test import Client  # noqa: E402

from apps.core.mongo import ensure_indexes  # noqa: E402
from apps.core.repositories import (  # noqa: E402
    AdminUserRepository,
    CartRepository,
    CatalogRepository,
    CustomerRepository,
    OrderRepository,
    UnifiedAuthRepository,
)
from tests._mongo_test_isolation import MongoTestIsolationMixin  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PROJECT_ROOT.parent


class LunaBackendIntegrityTests(MongoTestIsolationMixin, TestCase):
    """Covers MongoDB-only configuration, unified login, OTP (12345), storefront APIs, checkout, and admin dashboard (runs on abaya_store_test)."""

    def setUp(self) -> None:
        self.db = self.get_isolated_test_db()
        self.tag = f"test-luna-{uuid.uuid4().hex[:8]}"
        self.client = Client()

        # Track IDs/slugs created by this test so tearDown removes ONLY test records
        self.created_admin_usernames: list[str] = []
        self.created_customer_emails: list[str] = []
        self.created_product_slugs: list[str] = []
        self.created_collection_slugs: list[str] = []
        self.created_category_slugs: list[str] = []
        self.created_order_numbers: list[str] = []
        self.created_cart_keys: list[str] = []

        # Create isolated test admin accounts (NEVER touches existing `lunaadmin`)
        self.active_admin_username = f"{self.tag}_admin"
        self.active_admin_email = f"{self.tag}_admin@lunaabayas.test"
        self.active_admin_password = "StrongAdminPassword!2026"
        AdminUserRepository.create_or_update_admin(
            username=self.active_admin_username,
            email=self.active_admin_email,
            full_name="Test Atelier Admin",
            password=self.active_admin_password,
            role="store_admin",
            is_active=True,
        )
        self.created_admin_usernames.append(self.active_admin_username)

        self.inactive_admin_username = f"{self.tag}_inactive"
        self.inactive_admin_email = f"{self.tag}_inactive@lunaabayas.test"
        self.inactive_admin_password = "InactiveAdminPassword!2026"
        AdminUserRepository.create_or_update_admin(
            username=self.inactive_admin_username,
            email=self.inactive_admin_email,
            full_name="Inactive Test Admin",
            password=self.inactive_admin_password,
            role="inventory_manager",
            is_active=False,
        )
        self.created_admin_usernames.append(self.inactive_admin_username)

        # Create an isolated test product for inventory/checkout/cancellation tests
        self.test_product_slug = f"{self.tag}-abaya"
        CatalogRepository.create_product(
            {
                "slug": self.test_product_slug,
                "name_en": "Test Atelier Abaya",
                "style": "Straight Cut",
                "sleeve_type": "Regular Sleeves",
                "material": "Crepe",
                "available_sizes": ["52", "54", "56"],
                "price_bhd": 45.0,
                "stock_quantity": 5,
                "low_stock_threshold": 2,
                "is_available": True,
                "description_en": "Isolated test product for automated verification.",
                "images": ["/assets/rtw/products/noor-abaya_black_front.jpg"],
            }
        )
        self.created_product_slugs.append(self.test_product_slug)

    def tearDown(self) -> None:
        if self.created_admin_usernames:
            self.db["admin_users"].delete_many({"username": {"$in": self.created_admin_usernames}})
        if self.created_customer_emails:
            cust_docs = list(self.db["customers"].find({"email": {"$in": self.created_customer_emails}}, {"_id": 1}))
            cust_oids = [c["_id"] for c in cust_docs]
            if cust_oids:
                self.db["carts"].delete_many({"customer_id": {"$in": cust_oids}})
            self.db["customers"].delete_many({"email": {"$in": self.created_customer_emails}})
        if self.created_product_slugs:
            self.db["products"].delete_many({"slug": {"$in": self.created_product_slugs}})
            self.db["inventory_logs"].delete_many({"product_slug": {"$in": self.created_product_slugs}})
        if self.created_collection_slugs:
            self.db["collections"].delete_many({"slug": {"$in": self.created_collection_slugs}})
        if self.created_category_slugs:
            self.db["categories"].delete_many({"slug": {"$in": self.created_category_slugs}})
        if self.created_order_numbers:
            self.db["orders"].delete_many({"order_number": {"$in": self.created_order_numbers}})
        if self.created_cart_keys:
            self.db["carts"].delete_many({"session_key": {"$in": self.created_cart_keys}})

    # =========================================================================
    # 1. DATABASE & ARCHITECTURE (ZERO SQLITE)
    # =========================================================================
    def test_01_mongodb_only_configuration_and_indexes(self) -> None:
        db_cfg = settings.DATABASES["default"]
        self.assertEqual(db_cfg["ENGINE"], "django_mongodb_backend")
        self.assertNotIn("sqlite", str(db_cfg).lower())
        self.assertEqual(settings.SESSION_ENGINE, "django.contrib.sessions.backends.db")

        # Verify indexes initialize cleanly and ping succeeds
        ensure_indexes()
        ping = self.db.command("ping")
        self.assertEqual(ping.get("ok"), 1)

    def _verify_api_otp(self, client: Client, code: str = "12345"):
        return client.post(
            "/api/auth/otp/verify/",
            data=json.dumps({"otp_code": code}),
            content_type="application/json",
        )

    # =========================================================================
    # 2. UNIFIED ROLE-BASED AUTHENTICATION + MANDATORY OTP (12345)
    # =========================================================================
    def test_02_unified_login_admin_redirects_to_dashboard(self) -> None:
        # Scenario 1a: JSON API login with admin email -> requires OTP first (not yet authenticated)
        res = self.client.post(
            "/api/auth/login/",
            data=json.dumps({
                "identifier": self.active_admin_email,
                "password": self.active_admin_password,
            }),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        payload = res.json()
        self.assertFalse(payload["authenticated"])
        self.assertTrue(payload["requires_otp"])
        self.assertEqual(payload["dev_otp"], "12345")

        # Protected admin routes MUST remain blocked before OTP verification completes
        pre_otp_dash = self.client.get("/atelier-admin/dashboard/")
        self.assertEqual(pre_otp_dash.status_code, 302)
        pre_otp_api = self.client.get("/atelier-admin/api/overview/")
        self.assertEqual(pre_otp_api.status_code, 401)

        # Complete OTP verification with 12345
        otp_res = self._verify_api_otp(self.client, "12345")
        self.assertEqual(otp_res.status_code, 200)
        otp_payload = otp_res.json()
        self.assertTrue(otp_payload["authenticated"])
        self.assertEqual(otp_payload["role"], "admin")
        self.assertEqual(otp_payload["redirect_url"], "/atelier-admin/dashboard/")

        # Authenticated admin can now access protected dashboard, customers directory, & JSON API
        dash = self.client.get("/atelier-admin/dashboard/")
        self.assertEqual(dash.status_code, 200)
        customers_page = self.client.get("/atelier-admin/customers/")
        self.assertEqual(customers_page.status_code, 200)
        overview = self.client.get("/atelier-admin/api/overview/")
        self.assertEqual(overview.status_code, 200)

        # Scenario 1b: Django HTML unified login form -> redirects to OTP -> completes to dashboard
        html_client = Client()
        html_res = html_client.post(
            "/account/login/",
            data={"identifier": self.active_admin_username, "password": self.active_admin_password},
        )
        self.assertEqual(html_res.status_code, 302)
        self.assertIn("/account/otp/", html_res["Location"])
        html_otp = html_client.post(
            "/account/otp/",
            data={"d0": "1", "d1": "2", "d2": "3", "d3": "4", "d4": "5"},
        )
        self.assertEqual(html_otp.status_code, 302)
        self.assertIn("/atelier-admin/dashboard/", html_otp["Location"])

    def test_03_customer_signup_unified_login_and_admin_isolation(self) -> None:
        # Scenario 2: Customer signs up -> password PBKDF2 hashed, role strictly "customer", OTP required
        cust_email = f"{self.tag}_cust@example.com"
        self.created_customer_emails.append(cust_email)
        cust_password = "CustomerSecret!2026"

        signup_res = self.client.post(
            "/api/auth/signup/",
            data=json.dumps({
                "full_name": "Noora Test Customer",
                "email": cust_email,
                "country_code": "+973",
                "mobile": "39991234",
                "password": cust_password,
                "role": "super_admin",  # Attempted privilege escalation must be ignored
            }),
            content_type="application/json",
        )
        self.assertEqual(signup_res.status_code, 201)
        signup_data = signup_res.json()
        self.assertFalse(signup_data["authenticated"])
        self.assertTrue(signup_data["requires_otp"])

        # Complete mandatory OTP verification (12345)
        otp_signup = self._verify_api_otp(self.client, "12345")
        self.assertEqual(otp_signup.status_code, 200)
        self.assertTrue(otp_signup.json()["authenticated"])
        self.assertEqual(otp_signup.json()["role"], "customer")

        # Verify MongoDB record stores PBKDF2 hash (not plaintext) and role == "customer"
        stored = self.db["customers"].find_one({"email": cust_email})
        self.assertIsNotNone(stored)
        self.assertEqual(stored["role"], "customer")
        self.assertNotEqual(stored["password_hash"], cust_password)
        self.assertTrue(stored["password_hash"].startswith("pbkdf2_"))
        self.assertTrue(check_password(cust_password, stored["password_hash"]))

        # Logout and log back in via unified login + mandatory OTP
        self.client.post("/api/auth/logout/", data="{}", content_type="application/json")
        login_res = self.client.post(
            "/api/auth/login/",
            data=json.dumps({"identifier": cust_email, "password": cust_password}),
            content_type="application/json",
        )
        self.assertEqual(login_res.status_code, 200)
        self.assertTrue(login_res.json()["requires_otp"])
        otp_login = self._verify_api_otp(self.client, "12345")
        self.assertEqual(otp_login.status_code, 200)
        self.assertEqual(otp_login.json()["role"], "customer")

        # Scenario 4: Authenticated customer CANNOT access admin routes or APIs
        admin_page = self.client.get("/atelier-admin/dashboard/")
        self.assertEqual(admin_page.status_code, 302)
        admin_api = self.client.get("/atelier-admin/api/overview/")
        self.assertIn(admin_api.status_code, (401, 403))

        # Scenario 6: Logout clears session completely
        self.client.post("/api/auth/logout/", data="{}", content_type="application/json")
        me_after = self.client.get("/api/auth/me/")
        self.assertFalse(me_after.json()["authenticated"])

    def test_04_invalid_credentials_and_inactive_admin_denied(self) -> None:
        # Scenario 3: Invalid credentials -> generic message, does not reveal account type
        bad_res = self.client.post(
            "/api/auth/login/",
            data=json.dumps({"identifier": self.active_admin_email, "password": "WrongPassword!"}),
            content_type="application/json",
        )
        self.assertEqual(bad_res.status_code, 401)
        self.assertEqual(bad_res.json()["error"], "Invalid email or password.")

        # Scenario 5: Inactive admin is denied login
        inactive_res = self.client.post(
            "/api/auth/login/",
            data=json.dumps({
                "identifier": self.inactive_admin_email,
                "password": self.inactive_admin_password,
            }),
            content_type="application/json",
        )
        self.assertEqual(inactive_res.status_code, 401)
        self.assertEqual(inactive_res.json()["error"], "Invalid email or password.")

        # Scenario 5b: Even if a matching email exists in `customers`, an admin email NEVER authenticates as customer
        self.db["customers"].insert_one(
            {
                "full_name": "Shadow Customer",
                "email": self.active_admin_email,
                "phone": "+97339990001",
                "password_hash": self.db["admin_users"].find_one({"username": self.inactive_admin_username})["password_hash"],
                "role": "customer",
                "is_active": True,
            }
        )
        self.created_customer_emails.append(self.active_admin_email)
        fallthrough_res = self.client.post(
            "/api/auth/login/",
            data=json.dumps({
                "identifier": self.active_admin_email,
                "password": self.inactive_admin_password,
            }),
            content_type="application/json",
        )
        self.assertEqual(fallthrough_res.status_code, 401)
        self.assertEqual(fallthrough_res.json()["error"], "Invalid email or password.")

    # =========================================================================
    # 3. CATALOGUE, WISHLIST, CUSTOM DESIGN STUDIO, CART, CHECKOUT & STOCK INTEGRITY
    # =========================================================================
    def test_05_catalogue_wishlist_and_custom_design_apis(self) -> None:
        # Catalogue API returns collections, categories, and products
        cat_res = self.client.get(f"/api/catalogue/?q={self.test_product_slug}")
        self.assertEqual(cat_res.status_code, 200)
        cat_json = cat_res.json()
        self.assertIn("collections", cat_json)
        self.assertIn("categories", cat_json)
        self.assertIn("products", cat_json)

        # Wishlist API toggle & fetch
        w_add = self.client.post(
            "/api/wishlist/",
            data=json.dumps({"action": "toggle", "slug": self.test_product_slug}),
            content_type="application/json",
        )
        self.assertEqual(w_add.status_code, 200)
        self.assertTrue(w_add.json()["added"])
        self.assertIn(self.test_product_slug, w_add.json()["wishlist"])

        w_get = self.client.get("/api/wishlist/")
        self.assertEqual(w_get.status_code, 200)
        self.assertIn(self.test_product_slug, w_get.json()["wishlist"])

        # Custom Design Studio save, list, and delete
        session_tag = f"{self.tag}-session"
        design = CustomDesignRepository.save_design(
            customer_id=None,
            session_key=session_tag,
            raw_spec={
                "cut": {"id": "bisht", "label": "Bisht"},
                "fabric": {"id": "korean-nida", "label": "Korean Nida"},
                "colour": {"id": "black", "label": "Black"},
                "shila": {"included": True, "id": "classic-200"},
            },
            base_price_bhd=34.0,
            client_design_id=f"{self.tag}-design",
            design_name="Test Bespoke Abaya",
        )
        self.created_design_ids.append(str(design["_id"]))
        self.assertGreaterEqual(design["unit_price_bhd"], 34.0)

        fetched = CustomDesignRepository.get_design_by_id(design["_id"])
        self.assertIsNotNone(fetched)
        deleted = CustomDesignRepository.delete_design(
            f"{self.tag}-design", customer_id=None, session_key=session_tag
        )
        self.assertTrue(deleted)

    def test_06_checkout_atomic_stock_deduction_idempotency_and_cancellation(self) -> None:
        cust_email = f"{self.tag}_buyer@example.com"
        self.created_customer_emails.append(cust_email)
        customer_doc = CustomerRepository.register_customer(
            full_name="Amna Checkout",
            email=cust_email,
            phone_display="+97337755046",
            phone_country="BH",
            password="BuyerPassword!2026",
        )

        # Attempt to order more than available stock (5) -> must fail with zero stock change
        with self.assertRaises(ValueError):
            OrderRepository.create_order(
                customer_id=customer_doc["_id"],
                customer_snapshot={
                    "full_name": "Amna Checkout",
                    "phone": "+97337755046",
                    "phone_country": "BH",
                    "address": "Seef, Bahrain",
                },
                cart_items=[{"slug": self.test_product_slug, "quantity": 9, "size": "54"}],
                delivery_method="delivery",
                payment_method="cod",
                delivery_fee_bhd=2.5,
                free_threshold_bhd=50.0,
                checkout_token=f"{self.tag}-oversell",
            )
        prod_after_fail = CatalogRepository.get_product_by_slug(self.test_product_slug)
        self.assertEqual(prod_after_fail["stock_quantity"], 5)

        # Valid checkout of 2 units with idempotency token
        token = f"{self.tag}-valid-token"
        order = OrderRepository.create_order(
            customer_id=customer_doc["_id"],
            customer_snapshot={
                "full_name": "Amna Checkout",
                "phone": "+97337755046",
                "phone_country": "BH",
                "address": "Riffa, Bahrain",
            },
            cart_items=[{"slug": self.test_product_slug, "quantity": 2, "size": "54"}],
            delivery_method="delivery",
            payment_method="benefitpay",
            delivery_fee_bhd=2.5,
            free_threshold_bhd=50.0,
            checkout_token=token,
        )
        self.created_order_numbers.append(order["order_number"])
        self.assertTrue(order["stock_deducted"])
        self.assertEqual(CatalogRepository.get_product_by_slug(self.test_product_slug)["stock_quantity"], 3)

        # Duplicate submission with same checkout_token returns existing order, does NOT deduct twice
        dup_order = OrderRepository.create_order(
            customer_id=customer_doc["_id"],
            customer_snapshot={
                "full_name": "Amna Checkout",
                "phone": "+97337755046",
                "phone_country": "BH",
                "address": "Riffa, Bahrain",
            },
            cart_items=[{"slug": self.test_product_slug, "quantity": 2, "size": "54"}],
            delivery_method="delivery",
            payment_method="benefitpay",
            delivery_fee_bhd=2.5,
            free_threshold_bhd=50.0,
            checkout_token=token,
        )
        self.assertEqual(dup_order["order_number"], order["order_number"])
        self.assertEqual(CatalogRepository.get_product_by_slug(self.test_product_slug)["stock_quantity"], 3)

        # Cancel order -> restores stock ONCE (3 -> 5)
        ok, msg = OrderRepository.update_order_status(
            order["order_number"], "Cancelled", actor=self.active_admin_username, note="Test cancel"
        )
        self.assertTrue(ok, msg)
        self.assertEqual(CatalogRepository.get_product_by_slug(self.test_product_slug)["stock_quantity"], 5)

        # Second cancellation attempt MUST NOT restore stock a second time
        OrderRepository.update_order_status(
            order["order_number"], "Cancelled", actor=self.active_admin_username, note="Repeat cancel"
        )
        self.assertEqual(CatalogRepository.get_product_by_slug(self.test_product_slug)["stock_quantity"], 5)

    # =========================================================================
    # 4. ADMIN CRUD (COLLECTIONS & CATEGORIES) + SAFE DELETE
    # =========================================================================
    def test_07_admin_category_and_collection_crud(self) -> None:
        col_slug = f"{self.tag}-col"
        cat_slug = f"{self.tag}-cat"
        self.created_collection_slugs.append(col_slug)
        self.created_category_slugs.append(cat_slug)

        CatalogRepository.create_collection(slug=col_slug, name_en="Test Capsule", is_active=True)
        CatalogRepository.create_category(slug=cat_slug, name_en="Test Occasion", is_active=True)

        self.assertIsNotNone(CatalogRepository.get_collection_by_slug(col_slug))
        self.assertIsNotNone(CatalogRepository.get_category_by_slug(cat_slug))

        ok_del_col, _ = CatalogRepository.safe_delete_collection(col_slug)
        ok_del_cat, _ = CatalogRepository.safe_delete_category(cat_slug)
        self.assertTrue(ok_del_col)
        self.assertTrue(ok_del_cat)

    # =========================================================================
    # 5. SEED SCRIPT SAFETY & OFFICIAL WHATSAPP NUMBER AUDIT
    # =========================================================================
    def test_08_seed_script_safety_and_whatsapp_number(self) -> None:
        seed_path = PROJECT_ROOT / "scripts" / "seed_abaya_store.py"
        source = seed_path.read_text(encoding="utf-8")
        tree = ast.parse(source)

        # Ensure `import os` is present and AdminUserRepository is NOT imported/called
        imported_names = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_names.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported_names.extend(alias.name for alias in node.names)

        self.assertIn("os", imported_names)
        self.assertNotIn("AdminUserRepository", imported_names)
        self.assertNotIn("create_or_update_admin", source)
        self.assertNotIn("admin_username", source)
        self.assertIn("$setOnInsert", source)
        self.assertIn('"stock_deducted": False', source)

        # Ensure official WhatsApp number (+973 37755046) is configured and old placeholder is gone
        for rel in [
            "index.html",
            "django_project/templates/base.html",
            "django_project/templates/store/login.html",
            "django_project/templates/store/account.html",
        ]:
            content = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("17004500", content, f"Placeholder WhatsApp found in {rel}")
            self.assertTrue(
                bool(re.search(r"97337755046", content)),
                f"Official WhatsApp 97337755046 missing in {rel}",
            )

    # =========================================================================
    # 6. SECURITY & DATA INTEGRITY HARDENING (QA PASS 2)
    # =========================================================================
    def test_09_security_and_data_integrity_hardening(self) -> None:
        # 1. Category filtering on /api/catalogue/?category=<slug>
        cat_slug = f"{self.tag}-evening-cat"
        self.created_category_slugs.append(cat_slug)
        cat_doc = CatalogRepository.create_category(slug=cat_slug, name_en="Test Evening Wear", is_active=True)

        prod_slug = f"{self.tag}-cat-abaya"
        self.created_product_slugs.append(prod_slug)
        CatalogRepository.create_product(
            {
                "slug": prod_slug,
                "name_en": "Evening Category Abaya",
                "category_id": str(cat_doc["_id"]),
                "price_bhd": 52.0,
                "stock_quantity": 4,
                "low_stock_threshold": 2,
                "is_available": True,
            }
        )
        cat_filter_res = self.client.get(f"/api/catalogue/?category={cat_slug}")
        self.assertEqual(cat_filter_res.status_code, 200)
        returned_slugs = [p["slug"] for p in cat_filter_res.json().get("products", [])]
        self.assertIn(prod_slug, returned_slugs)

        # 2. Register two customers & verify duplicate email update returns 400 (not 500)
        c1_email = f"{self.tag}_c1@example.com"
        c2_email = f"{self.tag}_c2@example.com"
        self.created_customer_emails.extend([c1_email, c2_email])
        c1 = CustomerRepository.register_customer(
            full_name="Customer One",
            email=c1_email,
            phone_display="+97338880001",
            phone_country="BH",
            password="PasswordOne!2026",
        )
        CustomerRepository.register_customer(
            full_name="Customer Two",
            email=c2_email,
            phone_display="+97338880002",
            phone_country="BH",
            password="PasswordTwo!2026",
        )

        # Guest checkout with Customer One's phone MUST NOT overwrite Customer One's registered name/email
        CustomerRepository.upsert_customer(
            full_name="Spoofed Guest Name",
            email=f"{self.tag}_spoof@example.com",
            phone_display="+97338880001",
            phone_country="BH",
        )
        refreshed_c1 = CustomerRepository.get_by_id(c1["_id"])
        self.assertEqual(refreshed_c1["full_name"], "Customer One")
        self.assertEqual(refreshed_c1["email"], c1_email)

        # Sign in as Customer One (with OTP 12345) and verify duplicate email update returns 400
        login_res = self.client.post(
            "/api/auth/login/",
            data=json.dumps({"identifier": c1_email, "password": "PasswordOne!2026"}),
            content_type="application/json",
        )
        self.assertEqual(login_res.status_code, 200)
        self.assertTrue(login_res.json()["requires_otp"])
        otp_res = self._verify_api_otp(self.client, "12345")
        self.assertEqual(otp_res.status_code, 200)

        dup_email_res = self.client.post(
            "/api/account/profile/",
            data=json.dumps({"email": c2_email}),
            content_type="application/json",
        )
        self.assertEqual(dup_email_res.status_code, 400)

        # 3. Internal staff notes are stripped from customer order APIs, and cancelled orders cannot reopen
        order = OrderRepository.create_order(
            customer_id=c1["_id"],
            customer_snapshot={
                "full_name": "Customer One",
                "phone": "+97338880001",
                "phone_country": "BH",
                "address": "Seef, Bahrain",
            },
            cart_items=[{"slug": prod_slug, "quantity": 1, "size": "54"}],
            delivery_method="delivery",
            payment_method="Cash on Delivery",
            delivery_fee_bhd=2.5,
            free_threshold_bhd=50.0,
            checkout_token=f"{self.tag}-notes-token",
        )
        self.created_order_numbers.append(order["order_number"])
        OrderRepository.add_internal_note(
            order["order_number"], "Staff-only tailoring remark", actor=self.active_admin_username
        )

        my_orders_res = self.client.get("/api/orders/me/")
        self.assertEqual(my_orders_res.status_code, 200)
        matched = next(
            (o for o in my_orders_res.json().get("orders", []) if o["order_number"] == order["order_number"]),
            None,
        )
        self.assertIsNotNone(matched)
        self.assertNotIn("internal_notes", matched)

        detail_res = self.client.get(f"/api/orders/{order['order_number']}/")
        self.assertEqual(detail_res.status_code, 200)
        self.assertNotIn("internal_notes", detail_res.json().get("order", {}))

        ok_cancel, _ = OrderRepository.update_order_status(
            order["order_number"], "Cancelled", actor=self.active_admin_username
        )
        self.assertTrue(ok_cancel)
        ok_reopen, _ = OrderRepository.update_order_status(
            order["order_number"], "Processing", actor=self.active_admin_username
        )
        self.assertFalse(ok_reopen)

    # =========================================================================
    # 7. GUEST EXPERIENCE, BESPOKE STUDIO, CART MERGE & MANDATORY OTP (SCENARIOS A-H)
    # =========================================================================
    def test_10_mandatory_otp_enforcement_and_rejection(self) -> None:
        """Scenario G & H: Wrong OTP fails, protected routes stay blocked before OTP, 12345 succeeds."""
        cust_email = f"{self.tag}_otp@example.com"
        self.created_customer_emails.append(cust_email)
        CustomerRepository.register_customer(
            full_name="Huda OTP Test",
            email=cust_email,
            phone_display="+97338881111",
            phone_country="BH",
            password="OtpPassword!2026",
        )

        c = Client()
        # Step 1: Valid credentials initiate pending OTP (must NOT authenticate yet)
        step1 = c.post(
            "/api/auth/login/",
            data=json.dumps({"identifier": cust_email, "password": "OtpPassword!2026"}),
            content_type="application/json",
        )
        self.assertEqual(step1.status_code, 200)
        self.assertFalse(step1.json()["authenticated"])
        self.assertTrue(step1.json()["requires_otp"])

        # Protected customer endpoints MUST reject before OTP completion
        self.assertFalse(c.get("/api/auth/me/").json()["authenticated"])
        self.assertEqual(c.get("/api/orders/me/").status_code, 401)
        self.assertEqual(
            c.post("/api/account/profile/", data=json.dumps({"name": "Hack"}), content_type="application/json").status_code,
            401,
        )

        # Wrong OTP codes MUST fail and keep session unauthenticated
        for bad_code in ("00000", "99999", "123456", ""):
            bad = self._verify_api_otp(c, bad_code)
            self.assertEqual(bad.status_code, 400)
            self.assertFalse(bad.json().get("authenticated", False))
            self.assertFalse(c.get("/api/auth/me/").json()["authenticated"])

        # Resend refreshes pending OTP cleanly
        resend = c.post("/api/auth/otp/resend/", data="{}", content_type="application/json")
        self.assertEqual(resend.status_code, 200)
        self.assertTrue(resend.json()["ok"])

        # Valid 5-digit OTP `12345` completes authentication
        ok_otp = self._verify_api_otp(c, "12345")
        self.assertEqual(ok_otp.status_code, 200)
        self.assertTrue(ok_otp.json()["authenticated"])
        self.assertEqual(c.get("/api/orders/me/").status_code, 200)

        # After logout, signing in again requires OTP again (never bypassed)
        c.post("/api/auth/logout/", data="{}", content_type="application/json")
        relogin = c.post(
            "/api/auth/login/",
            data=json.dumps({"identifier": cust_email, "password": "OtpPassword!2026"}),
            content_type="application/json",
        )
        self.assertEqual(relogin.status_code, 200)
        self.assertFalse(relogin.json()["authenticated"])
        self.assertTrue(relogin.json()["requires_otp"])

    def test_11_fresh_guest_cart_isolation(self) -> None:
        """Scenarios A, B, C: Fresh guest starts empty and separate guests stay completely isolated."""
        guest_a = Client()
        guest_b = Client()

        # Brand-new guest starts with completely empty cart and wishlist
        me_a = guest_a.get("/api/auth/me/").json()
        self.assertFalse(me_a["authenticated"])
        self.assertEqual(me_a["cart"]["items"], [])
        self.assertEqual(me_a["wishlist"], [])

        # Guest A adds 1 RTW item to cart
        add_res = guest_a.post(
            "/api/cart/",
            data=json.dumps({"action": "add", "slug": self.test_product_slug, "quantity": 1, "size": "54"}),
            content_type="application/json",
        )
        self.assertEqual(add_res.status_code, 201)
        self.assertEqual(len(add_res.json()["items"]), 1)

        # Refresh persistence for Guest A
        self.assertEqual(len(guest_a.get("/api/cart/").json()["items"]), 1)
        self.assertEqual(len(guest_a.get("/api/auth/me/").json()["cart"]["items"]), 1)

        # Track Guest A session key for tearDown cleanup
        if guest_a.session.session_key:
            self.created_cart_keys.append(guest_a.session.session_key)

        # Guest B (different visitor) MUST see completely empty cart
        me_b = guest_b.get("/api/auth/me/").json()
        self.assertEqual(me_b["cart"]["items"], [])

    def test_12_guest_to_new_customer_signup_merge_with_otp(self) -> None:
        """Scenario D: Guest cart merges cleanly on new customer signup after OTP 12345."""
        guest = Client()
        guest.post(
            "/api/cart/",
            data=json.dumps({"action": "add", "slug": self.test_product_slug, "quantity": 2, "size": "54"}),
            content_type="application/json",
        )

        new_email = f"{self.tag}_newsignup@example.com"
        self.created_customer_emails.append(new_email)
        s_res = guest.post(
            "/api/auth/signup/",
            data=json.dumps({
                "full_name": "Test Signup Customer",
                "email": new_email,
                "country_code": "+973",
                "mobile": "38882222",
                "password": "NewSignupPassword!2026",
            }),
            content_type="application/json",
        )
        self.assertEqual(s_res.status_code, 201)
        self.assertTrue(s_res.json()["requires_otp"])
        self.assertFalse(s_res.json()["authenticated"])

        # Verify OTP 12345 -> completes registration & merges guest cart
        v_res = self._verify_api_otp(guest, "12345")
        self.assertEqual(v_res.status_code, 200)
        v_json = v_res.json()
        self.assertTrue(v_json["authenticated"])
        self.assertEqual(len(v_json["cart"]["items"]), 1)
        self.assertEqual(v_json["cart"]["items"][0]["quantity"], 2)

        # Separate brand-new customer with EMPTY guest cart starts with empty cart
        empty_client = Client()
        empty_email = f"{self.tag}_emptynew@example.com"
        self.created_customer_emails.append(empty_email)
        empty_client.post(
            "/api/auth/signup/",
            data=json.dumps({
                "full_name": "Sara Fresh Customer",
                "email": empty_email,
                "country_code": "+973",
                "mobile": "38883333",
                "password": "EmptyNewPassword!2026",
            }),
            content_type="application/json",
        )
        empty_verified = self._verify_api_otp(empty_client, "12345").json()
        self.assertTrue(empty_verified["authenticated"])
        self.assertEqual(empty_verified["cart"]["items"], [])

    def test_13_guest_to_existing_customer_login_merge_stock_cap_and_logout_isolation(self) -> None:
        """Scenarios E & F: Deduplicated stock-capped cart merge and clean logout isolation."""
        cust_email = f"{self.tag}_existing@example.com"
        self.created_customer_emails.append(cust_email)
        cust = CustomerRepository.register_customer(
            full_name="Fatima Existing Customer",
            email=cust_email,
            phone_display="+97338884444",
            phone_country="BH",
            password="ExistingPassword!2026",
        )
        prod = CatalogRepository.get_product_by_slug(self.test_product_slug)
        # Seed Customer's existing cart with 2 units of test_product (live stock = 5)
        CartRepository.save_cart_items(
            cust["_id"],
            "",
            [{
                "product_id": str(prod["_id"]),
                "slug": self.test_product_slug,
                "name": prod["name"]["en"],
                "size": "54",
                "colour": "Original",
                "include_shila": False,
                "buttons": "Full Buttons",
                "notes": "",
                "quantity": 2,
                "unit_price_bhd": 45.0,
                "line_total_bhd": 90.0,
            }],
        )

        # Guest adds 4 units of the SAME variant (2 + 4 = 6 > live stock 5 -> must cap at 5, 1 deduplicated line)
        guest = Client()
        guest.post(
            "/api/cart/",
            data=json.dumps({
                "action": "add",
                "slug": self.test_product_slug,
                "quantity": 4,
                "size": "54",
                "colour": "Original",
                "include_shila": False,
                "buttons": "Full Buttons",
                "notes": "",
            }),
            content_type="application/json",
        )
        guest_session_key_before_login = guest.session.session_key

        # Guest logs in as Existing Customer + completes OTP 12345
        l_res = guest.post(
            "/api/auth/login/",
            data=json.dumps({"identifier": cust_email, "password": "ExistingPassword!2026"}),
            content_type="application/json",
        )
        self.assertEqual(l_res.status_code, 200)
        self.assertTrue(l_res.json()["requires_otp"])
        v_res = self._verify_api_otp(guest, "12345")
        self.assertEqual(v_res.status_code, 200)
        v_data = v_res.json()
        self.assertTrue(v_data["authenticated"])

        # Cart has ONE deduplicated line item capped at live stock (5)
        self.assertEqual(len(v_data["cart"]["items"]), 1)
        self.assertEqual(v_data["cart"]["items"][0]["quantity"], 5)

        # Calling merge again with the old guest session key is idempotent (no duplicates)
        CartRepository.merge_guest_cart_into_customer(guest_session_key_before_login, cust["_id"])
        self.assertEqual(len(CartRepository.get_cart_items(cust["_id"], "")), 1)
        self.assertEqual(CartRepository.get_cart_items(cust["_id"], "")[0]["quantity"], 5)

        # Scenario F: Logout clears session -> new guest view is completely empty, while customer DB data remains intact
        guest.post("/api/auth/logout/", data="{}", content_type="application/json")
        after_logout_me = guest.get("/api/auth/me/").json()
        self.assertFalse(after_logout_me["authenticated"])
        self.assertEqual(after_logout_me["cart"]["items"], [])

        # Existing customer's MongoDB cart was NOT deleted by logout
        self.assertEqual(len(CartRepository.get_cart_items(cust["_id"], "")), 1)

    def test_10_checkout_prefill_isolation_and_api_phone_length_enforcement(self):
        """
        Verify:
          1. Clean guest cart page has no prefilled customer name and no hardcoded sample placeholder.
          2. Authenticated customer cart page prefills ONLY that customer's own saved profile.
          3. Direct API submissions with invalid country-specific phone lengths are rejected (HTTP 400).
        """
        # 1. Clean guest cart page
        guest = Client()
        guest.post(
            "/api/cart/",
            data=json.dumps({"action": "add", "slug": self.prod_slug, "quantity": 1, "size": "54"}),
            content_type="application/json",
        )
        guest_cart_res = guest.get("/cart/")
        self.assertEqual(guest_cart_res.status_code, 200)
        guest_html = guest_cart_res.content.decode("utf-8")
        self.assertNotIn("Mariam Mohammed", guest_html)
        self.assertIn("djGuestCheckoutGate", guest_html)
        self.assertNotIn("djCheckoutForm", guest_html)
        self.assertEqual(guest_cart_res.context["checkout_prefill_name"], "")
        self.assertEqual(guest_cart_res.context["checkout_prefill_phone_national"], "")

        # 2. Authenticated customer sees only their own profile name/phone and checkout form
        authed, cust = self._make_authed_customer("checkoutprefill", phone="+97337755046")
        authed.post(
            "/api/cart/",
            data=json.dumps({"action": "add", "slug": self.prod_slug, "quantity": 1, "size": "54"}),
            content_type="application/json",
        )
        authed_cart_res = authed.get("/cart/")
        self.assertEqual(authed_cart_res.status_code, 200)
        authed_html = authed_cart_res.content.decode("utf-8")
        self.assertIn("djCheckoutForm", authed_html)
        self.assertIn('placeholder="Enter your full name"', authed_html)
        self.assertNotIn("Mariam Mohammed", authed_html)
        self.assertEqual(authed_cart_res.context["checkout_prefill_name"], cust["full_name"])
        self.assertEqual(authed_cart_res.context["checkout_prefill_phone_country"], "BH")
        self.assertEqual(authed_cart_res.context["checkout_prefill_phone_national"], "37755046")

        # 3. Direct API submissions with invalid phone lengths are rejected server-side
        bad_signup_9 = Client().post(
            "/api/auth/signup/",
            data=json.dumps({
                "full_name": "Invalid BH Nine",
                "email": f"{self.tag}_bh9@example.com",
                "country_code": "BH",
                "mobile": "377550469",
                "password": "ValidPassword!2026",
            }),
            content_type="application/json",
        )
        self.assertEqual(bad_signup_9.status_code, 400)
        self.assertIn("Bahrain mobile numbers must contain exactly 8 digits.", bad_signup_9.json().get("error", ""))

        bad_signup_7 = Client().post(
            "/api/auth/signup/",
            data=json.dumps({
                "full_name": "Invalid BH Seven",
                "email": f"{self.tag}_bh7@example.com",
                "country_code": "BH",
                "mobile": "3775504",
                "password": "ValidPassword!2026",
            }),
            content_type="application/json",
        )
        self.assertEqual(bad_signup_7.status_code, 400)
        self.assertIn("Bahrain mobile numbers must contain exactly 8 digits.", bad_signup_7.json().get("error", ""))

        bad_profile = authed.post(
            "/api/account/profile/",
            data=json.dumps({
                "name": cust["full_name"],
                "email": cust["email"],
                "phone_country": "SA",
                "phone": "50123456",  # 8 digits instead of 9 for SA
            }),
            content_type="application/json",
        )
        self.assertEqual(bad_profile.status_code, 400)
        self.assertIn("Saudi Arabia mobile numbers must contain exactly 9 digits.", bad_profile.json().get("error", ""))

        bad_checkout = authed.post(
            "/api/checkout/",
            data=json.dumps({
                "full_name": cust["full_name"],
                "phone_country": "BH",
                "phone": "377550469",
                "address": "Riffa, Bahrain",
                "payment_method": "benefitpay",
                "checkout_token": f"{self.tag}-bad-phone-chk",
            }),
            content_type="application/json",
        )
        self.assertEqual(bad_checkout.status_code, 400)
        self.assertIn("Bahrain mobile numbers must contain exactly 8 digits.", bad_checkout.json().get("error", ""))

    def test_14_mandatory_account_before_checkout_and_merge_flow(self):
        """
        Verify mandatory customer authentication before checkout:
          1. Guests can browse and manage their cart.
          2. Guest checkout is completely disabled on both HTML (/cart/checkout/) and JSON (/api/checkout/) endpoints.
          3. Pending-OTP sessions cannot place orders until manual OTP (12345) succeeds.
          4. New registration from checkout preserves guest cart and redirects to /cart/?checkout=1.
          5. Existing customer login from checkout merges guest cart without duplicates or data loss.
          6. Unsafe open-redirect `next` parameters are ignored and fall back to /account/.
        """
        # 1. Guest browsing and cart addition remain fully functional
        guest_new = Client()
        cat_res = guest_new.get("/api/catalogue/")
        self.assertEqual(cat_res.status_code, 200)

        cart_add = guest_new.post(
            "/api/cart/",
            data=json.dumps({"action": "add", "slug": self.prod_slug, "quantity": 1, "size": "54"}),
            content_type="application/json",
        )
        self.assertEqual(cart_add.status_code, 200)

        # 2. Guest HTML cart shows login gate (no checkout form); HTML & API checkout are blocked
        cart_page = guest_new.get("/cart/")
        self.assertEqual(cart_page.status_code, 200)
        cart_html = cart_page.content.decode("utf-8")
        self.assertIn("djGuestCheckoutGate", cart_html)
        self.assertIn("/account/login/?next=/cart/?checkout=1", cart_html)
        self.assertNotIn("djCheckoutForm", cart_html)

        html_chk = guest_new.post(
            "/cart/checkout/",
            data={
                "full_name": "Blocked Guest",
                "phone_country": "BH",
                "phone": "33112233",
                "address": "Seef, Bahrain",
                "payment_method": "benefitpay",
                "delivery_method": "delivery",
            },
        )
        self.assertEqual(html_chk.status_code, 302)
        self.assertIn("/account/login/?next=/cart/?checkout=1", html_chk["Location"])

        api_guest_chk = guest_new.post(
            "/api/checkout/",
            data=json.dumps({
                "full_name": "Blocked Guest",
                "phone_country": "BH",
                "phone": "33112233",
                "address": "Seef, Bahrain",
                "payment_method": "benefitpay",
                "checkout_token": f"{self.tag}-blocked-guest-chk",
            }),
            content_type="application/json",
        )
        self.assertEqual(api_guest_chk.status_code, 401)
        self.assertTrue(api_guest_chk.json().get("requires_auth"))
        self.assertFalse(api_guest_chk.json().get("authenticated"))

        # 3 & 4. Guest registers a new account from checkout -> pending OTP cannot checkout -> OTP 12345 succeeds
        new_email = f"{self.tag}_new_chk@example.com"
        self.created_customer_emails.append(new_email)
        signup_res = guest_new.post(
            "/api/auth/signup/",
            data=json.dumps({
                "full_name": "Noor Hasan",
                "email": new_email,
                "country_code": "BH",
                "mobile": "36441122",
                "password": "StrongPassword!2026",
                "next": "/cart/?checkout=1",
            }),
            content_type="application/json",
        )
        self.assertEqual(signup_res.status_code, 200)
        self.assertTrue(signup_res.json().get("otp_required"))

        # Pending OTP session MUST still be blocked from checkout
        pending_chk = guest_new.post(
            "/api/checkout/",
            data=json.dumps({
                "full_name": "Noor Hasan",
                "phone_country": "BH",
                "phone": "36441122",
                "address": "Seef, Bahrain",
                "payment_method": "benefitpay",
                "checkout_token": f"{self.tag}-pending-otp-chk",
            }),
            content_type="application/json",
        )
        self.assertEqual(pending_chk.status_code, 401)

        # Wrong OTP is rejected and checkout remains blocked
        bad_otp = guest_new.post(
            "/api/auth/otp/verify/",
            data=json.dumps({"otp": "99999"}),
            content_type="application/json",
        )
        self.assertEqual(bad_otp.status_code, 400)
        still_blocked = guest_new.post(
            "/api/checkout/",
            data=json.dumps({
                "full_name": "Noor Hasan",
                "phone_country": "BH",
                "phone": "36441122",
                "address": "Seef, Bahrain",
                "payment_method": "benefitpay",
                "checkout_token": f"{self.tag}-still-blocked-chk",
            }),
            content_type="application/json",
        )
        self.assertEqual(still_blocked.status_code, 401)

        # Correct OTP establishes session, returns checkout redirect, preserves guest cart
        good_otp = guest_new.post(
            "/api/auth/otp/verify/",
            data=json.dumps({"otp": "12345"}),
            content_type="application/json",
        )
        self.assertEqual(good_otp.status_code, 200)
        otp_data = good_otp.json()
        self.assertTrue(otp_data.get("authenticated"))
        self.assertEqual(otp_data.get("redirect_url"), "/cart/?checkout=1")
        self.assertEqual(len(otp_data["cart"]["items"]), 1)
        self.assertEqual(otp_data["cart"]["items"][0]["slug"], self.prod_slug)

        # Now authenticated checkout succeeds
        ok_chk = guest_new.post(
            "/api/checkout/",
            data=json.dumps({
                "full_name": "Noor Hasan",
                "phone_country": "BH",
                "phone": "36441122",
                "address": "Seef, Bahrain",
                "payment_method": "benefitpay",
                "checkout_token": f"{self.tag}-authed-new-chk",
            }),
            content_type="application/json",
        )
        self.assertEqual(ok_chk.status_code, 201)
        self.assertTrue(ok_chk.json().get("ok"))

        # 5. Existing customer login from checkout merges cart cleanly
        existing_client, existing_cust = self._make_authed_customer("existing_chk", phone="+97336990011")
        existing_client.post(
            "/api/cart/",
            data=json.dumps({"action": "add", "slug": self.prod_slug, "quantity": 1, "size": "54"}),
            content_type="application/json",
        )

        guest_returning = Client()
        guest_returning.post(
            "/api/cart/",
            data=json.dumps({"action": "add", "slug": self.prod_slug, "quantity": 1, "size": "54"}),
            content_type="application/json",
        )

        login_res = guest_returning.post(
            "/api/auth/login/",
            data=json.dumps({
                "identifier": existing_cust["email"],
                "password": "TestPassword!2026",
                "next": "/cart/?checkout=1",
            }),
            content_type="application/json",
        )
        self.assertEqual(login_res.status_code, 200)
        self.assertTrue(login_res.json().get("otp_required"))

        verify_existing = guest_returning.post(
            "/api/auth/otp/verify/",
            data=json.dumps({"otp": "12345"}),
            content_type="application/json",
        )
        self.assertEqual(verify_existing.status_code, 200)
        self.assertEqual(verify_existing.json().get("redirect_url"), "/cart/?checkout=1")
        merged_items = verify_existing.json()["cart"]["items"]
        self.assertEqual(len(merged_items), 1)
        self.assertEqual(merged_items[0]["quantity"], 2)

        # 6. Open-redirect protection: unsafe `next` values fall back to /account/
        for unsafe_next in ("https://evil.example/steal", "//evil.example/path", "/atelier-admin/dashboard/"):
            c_redir = Client()
            r_login = c_redir.post(
                "/api/auth/login/",
                data=json.dumps({
                    "identifier": existing_cust["email"],
                    "password": "TestPassword!2026",
                    "next": unsafe_next,
                }),
                content_type="application/json",
            )
            self.assertEqual(r_login.status_code, 200)
            r_otp = c_redir.post(
                "/api/auth/otp/verify/",
                data=json.dumps({"otp": "12345"}),
                content_type="application/json",
            )
            self.assertEqual(r_otp.status_code, 200)
            self.assertEqual(r_otp.json().get("redirect_url"), "/account/")

