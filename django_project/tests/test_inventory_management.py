"""
Automated Integration & Integrity Tests for LUNA ABAYAS Inventory & Stock Management.

Runs against the isolated `abaya_store_test` MongoDB database (NEVER modifies
production `abaya_store` records).

Run locally against MongoDB:
    cd django_project
    python manage.py test tests.test_inventory_management --verbosity=2
"""

from __future__ import annotations

import uuid

from django.test import Client, SimpleTestCase

from apps.core.inventory_repository import (
    INITIAL_SHILA_SPECS,
    InventoryRepository,
)
from apps.core.mongo import ensure_indexes, make_slug
from apps.core.repositories import AdminUserRepository, CatalogRepository
from tests._mongo_test_isolation import MongoTestIsolationMixin


class LunaInventoryManagementTests(MongoTestIsolationMixin, SimpleTestCase):
    """End-to-end Django + MongoDB tests for Atelier Admin Inventory & Stock Management (Finished Abayas + Shila Inventory)."""

    def setUp(self):
        self.db = self.get_isolated_test_db()
        ensure_indexes(self.db)
        self.tag = f"invtest_{uuid.uuid4().hex[:8]}"

        # Snapshot existing Shila records in isolated test DB
        InventoryRepository.ensure_initial_inventory_records(db=self.db)
        self._materials_snapshot = list(self.db.inventory_materials.find({}))

        # Create isolated test admin and test finished abaya product
        self.admin_username = f"{self.tag}_admin"
        self.admin_email = f"{self.tag}_admin@luna-abayas.bh"
        self.admin_password = "InvAdminPassword!2026"
        self.admin_doc = AdminUserRepository.create_or_update_admin(
            username=self.admin_username,
            email=self.admin_email,
            password=self.admin_password,
            full_name="Inventory QA Manager",
            role="inventory_manager",
        )

        col = self.db.collections.find_one({})
        if not col:
            col = CatalogRepository.create_collection(
                name_en=f"Collection {self.tag}",
                slug=f"col-{self.tag}",
                is_active=True,
            )
            self._created_col_slug = col["slug"]
        else:
            self._created_col_slug = None

        self.prod_slug = make_slug(f"abaya-{self.tag}")
        self.prod = CatalogRepository.create_product(
            {
                "name_en": f"QA Abaya {self.tag}",
                "slug": self.prod_slug,
                "collection_id": str(col["_id"]),
                "price_bhd": 55.0,
                "stock_quantity": 10,
                "low_stock_threshold": 3,
                "style": "Open Abaya",
                "sleeve_type": "Regular Sleeves",
                "material": "Crepe",
                "is_available": True,
            }
        )

        self.client = Client()
        session = self.client.session
        session["atelier_admin_id"] = str(self.admin_doc["_id"])
        session["atelier_admin_username"] = self.admin_doc["username"]
        session["atelier_admin_role"] = self.admin_doc["role"]
        session.save()

        self._created_tokens: list[str] = []

    def tearDown(self):
        self.db.admin_users.delete_one({"username": self.admin_username})
        self.db.products.delete_one({"slug": self.prod_slug})
        self.db.inventory_logs.delete_many({"product_slug": self.prod_slug})
        if self._created_col_slug:
            self.db.collections.delete_one({"slug": self._created_col_slug})
        if self._created_tokens:
            self.db.material_purchases.delete_many({"submission_token": {"$in": self._created_tokens}})
            self.db.material_stock_movements.delete_many({"submission_token": {"$in": self._created_tokens}})
        for snap in self._materials_snapshot:
            self.db.inventory_materials.replace_one({"_id": snap["_id"]}, snap, upsert=True)

    def test_01_initial_shila_colours_non_destructive(self):
        shilas = InventoryRepository.list_materials(category="shila", db=self.db)
        shila_keys = {s["material_key"] for s in shilas}
        expected_keys = {spec["material_key"] for spec in INITIAL_SHILA_SPECS}
        self.assertTrue(expected_keys.issubset(shila_keys))
        self.assertEqual(len(expected_keys), 10)
        for s in shilas:
            if s["material_key"] in expected_keys:
                self.assertEqual(s["unit"], "metres")

        # Modify a Shila balance, re-run ensure_initial_inventory_records -> MUST NOT reset stock
        tok = f"{self.tag}-nondest"
        self._created_tokens.append(tok)
        before = InventoryRepository.get_material_by_key("shila-midnight-black", db=self.db)["stock_quantity"]
        InventoryRepository.receive_material_purchase(
            material_key="shila-midnight-black",
            quantity_received=15.5,
            supplier="Al Manama Textiles",
            unit_cost_bhd=2.4,
            purchase_date="2026-11-20",
            actor="Inventory QA Manager",
            submission_token=tok,
            db=self.db,
        )
        InventoryRepository.ensure_initial_inventory_records(db=self.db)
        after = InventoryRepository.get_material_by_key("shila-midnight-black", db=self.db)["stock_quantity"]
        self.assertAlmostEqual(after, before + 15.5, places=3)

    def test_02_shila_purchases_add_to_balance_calculate_totals_and_prevent_duplicates(self):
        tok1 = f"{self.tag}-purch-1"
        tok2 = f"{self.tag}-purch-2"
        self._created_tokens.extend([tok1, tok2])

        start_qty = InventoryRepository.get_material_by_key("shila-deep-plum", db=self.db)["stock_quantity"]

        res = self.client.post(
            "/atelier-admin/inventory/materials/shila-deep-plum/purchase/",
            {
                "return_tab": "shila",
                "quantity_received": "25.5",
                "supplier": "Gulf Silk House",
                "unit_cost_bhd": "3.200",
                "purchase_date": "2026-11-21",
                "notes": "Shila roll batch #S12",
                "submission_token": tok1,
            },
        )
        self.assertEqual(res.status_code, 302)
        self.assertIn("tab=shila", res["Location"])

        after_first = InventoryRepository.get_material_by_key("shila-deep-plum", db=self.db)["stock_quantity"]
        self.assertAlmostEqual(after_first, start_qty + 25.5, places=3)

        p1 = self.db.material_purchases.find_one({"submission_token": tok1})
        self.assertIsNotNone(p1)
        self.assertAlmostEqual(p1["total_cost_bhd"], 81.6, places=3)
        self.assertEqual(p1["supplier"], "Gulf Silk House")

        # Duplicate submission with identical token MUST NOT double-add stock
        self.client.post(
            "/atelier-admin/inventory/materials/shila-deep-plum/purchase/",
            {
                "return_tab": "shila",
                "quantity_received": "25.5",
                "supplier": "Gulf Silk House",
                "unit_cost_bhd": "3.200",
                "purchase_date": "2026-11-21",
                "submission_token": tok1,
            },
        )
        after_dup = InventoryRepository.get_material_by_key("shila-deep-plum", db=self.db)["stock_quantity"]
        self.assertAlmostEqual(after_dup, after_first, places=3)
        self.assertEqual(self.db.material_purchases.count_documents({"submission_token": tok1}), 1)

        # Second distinct purchase without optional unit cost preserves first purchase record
        self.client.post(
            "/atelier-admin/inventory/materials/shila-deep-plum/purchase/",
            {
                "return_tab": "shila",
                "quantity_received": "10",
                "purchase_date": "2026-11-22",
                "submission_token": tok2,
            },
        )
        p2 = self.db.material_purchases.find_one({"submission_token": tok2})
        self.assertIsNotNone(p2)
        self.assertIsNone(p2["unit_cost_bhd"])
        self.assertIsNone(p2["total_cost_bhd"])
        self.assertIsNotNone(self.db.material_purchases.find_one({"submission_token": tok1}))

    def test_03_shila_manual_adjustments_non_negative_and_threshold_isolation(self):
        tok_inc = f"{self.tag}-adj-inc"
        tok_dec = f"{self.tag}-adj-dec"
        tok_neg = f"{self.tag}-adj-neg"
        self._created_tokens.extend([tok_inc, tok_dec, tok_neg])

        start_qty = InventoryRepository.get_material_by_key("shila-olive-green", db=self.db)["stock_quantity"]
        res_inc = self.client.post(
            "/atelier-admin/inventory/materials/shila-olive-green/adjust/",
            {
                "return_tab": "shila",
                "direction": "increase",
                "quantity": "20",
                "reason": "Opening stock verification",
                "notes": "Verified Shila roll",
                "submission_token": tok_inc,
            },
        )
        self.assertEqual(res_inc.status_code, 302)
        mid_qty = InventoryRepository.get_material_by_key("shila-olive-green", db=self.db)["stock_quantity"]
        self.assertAlmostEqual(mid_qty, start_qty + 20.0, places=3)

        # Decrease within balance succeeds and logs movement
        self.client.post(
            "/atelier-admin/inventory/materials/shila-olive-green/adjust/",
            {
                "return_tab": "shila",
                "direction": "decrease",
                "quantity": "4.5",
                "reason": "Production / tailoring usage",
                "submission_token": tok_dec,
            },
        )
        after_dec = InventoryRepository.get_material_by_key("shila-olive-green", db=self.db)["stock_quantity"]
        self.assertAlmostEqual(after_dec, mid_qty - 4.5, places=3)
        mov = self.db.material_stock_movements.find_one({"submission_token": tok_dec})
        self.assertIsNotNone(mov)
        self.assertEqual(mov["unit"], "metres")
        self.assertAlmostEqual(mov["quantity_delta"], -4.5, places=3)

        # Attempt to decrease more than current balance -> MUST NOT go negative
        self.client.post(
            "/atelier-admin/inventory/materials/shila-olive-green/adjust/",
            {
                "return_tab": "shila",
                "direction": "decrease",
                "quantity": str(after_dec + 500),
                "reason": "Stock count correction",
                "submission_token": tok_neg,
            },
        )
        still_same = InventoryRepository.get_material_by_key("shila-olive-green", db=self.db)["stock_quantity"]
        self.assertAlmostEqual(still_same, after_dec, places=3)
        self.assertIsNone(self.db.material_stock_movements.find_one({"submission_token": tok_neg}))

        # Updating threshold/settings MUST NOT change stock balance
        self.client.post(
            "/atelier-admin/inventory/materials/shila-olive-green/settings/",
            {
                "return_tab": "shila",
                "low_stock_threshold": "50",
                "supplier": "Bahrain Shila Co.",
                "notes": "Laser-cut chiffon Shila",
            },
        )
        updated_mat = InventoryRepository.get_material_by_key("shila-olive-green", db=self.db)
        self.assertAlmostEqual(updated_mat["stock_quantity"], after_dec, places=3)
        self.assertEqual(updated_mat["low_stock_threshold"], 50.0)
        self.assertEqual(updated_mat["stock_status"], "low_stock")

    def test_04_finished_abaya_receive_adjust_non_negative_and_threshold(self):
        tok_r = f"{self.tag}-fin-rec"
        tok_d = f"{self.tag}-fin-dec"
        self.client.post(
            f"/atelier-admin/inventory/{self.prod_slug}/movement/",
            {"mode": "receive", "quantity": "5", "reason": "Atelier production batch received", "submission_token": tok_r},
        )
        self.assertEqual(CatalogRepository.get_product_by_slug(self.prod_slug)["stock_quantity"], 15)

        # Duplicate receipt ignored
        self.client.post(
            f"/atelier-admin/inventory/{self.prod_slug}/movement/",
            {"mode": "receive", "quantity": "5", "reason": "Atelier production batch received", "submission_token": tok_r},
        )
        self.assertEqual(CatalogRepository.get_product_by_slug(self.prod_slug)["stock_quantity"], 15)

        # Oversized decrease blocked (cannot go negative)
        self.client.post(
            f"/atelier-admin/inventory/{self.prod_slug}/movement/",
            {"mode": "decrease", "quantity": "99", "reason": "Stock count correction", "submission_token": tok_d},
        )
        self.assertEqual(CatalogRepository.get_product_by_slug(self.prod_slug)["stock_quantity"], 15)

        # Threshold update leaves stock untouched
        self.client.post(
            f"/atelier-admin/inventory/{self.prod_slug}/threshold/",
            {"low_stock_threshold": "6"},
        )
        prod_after = CatalogRepository.get_product_by_slug(self.prod_slug)
        self.assertEqual(prod_after["stock_quantity"], 15)
        self.assertEqual(prod_after["low_stock_threshold"], 6)

    def test_05_active_tabs_render_and_rbac_blocks_unauthenticated(self):
        for tab in ("finished", "shila", "movements"):
            resp = self.client.get(f"/atelier-admin/inventory/?tab={tab}")
            self.assertEqual(resp.status_code, 200)

        anon = Client()
        self.assertEqual(anon.get("/atelier-admin/inventory/").status_code, 302)
        self.assertEqual(
            anon.post(
                "/atelier-admin/inventory/materials/shila-midnight-black/purchase/",
                {"quantity_received": "10"},
            ).status_code,
            302,
        )
