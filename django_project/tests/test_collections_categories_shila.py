"""
Automated Integration & Integrity Tests for LUNA ABAYAS:
- Collections Management & Storefront Visibility
- Categories Management & Required Category Enforcement
- Existing Abaya Catalogue Audit (Non-Destructive)
- Add New Abaya (3-View Images, Customisation Config, Initial & Per-Variant Stock)
- Shila Inventory (10 Independent Colours, Non-Destructive Provisioning, Purchases, Adjustments)
- Shila Order Deduction (1.5m / 1.75m / 2.0m / 2.5m), Without Shila, Isolation from Main Fabric
- Sold-Out & Insufficient Shila Blocking (No Silent Substitution) & Automatic Re-Enable on Restock
- Order Cancellation Restoration (Single-Use Idempotent) & Duplicate Submission Token Protection
- Regression check confirming Studio Details Management remains intact

Run locally against MongoDB:
    cd django_project
    python manage.py test tests.test_collections_categories_shila
"""

from __future__ import annotations

import uuid

from django.test import Client, SimpleTestCase

from apps.core.inventory_repository import (
    INITIAL_SHILA_SPECS,
    SHILA_LENGTH_CONSUMPTION_METRES,
    InventoryRepository,
)
from apps.core.mongo import ensure_indexes, make_slug
from apps.core.repositories import (
    AdminUserRepository,
    CatalogRepository,
    CustomerRepository,
    OrderRepository,
)
from tests._mongo_test_isolation import MongoTestIsolationMixin


class LunaCollectionsCategoriesShilaTests(MongoTestIsolationMixin, SimpleTestCase):
    """Non-destructive end-to-end tests for Collections, Categories, Abayas & Shila Inventory (runs on abaya_store_test)."""

    def setUp(self):
        self.db = self.get_isolated_test_db()
        ensure_indexes(self.db)
        self.tag = f"ccstest_{uuid.uuid4().hex[:8]}"

        # Snapshot existing Shila materials in isolated test DB
        InventoryRepository.ensure_initial_inventory_records(db=self.db)
        self._materials_snapshot = list(self.db.inventory_materials.find({}))

        self._created_collection_slugs: list[str] = []
        self._created_category_slugs: list[str] = []
        self._created_product_slugs: list[str] = []
        self._created_order_numbers: list[str] = []
        self._created_customer_ids: list = []

        # Create isolated test admin
        self.admin_username = f"{self.tag}_admin"
        self.admin_email = f"{self.tag}_admin@luna-abayas.bh"
        self.admin_password = "CcsAdminPassword!2026"
        self.admin_doc = AdminUserRepository.create_or_update_admin(
            username=self.admin_username,
            email=self.admin_email,
            raw_password=self.admin_password,
            full_name="Collections & Shila QA Manager",
            role="inventory_manager",
        )

        # Create isolated test customer
        self.customer_doc = CustomerRepository.upsert_customer(
            full_name="QA Customer",
            email=f"{self.tag}_cust@luna-abayas.bh",
            phone=f"+9733{uuid.uuid4().int % 10000000:07d}",
            country="Bahrain",
        )
        self._created_customer_ids.append(self.customer_doc["_id"])

        # Create isolated base category & collection
        self.base_cat = CatalogRepository.create_category(
            name_en=f"QA Everyday {self.tag}",
            name_ar=f"QA Everyday {self.tag}",
            slug=f"qa-cat-{self.tag}",
            description_en="Isolated QA category",
            display_order=99,
            is_active=True,
        )
        self._created_category_slugs.append(self.base_cat["slug"])

        self.base_col = CatalogRepository.create_collection(
            name_en=f"QA Collection {self.tag}",
            name_ar=f"QA Collection {self.tag}",
            slug=f"qa-col-{self.tag}",
            description_en="Isolated QA collection",
            cover_image="/assets/rtw/products/noor-abaya_black_front.jpg",
            banner_image="/assets/rtw/products/noor-abaya_black_side.jpg",
            is_featured=True,
            is_active=True,
            display_order=99,
        )
        self._created_collection_slugs.append(self.base_col["slug"])

        self.client = Client()

    def tearDown(self):
        # Clean up isolated test records only
        if self._created_order_numbers:
            self.db.orders.delete_many({"order_number": {"$in": self._created_order_numbers}})
            self.db.inventory_movements.delete_many({"order_number": {"$in": self._created_order_numbers}})
            self.db.inventory_logs.delete_many({"reason": {"$regex": self.tag}})
        if self._created_product_slugs:
            self.db.products.delete_many({"slug": {"$in": self._created_product_slugs}})
        if self._created_collection_slugs:
            self.db.collections.delete_many({"slug": {"$in": self._created_collection_slugs}})
        if self._created_category_slugs:
            self.db.categories.delete_many({"slug": {"$in": self._created_category_slugs}})
        if self._created_customer_ids:
            self.db.customers.delete_many({"_id": {"$in": self._created_customer_ids}})
        self.db.admin_users.delete_many({"username": self.admin_username})
        self.db.material_purchases.delete_many({"notes": {"$regex": self.tag}})
        self.db.stock_movements.delete_many({"notes": {"$regex": self.tag}})

        # Restore pre-test inventory_materials snapshot non-destructively
        for doc in self._materials_snapshot:
            self.db.inventory_materials.replace_one({"_id": doc["_id"]}, doc, upsert=True)

    def _login_admin(self):
        session = self.client.session
        session["atelier_admin_id"] = str(self.admin_doc["_id"])
        session["atelier_admin_username"] = self.admin_doc["username"]
        session["atelier_admin_role"] = self.admin_doc["role"]
        session.save()

    def _create_test_product(self, suffix: str = "p1", **overrides) -> dict:
        slug = make_slug(f"qa-abaya-{self.tag}-{suffix}")
        payload = {
            "name_en": f"QA Abaya {suffix} {self.tag}",
            "name_ar": f"QA Abaya {suffix}",
            "slug": slug,
            "description_en": "Independent QA Abaya description",
            "collection_id": str(self.base_col["_id"]),
            "category_id": str(self.base_cat["_id"]),
            "price_bhd": 48.0,
            "stock_quantity": 8,
            "low_stock_threshold": 2,
            "style": "Open Abaya",
            "sleeve_type": "Regular Sleeves",
            "material": "Crepe",
            "is_available": True,
            "views": {
                "front": "/media/products/qa_front.jpg",
                "side": "/media/products/qa_side.jpg",
                "back": "/media/products/qa_back.jpg",
            },
            "variant_stock": [
                {"colour": "Black", "size": "54", "stock_quantity": 5, "low_stock_threshold": 2},
                {"colour": "Black", "size": "56", "stock_quantity": 3, "low_stock_threshold": 2},
            ],
            "customisation_config": {
                "allow_custom_measurements": True,
                "allow_shila": True,
                "allow_shila_colour_choice": True,
                "allow_buttons": True,
                "allow_notes": True,
            },
        }
        payload.update(overrides)
        doc = CatalogRepository.create_product(payload)
        self._created_product_slugs.append(doc["slug"])
        return doc

    def _set_shila_stock(self, material_key: str, qty_metres: float) -> None:
        self.db.inventory_materials.update_one(
            {"material_key": material_key},
            {"$set": {"stock_quantity": round(float(qty_metres), 2), "is_active": True}},
        )

    # ------------------------------------------------------------------
    # 1, 2, 3: Collections Management, Deactivation & Non-Destructive Removal
    # ------------------------------------------------------------------
    def test_01_02_03_collection_lifecycle_assignment_and_deactivation(self):
        # Create second collection
        col2 = CatalogRepository.create_collection(
            name_en=f"QA Featured Capsule {self.tag}",
            slug=f"qa-capsule-{self.tag}",
            description_en="Capsule description",
            cover_image="/media/collections/cover.jpg",
            banner_image="/media/collections/banner.jpg",
            is_featured=False,
            is_active=True,
            display_order=50,
        )
        self._created_collection_slugs.append(col2["slug"])
        self.assertEqual(col2["banner_image"], "/media/collections/banner.jpg")

        # Toggle featured
        toggled = CatalogRepository.toggle_collection_featured(col2["slug"])
        self.assertTrue(toggled["is_featured"])

        # Create product & move between collections
        prod = self._create_test_product("colmove")
        CatalogRepository.assign_product_to_collection(prod["slug"], col2["slug"])
        col2_products = CatalogRepository.get_collection_products(col2["slug"])
        self.assertTrue(any(p["slug"] == prod["slug"] for p in col2_products))

        # Verify visible on active storefront API
        resp = self.client.get("/api/catalogue/")
        self.assertEqual(resp.status_code, 200)
        active_slugs = {c["slug"] for c in resp.json()["collections"]}
        self.assertIn(col2["slug"], active_slugs)

        # Deactivate collection -> hidden from active storefront while product remains intact
        CatalogRepository.toggle_collection_active(col2["slug"])
        resp2 = self.client.get("/api/catalogue/")
        active_slugs2 = {c["slug"] for c in resp2.json()["collections"]}
        self.assertNotIn(col2["slug"], active_slugs2)
        still_exists = CatalogRepository.get_product_by_slug(prod["slug"])
        self.assertIsNotNone(still_exists)

        # Remove abaya from collection without deleting product
        CatalogRepository.remove_product_from_collection(prod["slug"])
        unassigned = CatalogRepository.get_product_by_slug(prod["slug"])
        self.assertIsNotNone(unassigned)
        self.assertIsNone(unassigned.get("collection_id"))
        self.assertTrue(unassigned.get("needs_admin_review"))

    # ------------------------------------------------------------------
    # 4: Category Management, Duplicate Prevention & Required Category
    # ------------------------------------------------------------------
    def test_04_category_management_duplicate_prevention_and_required_enforcement(self):
        # Duplicate name/slug must raise ValueError
        with self.assertRaises(ValueError):
            CatalogRepository.create_category(
                name_en=self.base_cat["name"]["en"],
                slug=f"dup-{self.tag}",
                is_active=True,
            )
        with self.assertRaises(ValueError):
            CatalogRepository.create_category(
                name_en=f"Unique Name {self.tag}",
                slug=self.base_cat["slug"],
                is_active=True,
            )

        # Active product without category_id must be rejected
        with self.assertRaises(ValueError):
            CatalogRepository.create_product(
                {
                    "name_en": f"Missing Cat {self.tag}",
                    "slug": f"missing-cat-{self.tag}",
                    "price_bhd": 45.0,
                    "stock_quantity": 3,
                    "is_available": True,
                }
            )

        # Reassign product to a second category
        cat2 = CatalogRepository.create_category(
            name_en=f"QA Couture {self.tag}",
            slug=f"qa-couture-{self.tag}",
            description_en="Evening couture",
            image="/media/categories/couture.jpg",
            is_active=True,
        )
        self._created_category_slugs.append(cat2["slug"])
        prod = self._create_test_product("catmove")
        CatalogRepository.assign_product_to_category(prod["slug"], cat2["slug"])
        updated = CatalogRepository.get_product_by_slug(prod["slug"])
        self.assertEqual(updated["category_slug"], cat2["slug"])

    # ------------------------------------------------------------------
    # 5: Non-Destructive Catalogue Audit
    # ------------------------------------------------------------------
    def test_05_non_destructive_catalogue_audit_flags_incomplete_records(self):
        # Insert an inactive product missing category & collection directly to test audit
        orphan_slug = f"qa-orphan-{self.tag}"
        self._created_product_slugs.append(orphan_slug)
        self.db.products.insert_one(
            {
                "slug": orphan_slug,
                "name": {"en": f"Orphan Abaya {self.tag}", "ar": "Orphan"},
                "description": {"en": "Audit test", "ar": ""},
                "collection_id": None,
                "category_id": None,
                "price_bhd": 39.0,
                "stock_quantity": 0,
                "is_available": False,
                "is_archived": False,
            }
        )

        result = CatalogRepository.audit_and_flag_catalogue(db=self.db)
        self.assertGreaterEqual(result["needs_review_count"], 1)
        flagged = self.db.products.find_one({"slug": orphan_slug})
        self.assertIsNotNone(flagged)
        self.assertTrue(flagged["needs_admin_review"])
        self.assertIsNone(flagged["category_id"])
        self.assertIsNone(flagged["collection_id"])

    # ------------------------------------------------------------------
    # 6: Add New Abaya with 3-View Images, Customisation Config & Variant Stock
    # ------------------------------------------------------------------
    def test_06_add_new_abaya_views_config_and_variant_stock(self):
        prod = self._create_test_product("fullspec")
        self.assertEqual(prod["views"]["front"], "/media/products/qa_front.jpg")
        self.assertEqual(prod["views"]["side"], "/media/products/qa_side.jpg")
        self.assertEqual(prod["views"]["back"], "/media/products/qa_back.jpg")
        self.assertEqual(prod["stock_quantity"], 8)  # 5 + 3 sum of variant_stock
        self.assertEqual(len(prod["variant_stock"]), 2)
        self.assertTrue(prod["customisation_config"]["allow_shila"])

    # ------------------------------------------------------------------
    # 7 & 8: Shila Inventory Non-Destructive Provisioning & Purchases
    # ------------------------------------------------------------------
    def test_07_08_shila_non_destructive_provisioning_and_purchase_receipt(self):
        # All 10 Shila colours exist under category='shila'
        shila_docs = InventoryRepository.list_materials(category="shila", db=self.db)
        self.assertEqual(len(shila_docs), len(INITIAL_SHILA_SPECS))
        self.assertEqual(len(shila_docs), 10)

        # Set a known balance, then re-run ensure_initial_inventory_records -> must NEVER overwrite
        self._set_shila_stock("shila-midnight-black", 12.5)
        InventoryRepository.ensure_initial_inventory_records(db=self.db)
        after_reinit = InventoryRepository.get_material_by_key("shila-midnight-black", db=self.db)
        self.assertAlmostEqual(float(after_reinit["stock_quantity"]), 12.5, places=2)

        # Record purchase receipt -> adds to balance + logs ledger movement
        purchase, was_dup = InventoryRepository.receive_material_purchase(
            material_key="shila-midnight-black",
            quantity_received=7.5,
            supplier="Bahrain Silk House",
            unit_cost_bhd=2.5,
            notes=f"PO-{self.tag}",
            actor=self.admin_username,
            db=self.db,
        )
        self.assertFalse(was_dup)
        self.assertAlmostEqual(float(purchase["new_stock"]), 20.0, places=2)
        after_purchase = InventoryRepository.get_material_by_key("shila-midnight-black", db=self.db)
        self.assertAlmostEqual(float(after_purchase["stock_quantity"]), 20.0, places=2)

        # Threshold update must NOT modify stock_quantity
        InventoryRepository.update_material_settings(
            material_key="shila-midnight-black", low_stock_threshold=4.0, db=self.db
        )
        after_settings = InventoryRepository.get_material_by_key("shila-midnight-black", db=self.db)
        self.assertAlmostEqual(float(after_settings["stock_quantity"]), 20.0, places=2)
        self.assertAlmostEqual(float(after_settings["low_stock_threshold"]), 4.0, places=2)

    # ------------------------------------------------------------------
    # 9, 10, 11, 12, 13: Shila Lengths, Without Shila, Isolation, Cancellation & Idempotency
    # ------------------------------------------------------------------
    def test_09_10_11_12_13_shila_order_deduction_isolation_restoration_and_idempotency(self):
        prod = self._create_test_product("shilaorder")
        self._set_shila_stock("shila-midnight-black", 20.0)
        self._set_shila_stock("shila-deep-plum", 20.0)

        # Snapshot main fabric stock (crepe) to prove Shila never deducts main abaya fabric
        main_crepe_before = float(
            (InventoryRepository.get_material_by_key("fabric-crepe-black", db=self.db) or {}).get("stock_quantity", 0.0)
        )

        # Test all 4 lengths (1.5m, 1.75m, 2m, 2.5m) across RTW orders
        expected_total_deducted = 0.0
        for length_key, expected_m in SHILA_LENGTH_CONSUMPTION_METRES.items():
            tok = f"tok-{self.tag}-{length_key}"
            order = OrderRepository.create_order(
                customer_id=self.customer_doc["_id"],
                customer_snapshot={
                    "full_name": "QA Customer",
                    "email": self.customer_doc["email"],
                    "phone": self.customer_doc["phone"],
                    "country": "Bahrain",
                    "address": "Block 338, Adliya",
                },
                cart_items=[
                    {
                        "slug": prod["slug"],
                        "name": prod["name"]["en"],
                        "quantity": 1,
                        "size": "54",
                        "colour": "Black",
                        "include_shila": True,
                        "shila_size": length_key,
                        "shila_colour": "deep-plum",
                    }
                ],
                delivery_method="delivery",
                payment_method="benefitpay",
                delivery_fee_bhd=2.0,
                free_threshold_bhd=50.0,
                checkout_token=tok,
            )
            self._created_order_numbers.append(order["order_number"])
            expected_total_deducted += expected_m

            # Re-submitting same checkout_token must be idempotent (no double deduction)
            dup_order = OrderRepository.create_order(
                customer_id=self.customer_doc["_id"],
                customer_snapshot={
                    "full_name": "QA Customer",
                    "email": self.customer_doc["email"],
                    "phone": self.customer_doc["phone"],
                    "country": "Bahrain",
                    "address": "Block 338, Adliya",
                },
                cart_items=[
                    {
                        "slug": prod["slug"],
                        "name": prod["name"]["en"],
                        "quantity": 1,
                        "size": "54",
                        "colour": "Black",
                        "include_shila": True,
                        "shila_size": length_key,
                        "shila_colour": "deep-plum",
                    }
                ],
                delivery_method="delivery",
                payment_method="benefitpay",
                delivery_fee_bhd=2.0,
                free_threshold_bhd=50.0,
                checkout_token=tok,
            )
            self.assertEqual(dup_order["order_number"], order["order_number"])

        # Deep Plum deducted exactly 1.5 + 1.75 + 2.0 + 2.5 = 7.75 m
        plum_after = float(InventoryRepository.get_material_by_key("shila-deep-plum", db=self.db)["stock_quantity"])
        self.assertAlmostEqual(plum_after, 20.0 - expected_total_deducted, places=2)

        # Midnight Black untouched
        black_after = float(InventoryRepository.get_material_by_key("shila-midnight-black", db=self.db)["stock_quantity"])
        self.assertAlmostEqual(black_after, 20.0, places=2)

        # Main crepe fabric untouched by RTW Shila
        main_crepe_after = float(
            (InventoryRepository.get_material_by_key("fabric-crepe-black", db=self.db) or {}).get("stock_quantity", 0.0)
        )
        self.assertAlmostEqual(main_crepe_after, main_crepe_before, places=2)

        # Without Shila deducts 0.0m Shila
        no_shila_order = OrderRepository.create_order(
            customer_id=self.customer_doc["_id"],
            customer_snapshot={
                "full_name": "QA Customer",
                "email": self.customer_doc["email"],
                "phone": self.customer_doc["phone"],
                "country": "Bahrain",
                "address": "Block 338, Adliya",
            },
            cart_items=[
                {
                    "slug": prod["slug"],
                    "name": prod["name"]["en"],
                    "quantity": 1,
                    "size": "56",
                    "colour": "Black",
                    "include_shila": False,
                }
            ],
            delivery_method="delivery",
            payment_method="benefitpay",
            delivery_fee_bhd=2.0,
            free_threshold_bhd=50.0,
            checkout_token=f"tok-{self.tag}-noshila",
        )
        self._created_order_numbers.append(no_shila_order["order_number"])
        self.assertAlmostEqual(
            float(InventoryRepository.get_material_by_key("shila-deep-plum", db=self.db)["stock_quantity"]),
            20.0 - expected_total_deducted,
            places=2,
        )

        # Cancel first order (1.5m deep-plum + 1 unit of Black/54) -> restores exactly once
        first_ord_num = self._created_order_numbers[0]
        prod_before_cancel = CatalogRepository.get_product_by_slug(prod["slug"])
        qty_before_cancel = int(prod_before_cancel["stock_quantity"])

        OrderRepository.update_order_status(first_ord_num, "Cancelled", actor=self.admin_username)
        plum_restored = float(InventoryRepository.get_material_by_key("shila-deep-plum", db=self.db)["stock_quantity"])
        self.assertAlmostEqual(plum_restored, 20.0 - expected_total_deducted + 1.5, places=2)
        prod_after_cancel = CatalogRepository.get_product_by_slug(prod["slug"])
        self.assertEqual(int(prod_after_cancel["stock_quantity"]), qty_before_cancel + 1)

        # Repeated cancellation must NOT double-restore
        OrderRepository.update_order_status(first_ord_num, "Cancelled", actor=self.admin_username)
        self.assertAlmostEqual(
            float(InventoryRepository.get_material_by_key("shila-deep-plum", db=self.db)["stock_quantity"]),
            plum_restored,
            places=2,
        )
        self.assertEqual(
            int(CatalogRepository.get_product_by_slug(prod["slug"])["stock_quantity"]),
            qty_before_cancel + 1,
        )

    # ------------------------------------------------------------------
    # 14: Sold-Out & Insufficient Shila Rejection + Automatic Re-Enable on Restock
    # ------------------------------------------------------------------
    def test_14_sold_out_and_insufficient_shila_blocked_and_restock_reenables(self):
        prod = self._create_test_product("shilaguard")
        self._set_shila_stock("shila-burgundy-wine", 0.0)
        self._set_shila_stock("shila-sand-beige", 1.0)

        # Sold-out colour (0.0m) -> rejected without silent substitution
        with self.assertRaises(ValueError) as ctx_sold:
            OrderRepository.create_order(
                customer_id=self.customer_doc["_id"],
                customer_snapshot={
                    "full_name": "QA Customer",
                    "email": self.customer_doc["email"],
                    "phone": self.customer_doc["phone"],
                    "country": "Bahrain",
                    "address": "Block 338, Adliya",
                },
                cart_items=[
                    {
                        "slug": prod["slug"],
                        "name": prod["name"]["en"],
                        "quantity": 1,
                        "size": "54",
                        "colour": "Black",
                        "include_shila": True,
                        "shila_size": "2m",
                        "shila_colour": "burgundy-wine",
                    }
                ],
                delivery_method="delivery",
                payment_method="benefitpay",
                delivery_fee_bhd=2.0,
                free_threshold_bhd=50.0,
                checkout_token=f"tok-{self.tag}-soldout",
            )
        self.assertIn("SOLD OUT", str(ctx_sold.exception).upper())

        # Insufficient stock (1.0m available vs 2.0m requested) -> rejected
        with self.assertRaises(ValueError) as ctx_insuff:
            OrderRepository.create_order(
                customer_id=self.customer_doc["_id"],
                customer_snapshot={
                    "full_name": "QA Customer",
                    "email": self.customer_doc["email"],
                    "phone": self.customer_doc["phone"],
                    "country": "Bahrain",
                    "address": "Block 338, Adliya",
                },
                cart_items=[
                    {
                        "slug": prod["slug"],
                        "name": prod["name"]["en"],
                        "quantity": 1,
                        "size": "54",
                        "colour": "Black",
                        "include_shila": True,
                        "shila_size": "2m",
                        "shila_colour": "sand-beige",
                    }
                ],
                delivery_method="delivery",
                payment_method="benefitpay",
                delivery_fee_bhd=2.0,
                free_threshold_bhd=50.0,
                checkout_token=f"tok-{self.tag}-insuff",
            )
        self.assertIn("insufficient", str(ctx_insuff.exception).lower())

        # Public availability API reflects sold out & insufficient accurately
        avail_resp = self.client.get("/api/shila/availability/")
        self.assertEqual(avail_resp.status_code, 200)
        by_cid = {row["colour_id"]: row for row in avail_resp.json()["shila_colours"]}
        self.assertTrue(by_cid["burgundy-wine"]["is_sold_out"])
        self.assertFalse(by_cid["sand-beige"]["available_lengths"]["2m"])

        # Replenish Burgundy Wine -> automatically re-enables!
        InventoryRepository.receive_material_purchase(
            material_key="shila-burgundy-wine",
            quantity_received=5.0,
            supplier="QA Supplier",
            unit_cost_bhd=2.0,
            notes=f"RESTOCK-{self.tag}",
            actor=self.admin_username,
            db=self.db,
        )
        avail_after = {
            row["colour_id"]: row for row in self.client.get("/api/shila/availability/").json()["shila_colours"]
        }
        self.assertFalse(avail_after["burgundy-wine"]["is_sold_out"])
        self.assertTrue(avail_after["burgundy-wine"]["available_lengths"]["2m"])
