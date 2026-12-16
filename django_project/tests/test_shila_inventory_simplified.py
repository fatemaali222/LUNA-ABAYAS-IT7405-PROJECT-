"""
Automated Regression Tests for the Simplified Shila Inventory Interface & Workflow.

Covers all 9 required scenarios against the isolated `abaya_store_test` database
(NEVER modifies production `abaya_store` records):
  1. Increase Shila stock by a specified number of metres.
  2. Decrease Shila stock by a specified number of metres.
  3. Update low-stock threshold independently and alongside a stock change
     (without altering supplier/cost/notes or creating empty movement logs).
  4. Prevent negative Shila stock balances.
  5. Record exactly one stock movement entry per stock adjustment.
  6. Hide a Shila colour and verify it disappears from customer customisation
     options and is blocked by order validation while preserving history.
  7. Show a hidden Shila colour again and verify it returns to customer options.
  8. Safely remove (archive) a Shila colour without deleting historical orders,
     custom designs, purchase receipts, or movement records, and without re-seeding.
  9. Confirm Finished Abayas inventory continues to work identically.

Run locally against MongoDB:
    cd django_project
    python manage.py test tests.test_shila_inventory_simplified --verbosity=2
"""

from __future__ import annotations

import uuid

from django.test import Client, SimpleTestCase

from apps.core.inventory_repository import InventoryRepository
from apps.core.mongo import ensure_indexes, make_slug
from apps.core.repositories import AdminUserRepository, CatalogRepository
from tests._mongo_test_isolation import MongoTestIsolationMixin


class ShilaInventorySimplifiedTests(MongoTestIsolationMixin, SimpleTestCase):
    """End-to-end tests for the streamlined Shila Inventory workflow."""

    def setUp(self):
        self.db = self.get_isolated_test_db()
        ensure_indexes(self.db)
        self.tag = f"shilaredesign_{uuid.uuid4().hex[:8]}"

        InventoryRepository.ensure_initial_inventory_records(db=self.db)
        self._materials_snapshot = list(self.db.inventory_materials.find({}))

        self.admin_username = f"{self.tag}_admin"
        self.admin_doc = AdminUserRepository.create_or_update_admin(
            username=self.admin_username,
            email=f"{self.tag}_admin@luna-abayas.bh",
            password="ShilaAdminPassword!2026",
            full_name="Shila QA Manager",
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
                "name_en": f"Finished QA Abaya {self.tag}",
                "slug": self.prod_slug,
                "collection_id": str(col["_id"]),
                "price_bhd": 58.0,
                "stock_quantity": 12,
                "low_stock_threshold": 4,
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
        self._created_order_numbers: list[str] = []
        self._created_design_ids: list[str] = []

    def tearDown(self):
        self.db.admin_users.delete_one({"username": self.admin_username})
        self.db.products.delete_one({"slug": self.prod_slug})
        self.db.inventory_logs.delete_many({"product_slug": self.prod_slug})
        if self._created_col_slug:
            self.db.collections.delete_one({"slug": self._created_col_slug})
        if self._created_tokens:
            self.db.material_purchases.delete_many({"submission_token": {"$in": self._created_tokens}})
            self.db.material_stock_movements.delete_many({"submission_token": {"$in": self._created_tokens}})
        if self._created_order_numbers:
            self.db.orders.delete_many({"order_number": {"$in": self._created_order_numbers}})
        if self._created_design_ids:
            self.db.custom_designs.delete_many({"design_tag": {"$in": self._created_design_ids}})
        self.db.inventory_materials.delete_many({})
        for snap in self._materials_snapshot:
            self.db.inventory_materials.replace_one({"_id": snap["_id"]}, snap, upsert=True)

    def test_01_ui_minimal_layout_and_compact_modal(self):
        resp = self.client.get("/atelier-admin/inventory/?tab=shila")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")

        # Removed buttons and modals must not appear
        self.assertNotIn("Receive Purchase", html)
        self.assertNotIn("materialPurchaseModal", html)
        self.assertNotIn("materialSettingsModal", html)
        self.assertNotIn("js-open-purchase-modal", html)
        self.assertNotIn("js-open-settings-modal", html)
        self.assertNotIn("adjReasonSelect", html)
        self.assertNotIn("adjNotesInput", html)
        self.assertNotIn("adjConfirmCheckbox", html)
        self.assertNotIn("adjReductionConfirmBox", html)

        # Required 3 actions and compact modal fields must appear
        self.assertIn("js-open-adjust-modal", html)
        self.assertIn("Increase Stock", html)
        self.assertIn("Decrease Stock", html)
        self.assertIn("Quantity (Metres) *", html)
        self.assertIn("Low-Stock Threshold (Metres) *", html)
        self.assertIn("Apply Adjustment", html)
        self.assertIn(">Hide<", html)
        self.assertIn(">Remove<", html)

    def test_02_increase_decrease_threshold_negative_guard_and_single_movement(self):
        key = "shila-burgundy-wine"
        before = InventoryRepository.get_material_by_key(key, db=self.db)
        self.assertIsNotNone(before)
        start_qty = float(before["stock_quantity"])

        # Seed supplier/cost/notes to ensure threshold & adjust operations preserve them
        self.db.inventory_materials.update_one(
            {"_id": before["_id"]},
            {
                "$set": {
                    "supplier": "Atelier Silk House",
                    "unit_cost_bhd": 1.85,
                    "last_purchase_date": "2026-04-01",
                    "notes": "Fine chiffon weave",
                }
            },
        )

        # 1. Increase stock by 12.5 m -> exactly 1 movement entry
        tok_inc = f"tok_inc_{uuid.uuid4().hex[:8]}"
        self._created_tokens.append(tok_inc)
        resp_inc = self.client.post(
            f"/atelier-admin/inventory/materials/{key}/adjust/",
            {
                "direction": "increase",
                "quantity": "12.5",
                "low_stock_threshold": str(before["low_stock_threshold"]),
                "submission_token": tok_inc,
                "return_tab": "shila",
            },
        )
        self.assertEqual(resp_inc.status_code, 302)
        after_inc = InventoryRepository.get_material_by_key(key, db=self.db)
        self.assertAlmostEqual(float(after_inc["stock_quantity"]), round(start_qty + 12.5, 3), places=3)
        inc_movs = list(self.db.material_stock_movements.find({"submission_token": tok_inc}))
        self.assertEqual(len(inc_movs), 1)
        self.assertEqual(inc_movs[0]["movement_type"], "manual_increase")
        self.assertAlmostEqual(float(inc_movs[0]["quantity_delta"]), 12.5, places=3)

        # 2. Decrease stock by 4.25 m -> exactly 1 movement entry
        tok_dec = f"tok_dec_{uuid.uuid4().hex[:8]}"
        self._created_tokens.append(tok_dec)
        resp_dec = self.client.post(
            f"/atelier-admin/inventory/materials/{key}/adjust/",
            {
                "direction": "decrease",
                "quantity": "4.25",
                "low_stock_threshold": "18",
                "submission_token": tok_dec,
                "return_tab": "shila",
            },
        )
        self.assertEqual(resp_dec.status_code, 302)
        after_dec = InventoryRepository.get_material_by_key(key, db=self.db)
        expected_after_dec = round(start_qty + 12.5 - 4.25, 3)
        self.assertAlmostEqual(float(after_dec["stock_quantity"]), expected_after_dec, places=3)
        self.assertAlmostEqual(float(after_dec["low_stock_threshold"]), 18.0, places=3)
        dec_movs = list(self.db.material_stock_movements.find({"submission_token": tok_dec}))
        self.assertEqual(len(dec_movs), 1)
        self.assertEqual(dec_movs[0]["movement_type"], "manual_decrease")
        self.assertAlmostEqual(float(dec_movs[0]["quantity_delta"]), -4.25, places=3)

        # 3. Threshold-only update (quantity = 0) -> stock unchanged, 0 movements, supplier/cost/notes preserved
        mov_count_before = self.db.material_stock_movements.count_documents({"material_key": key})
        resp_thr = self.client.post(
            f"/atelier-admin/inventory/materials/{key}/adjust/",
            {
                "direction": "increase",
                "quantity": "0",
                "low_stock_threshold": "22.5",
                "return_tab": "shila",
            },
        )
        self.assertEqual(resp_thr.status_code, 302)
        after_thr = InventoryRepository.get_material_by_key(key, db=self.db)
        self.assertAlmostEqual(float(after_thr["stock_quantity"]), expected_after_dec, places=3)
        self.assertAlmostEqual(float(after_thr["low_stock_threshold"]), 22.5, places=3)
        self.assertEqual(after_thr["supplier"], "Atelier Silk House")
        self.assertAlmostEqual(float(after_thr["unit_cost_bhd"]), 1.85, places=3)
        self.assertEqual(after_thr["notes"], "Fine chiffon weave")
        self.assertEqual(
            self.db.material_stock_movements.count_documents({"material_key": key}),
            mov_count_before,
        )

        # 4. Prevent negative stock
        tok_neg = f"tok_neg_{uuid.uuid4().hex[:8]}"
        self._created_tokens.append(tok_neg)
        resp_neg = self.client.post(
            f"/atelier-admin/inventory/materials/{key}/adjust/",
            {
                "direction": "decrease",
                "quantity": str(expected_after_dec + 100.0),
                "low_stock_threshold": "99",
                "submission_token": tok_neg,
                "return_tab": "shila",
            },
        )
        self.assertEqual(resp_neg.status_code, 302)
        after_neg = InventoryRepository.get_material_by_key(key, db=self.db)
        self.assertAlmostEqual(float(after_neg["stock_quantity"]), expected_after_dec, places=3)
        self.assertAlmostEqual(float(after_neg["low_stock_threshold"]), 22.5, places=3)
        self.assertEqual(self.db.material_stock_movements.count_documents({"submission_token": tok_neg}), 0)

    def test_03_hide_show_visibility_and_customer_selection(self):
        key = "shila-olive-green"
        # Ensure Olive Green has positive stock so showing it makes it orderable
        tok_seed = f"tok_seed_{uuid.uuid4().hex[:8]}"
        self._created_tokens.append(tok_seed)
        InventoryRepository.adjust_material_stock(
            material_key=key,
            direction="increase",
            quantity=10.0,
            actor=self.admin_username,
            actor_id=str(self.admin_doc["_id"]),
            submission_token=tok_seed,
            db=self.db,
        )
        before = InventoryRepository.get_material_by_key(key, db=self.db)
        self.assertIsNotNone(before)
        orig_stock = float(before["stock_quantity"])

        # Hide Olive Green Shila
        resp_hide = self.client.post(
            f"/atelier-admin/inventory/materials/{key}/toggle-visibility/",
            {"return_tab": "shila"},
        )
        self.assertEqual(resp_hide.status_code, 302)
        hidden = InventoryRepository.get_material_by_key(key, db=self.db)
        self.assertFalse(hidden["is_visible_to_customers"])
        self.assertAlmostEqual(float(hidden["stock_quantity"]), orig_stock, places=3)

        # Must disappear from storefront public Shila availability & fail validation
        pub_hidden = InventoryRepository.get_public_shila_availability(db=self.db)["colours"]
        self.assertNotIn("Olive Green", [s["colour"] for s in pub_hidden])
        val_hidden = InventoryRepository.validate_shila_requirement(
            colour_value="Olive Green", length_value="2m", db=self.db
        )
        self.assertFalse(val_hidden["ok"])

        # Show Olive Green Shila again
        resp_show = self.client.post(
            f"/atelier-admin/inventory/materials/{key}/toggle-visibility/",
            {"return_tab": "shila"},
        )
        self.assertEqual(resp_show.status_code, 302)
        shown = InventoryRepository.get_material_by_key(key, db=self.db)
        self.assertTrue(shown["is_visible_to_customers"])

        # Must return to storefront public Shila availability & pass validation
        pub_shown = InventoryRepository.get_public_shila_availability(db=self.db)["colours"]
        self.assertIn("Olive Green", [s["colour"] for s in pub_shown])
        val_shown = InventoryRepository.validate_shila_requirement(
            colour_value="Olive Green", length_value="2m", db=self.db
        )
        self.assertTrue(val_shown["ok"])

    def test_04_safe_remove_preserves_history_and_does_not_reseed(self):
        key = "shila-espresso-brown"
        tok_hist = f"tok_hist_{uuid.uuid4().hex[:8]}"
        self._created_tokens.append(tok_hist)

        # Record a movement, an order, and a custom design referencing Espresso Brown Shila
        InventoryRepository.adjust_material_stock(
            material_key=key,
            direction="increase",
            quantity=3.0,
            actor=self.admin_username,
            actor_id=str(self.admin_doc["_id"]),
            submission_token=tok_hist,
            db=self.db,
        )
        order_no = f"LUNA-QA-{self.tag}"
        self._created_order_numbers.append(order_no)
        self.db.orders.insert_one(
            {
                "order_number": order_no,
                "items": [{"shila_colour": "Espresso Brown", "shila_length": "2m"}],
            }
        )
        design_tag = f"design-{self.tag}"
        self._created_design_ids.append(design_tag)
        self.db.custom_designs.insert_one(
            {"design_tag": design_tag, "spec": {"shila": {"colourId": "espresso-brown"}}}
        )

        # Remove Espresso Brown Shila
        resp_rm = self.client.post(
            f"/atelier-admin/inventory/materials/{key}/remove/",
            {"return_tab": "shila"},
        )
        self.assertEqual(resp_rm.status_code, 302)

        # Removed from active admin inventory and storefront customer options
        active_keys = [m["material_key"] for m in InventoryRepository.list_materials(category="shila", db=self.db)]
        self.assertNotIn(key, active_keys)
        pub_colours = [s["colour"] for s in InventoryRepository.get_public_shila_availability(db=self.db)["colours"]]
        self.assertNotIn("Espresso Brown", pub_colours)

        # Re-running initial seed MUST NOT re-create the removed Shila colour
        InventoryRepository.ensure_initial_inventory_records(db=self.db)
        active_keys_after_seed = [
            m["material_key"] for m in InventoryRepository.list_materials(category="shila", db=self.db)
        ]
        self.assertNotIn(key, active_keys_after_seed)

        # Historical orders, custom designs, and movement records remain 100% intact
        self.assertEqual(self.db.orders.count_documents({"order_number": order_no}), 1)
        self.assertEqual(self.db.custom_designs.count_documents({"design_tag": design_tag}), 1)
        self.assertEqual(self.db.material_stock_movements.count_documents({"submission_token": tok_hist}), 1)

    def test_05_finished_abaya_inventory_unaffected(self):
        resp_fin = self.client.get("/atelier-admin/inventory/?tab=finished")
        self.assertEqual(resp_fin.status_code, 200)
        html = resp_fin.content.decode("utf-8")
        self.assertIn("Finished Abayas Inventory", html)
        self.assertIn("finishedThresholdModal", html)

        # Seed a colour x size variant on the test abaya and adjust it
        self.db.products.update_one(
            {"slug": self.prod_slug},
            {
                "$set": {
                    "available_colours": ["Black"],
                    "available_sizes": ["54"],
                    "variant_stock": [
                        {
                            "colour": "Black",
                            "size": "54",
                            "stock_quantity": 12,
                            "low_stock_threshold": 4,
                            "stock_unverified": False,
                        }
                    ],
                }
            },
        )
        log_doc, was_dup = InventoryRepository.adjust_finished_abaya_stock(
            slug=self.prod_slug,
            mode="increase",
            quantity=5,
            variant_colour="Black",
            variant_size="54",
            reason="QA Restock",
            actor=self.admin_username,
            actor_id=str(self.admin_doc["_id"]),
            db=self.db,
        )
        self.assertFalse(was_dup)
        self.assertEqual(log_doc["new_stock"], 17)
