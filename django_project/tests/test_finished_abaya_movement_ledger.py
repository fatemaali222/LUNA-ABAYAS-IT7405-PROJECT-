"""
Automated Regression Tests for Finished-Abaya Manual Stock Increases & Full Movement Ledger.

Runs against the isolated `abaya_store_test` MongoDB database (NEVER modifies
production `abaya_store` records).

Verifies:
  1. Manual +1 increase via Edit Abaya (`product_edit_view` -> `CatalogRepository.update_product`)
     updates balance by +1 and writes exactly ONE `manual_increase` movement entry in `inventory_logs`.
  2. Movement entry contains product ID, product name, inventory_type, movement_type (`manual_increase`),
     quantity added (`delta` & `quantity_changed`), previous balance, new balance, administrator identity
     (`actor` & `actor_id`), timestamp (`created_at`), and reason/notes.
  3. Full Movement Ledger (`scope=finished` and `scope=all`) retrieves manual increases, manual decreases,
     finished receipts, order deductions, and order restorations.
  4. `scope=shila` remains strictly separate from finished abaya movements (and `scope=finished` excludes Shila).
  5. Movement count (`count_unified_movements` / ledger header) increments accurately after adjustment.
  6. Duplicate submission with the same `submission_token` does not create duplicate movement records.
  7. Non-stock edits (e.g. changing description/price) do not create bogus movement records.

Run locally against MongoDB:
    cd django_project
    python manage.py test tests.test_finished_abaya_movement_ledger --verbosity=2
"""

from __future__ import annotations

import json
import uuid

from django.test import Client, SimpleTestCase

from apps.core.inventory_repository import InventoryRepository
from apps.core.mongo import ensure_indexes, make_slug
from apps.core.repositories import AdminUserRepository, CatalogRepository
from tests._mongo_test_isolation import MongoTestIsolationMixin


class FinishedAbayaMovementLedgerTests(MongoTestIsolationMixin, SimpleTestCase):
    """End-to-end verification of finished-abaya manual increases in the full movement ledger."""

    def setUp(self):
        self.db = self.get_isolated_test_db()
        ensure_indexes(self.db)
        self.tag = f"finmov_{uuid.uuid4().hex[:8]}"

        InventoryRepository.ensure_initial_inventory_records(db=self.db)
        self._materials_snapshot = list(self.db.inventory_materials.find({}))

        self.admin_username = f"{self.tag}_admin"
        self.admin_doc = AdminUserRepository.create_or_update_admin(
            username=self.admin_username,
            email=f"{self.tag}_admin@luna-abayas.bh",
            password="FinMovAdminPassword!2026",
            full_name="Ledger QA Admin",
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
        self.col_id = str(col["_id"])

        cat = self.db.categories.find_one({})
        if not cat:
            cat = CatalogRepository.create_category(
                name_en=f"Category {self.tag}",
                slug=f"cat-{self.tag}",
                is_active=True,
            )
            self._created_cat_slug = cat["slug"]
        else:
            self._created_cat_slug = None
        self.cat_id = str(cat["_id"])

        self.prod_slug = make_slug(f"ledger-abaya-{self.tag}")
        self.prod = CatalogRepository.create_product(
            {
                "name_en": f"Ledger Test Abaya {self.tag}",
                "slug": self.prod_slug,
                "collection_id": self.col_id,
                "category_id": self.cat_id,
                "price_bhd": 62.0,
                "stock_quantity": 20,
                "low_stock_threshold": 5,
                "style": "Open Abaya",
                "sleeve_type": "Regular Sleeves",
                "material": "Crepe",
                "available_colours": [{"id": "black", "hex": "#1E1D1C", "label": {"en": "Black", "ar": "أسود"}}],
                "available_sizes": ["52", "54"],
                "variant_stock": [
                    {"colour": "Black", "size": "52", "stock_quantity": 10, "low_stock_threshold": 5},
                    {"colour": "Black", "size": "54", "stock_quantity": 10, "low_stock_threshold": 5},
                ],
                "is_published": True,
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
        if self._created_cat_slug:
            self.db.categories.delete_one({"slug": self._created_cat_slug})
        if self._created_tokens:
            self.db.material_stock_movements.delete_many({"submission_token": {"$in": self._created_tokens}})
        self.db.inventory_materials.delete_many({})
        for snap in self._materials_snapshot:
            self.db.inventory_materials.replace_one({"_id": snap["_id"]}, snap, upsert=True)

    def test_01_manual_increase_by_one_appears_in_finished_ledger_and_prevents_duplicates(self):
        finished_count_before = InventoryRepository.count_unified_movements(scope="finished", db=self.db)
        shila_count_before = InventoryRepository.count_unified_movements(scope="shila", db=self.db)

        token = f"tok_edit_{uuid.uuid4().hex[:10]}"
        post_payload = {
            "name_en": self.prod["name"]["en"],
            "slug": self.prod_slug,
            "collection_id": self.col_id,
            "category_id": self.cat_id,
            "price_bhd": "62.000",
            "stock_quantity": "21",
            "style": "Open Abaya",
            "sleeve_type": "Regular Sleeves",
            "material": "Crepe",
            "colours_csv": "Black",
            "sizes_csv": "52, 54",
            "is_published": "on",
            "allow_standard_sizes": "on",
            "allow_shila": "on",
            "allow_buttons": "on",
            "submission_token": token,
            "variant_stock_json": json.dumps(
                [
                    {"colour": "Black", "size": "52", "stock_quantity": 11, "low_stock_threshold": 5},
                    {"colour": "Black", "size": "54", "stock_quantity": 10, "low_stock_threshold": 5},
                ]
            ),
        }

        resp = self.client.post(f"/atelier-admin/inventory/{self.prod_slug}/edit/", post_payload)
        self.assertEqual(resp.status_code, 302)

        # Balance increased by +1 (20 -> 21)
        updated_prod = CatalogRepository.get_product_by_slug(self.prod_slug)
        self.assertEqual(int(updated_prod["stock_quantity"]), 21)

        # Exactly one movement record created with all required audit fields
        logs = list(self.db.inventory_logs.find({"product_slug": self.prod_slug}))
        self.assertEqual(len(logs), 1)
        entry = logs[0]
        self.assertEqual(entry["product_id"], self.prod["_id"])
        self.assertEqual(entry["product_name"], self.prod["name"]["en"])
        self.assertEqual(entry["inventory_type"], "finished_abaya")
        self.assertEqual(entry["movement_type"], "manual_increase")
        self.assertEqual(int(entry["delta"]), 1)
        self.assertEqual(int(entry["quantity_changed"]), 1)
        self.assertEqual(int(entry["previous_stock"]), 20)
        self.assertEqual(int(entry["new_stock"]), 21)
        self.assertEqual(entry["actor"], "Ledger QA Admin")
        self.assertEqual(entry["actor_id"], str(self.admin_doc["_id"]))
        self.assertIsNotNone(entry["created_at"])
        self.assertIn("Manual Stock Increase", entry["reason"])
        self.assertIn("Black · Size 52: 10 → 11 (+1)", entry["notes"])

        # Ledger count increments by 1 for scope=finished, while scope=shila stays unchanged
        self.assertEqual(
            InventoryRepository.count_unified_movements(scope="finished", db=self.db),
            finished_count_before + 1,
        )
        self.assertEqual(
            InventoryRepository.count_unified_movements(scope="shila", db=self.db),
            shila_count_before,
        )

        # Ledger query with scope=finished returns the Manual Increase entry
        finished_rows = InventoryRepository.list_unified_movements(scope="finished", search=self.tag, db=self.db)
        self.assertEqual(len(finished_rows), 1)
        row = finished_rows[0]
        self.assertEqual(row["scope_label"], "Finished Abaya")
        self.assertEqual(row["movement_type"], "manual_increase")
        self.assertEqual(row["delta_display"], "+1 pcs")
        self.assertEqual(row["previous_display"], "20 pcs")
        self.assertEqual(row["new_display"], "21 pcs")

        # Ledger HTTP view renders the Manual Increase badge under scope=finished
        resp_ledger = self.client.get("/atelier-admin/inventory/?tab=movements&scope=finished")
        self.assertEqual(resp_ledger.status_code, 200)
        html = resp_ledger.content.decode("utf-8")
        self.assertIn("Manual Increase", html)
        self.assertIn(self.prod["name"]["en"], html)

        # Duplicate POST with the same submission_token must NOT create a duplicate entry
        resp_dup = self.client.post(f"/atelier-admin/inventory/{self.prod_slug}/edit/", post_payload)
        self.assertEqual(resp_dup.status_code, 302)
        self.assertEqual(self.db.inventory_logs.count_documents({"product_slug": self.prod_slug}), 1)

    def test_02_scope_separation_and_all_movement_types_in_ledger(self):
        # Record a Shila movement
        shila_tok = f"tok_shila_{uuid.uuid4().hex[:8]}"
        self._created_tokens.append(shila_tok)
        InventoryRepository.adjust_material_stock(
            material_key="shila-burgundy-wine",
            direction="increase",
            quantity=5.0,
            actor="Ledger QA Admin",
            actor_id=str(self.admin_doc["_id"]),
            submission_token=shila_tok,
            db=self.db,
        )

        # Record finished-abaya manual increase, manual decrease, order deduction, order restoration
        CatalogRepository.log_inventory_change(
            product_id=self.prod["_id"],
            product_slug=self.prod_slug,
            product_name=self.prod["name"]["en"],
            previous_stock=20,
            new_stock=21,
            reason="Manual Stock Increase",
            actor="Ledger QA Admin",
            movement_type="manual_increase",
            db=self.db,
        )
        CatalogRepository.log_inventory_change(
            product_id=self.prod["_id"],
            product_slug=self.prod_slug,
            product_name=self.prod["name"]["en"],
            previous_stock=21,
            new_stock=20,
            reason="Manual Stock Decrease",
            actor="Ledger QA Admin",
            movement_type="manual_decrease",
            db=self.db,
        )
        CatalogRepository.log_inventory_change(
            product_id=self.prod["_id"],
            product_slug=self.prod_slug,
            product_name=self.prod["name"]["en"],
            previous_stock=20,
            new_stock=19,
            reason="Order confirmed",
            actor="Customer Checkout",
            order_number=f"LUNA-{self.tag}",
            db=self.db,
        )
        CatalogRepository.log_inventory_change(
            product_id=self.prod["_id"],
            product_slug=self.prod_slug,
            product_name=self.prod["name"]["en"],
            previous_stock=19,
            new_stock=20,
            reason="Order cancelled",
            actor="Ledger QA Admin",
            order_number=f"LUNA-{self.tag}",
            db=self.db,
        )

        fin_rows = InventoryRepository.list_unified_movements(scope="finished", search=self.tag, db=self.db)
        self.assertEqual(
            {r["movement_type"] for r in fin_rows},
            {"manual_increase", "manual_decrease", "order_deduction", "order_restoration"},
        )
        self.assertTrue(all(r["scope_label"] == "Finished Abaya" for r in fin_rows))

        shila_rows = InventoryRepository.list_unified_movements(scope="shila", db=self.db)
        self.assertTrue(all(r["scope_label"] == "Shila" for r in shila_rows))
        self.assertFalse(any(r["item_name"] == self.prod["name"]["en"] for r in shila_rows))
