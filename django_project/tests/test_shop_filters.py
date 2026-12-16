"""
Automated Integration & Integrity Tests for LUNA ABAYAS — Shop Filters Management:
- Non-destructive provisioning of the 8 initial Shop Filter groups via `$setOnInsert`
- Strict separation between Categories, Collections, and Shop Filters (no duplication)
- Collection -> Occasions / Collections filter synchronization (`show_in_shop_filters`)
- Dynamic auto-update of storefront filter options when new abayas/attributes/colours are added
- Editing option display labels NEVER renames or corrupts underlying categories, collections, or products
- Safe removal of unused custom options vs safe deactivation of linked/in-use options (zero product deletion)
- Hiding empty options on storefront by default unless `show_when_empty=True`
- Group ordering, option ordering, group activate/deactivate, expanded/collapsed defaults, colour control types
- Multi-filter combination (`category`, `collection`, `style`, `sleeve`, `colour`, `material`, price, `availability`, `q`, `sort`)
- Availability filter strictly reflects real inventory stock (`is_available and stock_quantity > 0`)
- Backend validation rejecting fake availability states and normalizing inverted price ranges
- `/api/shop-filters/` live endpoint & Atelier Admin RBAC views

Run locally against MongoDB:
    cd django_project
    python manage.py test tests.test_shop_filters
"""

from __future__ import annotations

import uuid

from django.test import Client, SimpleTestCase

from apps.core.mongo import ensure_indexes
from apps.core.repositories import AdminUserRepository, CatalogRepository
from apps.core.shop_filters_repository import INITIAL_FILTER_GROUP_SPECS, ShopFiltersRepository
from tests._mongo_test_isolation import MongoTestIsolationMixin


class LunaShopFiltersManagementTests(MongoTestIsolationMixin, SimpleTestCase):
    """Non-destructive end-to-end tests for Shop Filters Management & dynamic storefront filtering (runs on abaya_store_test)."""

    def setUp(self):
        self.db = self.get_isolated_test_db()
        ensure_indexes(self.db)
        self.tag = f"sftest_{uuid.uuid4().hex[:8]}"

        # Snapshot existing shop_filter_groups so real admin configuration is restored cleanly
        ShopFiltersRepository.ensure_default_filter_groups(db=self.db)
        self._filter_groups_snapshot = list(self.db.shop_filter_groups.find({}))

        self._created_category_slugs: list[str] = []
        self._created_collection_slugs: list[str] = []
        self._created_product_slugs: list[str] = []

        self.admin_username = f"{self.tag}_admin"
        self.admin_email = f"{self.tag}_admin@luna-abayas.bh"
        self.admin_password = "ShopFiltersAdmin!2026"
        self.admin_doc = AdminUserRepository.create_or_update_admin(
            username=self.admin_username,
            email=self.admin_email,
            raw_password=self.admin_password,
            full_name="Shop Filters QA Admin",
            role="admin",
        )

        self.cat_everyday = CatalogRepository.create_category(
            name_en=f"QA Everyday {self.tag}",
            name_ar=f"QA Everyday {self.tag}",
            slug=f"qa-cat-everyday-{self.tag}",
            display_order=91,
            is_active=True,
        )
        self._created_category_slugs.append(self.cat_everyday["slug"])

        self.col_ramadan = CatalogRepository.create_collection(
            name_en=f"QA Ramadan {self.tag} Collection",
            name_ar=f"QA Ramadan {self.tag}",
            slug=f"qa-col-ramadan-{self.tag}",
            display_order=91,
            is_active=True,
            show_in_shop_filters=True,
        )
        self._created_collection_slugs.append(self.col_ramadan["slug"])

        self.col_hidden_filter = CatalogRepository.create_collection(
            name_en=f"QA Private Drop {self.tag}",
            name_ar=f"QA Private Drop {self.tag}",
            slug=f"qa-col-private-{self.tag}",
            display_order=92,
            is_active=True,
            show_in_shop_filters=False,
        )
        self._created_collection_slugs.append(self.col_hidden_filter["slug"])

        self.style_unique = f"CapeCut-{self.tag}"
        self.sleeve_unique = f"PleatedSleeve-{self.tag}"
        self.material_unique = f"SilkOrganza-{self.tag}"
        self.colour_unique = f"Emerald-{self.tag}"

        self.prod_in_stock = CatalogRepository.create_product(
            {
                "slug": f"qa-abaya-instock-{self.tag}",
                "name": {"en": f"QA Emerald Cape {self.tag}", "ar": f"QA Emerald Cape {self.tag}"},
                "category_id": self.cat_everyday["_id"],
                "collection_id": self.col_ramadan["_id"],
                "price_bhd": 52.0,
                "stock_quantity": 6,
                "low_stock_threshold": 2,
                "is_available": True,
                "style": self.style_unique,
                "sleeve_type": self.sleeve_unique,
                "material": self.material_unique,
                "available_colours": [
                    {"code": self.colour_unique.lower(), "label": {"en": self.colour_unique, "ar": self.colour_unique}, "hex": "#1B5E42"}
                ],
                "available_sizes": ["52", "54", "56"],
                "description": {"en": "QA test abaya in stock", "ar": ""},
            }
        )
        self._created_product_slugs.append(self.prod_in_stock["slug"])

        self.prod_out_stock = CatalogRepository.create_product(
            {
                "slug": f"qa-abaya-outstock-{self.tag}",
                "name": {"en": f"QA SoldOut Cape {self.tag}", "ar": f"QA SoldOut Cape {self.tag}"},
                "category_id": self.cat_everyday["_id"],
                "collection_id": self.col_ramadan["_id"],
                "price_bhd": 74.0,
                "stock_quantity": 0,
                "low_stock_threshold": 2,
                "is_available": False,
                "style": self.style_unique,
                "sleeve_type": self.sleeve_unique,
                "material": self.material_unique,
                "available_colours": [
                    {"code": self.colour_unique.lower(), "label": {"en": self.colour_unique, "ar": self.colour_unique}, "hex": "#1B5E42"}
                ],
                "available_sizes": ["52", "54"],
                "description": {"en": "QA test abaya out of stock", "ar": ""},
            }
        )
        self._created_product_slugs.append(self.prod_out_stock["slug"])

    def tearDown(self):
        # Clean up isolated test entities only
        if self._created_product_slugs:
            self.db.products.delete_many({"slug": {"$in": self._created_product_slugs}})
        if self._created_collection_slugs:
            self.db.collections.delete_many({"slug": {"$in": self._created_collection_slugs}})
        if self._created_category_slugs:
            self.db.categories.delete_many({"slug": {"$in": self._created_category_slugs}})
        self.db.admin_users.delete_many({"username": self.admin_username})

        # Restore original shop_filter_groups documents non-destructively
        self.db.shop_filter_groups.delete_many({})
        if self._filter_groups_snapshot:
            self.db.shop_filter_groups.insert_many(self._filter_groups_snapshot)

    def _login_admin(self) -> Client:
        client = Client()
        resp = client.post(
            "/atelier-admin/login/",
            {"identifier": self.admin_username, "password": self.admin_password},
        )
        self.assertEqual(resp.status_code, 302)
        return client

    def test_01_initial_filter_groups_provisioned_non_destructively(self):
        groups = ShopFiltersRepository.list_filter_groups(for_storefront=False, db=self.db)
        keys = [g["group_key"] for g in groups]
        expected = [s["group_key"] for s in INITIAL_FILTER_GROUP_SPECS]
        for key in expected:
            self.assertIn(key, keys)

        # Updating a group label must NOT be overwritten when ensure_default_filter_groups runs again
        ShopFiltersRepository.update_group_settings(
            "style",
            label="Custom Style Label",
            display_order=3,
            control_type="checkbox",
            is_active=True,
            is_expanded_default=False,
            db=self.db,
        )
        ShopFiltersRepository.ensure_default_filter_groups(db=self.db)
        detail = ShopFiltersRepository.get_filter_group_detail("style", db=self.db)
        self.assertIsNotNone(detail)
        self.assertEqual(detail["label"], "Custom Style Label")
        self.assertFalse(detail["is_expanded_default"])

    def test_02_auto_derivation_of_new_attributes_colours_categories_and_collections(self):
        payload = ShopFiltersRepository.get_storefront_payload(db=self.db)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["live"])
        by_key = {g["group_key"]: g for g in payload["groups"]}

        # Linked Category appears automatically
        cat_vals = {o["value"] for o in by_key["categories"]["options"]}
        self.assertIn(self.cat_everyday["slug"], cat_vals)

        # Linked Collection with show_in_shop_filters=True appears, while show_in_shop_filters=False does NOT
        col_vals = {o["value"] for o in by_key["collections"]["options"]}
        self.assertIn(self.col_ramadan["slug"], col_vals)
        self.assertNotIn(self.col_hidden_filter["slug"], col_vals)

        # Dynamically added product style, sleeve, material, and colour appear automatically
        self.assertIn(self.style_unique, {o["value"] for o in by_key["style"]["options"]})
        self.assertIn(self.sleeve_unique, {o["value"] for o in by_key["sleeve"]["options"]})
        self.assertIn(self.material_unique, {o["value"] for o in by_key["material"]["options"]})
        colour_opt = next(o for o in by_key["colour"]["options"] if o["value"] == self.colour_unique)
        self.assertEqual(colour_opt["colour_hex"], "#1B5E42")
        self.assertEqual(colour_opt["product_count"], 2)

    def test_03_editing_filter_option_label_never_renames_underlying_records(self):
        # Cannot manually add duplicate options to Categories or Collections filter groups
        with self.assertRaises(ValueError):
            ShopFiltersRepository.add_option("categories", label="Fake Category", db=self.db)
        with self.assertRaises(ValueError):
            ShopFiltersRepository.add_option("collections", label="Fake Collection", db=self.db)

        # Rename display label on Categories filter option -> underlying category name/slug stays intact
        cat_group = ShopFiltersRepository.get_filter_group_detail("categories", db=self.db)
        cat_opt = next(o for o in cat_group["options"] if o["value"] == self.cat_everyday["slug"])
        ShopFiltersRepository.edit_option(
            "categories",
            cat_opt["option_key"],
            label="Daily Chic Display Label",
            display_order=cat_opt["display_order"],
            is_active=True,
            show_when_empty=False,
            db=self.db,
        )
        raw_cat = self.db.categories.find_one({"slug": self.cat_everyday["slug"]})
        self.assertEqual(raw_cat["name"]["en"], self.cat_everyday["name"]["en"])

        # Rename display label on Style filter option -> underlying product style stays intact
        style_group = ShopFiltersRepository.get_filter_group_detail("style", db=self.db)
        style_opt = next(o for o in style_group["options"] if o["value"] == self.style_unique)
        ShopFiltersRepository.edit_option(
            "style",
            style_opt["option_key"],
            label="Signature Cape Silhouette",
            display_order=style_opt["display_order"],
            is_active=True,
            show_when_empty=False,
            db=self.db,
        )
        raw_prod = self.db.products.find_one({"slug": self.prod_in_stock["slug"]})
        self.assertEqual(raw_prod["style"], self.style_unique)

    def test_04_empty_option_hidden_by_default_and_safe_removal_vs_deactivation(self):
        # Add custom unused option (0 products) -> hidden on storefront unless show_when_empty=True
        added = ShopFiltersRepository.add_option(
            "material",
            label=f"Cashmere-{self.tag}",
            show_when_empty=False,
            db=self.db,
        )
        sf_mat = ShopFiltersRepository.get_filter_group_detail("material", for_storefront=True, db=self.db)
        self.assertNotIn(added["option_key"], {o["option_key"] for o in sf_mat["options"]})

        # Enable show_when_empty -> visible on storefront
        ShopFiltersRepository.edit_option(
            "material",
            added["option_key"],
            label=added["label"],
            display_order=added["display_order"],
            is_active=True,
            show_when_empty=True,
            db=self.db,
        )
        sf_mat2 = ShopFiltersRepository.get_filter_group_detail("material", for_storefront=True, db=self.db)
        self.assertIn(added["option_key"], {o["option_key"] for o in sf_mat2["options"]})

        # Remove unused custom option -> cleanly removed
        action, _ = ShopFiltersRepository.remove_or_deactivate_option("material", added["option_key"], db=self.db)
        self.assertEqual(action, "removed")

        # Attempt to remove an in-use product-backed option -> safely DEACTIVATED, products untouched!
        mat_group = ShopFiltersRepository.get_filter_group_detail("material", for_storefront=False, db=self.db)
        in_use_opt = next(o for o in mat_group["options"] if o["value"] == self.material_unique)
        self.assertEqual(in_use_opt["product_count"], 2)
        action2, msg2 = ShopFiltersRepository.remove_or_deactivate_option("material", in_use_opt["option_key"], db=self.db)
        self.assertEqual(action2, "deactivated")
        self.assertIn("2 abaya", msg2)
        # Verify both products still exist with original material intact
        self.assertEqual(
            self.db.products.count_documents({"material": self.material_unique, "slug": {"$in": self._created_product_slugs}}),
            2,
        )
        # Hidden on storefront after deactivation
        sf_mat3 = ShopFiltersRepository.get_filter_group_detail("material", for_storefront=True, db=self.db)
        self.assertNotIn(in_use_opt["option_key"], {o["option_key"] for o in (sf_mat3["options"] if sf_mat3 else [])})

    def test_05_multi_filter_combination_inventory_availability_and_validation(self):
        # Backend validation strips invalid availability & normalizes inverted min/max prices
        validated = ShopFiltersRepository.validate_filter_params(
            categories=[self.cat_everyday["slug"]],
            collections=[self.col_ramadan["slug"]],
            styles=[self.style_unique],
            sleeves=[self.sleeve_unique],
            colours=[self.colour_unique],
            materials=[self.material_unique],
            min_price=60.0,
            max_price=40.0,  # inverted intentionally -> swapped to 40..60
            availability=["in_stock", "fake_status_injected"],
            db=self.db,
        )
        self.assertEqual(validated["availability"], ["in_stock"])
        self.assertEqual(validated["min_price"], 40.0)
        self.assertEqual(validated["max_price"], 60.0)

        matches = CatalogRepository.filter_catalogue(
            categories=validated["categories"],
            collections=validated["collections"],
            styles=validated["styles"],
            sleeves=validated["sleeves"],
            colours=validated["colours"],
            materials=validated["materials"],
            min_price=validated["min_price"],
            max_price=validated["max_price"],
            availability=validated["availability"],
        )
        slugs = [p["slug"] for p in matches]
        self.assertEqual(slugs, [self.prod_in_stock["slug"]])

        # Filtering for out_of_stock returns only the real out-of-stock abaya
        out_matches = CatalogRepository.filter_catalogue(
            collections=[self.col_ramadan["slug"]],
            availability=["out_of_stock"],
        )
        self.assertEqual([p["slug"] for p in out_matches], [self.prod_out_stock["slug"]])

    def test_06_api_and_atelier_admin_endpoints(self):
        # Public /api/shop-filters/ returns live JSON with Cache-Control: no-store
        public_client = Client()
        api_resp = public_client.get("/api/shop-filters/")
        self.assertEqual(api_resp.status_code, 200)
        self.assertEqual(api_resp["Cache-Control"], "no-store")
        data = api_resp.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["live"])
        self.assertTrue(len(data["groups"]) >= 1)

        # Unauthenticated access to Atelier Admin Shop Filters redirects to admin login
        anon_admin_resp = public_client.get("/atelier-admin/shop-filters/")
        self.assertEqual(anon_admin_resp.status_code, 302)

        # Authenticated Atelier Admin can load overview, detail, and switch colour control type
        admin_client = self._login_admin()
        list_resp = admin_client.get("/atelier-admin/shop-filters/")
        self.assertEqual(list_resp.status_code, 200)
        self.assertContains(list_resp, "Shop Filters Management")

        detail_resp = admin_client.get("/atelier-admin/shop-filters/colour/")
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(detail_resp, self.colour_unique)

        save_resp = admin_client.post(
            "/atelier-admin/shop-filters/colour/",
            {
                "label": "Fabric Colours",
                "description": "Swatches or checkboxes",
                "display_order": 5,
                "control_type": "checkbox",
                "is_active": "on",
                "is_expanded_default": "",
            },
        )
        self.assertEqual(save_resp.status_code, 302)
        updated_col = ShopFiltersRepository.get_filter_group_detail("colour", db=self.db)
        self.assertEqual(updated_col["label"], "Fabric Colours")
        self.assertEqual(updated_col["control_type"], "checkbox")
        self.assertFalse(updated_col["is_expanded_default"])
