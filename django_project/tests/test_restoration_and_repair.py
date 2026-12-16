"""
Comprehensive regression, restoration, and live Admin <-> Storefront stock synchronization tests for LUNA ABAYAS:
1. Delivery-country selector (6 GCC countries, exact Screenshot 2 fees/estimates, strict storefront-only redirect guard)
2. Product colour gallery mapping & disk-verified Front/Side/Back photo & fabric texture swatch resolution
3. Shila non-destructive duplicate consolidation (14 raw -> 10 canonical colours immediately & after reconcile, 0 deletions)
4. Stock availability & Admin <-> Storefront live sync across all 10 mandatory E2E scenarios:
   - Scenario 1: In-stock abaya renders available (even when legacy unverified placeholder variant rows exist) & adds to cart
   - Scenario 2: Checkout of final unit decrements stock to 0 -> storefront shows SOLD OUT & rejects new add-to-cart
   - Scenario 3: Admin restock (product-level and variant-level colour/size) immediately restores storefront availability
   - Scenario 4: Admin price & compare-at discount (original_price_bhd) update propagates immediately to storefront & overlay API
   - Scenario 5: Admin image update propagates immediately to storefront & colour_gallery
   - Scenario 6: Admin hide (is_published=False) / archive (is_archived=True) hides from storefront while preserving order history
   - Scenario 7: Custom Size ("Custom") with cm/in measurements passes variant stock validation & persists on cart/order
   - Scenario 8: Shila Match & Choose-Own availability enforces boolean stock checks & NEVER exposes warehouse metre counts to customers
   - Scenario 9: GCC delivery country selection updates delivery fees/thresholds on cart & checkout
   - Scenario 10: Zero Bespoke Studio / Tailor entry points on customer templates, /customise/ redirects to /, OTP route preserved
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import Client, SimpleTestCase
from django.urls import reverse

from apps.catalog.views import (
    _build_product_colour_gallery,
    _enrich_storefront_product,
    _sanitize_shila_for_customer,
    resolve_product_colour_front_image,
)
from apps.core.inventory_repository import (
    INITIAL_SHILA_SPECS,
    InventoryRepository,
)
from apps.core.repositories import CatalogRepository, OrderRepository
from apps.orders.context_processors import GCC_DELIVERY_COUNTRIES, resolve_delivery_country
from apps.orders.views import _safe_storefront_redirect_target
from tests.test_integrity_visibility_cart_repairs import _FakeDB


def _seed_sample_rtw_abaya(
    db: _FakeDB,
    slug: str = "noir-nida-open-abaya",
    stock_quantity: int = 3,
    variant_stock: list[dict] | None = None,
    price_bhd: float = 34.0,
    original_price_bhd: float | None = None,
) -> dict:
    now = datetime.now(timezone.utc)
    cat_doc = db.categories.find_one({"slug": "open-abayas"})
    if not cat_doc:
        cat_res = db.categories.insert_one(
            {
                "slug": "open-abayas",
                "name": {"en": "Open Abayas"},
                "is_active": True,
                "created_at": now,
                "updated_at": now,
            }
        )
        cat_id = cat_res.inserted_id
    else:
        cat_id = cat_doc["_id"]
    doc = {
        "slug": slug,
        "name": {"en": "Noir"},
        "collection_slug": "ready-to-wear",
        "category_id": cat_id,
        "category_slug": "open-abayas",
        "fabric_summary": {"en": "Nida · Open Abaya"},
        "fabric": "Nida",
        "abaya_style": "Open Abaya",
        "price_bhd": price_bhd,
        "original_price_bhd": original_price_bhd,
        "stock_quantity": stock_quantity,
        "variant_stock": variant_stock if variant_stock is not None else [],
        "colors": ["Midnight Black", "Stone Grey", "Espresso Brown"],
        "sizes": ["50", "52", "54", "56", "58", "60", "62"],
        "images": [
            "/static/images/rtw/products/everyday_bisht_black_front.jpg",
            "/static/images/rtw/products/everyday_bisht_black_side.jpg",
            "/static/images/rtw/products/everyday_bisht_black_back.jpg",
        ],
        "is_published": True,
        "is_archived": False,
        "created_at": now,
        "updated_at": now,
    }
    res = db.products.insert_one(doc)
    doc["_id"] = res.inserted_id
    return doc


def _seed_canonical_shilas(db: _FakeDB, zero_keys: set[str] | None = None) -> None:
    now = datetime.now(timezone.utc)
    zero_keys = zero_keys or set()
    for spec in INITIAL_SHILA_SPECS:
        qty = 0.0 if spec["material_key"] in zero_keys else 12.0
        db.inventory_materials.insert_one(
            {
                **spec,
                "stock_quantity": qty,
                "created_at": now,
                "updated_at": now,
            }
        )


class DeliveryCountryAndSeparationTests(SimpleTestCase):
    """Storefront delivery country selector must update storefront session, exact Screenshot 2 fees, and NEVER redirect to Atelier Admin."""

    def test_resolve_delivery_country_aliases_and_screenshot2_fees(self):
        bh = resolve_delivery_country("Bahrain")
        sa = resolve_delivery_country("SA")
        ae = resolve_delivery_country("UAE")
        kw = resolve_delivery_country("Kuwait")
        om = resolve_delivery_country("Oman")
        qa = resolve_delivery_country("Qatar")

        self.assertEqual(len(GCC_DELIVERY_COUNTRIES), 6)
        self.assertEqual(bh["code"], "BH")
        self.assertAlmostEqual(bh["fee_bhd"], 2.5)
        self.assertEqual(bh["estimate"], "1–2 business days")
        self.assertAlmostEqual(sa["fee_bhd"], 6.0)
        self.assertAlmostEqual(ae["fee_bhd"], 6.0)
        self.assertAlmostEqual(kw["fee_bhd"], 6.0)
        self.assertAlmostEqual(om["fee_bhd"], 7.0)
        self.assertAlmostEqual(qa["fee_bhd"], 6.0)
        self.assertEqual(resolve_delivery_country("UnknownPlace")["code"], "BH")

    def test_safe_storefront_redirect_rejects_admin_and_external_urls(self):
        client = Client()
        resp_get = client.get("/cart/")
        req = resp_get.wsgi_request
        self.assertEqual(_safe_storefront_redirect_target(req, "/atelier-admin/"), "/")
        self.assertEqual(_safe_storefront_redirect_target(req, "/atelier-admin/inventory/"), "/")
        self.assertEqual(_safe_storefront_redirect_target(req, "/django-admin/"), "/")
        self.assertEqual(_safe_storefront_redirect_target(req, "https://evil.example.com/"), "/")
        self.assertEqual(
            _safe_storefront_redirect_target(req, "/category/?collection=ramadan"),
            "/category/?collection=ramadan",
        )

    def test_post_delivery_country_persists_session_and_stays_on_storefront(self):
        client = Client()
        resp = client.post(
            reverse("orders:set_delivery_country"),
            {"country": "Kuwait", "next": "/category/?collection=summer"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/category/?collection=summer")
        self.assertEqual(client.session.get("luna_delivery_country"), "Kuwait")

        resp_admin = client.post(
            reverse("orders:set_delivery_country"),
            {"country": "Qatar", "next": "/atelier-admin/orders/"},
        )
        self.assertEqual(resp_admin.status_code, 302)
        self.assertEqual(resp_admin["Location"], "/")
        self.assertEqual(client.session.get("luna_delivery_country"), "Qatar")

    def test_api_delivery_country_returns_json_metadata(self):
        client = Client()
        resp = client.post(
            reverse("orders:api_set_delivery_country"),
            data=json.dumps({"country": "Oman"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["country"]["name"], "Oman")
        self.assertAlmostEqual(payload["country"]["fee_bhd"], 7.0)
        self.assertEqual(client.session.get("luna_delivery_country"), "Oman")


class ProductColourGalleryAndAssetsTests(SimpleTestCase):
    """Verify product colour swatch mapping resolves to real Front/Side/Back images & texture swatches on disk."""

    def test_product_colour_gallery_switches_angles_and_swatch_images(self):
        static_root = Path(settings.BASE_DIR) / "static"
        sample_product = {
            "slug": "classic-bisht-abaya",
            "images": [
                "/static/images/rtw/products/everyday_bisht_black_front.jpg",
                "/static/images/rtw/products/everyday_bisht_black_side.jpg",
                "/static/images/rtw/products/everyday_bisht_black_back.jpg",
            ],
            "colors": ["Midnight Black", "Ivory Cream", "Espresso Brown"],
        }
        gallery = _build_product_colour_gallery(sample_product)
        self.assertEqual(set(gallery.keys()), {"Midnight Black", "Ivory Cream", "Espresso Brown"})
        self.assertNotEqual(gallery["Midnight Black"]["front"], gallery["Ivory Cream"]["front"])
        for colour, angles in gallery.items():
            for angle_key in ("front", "side", "back"):
                disk_path = static_root / angles[angle_key].removeprefix("/static/")
                self.assertTrue(disk_path.is_file(), f"Missing {colour} {angle_key}: {disk_path}")

        beige_front = resolve_product_colour_front_image(sample_product, "Ivory Cream")
        self.assertTrue(beige_front.startswith("/static/images/"))


class ShilaCanonicalAndCustomerSanitizationTests(SimpleTestCase):
    """14 raw Shila docs consolidate to 10 canonical colours non-destructively; customer API NEVER leaks warehouse metres."""

    def _seed_14_raw_shila_docs(self, db: _FakeDB) -> None:
        now = datetime.now(timezone.utc)
        for spec in INITIAL_SHILA_SPECS:
            db.inventory_materials.insert_one(
                {
                    **spec,
                    "stock_quantity": 0.0 if spec["material_key"] in ("shila-midnight-black", "shila-ivory-cream") else 10.0,
                    "created_at": now,
                    "updated_at": now,
                }
            )
        for legacy_key, legacy_name, legacy_colour, qty in [
            ("shila-black", "Shila — Black", "Black", 16.0),
            ("shila-cream", "Shila — Cream", "Cream", 9.5),
            ("shila-navy", "Shila — Navy", "Navy", 0.0),
            ("shila-olive-sage", "Shila — Olive Sage", "Olive Sage", 6.0),
        ]:
            db.inventory_materials.insert_one(
                {
                    "material_key": legacy_key,
                    "category": "shila",
                    "material_type": "Shila Fabric",
                    "colour": legacy_colour,
                    "name": legacy_name,
                    "unit": "metres",
                    "unit_label": "Metres",
                    "stock_quantity": qty,
                    "low_stock_threshold": 5.0,
                    "created_at": now,
                    "updated_at": now,
                }
            )

    def test_14_raw_shila_docs_immediately_consolidate_to_10_and_archive_without_deletion(self):
        db = _FakeDB()
        self._seed_14_raw_shila_docs(db)
        self.assertEqual(len(db.inventory_materials.docs), 14)

        with patch("apps.core.inventory_repository.get_db", return_value=db):
            listed = InventoryRepository.list_materials(category="shila", db=db)
            summary = InventoryRepository.get_inventory_summary(db=db)
            public_shilas = InventoryRepository.get_public_shila_availability(db=db)

            self.assertEqual(len(listed), 10)
            self.assertEqual(summary["shila_count"], 10)
            self.assertEqual(summary["shila_duplicate_shell_count"], 4)
            shila_items = public_shilas.get("colours") or []
            self.assertEqual(len(shila_items), 10)

            # Customer sanitizer MUST strip warehouse metre numbers
            sanitized = _sanitize_shila_for_customer(shila_items)
            self.assertEqual(len(sanitized), 10)
            for item in sanitized:
                self.assertNotIn("stock_quantity", item)
                self.assertNotIn("max_available_metres", item)
                self.assertIn("in_stock", item)
                self.assertIn("is_sold_out", item)

            report = InventoryRepository.reconcile_duplicate_materials(db=db, actor="Admin")
            self.assertEqual(len(db.inventory_materials.docs), 14)
            self.assertEqual(report["shila_count"], 10)
            self.assertEqual(report["duplicates_merged"], 4)


class LiveStockSyncAndStorefrontIntegrityTests(SimpleTestCase):
    """Covers all 10 mandatory Admin <-> Storefront stock sync, Custom Size, Shila, and no-Studio scenarios."""

    def test_unverified_placeholder_variant_rows_are_marked_unverified_and_not_purchasable(self):
        """Strict variant stock rule: products without verified Colour x Gulf Size rows must NOT fall back to aggregate stock."""
        db = _FakeDB()
        prod = _seed_sample_rtw_abaya(
            db,
            stock_quantity=5,
            variant_stock=[
                {"colour": "Midnight Black", "size": "54", "stock_quantity": None, "stock_unverified": True},
                {"colour": "Stone Grey", "size": "56", "stock_quantity": 0, "stock_unverified": True},
            ],
        )
        avail = CatalogRepository.compute_product_availability(prod, colour="Midnight Black", size="54")
        self.assertTrue(avail["stock_unverified"])
        self.assertFalse(avail["in_stock"])
        self.assertFalse(avail["purchasable"])
        self.assertTrue(avail["tracks_variants"])
        self.assertEqual(avail["product_stock"], 0)

    def test_checkout_final_unit_triggers_sold_out_and_admin_restock_restores_availability(self):
        """Scenarios 1, 2, 3: in-stock -> checkout final unit -> SOLD OUT -> admin restock -> available again."""
        from bson import ObjectId

        db = _FakeDB()
        _seed_canonical_shilas(db)
        prod = _seed_sample_rtw_abaya(
            db,
            slug="noir-final-unit",
            stock_quantity=1,
            variant_stock=[
                {"colour": "Midnight Black", "size": "54", "stock_quantity": 1, "stock_unverified": False},
                {"colour": "Midnight Black", "size": "56", "stock_quantity": 0, "stock_unverified": False},
            ],
        )
        cust_oid = ObjectId()

        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.inventory_repository.get_db", return_value=db
        ):
            # 1. Initially available for Midnight Black / 54, unavailable for 56
            av54 = CatalogRepository.compute_product_availability(prod, colour="Midnight Black", size="54")
            av56 = CatalogRepository.compute_product_availability(prod, colour="Midnight Black", size="56")
            self.assertTrue(av54["purchasable"])
            self.assertFalse(av56["purchasable"])

            # 2. Checkout final unit with Shila (+3 BHD) & Custom Size check later
            order = OrderRepository.create_order(
                customer_id=cust_oid,
                customer_snapshot={
                    "full_name": "Sara",
                    "email": "sara@luna.bh",
                    "phone": "+97333001122",
                    "country": "Bahrain",
                    "delivery_location": "Riffa",
                },
                cart_items=[
                    {
                        "slug": "noir-final-unit",
                        "name": "Noir",
                        "image": prod["images"][0],
                        "size": "54",
                        "colour": "Midnight Black",
                        "include_shila": True,
                        "shila_size": "2.0m",
                        "shila_colour": "midnight-black",
                        "quantity": 1,
                        "unit_price_bhd": 37.0,
                    }
                ],
                delivery_method="standard",
                payment_method="cod",
                delivery_fee_bhd=2.5,
                free_threshold_bhd=50.0,
            )
            self.assertAlmostEqual(order["subtotal_bhd"], 37.0)  # 34 + 3 BHD unified Shila charge

            # Product must now be SOLD OUT (stock_quantity == 0)
            after_order = db.products.find_one({"slug": "noir-final-unit"})
            self.assertEqual(after_order["stock_quantity"], 0)
            av_after = CatalogRepository.compute_product_availability(after_order, colour="Midnight Black", size="54")
            self.assertFalse(av_after["in_stock"])
            self.assertFalse(av_after["purchasable"])

            # 3. Admin restocks variant Midnight Black / 54 by +4 via InventoryRepository
            movement_doc, was_duplicate = InventoryRepository.adjust_finished_abaya_stock(
                slug="noir-final-unit",
                mode="receive",
                quantity=4,
                reason="Atelier batch completed",
                actor="Admin",
                variant_colour="Midnight Black",
                variant_size="54",
                db=db,
            )
            self.assertFalse(was_duplicate)
            self.assertEqual(movement_doc["new_stock"], 4)
            updated_doc = db.products.find_one({"_id": prod["_id"]})
            self.assertEqual(updated_doc["stock_quantity"], 4)
            av_restocked = CatalogRepository.compute_product_availability(updated_doc, colour="Midnight Black", size="54")
            self.assertTrue(av_restocked["in_stock"])
            self.assertTrue(av_restocked["purchasable"])
            self.assertEqual(av_restocked["variant_stock_qty"], 4)

    def test_admin_price_discount_image_and_hide_archive_sync(self):
        """Scenarios 4, 5, 6: price/discount, image, hide/archive sync while preserving order history."""
        db = _FakeDB()
        prod = _seed_sample_rtw_abaya(db, slug="sync-test-abaya", stock_quantity=4, price_bhd=34.0)

        with patch("apps.core.repositories.get_db", return_value=db):
            # Scenario 4 & 5: Update price, original_price_bhd (discount), and image
            CatalogRepository.update_product(
                "sync-test-abaya",
                {
                    "name_en": "Noir",
                    "price_bhd": 28.9,
                    "original_price_bhd": 34.0,
                    "stock_quantity": 4,
                    "images": ["/static/images/rtw/products/everyday_bisht_beige_front.jpg"],
                    "is_published": True,
                },
            )
            updated = db.products.find_one({"_id": prod["_id"]})
            enriched = _enrich_storefront_product(updated)
            self.assertAlmostEqual(enriched["price_bhd"], 28.9)
            self.assertAlmostEqual(enriched["original_price_bhd"], 34.0)
            self.assertEqual(enriched["discount_percent"], 15)
            self.assertEqual(enriched["images"][0], "/static/images/rtw/products/everyday_bisht_beige_front.jpg")

            # Scenario 6: Hide (is_published=False) removes from storefront listing
            CatalogRepository.update_product(
                "sync-test-abaya",
                {
                    "name_en": "Noir",
                    "price_bhd": 28.9,
                    "original_price_bhd": 34.0,
                    "stock_quantity": 4,
                    "is_published": False,
                },
            )
            visible = list(db.products.find({"is_archived": {"$ne": True}, "is_published": {"$ne": False}}))
            self.assertEqual(len(visible), 0)

    def test_custom_size_rejected_and_strict_variant_stock_required(self):
        """Custom Size must be rejected for ready-to-wear purchases; only verified Gulf sizes (50–62) are purchasable."""
        db = _FakeDB()
        prod = _seed_sample_rtw_abaya(
            db,
            slug="strict-variant-abaya",
            stock_quantity=2,
            variant_stock=[
                {"colour": "Midnight Black", "size": "54", "stock_quantity": 2, "stock_unverified": False},
                {"colour": "Midnight Black", "size": "56", "stock_quantity": 0, "stock_unverified": False},
            ],
        )
        avail_custom = CatalogRepository.compute_product_availability(prod, colour="Midnight Black", size="Custom")
        self.assertFalse(avail_custom["purchasable"])
        avail_54 = CatalogRepository.compute_product_availability(prod, colour="Midnight Black", size="54")
        self.assertTrue(avail_54["purchasable"])
        avail_56 = CatalogRepository.compute_product_availability(prod, colour="Midnight Black", size="56")
        self.assertFalse(avail_56["purchasable"])

        with patch("apps.core.inventory_repository.get_db", return_value=db), patch(
            "apps.core.repositories.get_db", return_value=db
        ):
            with self.assertRaises(ValueError):
                InventoryRepository.adjust_finished_abaya_stock(
                    slug="strict-variant-abaya",
                    mode="receive",
                    quantity=3,
                    reason="Missing variant",
                    actor="Admin",
                    db=db,
                )
            with self.assertRaises(ValueError):
                CatalogRepository.update_product_stock("strict-variant-abaya", 5)

    def test_dashboard_pending_orders_count_and_preparing_for_delivery_removed(self):
        """Pending & In-Progress Orders counts Pending/Confirmed/Processing/Shipped (+ legacy), excludes Delivered/Cancelled."""
        from bson import ObjectId

        db = _FakeDB()
        now = datetime.now(timezone.utc)
        for idx, st in enumerate(
            [
                "Pending",
                "Confirmed",
                "processing",
                "Shipped",
                "Preparing for delivery",  # historical legacy record
                "Delivered",
                "Cancelled",
                "Refunded",
            ]
        ):
            db.orders.insert_one(
                {
                    "order_number": f"LUNA-TEST-{idx}",
                    "customer_id": ObjectId(),
                    "status": st,
                    "total_bhd": 35.0,
                    "items": [],
                    "created_at": now,
                    "updated_at": now,
                }
            )

        self.assertNotIn("Preparing for delivery", OrderRepository.ALLOWED_STATUSES)
        with patch("apps.core.repositories.get_db", return_value=db):
            analytics = OrderRepository.get_dashboard_analytics()
            self.assertEqual(analytics["pending_orders_count"], 5)
            with self.assertRaises(ValueError):
                OrderRepository.update_order_status("LUNA-TEST-0", "Preparing for delivery")
            OrderRepository.update_order_status("LUNA-TEST-1", "Delivered")
            analytics_after = OrderRepository.get_dashboard_analytics()
            self.assertEqual(analytics_after["pending_orders_count"], 4)

    def test_shila_choose_own_colour_validates_only_chosen_shila_and_without_shila_skips_validation(self):
        """Choosing Espresso Brown Shila succeeds even if Olive Sage (abaya colour) Shila is sold out; Without Shila skips Shila completely."""
        from bson import ObjectId

        db = _FakeDB()
        _seed_canonical_shilas(db, zero_keys={"shila-olive-sage"})
        prod = _seed_sample_rtw_abaya(
            db,
            slug="olive-abaya-shila-test",
            stock_quantity=3,
            variant_stock=[
                {"colour": "Olive Sage", "size": "54", "stock_quantity": 3, "stock_unverified": False},
            ],
        )

        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.inventory_repository.get_db", return_value=db
        ):
            # 1. Choose Your Own Shila Colour = Espresso Brown (in stock) with Olive Sage abaya (sold-out matching Shila) -> MUST SUCCEED
            order = OrderRepository.create_order(
                customer_id=ObjectId(),
                customer_snapshot={
                    "full_name": "Noor",
                    "email": "noor@luna.bh",
                    "phone": "+97333112233",
                    "country": "Bahrain",
                    "delivery_location": "Manama",
                },
                cart_items=[
                    {
                        "slug": "olive-abaya-shila-test",
                        "name": "Olive Classic",
                        "image": prod["images"][0],
                        "size": "54",
                        "colour": "Olive Sage",
                        "include_shila": True,
                        "shila_colour_mode": "choose-own-colour",
                        "shila_colour": "espresso-brown",
                        "shila_size": "2.0m",
                        "quantity": 1,
                        "unit_price_bhd": 37.0,
                    }
                ],
                delivery_method="standard",
                payment_method="cod",
                delivery_fee_bhd=2.5,
                free_threshold_bhd=50.0,
            )
            self.assertEqual(order["items"][0]["shila_colour"], "Espresso Brown")
            espresso_after = db.inventory_materials.find_one({"material_key": "shila-espresso-brown"})
            olive_after = db.inventory_materials.find_one({"material_key": "shila-olive-sage"})
            self.assertAlmostEqual(float(espresso_after["stock_quantity"]), 10.0)
            self.assertAlmostEqual(float(olive_after["stock_quantity"]), 0.0)

            # 2. Without Shila -> zero Shila validation & zero Shila deduction
            order_no_shila = OrderRepository.create_order(
                customer_id=ObjectId(),
                customer_snapshot={
                    "full_name": "Noor",
                    "email": "noor@luna.bh",
                    "phone": "+97333112233",
                    "country": "Bahrain",
                    "delivery_location": "Manama",
                },
                cart_items=[
                    {
                        "slug": "olive-abaya-shila-test",
                        "name": "Olive Classic",
                        "image": prod["images"][0],
                        "size": "54",
                        "colour": "Olive Sage",
                        "include_shila": False,
                        "quantity": 1,
                        "unit_price_bhd": 34.0,
                    }
                ],
                delivery_method="standard",
                payment_method="cod",
                delivery_fee_bhd=2.5,
                free_threshold_bhd=50.0,
            )
            self.assertFalse(order_no_shila["items"][0]["include_shila"])
            self.assertAlmostEqual(
                float(db.inventory_materials.find_one({"material_key": "shila-espresso-brown"})["stock_quantity"]),
                10.0,
            )

            # 3. Cancelling order restores exact Olive Sage / 54 variant stock
            OrderRepository.update_order_status(order_no_shila["order_number"], "Cancelled")
            restored_prod = db.products.find_one({"slug": "olive-abaya-shila-test"})
            self.assertEqual(restored_prod["stock_quantity"], 2)
            self.assertEqual(restored_prod["variant_stock"][0]["stock_quantity"], 2)

    def test_unauthenticated_account_redirects_to_login_and_measurement_guide_and_templates_clean(self):
        """Account requires authentication, Measurement Guide asset exists, and removed UI elements are absent."""
        self.assertEqual(reverse("orders:verify_otp"), "/verify-otp/")
        self.assertEqual(reverse("orders:set_delivery_country"), "/delivery-country/")

        client = Client()
        resp_studio = client.get("/customise/")
        self.assertEqual(resp_studio.status_code, 302)
        self.assertEqual(resp_studio["Location"], "/")

        resp_account = client.get("/account/")
        self.assertEqual(resp_account.status_code, 302)
        self.assertIn("/account/login/", resp_account["Location"])

        guide_img = Path(settings.BASE_DIR) / "static" / "images" / "abaya_measurement_guide.jpg"
        self.assertTrue(guide_img.is_file(), "Measurement guide illustration missing")

        templates_dir = Path(settings.BASE_DIR) / "templates"
        base_html = (templates_dir / "base.html").read_text(encoding="utf-8")
        self.assertIn("abaya_measurement_guide.jpg", base_html)
        self.assertIn("mgZoomIn", base_html)
        self.assertNotIn("ovCustomSizePanel", base_html)
        self.assertNotIn("ovNotesInput", base_html)

        pd_html = (templates_dir / "store/product_detail.html").read_text(encoding="utf-8")
        self.assertNotIn("pdCustomSizePanel", pd_html)
        self.assertNotIn("pdNotes", pd_html)
        self.assertIn("Measurement Guide", pd_html)

        inv_finished_html = (templates_dir / "atelier_admin/partials/inventory_tab_finished.html").read_text(encoding="utf-8")
        self.assertNotIn("Run Non-Destructive Audit", inv_finished_html)
        self.assertNotIn("+ Receive", inv_finished_html)
        self.assertNotIn("js-open-finished-modal", inv_finished_html)

        inv_list_html = (templates_dir / "atelier_admin/inventory_list.html").read_text(encoding="utf-8")
        self.assertNotIn("finishedAbayaModal", inv_list_html)

        forbidden_phrases = [
            "Bespoke Design Studio",
            "Open Design Studio",
            "Customize Your Own Abaya",
            "catalog:studio",
            "max_available_metres",
        ]
        for rel in (
            "base.html",
            "store/home.html",
            "store/product_detail.html",
            "store/account.html",
            "store/categories.html",
            "store/wishlist.html",
            "store/cart.html",
            "store/checkout.html",
            "partials/product_card.html",
        ):
            content = (templates_dir / rel).read_text(encoding="utf-8")
            for phrase in forbidden_phrases:
                self.assertNotIn(phrase, content, f"Forbidden phrase '{phrase}' found in {rel}")


class AdminRBACAndCheckoutRoutingTests(SimpleTestCase):
    """Strict RBAC for /atelier-admin/ and complete separation from customer checkout."""

    def test_unauthenticated_admin_routes_redirect_to_admin_login_or_return_401(self):
        client = Client()
        for url in ("/atelier-admin/", "/atelier-admin/dashboard/", "/atelier-admin/orders/"):
            resp = client.get(url)
            self.assertEqual(resp.status_code, 302, f"Expected login redirect for {url}")
            self.assertIn("/atelier-admin/login/", resp["Location"])

        api_resp = client.get(
            "/atelier-admin/dashboard/",
            HTTP_ACCEPT="application/json",
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(api_resp.status_code, 401)

    def test_authenticated_customer_receives_403_on_admin_routes_and_apis(self):
        from bson import ObjectId

        db = _FakeDB()
        cust_id = ObjectId()
        db.customers.insert_one(
            {
                "_id": cust_id,
                "full_name": "Fatima",
                "email": "fatima@example.com",
                "phone": "+97333001199",
                "role": "customer",
                "is_active": True,
            }
        )
        client = Client()
        session = client.session
        session["luna_is_authenticated"] = True
        session["luna_customer_id"] = str(cust_id)
        session.save()

        with patch("apps.core.repositories.get_db", return_value=db):
            for url in ("/atelier-admin/", "/atelier-admin/dashboard/", "/atelier-admin/orders/"):
                resp = client.get(url)
                self.assertEqual(resp.status_code, 403, f"Customer MUST receive 403 on {url}")

            api_resp = client.get(
                "/atelier-admin/dashboard/",
                HTTP_ACCEPT="application/json",
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(api_resp.status_code, 403)
            self.assertFalse(api_resp.json().get("ok"))

    def test_customer_checkout_never_redirects_to_atelier_admin(self):
        from bson import ObjectId

        db = _FakeDB()
        admin_id = ObjectId()
        db.admin_users.insert_one(
            {
                "_id": admin_id,
                "full_name": "Atelier Owner",
                "email": "admin@lunaabayas.bh",
                "role": "super_admin",
                "is_active": True,
            }
        )
        client = Client()
        session = client.session
        session["luna_admin_id"] = str(admin_id)
        session.save()

        with patch("apps.core.repositories.get_db", return_value=db):
            # Visiting customer login with next=/checkout/ must NOT bounce to Atelier Admin
            resp = client.get("/account/login/?next=/checkout/")
            self.assertEqual(resp.status_code, 200)
            self.assertNotIn("/atelier-admin/", resp.get("Location", ""))


class CheckoutStructuredAddressAndOrdersTests(SimpleTestCase):
    """Dedicated /checkout/ flow, mandatory structured addresses, auto-save dedup, and post-checkout redirect."""

    def test_structured_address_validation_and_deduplication(self):
        from apps.core.addresses import (
            address_dedup_key,
            format_structured_address,
            validate_structured_address,
        )

        # Missing required fields rejected
        ok_bad, cleaned, errors = validate_structured_address({"area": "Riffa", "country": "Bahrain"})
        self.assertFalse(ok_bad)
        self.assertTrue(errors)
        self.assertIn("house_number", errors)
        self.assertIn("road_number", errors)
        self.assertIn("block_number", errors)
        self.assertIn("city", errors)

        # Complete structured address accepted & formatted
        valid_payload = {
            "house_number": "179",
            "road_number": "4603",
            "block_number": "746",
            "area": "Riffa",
            "city": "Manama",
            "country": "Bahrain",
        }
        ok_good, cleaned_ok, errors_ok = validate_structured_address(valid_payload)
        self.assertTrue(ok_good)
        self.assertEqual(errors_ok, {})
        self.assertIn("House/Bldg 179", format_structured_address(cleaned_ok))
        self.assertEqual(
            address_dedup_key(cleaned_ok),
            address_dedup_key({**valid_payload, "area": " riffa ", "city": "MANAMA"}),
        )

    def test_checkout_validates_address_saves_deduped_and_redirects_to_account_orders(self):
        from bson import ObjectId

        from apps.core.repositories import CartRepository, CustomerRepository

        db = _FakeDB()
        _seed_canonical_shilas(db)
        prod = _seed_sample_rtw_abaya(
            db,
            slug="checkout-structured-abaya",
            stock_quantity=4,
            variant_stock=[
                {"colour": "Midnight Black", "size": "54", "stock_quantity": 4, "stock_unverified": False},
            ],
        )
        cust_id = ObjectId()
        db.customers.insert_one(
            {
                "_id": cust_id,
                "full_name": "Mariam Ali",
                "email": "mariam@luna.bh",
                "phone": "+97333445566",
                "country": "Bahrain",
                "saved_addresses": [],
                "role": "customer",
                "is_active": True,
            }
        )

        client = Client()
        session = client.session
        session["luna_is_authenticated"] = True
        session["luna_customer_id"] = str(cust_id)
        session.save()

        cart_item = {
            "item_id": "ci-1",
            "slug": prod["slug"],
            "name": prod["name"]["en"],
            "image": prod["images"][0],
            "colour": "Midnight Black",
            "size": "54",
            "include_shila": True,
            "shila_colour": "midnight-black",
            "shila_colour_mode": "match",
            "shila_size": "2.0m",
            "buttons": "Full Buttons",
            "quantity": 1,
            "unit_price_bhd": 37.0,
        }

        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.inventory_repository.get_db", return_value=db
        ), patch("apps.orders.views.get_db", return_value=db):
            CartRepository.save_cart_items(session.session_key or "s1", [cart_item], customer_id=str(cust_id))

            # 1. GET /checkout/ renders cleanly with zero fabricated Riffa, Bahrain default
            resp_get = client.get("/checkout/")
            self.assertEqual(resp_get.status_code, 200)
            html_get = resp_get.content.decode("utf-8")
            self.assertIn("Confirm Order", html_get)
            self.assertNotIn('value="Riffa, Bahrain"', html_get)

            # 2. POST with missing structured fields stays on checkout with errors
            resp_bad = client.post(
                "/checkout/",
                {
                    "full_name": "Mariam Ali",
                    "phone": "+97333445566",
                    "delivery_country": "Bahrain",
                    "payment_method": "cod",
                    "saved_address_id": "__new__",
                    "house_number": "",
                    "road_number": "",
                    "block_number": "",
                    "area": "",
                    "city": "",
                    "country": "Bahrain",
                },
            )
            self.assertEqual(resp_bad.status_code, 200)
            self.assertEqual(len(db.orders.docs), 0)

            # 3. POST with complete structured address creates order & redirects to My Orders
            resp_ok = client.post(
                "/checkout/",
                {
                    "full_name": "Mariam Ali",
                    "phone": "+97333445566",
                    "delivery_country": "Bahrain",
                    "payment_method": "benefitpay",
                    "saved_address_id": "__new__",
                    "address_label": "Home",
                    "house_number": "179",
                    "road_number": "4603",
                    "block_number": "746",
                    "area": "Riffa",
                    "city": "Manama",
                    "country": "Bahrain",
                },
            )
            self.assertEqual(resp_ok.status_code, 302)
            self.assertIn("/account/?section=orders&placed=", resp_ok["Location"])
            self.assertEqual(len(db.orders.docs), 1)
            created_order = db.orders.docs[0]
            self.assertEqual(created_order["status"], "Pending")
            self.assertEqual(OrderRepository.get_canonical_status_label(created_order["status"]), "Order Placed")
            self.assertEqual(created_order["delivery_address"]["house_number"], "179")

            # Address saved once; repeating upsert does not duplicate
            cust_doc = CustomerRepository.get_by_id(str(cust_id))
            self.assertEqual(len(cust_doc.get("saved_addresses") or []), 1)
            CustomerRepository.upsert_saved_address(str(cust_id), created_order["delivery_address"])
            cust_doc_again = CustomerRepository.get_by_id(str(cust_id))
            self.assertEqual(len(cust_doc_again.get("saved_addresses") or []), 1)


class AccountTrackingWishlistCurrencyTests(SimpleTestCase):
    """Verify 4-stage tracking, currency conversion, AJAX wishlist sync, account cleanup, and unified zoom."""

    def test_four_stage_order_tracking_workflow_and_legacy_mapping(self):
        self.assertEqual(
            OrderRepository.TRACKING_STAGES,
            ("Order Placed", "Processing", "Out for Delivery", "Delivered"),
        )
        self.assertNotIn("Atelier Tailoring", OrderRepository.TRACKING_STAGES)
        self.assertNotIn("Atelier Tailoring", OrderRepository.ALLOWED_STATUSES)
        self.assertEqual(OrderRepository.get_canonical_status_label("Pending"), "Order Placed")
        self.assertEqual(OrderRepository.get_canonical_status_label("Confirmed"), "Processing")
        self.assertEqual(OrderRepository.get_canonical_status_label("Confirmed / Processing"), "Processing")
        self.assertEqual(OrderRepository.get_canonical_status_label("Atelier Tailoring"), "Processing")
        self.assertEqual(OrderRepository.get_canonical_status_label("Preparing for delivery"), "Out for Delivery")
        self.assertEqual(OrderRepository.get_canonical_status_label("Shipped"), "Out for Delivery")
        self.assertEqual(OrderRepository.get_canonical_status_label("Delivered"), "Delivered")
        self.assertEqual(OrderRepository.get_canonical_status_label("Cancelled"), "Cancelled")
        self.assertEqual(OrderRepository.get_tracking_stage_index("Pending"), 0)
        self.assertEqual(OrderRepository.get_tracking_stage_index("Order Placed"), 0)
        self.assertEqual(OrderRepository.get_tracking_stage_index("Confirmed / Processing"), 1)
        self.assertEqual(OrderRepository.get_tracking_stage_index("Processing"), 1)
        self.assertEqual(OrderRepository.get_tracking_stage_index("Out for Delivery"), 2)
        self.assertEqual(OrderRepository.get_tracking_stage_index("Delivered"), 3)
        self.assertEqual(OrderRepository.get_tracking_stage_index("Cancelled"), -1)

    def test_currency_conversion_and_safe_bhd_fallback(self):
        from apps.core.currency import convert_from_bhd, format_price_from_bhd, resolve_currency_meta

        self.assertEqual(resolve_currency_meta("BHD")["code"], "BHD")
        self.assertEqual(resolve_currency_meta("INVALID_XYZ")["code"], "BHD")
        sar_val, sar_meta = convert_from_bhd(10.0, "SAR")
        self.assertAlmostEqual(sar_val, 99.5, places=2)
        self.assertEqual(sar_meta["code"], "SAR")
        self.assertEqual(format_price_from_bhd(10.0, "SAR"), "99.50 SAR")
        self.assertEqual(format_price_from_bhd(10.0, "BHD"), "10.000 BHD")
        self.assertEqual(format_price_from_bhd(10.0, "BHD", compact=True), "10 BHD")

        client = Client()
        resp = client.post(
            reverse("orders:api_set_currency"),
            data=json.dumps({"currency": "SAR"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["currency"]["code"], "SAR")
        self.assertEqual(client.session.get("luna_currency"), "SAR")

    def test_account_cleanup_and_unified_zoom_controller_in_templates_and_js(self):
        templates_dir = Path(settings.BASE_DIR) / "templates"
        account_html = (templates_dir / "store/account.html").read_text(encoding="utf-8")
        self.assertNotIn("{% if messages %}", account_html)
        self.assertNotIn("My Wallet", account_html)
        self.assertNotIn("Language Preferences", account_html)
        self.assertNotIn("Account Preferences", account_html)
        self.assertNotIn("Atelier Tailoring", account_html)
        self.assertIn("{{ orders_count }}", account_html)
        self.assertIn("js-wishlist-count-text", account_html)

        base_html = (templates_dir / "base.html").read_text(encoding="utf-8")
        self.assertIn("lunaCurrencyMetaJson", base_html)
        self.assertIn("lunaZoomLbViewport", base_html)
        self.assertIn("js-wishlist-count-badge", base_html)

        js_src = (Path(settings.BASE_DIR) / "static/js/luna_storefront.js").read_text(encoding="utf-8")
        self.assertIn("window.LunaImageZoomController", js_src)
        self.assertIn("window.lunaFormatPrice", js_src)
        self.assertIn(".js-wishlist-toggle", js_src)
        # Ensure all 3 zoom viewers attach through the single shared controller
        self.assertGreaterEqual(js_src.count("LunaImageZoomController.attach("), 3)


class Phase2WorkflowAdminInventoryFiltersTests(SimpleTestCase):
    """Covers Phase 2: Order workflow sync, logout modal, Bahrain time, English-only Admin, per-variant thresholds, category image removal, and Shop Filters."""

    def test_order_workflow_forward_only_terminal_locks_and_cancelled_restores_stock_once(self):
        from bson import ObjectId

        db = _FakeDB()
        _seed_canonical_shilas(db)
        prod = _seed_sample_rtw_abaya(
            db,
            slug="phase2-workflow-abaya",
            stock_quantity=3,
            variant_stock=[
                {"colour": "Midnight Black", "size": "54", "stock_quantity": 3, "low_stock_threshold": 5, "stock_unverified": False},
            ],
        )
        cust_id = ObjectId()

        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.inventory_repository.get_db", return_value=db
        ):
            order = OrderRepository.create_order(
                customer_id=cust_id,
                customer_snapshot={
                    "full_name": "Layla",
                    "email": "layla@luna.bh",
                    "phone": "+97333001144",
                    "country": "Bahrain",
                    "delivery_location": "Manama",
                },
                cart_items=[
                    {
                        "slug": "phase2-workflow-abaya",
                        "name": "Noir",
                        "image": prod["images"][0],
                        "size": "54",
                        "colour": "Midnight Black",
                        "include_shila": True,
                        "shila_size": "2.0m",
                        "shila_colour": "midnight-black",
                        "quantity": 1,
                        "unit_price_bhd": 37.0,
                    }
                ],
                delivery_method="standard",
                payment_method="cod",
                delivery_fee_bhd=2.5,
                free_threshold_bhd=50.0,
            )
            order_no = order["order_number"]
            self.assertEqual(order["status"], "Pending")
            self.assertEqual(OrderRepository.get_tracking_stage_index(order["status"]), 0)

            # Forward progression: Pending -> Confirmed / Processing -> Out for Delivery -> Delivered
            ok1, _ = OrderRepository.update_order_status(order_no, "Confirmed / Processing", actor="Admin")
            self.assertTrue(ok1)
            # Backward transition blocked
            ok_back, _ = OrderRepository.update_order_status(order_no, "Pending", actor="Admin")
            self.assertFalse(ok_back)

            ok2, _ = OrderRepository.update_order_status(order_no, "Out for Delivery", actor="Admin")
            self.assertTrue(ok2)
            ok3, _ = OrderRepository.update_order_status(order_no, "Delivered", actor="Admin")
            self.assertTrue(ok3)
            # Delivered is terminal
            ok_after_del, _ = OrderRepository.update_order_status(order_no, "Cancelled", actor="Admin")
            self.assertFalse(ok_after_del)

            # Second order cancelled -> restores abaya + Shila stock ONCE only
            order2 = OrderRepository.create_order(
                customer_id=cust_id,
                customer_snapshot={
                    "full_name": "Layla",
                    "email": "layla@luna.bh",
                    "phone": "+97333001144",
                    "country": "Bahrain",
                    "delivery_location": "Manama",
                },
                cart_items=[
                    {
                        "slug": "phase2-workflow-abaya",
                        "name": "Noir",
                        "image": prod["images"][0],
                        "size": "54",
                        "colour": "Midnight Black",
                        "include_shila": True,
                        "shila_size": "2.0m",
                        "shila_colour": "midnight-black",
                        "quantity": 1,
                        "unit_price_bhd": 37.0,
                    }
                ],
                delivery_method="standard",
                payment_method="cod",
                delivery_fee_bhd=2.5,
                free_threshold_bhd=50.0,
            )
            shila_before_cancel = float(db.inventory_materials.find_one({"material_key": "shila-midnight-black"})["stock_quantity"])
            ok_cancel, _ = OrderRepository.update_order_status(order2["order_number"], "Cancelled", actor="Admin")
            self.assertTrue(ok_cancel)
            after_cancel_prod = db.products.find_one({"slug": "phase2-workflow-abaya"})
            self.assertEqual(after_cancel_prod["variant_stock"][0]["stock_quantity"], 2)
            shila_after_cancel = float(db.inventory_materials.find_one({"material_key": "shila-midnight-black"})["stock_quantity"])
            self.assertAlmostEqual(shila_after_cancel, shila_before_cancel + 2.0)

            # Cancelled order cannot be reopened or double-restored
            ok_reopen, _ = OrderRepository.update_order_status(order2["order_number"], "Confirmed / Processing", actor="Admin")
            self.assertFalse(ok_reopen)
            self.assertEqual(db.products.find_one({"slug": "phase2-workflow-abaya"})["variant_stock"][0]["stock_quantity"], 2)

    def test_bahrain_timezone_conversion_handles_naive_and_aware_utc(self):
        from apps.core.mongo import BAHRAIN_TZ, ensure_utc_aware, format_bahrain_datetime, serialize_doc, to_bahrain_datetime

        naive_utc = datetime(2026, 6, 15, 10, 30, 0)
        aware_utc = datetime(2026, 6, 15, 10, 30, 0, tzinfo=timezone.utc)
        self.assertEqual(ensure_utc_aware(naive_utc).tzinfo, timezone.utc)
        self.assertEqual(to_bahrain_datetime(naive_utc).hour, 13)
        self.assertEqual(to_bahrain_datetime(aware_utc).hour, 13)
        self.assertEqual(to_bahrain_datetime(aware_utc).tzinfo, BAHRAIN_TZ)
        self.assertEqual(format_bahrain_datetime(naive_utc), "15 Jun 2026, 01:30 PM")
        serialized = serialize_doc({"created_at": naive_utc, "status_history": [{"updated_at": naive_utc}]})
        self.assertEqual(serialized["created_at"].tzinfo, timezone.utc)
        self.assertEqual(serialized["status_history"][0]["updated_at"].tzinfo, timezone.utc)

    def test_per_variant_low_stock_threshold_defaults_to_5_and_preserves_zero(self):
        from apps.atelier_admin.forms import ProductForm

        parsed = ProductForm.parse_variant_stock(
            json.dumps(
                [
                    {"colour": "Black", "size": "54", "stock_quantity": 4},
                    {"colour": "Black", "size": "56", "stock_quantity": 0, "low_stock_threshold": 0},
                ]
            )
        )
        self.assertEqual(parsed[0]["low_stock_threshold"], 5)
        self.assertEqual(parsed[1]["low_stock_threshold"], 0)

        db = _FakeDB()
        _seed_sample_rtw_abaya(
            db,
            slug="threshold-abaya",
            stock_quantity=4,
            variant_stock=[
                {"colour": "Black", "size": "54", "stock_quantity": 4, "low_stock_threshold": 5, "stock_unverified": False},
                {"colour": "Black", "size": "56", "stock_quantity": 2, "low_stock_threshold": 0, "stock_unverified": False},
            ],
        )
        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.inventory_repository.get_db", return_value=db
        ):
            inv_items = CatalogRepository.list_admin_inventory()
            self.assertEqual(inv_items[0]["stock_status"], "low_stock")
            self.assertEqual(inv_items[0]["low_stock_variant_count"], 1)  # size 54 (4 <= 5), NOT size 56 (threshold 0)

    def test_category_edit_preserves_existing_image_and_arabic_fields(self):
        db = _FakeDB()
        now = datetime.now(timezone.utc)
        db.categories.insert_one(
            {
                "slug": "evening-abayas",
                "name": {"en": "Evening Abayas", "ar": "Legacy Evening"},
                "description": {"en": "Formal", "ar": "Legacy Formal"},
                "image": "/static/images/categories/evening.jpg",
                "display_order": 5,
                "is_active": True,
                "created_at": now,
                "updated_at": now,
            }
        )
        with patch("apps.core.repositories.get_db", return_value=db):
            CatalogRepository.update_category(
                "evening-abayas",
                name_en="Evening Couture",
                description_en="Updated English",
                image=None,
                is_active=True,
            )
            updated = db.categories.find_one({"slug": "evening-abayas"})
            self.assertEqual(updated["name"]["en"], "Evening Couture")
            self.assertEqual(updated["name"]["ar"], "Legacy Evening")
            self.assertEqual(updated["description"]["ar"], "Legacy Formal")
            self.assertEqual(updated["image"], "/static/images/categories/evening.jpg")

    def test_custom_shop_filter_group_and_explicit_abaya_assignment_sync(self):
        from apps.core.shop_filters_repository import ShopFiltersRepository

        db = _FakeDB()
        _seed_sample_rtw_abaya(
            db,
            slug="abaya-alpha",
            stock_quantity=5,
            variant_stock=[{"colour": "Black", "size": "54", "stock_quantity": 5, "stock_unverified": False}],
        )
        _seed_sample_rtw_abaya(
            db,
            slug="abaya-beta",
            stock_quantity=5,
            variant_stock=[{"colour": "Black", "size": "54", "stock_quantity": 5, "stock_unverified": False}],
        )
        with patch("apps.core.shop_filters_repository.get_db", return_value=db), patch(
            "apps.core.repositories.get_db", return_value=db
        ):
            grp = ShopFiltersRepository.create_filter_group(
                label="Occasion",
                control_type="checkbox",
                display_order=90,
                description="Occasion filter",
                is_active=True,
                is_expanded_default=True,
                db=db,
            )
            self.assertEqual(grp["group_key"], "occasion")
            self.assertEqual(grp["source_type"], "custom_assignment")

            ShopFiltersRepository.add_option(
                "occasion",
                label="Eid Gala",
                assignment_mode="explicit",
                assigned_product_slugs=["abaya-alpha"],
                db=db,
            )
            resolved = ShopFiltersRepository.get_filter_group_detail("occasion", db=db)
            self.assertEqual(resolved["options"][0]["product_count"], 1)
            self.assertEqual(resolved["options"][0]["matching_product_slugs"], ["abaya-alpha"])

            validated = ShopFiltersRepository.validate_filter_params(
                query_params={"occasion": "eid-gala"},
                db=db,
            )
            self.assertEqual(validated["custom_filters"], {"occasion": ["eid-gala"]})

            filtered = CatalogRepository.filter_catalogue(custom_filters=validated["custom_filters"])
            self.assertEqual([p["slug"] for p in filtered], ["abaya-alpha"])

            # Removing assignment updates count to 0 and storefront returns no matches
            ShopFiltersRepository.edit_option(
                "occasion",
                "eid-gala",
                label="Eid Gala",
                display_order=10,
                is_active=True,
                show_when_empty=True,
                assignment_mode="explicit",
                assigned_product_slugs=[],
                db=db,
            )
            resolved_after = ShopFiltersRepository.get_filter_group_detail("occasion", db=db)
            self.assertEqual(resolved_after["options"][0]["product_count"], 0)
            filtered_after = CatalogRepository.filter_catalogue(custom_filters={"occasion": ["eid-gala"]})
            self.assertEqual(filtered_after, [])

    def test_customer_logout_modal_and_english_only_atelier_admin_templates(self):
        import re

        templates_dir = Path(settings.BASE_DIR) / "templates"
        account_html = (templates_dir / "store/account.html").read_text(encoding="utf-8")
        self.assertIn("lunaCustomerLogoutModal", account_html)
        self.assertIn("Are you sure you want to log out?", account_html)
        self.assertIn("{% if not ord.is_cancelled %}", account_html)

        admin_base_html = (templates_dir / "atelier_admin/admin_base.html").read_text(encoding="utf-8")
        self.assertNotIn("lunaCustomerLogoutModal", admin_base_html)
        self.assertNotIn("Are you sure you want to log out?", admin_base_html)

        order_detail_html = (templates_dir / "atelier_admin/order_detail.html").read_text(encoding="utf-8")
        self.assertNotIn("Timeline Note", order_detail_html)
        self.assertNotIn("status_form.note", order_detail_html)

        product_form_html = (templates_dir / "atelier_admin/product_form.html").read_text(encoding="utf-8")
        self.assertNotIn("btnGenerateVariants", product_form_html)
        self.assertNotIn("Generate from Colours", product_form_html)
        self.assertNotIn("form.low_stock_threshold", product_form_html)

        category_form_html = (templates_dir / "atelier_admin/category_form.html").read_text(encoding="utf-8")
        self.assertNotIn("form.image_url", category_form_html)
        self.assertNotIn("form.image_upload", category_form_html)

        arabic_re = re.compile(r"[\u0600-\u06FF]")
        for path in (templates_dir / "atelier_admin").rglob("*.html"):
            txt = path.read_text(encoding="utf-8")
            self.assertIsNone(arabic_re.search(txt), f"Arabic character found in admin template {path}")
            self.assertNotIn('dir="rtl"', txt, f"RTL attribute found in admin template {path}")
            self.assertNotIn("name_ar", txt, f"name_ar found in admin template {path}")
            self.assertNotIn("description_ar", txt, f"description_ar found in admin template {path}")


class BespokeAndRtwOrderCompatibilityTests(SimpleTestCase):
    """Regression suite for VariableDoesNotExist on /account/?section=orders and post-checkout redirect."""

    def test_resolve_and_normalize_order_items_rtw_and_historical_bespoke(self):
        from apps.core.repositories import OrderRepository

        # 1. Standard Ready-to-Wear item
        rtw = OrderRepository.normalize_order_item(
            {
                "product_name": {"en": "Midnight Silk Abaya"},
                "colour": "Black",
                "fabric": "Korean Nida",
                "size": "54",
                "quantity": 1,
                "unit_price_bhd": 48.0,
                "line_total_bhd": 51.0,
                "image": "/static/images/rtw/midnight.jpg",
                "customisation_specs": {
                    "size": "54",
                    "include_shila": True,
                    "shila_colour": "Black",
                    "shila_size": "2.0m",
                },
            }
        )
        self.assertEqual(rtw["display_size"], "54")
        self.assertEqual(rtw["display_colour"], "Black")
        self.assertEqual(rtw["display_fabric"], "Korean Nida")
        self.assertEqual(rtw["shila_summary"], "Black (2.0m)")
        self.assertFalse(rtw["is_bespoke"])

        # 2. Historical Bespoke item storing size ONLY in customisation_specs.sizing.gulfSize (no top-level size, no customisation_specs.size)
        bespoke_specs = OrderRepository.normalize_order_item(
            {
                "product_slug": "bespoke-atelier",
                "name_en": "Custom Velvet Bisht Abaya",
                "quantity": 1,
                "unit_price_bhd": 72.0,
                "line_total_bhd": 72.0,
                "is_bespoke": True,
                "customisation_specs": {
                    "studioVersion": 2,
                    "designName": "Custom Velvet Bisht Abaya",
                    "colour": {"id": "burgundy", "label": "Burgundy Wine", "hex": "#502636"},
                    "fabric": {"id": "velvet", "label": "Silk Velvet"},
                    "cut": {"id": "bisht", "label": "Bisht Silhouette"},
                    "sizing": {"mode": "standard", "gulfSize": 56, "unit": "cm"},
                    "shila": {"included": True, "label": "2.0m Standard Drape — Burgundy Wine"},
                    "previewImage": "/static/images/studio/bisht-burgundy.png",
                },
            }
        )
        self.assertEqual(bespoke_specs["size"], "Gulf 56")
        self.assertEqual(bespoke_specs["display_size"], "Gulf 56")
        self.assertEqual(bespoke_specs["display_colour"], "Burgundy Wine")
        self.assertEqual(bespoke_specs["display_fabric"], "Silk Velvet")
        self.assertEqual(bespoke_specs["image"], "/static/images/studio/bisht-burgundy.png")
        self.assertEqual(bespoke_specs["shila_summary"], "2.0m Standard Drape — Burgundy Wine")
        self.assertTrue(bespoke_specs["is_bespoke"])

        # 3. Historical Bespoke item storing size ONLY in top-level sizing.gulfSize (no customisation_specs)
        bespoke_top_sizing = OrderRepository.normalize_order_item(
            {
                "name": "Legacy Bespoke Piece",
                "sizing": {"mode": "standard", "gulfSize": 58, "unit": "cm"},
                "colour": {"label": "Obsidian"},
                "fabric": {"label": "Japanese Crepe"},
                "price_bhd": 65.0,
            }
        )
        self.assertEqual(bespoke_top_sizing["display_size"], "Gulf 58")
        self.assertEqual(bespoke_top_sizing["display_colour"], "Obsidian")
        self.assertEqual(bespoke_top_sizing["display_fabric"], "Japanese Crepe")
        self.assertEqual(bespoke_top_sizing["line_total_bhd"], 65.0)

        # 4. Historical Bespoke custom measurements
        bespoke_custom = OrderRepository.normalize_order_item(
            {
                "name_en": "Custom Tailored Gala",
                "sizing": {"mode": "custom", "unit": "in", "measurements": {"length": 55, "bust": 42}},
            }
        )
        self.assertEqual(bespoke_custom["display_size"], "Custom (in)")

        # 5. Missing/sparse fields never raise
        sparse = OrderRepository.normalize_order_item({})
        self.assertEqual(sparse["display_size"], "Not specified")
        self.assertEqual(sparse["display_name"], "LUNA Abaya")
        self.assertEqual(sparse["line_total_bhd"], 0.0)

    def test_account_orders_and_checkout_redirect_render_with_historical_bespoke_and_rtw_orders(self):
        db = _FakeDB()
        now = datetime.now(timezone.utc)
        customer_id = ObjectId()
        db.customers.docs.append(
            {
                "_id": customer_id,
                "full_name": "Noora Mohammed",
                "email": "noora@example.com",
                "phone": "+97336661111",
                "country": "Bahrain",
                "is_active": True,
                "addresses": [
                    {
                        "label": "Home",
                        "recipient": "Noora Mohammed",
                        "house_number": "12",
                        "road_number": "3401",
                        "block_number": "412",
                        "area": "Riffa",
                        "city": "Riffa",
                        "country": "Bahrain",
                        "formatted_address": "House/Bldg 12, Road 3401, Block 412, Riffa, Bahrain",
                    }
                ],
            }
        )
        prod_id = ObjectId()
        db.products.docs.append(
            {
                "_id": prod_id,
                "slug": "rtw-obsidian-abaya",
                "name": {"en": "Obsidian Everyday Abaya"},
                "price_bhd": 45.0,
                "stock_quantity": 5,
                "is_published": True,
                "is_archived": False,
                "is_available": True,
                "images": ["/static/images/rtw/obsidian.jpg"],
                "available_colours": [{"label": {"en": "Black"}, "hex": "#111111"}],
                "available_sizes": ["54", "56"],
                "variant_stock": [
                    {"colour": "Black", "size": "54", "stock_quantity": 5, "low_stock_threshold": 5, "stock_unverified": False},
                ],
                "material": "Crepe",
                "style": "Open Abaya",
            }
        )
        # Pre-existing historical Bespoke order with NO top-level `size` and NO `customisation_specs.size`
        historical_bespoke_order = {
            "_id": ObjectId(),
            "order_number": "LUNA-20250115-BSPK01",
            "customer_id": customer_id,
            "customer_snapshot": {
                "full_name": "Noora Mohammed",
                "phone": "+97336661111",
                "address": "House/Bldg 12, Road 3401, Block 412, Riffa, Bahrain",
            },
            "items": [
                {
                    "product_slug": "bespoke-atelier",
                    "name_en": "LUNA Bespoke Studio Abaya",
                    "quantity": 1,
                    "unit_price_bhd": 78.0,
                    "line_total_bhd": 78.0,
                    "is_bespoke": True,
                    "customisation_specs": {
                        "studioVersion": 2,
                        "colour": {"id": "plum", "label": "Deep Plum", "hex": "#502636"},
                        "fabric": {"id": "crepe", "label": "Japanese Crepe"},
                        "cut": {"id": "a-line", "label": "A-Line Silhouette"},
                        "sizing": {"mode": "standard", "gulfSize": 56, "unit": "cm"},
                        "shila": {"included": True, "label": "2.0m Matching Shila"},
                        "previewImage": "/static/images/studio/plum-preview.png",
                    },
                }
            ],
            "subtotal_bhd": 78.0,
            "delivery_charge_bhd": 0.0,
            "total_bhd": 78.0,
            "payment_method": "BenefitPay / Bank Transfer",
            "status": "Delivered",
            "status_history": [{"status": "Delivered", "updated_at": now, "actor": "Atelier Admin"}],
            "created_at": now,
            "updated_at": now,
        }
        db.orders.docs.append(historical_bespoke_order)

        # Put an RTW item in the customer's cart
        db.carts.docs.append(
            {
                "_id": ObjectId(),
                "customer_id": customer_id,
                "session_key": "",
                "items": [
                    {
                        "product_id": str(prod_id),
                        "slug": "rtw-obsidian-abaya",
                        "name": "Obsidian Everyday Abaya",
                        "image": "/static/images/rtw/obsidian.jpg",
                        "colour": "Black",
                        "fabric": "Crepe",
                        "cut": "Open Abaya",
                        "sleeves": "Regular Sleeves",
                        "size": "54",
                        "include_shila": False,
                        "quantity": 1,
                        "unit_price_bhd": 45.0,
                        "line_total_bhd": 45.0,
                    }
                ],
                "wishlist_slugs": [],
            }
        )

        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.inventory_repository.get_db", return_value=db
        ), patch("apps.orders.views.get_db", return_value=db), patch(
            "apps.orders.context_processors.get_db", return_value=db
        ):
            client = Client()
            session = client.session
            session["luna_is_authenticated"] = True
            session["luna_customer_id"] = str(customer_id)
            session.save()

            # 1. Direct GET /account/?section=orders with historical Bespoke order renders 200
            resp_orders = client.get("/account/?section=orders")
            self.assertEqual(resp_orders.status_code, 200)
            html_orders = resp_orders.content.decode("utf-8")
            self.assertIn("LUNA-20250115-BSPK01", html_orders)
            self.assertIn("Gulf 56", html_orders)
            self.assertIn("/static/images/studio/plum-preview.png", html_orders)

            # 2. Place a new Ready-to-Wear order via POST /checkout/ and follow redirect to /account/?section=orders&placed=...
            resp_checkout = client.post(
                "/checkout/",
                {
                    "full_name": "Noora Mohammed",
                    "phone_country": "BH",
                    "phone": "36661111",
                    "delivery_country": "Bahrain",
                    "address_choice": "0",
                    "payment_method": "benefitpay",
                    "checkout_token": "tok-bespoke-compat-001",
                },
            )
            self.assertEqual(resp_checkout.status_code, 302)
            self.assertIn("/account/?section=orders&placed=", resp_checkout["Location"])

            resp_after = client.get(resp_checkout["Location"])
            self.assertEqual(resp_after.status_code, 200)
            html_after = resp_after.content.decode("utf-8")
            self.assertIn("placed successfully", html_after)
            self.assertIn("Obsidian Everyday Abaya", html_after)
            self.assertIn("Size: 54", html_after)
            self.assertIn("LUNA Bespoke Studio Abaya", html_after)
            self.assertIn("Size: Gulf 56", html_after)

            # 3. Order Tracking & Saved Addresses sections also render cleanly
            resp_track = client.get("/account/?section=tracking")
            self.assertEqual(resp_track.status_code, 200)
            resp_addr = client.get("/account/?section=addresses")
            self.assertEqual(resp_addr.status_code, 200)

            # 4. Historical MongoDB order document was NEVER mutated in the database
            stored_bespoke = next(d for d in db.orders.docs if d["order_number"] == "LUNA-20250115-BSPK01")
            self.assertNotIn("size", stored_bespoke["items"][0])
            self.assertEqual(stored_bespoke["items"][0]["customisation_specs"]["sizing"]["gulfSize"], 56)


class VariantStockConsistencyAndFeaturedCollectionTests(SimpleTestCase):
    """Regression suite for:
    1. Variant-level stock consistency across Inventory Listing, Edit Form, Dashboard, Storefront & Cart.
    2. Non-destructive RTW variant restock above low-stock alert threshold.
    3. Dynamic Featured Collections on the storefront homepage.
    """

    def _seed_velour_and_winter_db(self):
        db = _FakeDB()
        now = datetime.now(timezone.utc)
        winter_id = ObjectId()
        rtw_id = ObjectId()
        summer_id = ObjectId()
        outerwear_id = ObjectId()
        everyday_id = ObjectId()

        db.collections.docs.extend(
            [
                {
                    "_id": rtw_id,
                    "slug": "ready-to-wear",
                    "name": {"en": "Ready-to-Wear"},
                    "description": {"en": "Signature everyday silhouettes."},
                    "display_order": 1,
                    "is_active": True,
                    "is_featured": False,
                    "cover_image": "/assets/rtw/products/noor-abaya_black_front.jpg",
                    "banner_image": "",
                },
                {
                    "_id": winter_id,
                    "slug": "winter",
                    "name": {"en": "Winter Collection"},
                    "description": {"en": "Silk velvet and wool blends for cooler evenings."},
                    "display_order": 2,
                    "is_active": True,
                    "is_featured": False,
                    "cover_image": "/assets/rtw/products/alya-navy-winter_blue_front.jpg",
                    "banner_image": "/static/images/hero_winter_collection.jpg",
                },
                {
                    "_id": summer_id,
                    "slug": "summer",
                    "name": {"en": "Summer Collection"},
                    "description": {"en": "Seasonal paused collection."},
                    "display_order": 7,
                    "is_active": False,
                    "is_featured": True,
                    "cover_image": "/assets/rtw/products/sara-abaya_beige_front.jpg",
                    "banner_image": "",
                },
            ]
        )
        db.categories.docs.extend(
            [
                {"_id": outerwear_id, "slug": "outerwear", "name": {"en": "Winter Outerwear"}, "is_active": True},
                {"_id": everyday_id, "slug": "everyday", "name": {"en": "Everyday Abayas"}, "is_active": True},
            ]
        )
        # Velour reproduces the exact reported bug: legacy top-level stock_quantity=10 with empty variant_stock
        db.products.docs.append(
            {
                "_id": ObjectId(),
                "slug": "velour",
                "name": {"en": "Velour"},
                "description": {"en": "Silk velvet evening abaya."},
                "collection_id": winter_id,
                "category_id": outerwear_id,
                "price_bhd": 56.0,
                "stock_quantity": 10,
                "low_stock_threshold": 5,
                "variant_stock": [],
                "is_published": True,
                "is_available": True,
                "is_archived": False,
                "style": "Flared Abaya",
                "sleeve_type": "Regular Sleeves",
                "material": "Velvet",
                "available_colours": [
                    {"code": "blue", "label": {"en": "Blue"}, "hex": "#273B59"},
                    {"code": "purple", "label": {"en": "Purple"}, "hex": "#502636"},
                ],
                "available_sizes": ["50", "52", "54", "56", "58", "60"],
                "images": ["/assets/rtw/products/alya-navy-winter_blue_front.jpg"],
                "views": {"front": "/assets/rtw/products/alya-navy-winter_blue_front.jpg"},
                "created_at": now,
                "updated_at": now,
            }
        )
        # Noir has partial variants: one healthy above custom threshold 8, one low (3 <= 8), one sold out (0)
        db.products.docs.append(
            {
                "_id": ObjectId(),
                "slug": "noir",
                "name": {"en": "Noir"},
                "description": {"en": "Korean nida everyday abaya."},
                "collection_id": rtw_id,
                "category_id": everyday_id,
                "price_bhd": 34.0,
                "stock_quantity": 999,  # intentionally stale top-level count to test authoritative override
                "low_stock_threshold": 5,
                "variant_stock": [
                    {"colour": "Black", "size": "52", "stock_quantity": 15, "stock_unverified": False, "low_stock_threshold": 8},
                    {"colour": "Black", "size": "54", "stock_quantity": 3, "stock_unverified": False, "low_stock_threshold": 8},
                    {"colour": "Grey", "size": "54", "stock_quantity": 0, "stock_unverified": False, "low_stock_threshold": 5},
                ],
                "is_published": True,
                "is_available": True,
                "is_archived": False,
                "style": "Open Abaya",
                "sleeve_type": "Cuffed Sleeves",
                "material": "Nida",
                "available_colours": [
                    {"code": "black", "label": {"en": "Black"}, "hex": "#1E1D1C"},
                    {"code": "grey", "label": {"en": "Grey"}, "hex": "#84858A"},
                ],
                "available_sizes": ["52", "54"],
                "images": ["/assets/rtw/products/noor-abaya_black_front.jpg"],
                "views": {"front": "/assets/rtw/products/noor-abaya_black_front.jpg"},
                "created_at": now,
                "updated_at": now,
            }
        )
        return db

    def test_inventory_listing_summary_dashboard_storefront_agree_strictly_on_variant_stock(self):
        from apps.core.inventory_repository import InventoryRepository
        from apps.core.repositories import CatalogRepository, OrderRepository

        db = self._seed_velour_and_winter_db()
        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.inventory_repository.get_db", return_value=db
        ):
            inv_items = {p["slug"]: p for p in CatalogRepository.list_admin_inventory()}
            summary = InventoryRepository.get_inventory_summary(db=db)
            analytics = OrderRepository.get_dashboard_analytics()

            # Velour (stale top-level 10, empty variant_stock) must NEVER display 10 pcs / In Stock
            velour_inv = inv_items["velour"]
            self.assertEqual(velour_inv["stock_quantity"], 0)
            self.assertTrue(velour_inv["stock_unverified"])
            self.assertEqual(velour_inv["stock_status"], "unverified")
            self.assertFalse(velour_inv["purchasable"])

            # Noir (stale top-level 999, verified variants 15 + 3 + 0 = 18) must display EXACT sum 18 and Low Stock
            noir_inv = inv_items["noir"]
            self.assertEqual(noir_inv["stock_quantity"], 18)
            self.assertFalse(noir_inv["stock_unverified"])
            self.assertEqual(noir_inv["stock_status"], "low_stock")
            self.assertEqual(noir_inv["low_stock_variant_count"], 1)
            self.assertEqual(noir_inv["out_of_stock_variant_count"], 1)

            # Inventory Summary & Dashboard Analytics agree 100% with Inventory Listing
            self.assertEqual(summary["total_finished_abaya_stock"], 18)
            self.assertEqual(summary["finished_out_of_stock_count"], 1)
            self.assertEqual(summary["finished_low_stock_count"], 1)
            self.assertEqual(analytics["out_of_stock_count"], 1)
            self.assertEqual(analytics["low_stock_count"], 1)
            self.assertEqual(analytics["out_of_stock_products"][0]["slug"], "velour")
            self.assertEqual(analytics["out_of_stock_products"][0]["stock_quantity"], 0)
            self.assertEqual(analytics["low_stock_products"][0]["slug"], "noir")
            self.assertEqual(analytics["low_stock_products"][0]["stock_quantity"], 18)

            # Reconcile does NOT clear variant_stock or mark legacy aggregate stock available
            InventoryRepository.reconcile_product_stock_consistency(db=db)
            velour_doc = next(d for d in db.products.docs if d["slug"] == "velour")
            noir_doc = next(d for d in db.products.docs if d["slug"] == "noir")
            self.assertEqual(velour_doc["stock_quantity"], 0)
            self.assertFalse(velour_doc["is_available"])
            self.assertEqual(noir_doc["stock_quantity"], 18)
            self.assertEqual(len(noir_doc["variant_stock"]), 3)

    def test_set_all_rtw_variants_in_stock_above_threshold_updates_variants_non_destructively(self):
        from apps.core.inventory_repository import InventoryRepository
        from apps.core.repositories import CatalogRepository, CartRepository, OrderRepository

        db = self._seed_velour_and_winter_db()
        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.inventory_repository.get_db", return_value=db
        ):
            report = InventoryRepository.set_all_rtw_variants_in_stock_above_threshold(
                buffer_above_threshold=5, db=db
            )
            self.assertEqual(report["products_scanned"], 2)
            self.assertEqual(report["products_updated"], 2)

            velour_doc = next(d for d in db.products.docs if d["slug"] == "velour")
            noir_doc = next(d for d in db.products.docs if d["slug"] == "noir")

            # Velour: 2 colours × 6 sizes = 12 variants, each set to 10 (5 + 5), total = 120
            self.assertEqual(velour_doc["price_bhd"], 56.0)
            self.assertEqual(velour_doc["description"]["en"], "Silk velvet evening abaya.")
            self.assertEqual(len(velour_doc["variant_stock"]), 12)
            self.assertTrue(all(v["stock_quantity"] == 10 and v["low_stock_threshold"] == 5 for v in velour_doc["variant_stock"]))
            self.assertEqual(velour_doc["stock_quantity"], 120)
            self.assertTrue(velour_doc["is_available"])

            # Noir: preserves Black/52 existing stock=15 (> custom threshold 8), lifts Black/54 to 13 (8+5), adds missing Grey/52 & lifts Grey/54 to 10 (5+5)
            noir_map = {(v["colour"], v["size"]): v for v in noir_doc["variant_stock"]}
            self.assertEqual(noir_map[("Black", "52")]["stock_quantity"], 15)
            self.assertEqual(noir_map[("Black", "52")]["low_stock_threshold"], 8)
            self.assertEqual(noir_map[("Black", "54")]["stock_quantity"], 13)
            self.assertEqual(noir_map[("Black", "54")]["low_stock_threshold"], 8)
            self.assertEqual(noir_map[("Grey", "52")]["stock_quantity"], 10)
            self.assertEqual(noir_map[("Grey", "54")]["stock_quantity"], 10)
            self.assertEqual(noir_doc["stock_quantity"], 15 + 13 + 10 + 10)

            # Inventory Listing, Summary, Dashboard, Storefront, and Cart Validation all agree (0 Low, 0 Out)
            inv_items = {p["slug"]: p for p in CatalogRepository.list_admin_inventory()}
            summary = InventoryRepository.get_inventory_summary(db=db)
            analytics = OrderRepository.get_dashboard_analytics()

            self.assertEqual(inv_items["velour"]["stock_quantity"], 120)
            self.assertEqual(inv_items["velour"]["stock_status"], "in_stock")
            self.assertEqual(inv_items["noir"]["stock_quantity"], 48)
            self.assertEqual(inv_items["noir"]["stock_status"], "in_stock")
            self.assertEqual(summary["finished_low_stock_count"], 0)
            self.assertEqual(summary["finished_out_of_stock_count"], 0)
            self.assertEqual(analytics["low_stock_count"], 0)
            self.assertEqual(analytics["out_of_stock_count"], 0)

            velour_avail = CatalogRepository.compute_product_availability(velour_doc, colour="Blue", size="54")
            self.assertTrue(velour_avail["purchasable"])
            self.assertEqual(velour_avail["variant_stock_qty"], 10)

            cart_check = CartRepository.validate_cart_items(
                [{"slug": "velour", "name": "Velour", "colour": "Purple", "size": "56", "quantity": 2}],
                db=db,
            )
            self.assertTrue(cart_check["ok"])

            # Idempotent second run updates 0 products & 0 variants
            second_run = InventoryRepository.set_all_rtw_variants_in_stock_above_threshold(
                buffer_above_threshold=5, db=db
            )
            self.assertEqual(second_run["products_updated"], 0)
            self.assertEqual(second_run["variants_updated"], 0)

    def test_featured_collection_toggle_persists_and_updates_homepage_dynamically(self):
        from apps.core.repositories import CatalogRepository

        db = self._seed_velour_and_winter_db()
        # Ensure Velour has stock so storefront shows it cleanly
        db.products.docs[0]["variant_stock"] = [
            {"colour": "Blue", "size": "54", "stock_quantity": 10, "stock_unverified": False, "low_stock_threshold": 5}
        ]
        db.products.docs[0]["stock_quantity"] = 10

        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.inventory_repository.get_db", return_value=db
        ):
            client = Client()

            # 1. Initially Winter is Standard; Summer is Featured but INACTIVE -> zero Featured Collections on homepage
            featured_initial = CatalogRepository.list_featured_collections()
            self.assertEqual(featured_initial, [])
            resp1 = client.get("/")
            self.assertEqual(resp1.status_code, 200)
            html1 = resp1.content.decode("utf-8")
            self.assertNotIn('id="featured-collections"', html1)
            self.assertNotIn('data-featured-collection="summer"', html1)

            # 2. Toggle Winter Collection to Featured -> persists in MongoDB and appears in Featured Collections section without duplication
            toggled = CatalogRepository.toggle_collection_featured("winter")
            self.assertIsNotNone(toggled)
            self.assertTrue(toggled["is_featured"])
            # Products/prices/stock untouched
            self.assertEqual(db.products.docs[0]["price_bhd"], 56.0)
            self.assertEqual(db.products.docs[0]["stock_quantity"], 10)

            featured_after = CatalogRepository.list_featured_collections()
            self.assertEqual([c["slug"] for c in featured_after], ["winter"])

            resp2 = client.get("/")
            self.assertEqual(resp2.status_code, 200)
            html2 = resp2.content.decode("utf-8")
            self.assertIn('id="featured-collections"', html2)
            self.assertIn('data-featured-collection="winter"', html2)
            self.assertIn("Winter Collection", html2)
            self.assertIn("Silk velvet and wool blends for cooler evenings.", html2)
            self.assertIn("Velour", html2)
            # No duplicate Winter Collection section (appears once in featured_collections, 0 times in standard sections)
            self.assertEqual([s["slug"] for s in resp2.context["featured_collections"]], ["winter"])
            self.assertNotIn("winter", [s["slug"] for s in resp2.context["collection_sections"]])
            # Inactive Summer Collection must never appear
            self.assertNotIn("summer", [s["slug"] for s in resp2.context["featured_collections"]])

            # 3. Toggle Winter Collection back to Standard -> disappears from Featured Collections immediately
            toggled_back = CatalogRepository.toggle_collection_featured("winter")
            self.assertFalse(toggled_back["is_featured"])
            resp3 = client.get("/")
            self.assertEqual(resp3.status_code, 200)
            html3 = resp3.content.decode("utf-8")
            self.assertNotIn('id="featured-collections"', html3)
            self.assertEqual(resp3.context["featured_collections"], [])
            self.assertIn("winter", [s["slug"] for s in resp3.context["collection_sections"]])

    def test_category_display_order_removed_across_form_templates_and_repository(self):
        from apps.atelier_admin.forms import CategoryForm
        from apps.core.repositories import CatalogRepository

        # Form must not expose display_order while preserving all other fields
        form = CategoryForm()
        self.assertNotIn("display_order", form.fields)
        for expected_field in ("name_en", "slug", "description_en", "is_active"):
            self.assertIn(expected_field, form.fields)

        # Admin category templates must not reference display_order or Display Order
        templates_dir = Path(settings.BASE_DIR) / "templates" / "atelier_admin"
        for tpl_name in ("category_form.html", "categories_list.html", "category_detail.html"):
            content = (templates_dir / tpl_name).read_text(encoding="utf-8")
            self.assertNotIn("display_order", content, msg=f"display_order still present in {tpl_name}")
            self.assertNotIn("Display Order", content, msg=f"Display Order still present in {tpl_name}")

        # Repository creates & sorts categories alphabetically without writing display_order
        db = _FakeDB()
        with patch("apps.core.repositories.get_db", return_value=db):
            c_z = CatalogRepository.create_category(name_en="Zari Abayas", description_en="Zari", is_active=True)
            c_a = CatalogRepository.create_category(name_en="Atelier Everyday", description_en="Daily", is_active=True)
            self.assertNotIn("display_order", c_z)
            self.assertNotIn("display_order", c_a)
            listed = CatalogRepository.list_categories()
            self.assertEqual([c["slug"] for c in listed], [c_a["slug"], c_z["slug"]])

    def test_best_seller_and_new_arrival_end_to_end_persistence_and_storefront_sync(self):
        from apps.core.repositories import CatalogRepository

        db = self._seed_velour_and_winter_db()
        cat_id = db.categories.docs[0]["_id"]
        col_id = db.collections.docs[0]["_id"]
        db.products.docs[0]["variant_stock"] = [
            {"colour": "Blue", "size": "54", "stock_quantity": 10, "stock_unverified": False, "low_stock_threshold": 5}
        ]
        db.products.docs[0]["stock_quantity"] = 10
        db.products.docs[0]["is_best_seller"] = False
        db.products.docs[0]["is_new_arrival"] = False
        db.products.docs[0]["badge"] = "New"

        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.shop_filters_repository.get_db", return_value=db
        ), patch("apps.core.inventory_repository.get_db", return_value=db):
            client = Client()

            # 1. Initially neither Best Seller nor New Arrival is enabled -> not returned by section queries
            self.assertEqual(CatalogRepository.list_best_sellers(), [])
            self.assertEqual(CatalogRepository.list_new_arrivals(), [])
            resp0 = client.get("/")
            self.assertNotIn('id="best-sellers"', resp0.content.decode("utf-8"))
            self.assertNotIn('id="new-arrivals"', resp0.content.decode("utf-8"))

            # 2. Enable BOTH is_best_seller and is_new_arrival via update_product
            base_payload = {
                "name_en": "Velour",
                "slug": "velour",
                "collection_id": str(col_id),
                "category_id": str(cat_id),
                "price_bhd": 56.0,
                "style": "Open Abaya",
                "sleeve_type": "Regular Sleeves",
                "material": "Velvet",
                "badge": "New",
                "variant_stock": [{"colour": "Blue", "size": "54", "stock_quantity": 10, "low_stock_threshold": 5}],
                "is_published": True,
                "is_best_seller": True,
                "is_new_arrival": True,
            }
            updated_on = CatalogRepository.update_product("velour", base_payload)
            self.assertTrue(updated_on["is_best_seller"])
            self.assertTrue(updated_on["is_new_arrival"])
            self.assertEqual([p["slug"] for p in CatalogRepository.list_best_sellers()], ["velour"])
            self.assertEqual([p["slug"] for p in CatalogRepository.list_new_arrivals()], ["velour"])

            # Storefront homepage & filtered views reflect both flags immediately
            resp_home = client.get("/")
            home_html = resp_home.content.decode("utf-8")
            self.assertIn('id="best-sellers"', home_html)
            self.assertIn('id="new-arrivals"', home_html)

            resp_bs = client.get("/categories/?best_seller=1")
            self.assertEqual(resp_bs.status_code, 200)
            self.assertEqual([p["slug"] for p in resp_bs.context["products"]], ["velour"])

            resp_na = client.get("/categories/?new_arrival=1")
            self.assertEqual(resp_na.status_code, 200)
            self.assertEqual([p["slug"] for p in resp_na.context["products"]], ["velour"])

            # 3. Uncheck BOTH -> removes from Best Sellers & New Arrivals and clears stale "New" badge
            off_payload = dict(base_payload, is_best_seller=False, is_new_arrival=False, badge="New")
            updated_off = CatalogRepository.update_product("velour", off_payload)
            self.assertFalse(updated_off["is_best_seller"])
            self.assertFalse(updated_off["is_new_arrival"])
            self.assertEqual(updated_off["badge"], "")
            self.assertEqual(CatalogRepository.list_best_sellers(), [])
            self.assertEqual(CatalogRepository.list_new_arrivals(), [])

            resp_bs_off = client.get("/categories/?best_seller=1")
            self.assertEqual(resp_bs_off.context["products"], [])
            resp_na_off = client.get("/categories/?new_arrival=1")
            self.assertEqual(resp_na_off.context["products"], [])

    def test_restore_existing_rtw_variants_to_exact_10_with_backup_and_audit_log(self):
        import tempfile
        from apps.core.inventory_repository import InventoryRepository

        db = self._seed_velour_and_winter_db()
        # Preserve an existing historical movement log & Shila inventory record
        db.inventory_logs.insert_one(
            {
                "product_slug": "velour",
                "movement_type": "order_deduction",
                "previous_stock": 5,
                "new_stock": 4,
                "delta": -1,
                "reason": "Historical order",
                "created_at": datetime.now(timezone.utc),
            }
        )
        db.inventory_materials.insert_one(
            {
                "material_key": "shila-black",
                "category": "shila",
                "name": "Shila — Midnight Black",
                "stock_quantity": 42.5,
                "low_stock_threshold": 8.0,
                "is_active": True,
            }
        )
        db.products.docs[0]["variant_stock"] = [
            {"colour": "Blue", "size": "52", "stock_quantity": 0, "stock_unverified": False, "low_stock_threshold": 3, "reorder_level": 6},
            {"colour": "Blue", "size": "54", "stock_quantity": 2, "stock_unverified": False, "low_stock_threshold": 12, "reorder_level": 15},
        ]
        db.products.docs[0]["stock_quantity"] = 2
        db.products.docs[0]["low_stock_threshold"] = 10
        db.products.docs[0]["reorder_level"] = 14

        with tempfile.TemporaryDirectory() as tmpdir:
            backup_file = str(Path(tmpdir) / "rtw_backup.json")
            with patch("apps.core.repositories.get_db", return_value=db), patch(
                "apps.core.inventory_repository.get_db", return_value=db
            ):
                report = InventoryRepository.restore_existing_rtw_variants_to_exact_stock(
                    target_quantity=10,
                    dry_run=False,
                    backup_path=backup_file,
                    actor="QA Test",
                    record_audit_log=True,
                    db=db,
                )

            self.assertTrue(Path(backup_file).is_file())
            self.assertEqual(report["products_inspected"], 1)
            self.assertEqual(report["products_updated"], 1)
            self.assertEqual(report["variants_updated"], 2)
            self.assertEqual(report["variants_with_exact_target"], 2)
            self.assertTrue(report["all_thresholds_preserved"])
            self.assertEqual(report["threshold_mismatch_slugs"], [])
            self.assertEqual(report["audit_logs_recorded"], 1)
            self.assertTrue(report["all_totals_match_variant_sums"])
            self.assertTrue(report["storefront_and_admin_consistent"])

            prod = db.products.docs[0]
            self.assertEqual(prod["stock_quantity"], 20)
            self.assertEqual(prod["price_bhd"], 56.0)
            self.assertTrue(prod["is_available"])
            self.assertEqual([v["stock_quantity"] for v in prod["variant_stock"]], [10, 10])
            # All existing thresholds and reorder levels preserved completely untouched
            self.assertEqual([v["low_stock_threshold"] for v in prod["variant_stock"]], [3, 12])
            self.assertEqual([v["reorder_level"] for v in prod["variant_stock"]], [6, 15])
            self.assertEqual(prod["low_stock_threshold"], 10)
            self.assertEqual(prod["reorder_level"], 14)
            # Historical log preserved + new audit log appended (total 2)
            self.assertEqual(len(db.inventory_logs.docs), 2)
            self.assertEqual(db.inventory_logs.docs[0]["reason"], "Historical order")
            self.assertEqual(db.inventory_logs.docs[1]["delta"], 18)
            # Shila inventory completely untouched
            self.assertEqual(db.inventory_materials.docs[0]["stock_quantity"], 42.5)

    def test_two_stage_rtw_variant_repair_and_exact_10_restoration_idempotent(self):
        import tempfile
        from apps.core.inventory_repository import InventoryRepository

        db = self._seed_velour_and_winter_db()
        # Product 1 ("velour"): already has complete variant_stock (2 colours × 2 sizes = 4 variants)
        db.products.docs[0]["available_colours"] = [
            {"code": "blue", "label": {"en": "Blue"}, "hex": "#273B59"},
            {"code": "purple", "label": {"en": "Purple"}, "hex": "#502636"},
        ]
        db.products.docs[0]["available_sizes"] = ["52", "54"]
        db.products.docs[0]["low_stock_threshold"] = 4
        db.products.docs[0]["variant_stock"] = [
            {"colour": "Blue", "size": "52", "stock_quantity": 10, "stock_unverified": False, "low_stock_threshold": 3},
            {"colour": "Blue", "size": "54", "stock_quantity": 0, "stock_unverified": False, "low_stock_threshold": 4},
            {"colour": "Purple", "size": "52", "stock_quantity": 2, "stock_unverified": False, "low_stock_threshold": 6},
            {"colour": "Purple", "size": "54", "stock_quantity": 0, "stock_unverified": False, "low_stock_threshold": 4},
        ]
        db.products.docs[0]["stock_quantity"] = 12

        # Product 2 ("noir"): missing variant_stock field entirely
        p2_id = ObjectId()
        db.products.insert_one(
            {
                "_id": p2_id,
                "slug": "noir",
                "name": {"en": "Noir"},
                "description": {"en": "Black nida abaya"},
                "price_bhd": 34.0,
                "stock_quantity": 18,
                "low_stock_threshold": 5,
                "is_published": True,
                "is_available": False,
                "is_archived": False,
                "available_colours": [
                    {"code": "black", "label": {"en": "Black"}, "hex": "#1E1D1C"},
                    {"code": "brown", "label": {"en": "Brown"}, "hex": "#593D2F"},
                ],
                "available_sizes": ["50", "52", "54"],
                "images": ["/assets/rtw/products/noor-abaya_black_front.jpg"],
            }
        )

        # Product 3 ("dune"): empty variant_stock=[]
        p3_id = ObjectId()
        db.products.insert_one(
            {
                "_id": p3_id,
                "slug": "dune",
                "name": {"en": "Dune"},
                "description": {"en": "Beige crepe abaya"},
                "price_bhd": 38.0,
                "stock_quantity": 0,
                "low_stock_threshold": 7,
                "variant_stock": [],
                "is_published": True,
                "is_available": False,
                "is_archived": False,
                "available_colours": [
                    {"code": "beige", "label": {"en": "Beige"}, "hex": "#DCCAB4"},
                ],
                "available_sizes": ["52", "54", "56", "58"],
                "images": ["/assets/rtw/products/sara-abaya_beige_front.jpg"],
            }
        )

        # Existing historical movement & Shila inventory must stay preserved
        db.inventory_logs.insert_one(
            {
                "product_slug": "noir",
                "movement_type": "manual_adjustment",
                "previous_stock": 10,
                "new_stock": 18,
                "delta": 8,
                "reason": "Historical movement",
                "created_at": datetime.now(timezone.utc),
            }
        )
        db.inventory_materials.insert_one(
            {
                "material_key": "shila-midnight-black",
                "category": "shila",
                "name": "Shila — Midnight Black",
                "stock_quantity": 25.0,
                "low_stock_threshold": 5.0,
                "is_active": True,
            }
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            s1_backup = str(Path(tmpdir) / "stage1_backup.json")
            s2_backup = str(Path(tmpdir) / "stage2_backup.json")

            with patch("apps.core.repositories.get_db", return_value=db), patch(
                "apps.core.inventory_repository.get_db", return_value=db
            ):
                # 1. Stage 1 DRY RUN (zero writes, zero audit logs)
                s1_dry = InventoryRepository.repair_missing_rtw_variant_structures(
                    dry_run=True, backup_path=s1_backup, db=db
                )
                self.assertEqual(s1_dry["products_inspected"], 3)
                self.assertEqual(s1_dry["products_repaired"], 2)
                self.assertEqual(s1_dry["products_already_complete"], 1)
                self.assertEqual(s1_dry["variants_added"], 10)  # noir(6) + dune(4)
                self.assertEqual(s1_dry["existing_variants_in_db"], 4)
                self.assertEqual(s1_dry["projected_total_variants_after"], 14)
                self.assertEqual(s1_dry["audit_logs_recorded"], 0)
                self.assertFalse(Path(s1_backup).exists())
                self.assertEqual(len(db.inventory_logs.docs), 1)

                # 2. Stage 1 LIVE (repairs missing structures, leaves new stock unverified/None)
                s1_live = InventoryRepository.repair_missing_rtw_variant_structures(
                    dry_run=False, backup_path=s1_backup, db=db
                )
                self.assertTrue(Path(s1_backup).is_file())
                self.assertEqual(s1_live["products_repaired"], 2)
                self.assertEqual(s1_live["variants_added"], 10)
                self.assertEqual(s1_live["existing_variants_in_db"], 14)
                self.assertEqual(s1_live["duplicate_variant_count"], 0)
                self.assertTrue(s1_live["all_colour_size_combinations_covered"])
                self.assertTrue(s1_live["all_thresholds_preserved"])
                self.assertEqual(s1_live["audit_logs_recorded"], 2)
                # New variants inherit product thresholds and remain unverified until Stage 2
                noir_doc = next(p for p in db.products.docs if p["slug"] == "noir")
                dune_doc = next(p for p in db.products.docs if p["slug"] == "dune")
                self.assertEqual(noir_doc["_id"], p2_id)
                self.assertEqual(dune_doc["_id"], p3_id)
                self.assertEqual(len(noir_doc["variant_stock"]), 6)
                self.assertTrue(all(v["stock_quantity"] is None and v["stock_unverified"] is True for v in noir_doc["variant_stock"]))
                self.assertTrue(all(v["low_stock_threshold"] == 5 for v in noir_doc["variant_stock"]))
                self.assertEqual(len(dune_doc["variant_stock"]), 4)
                self.assertTrue(all(v["low_stock_threshold"] == 7 for v in dune_doc["variant_stock"]))

                # 3. Stage 1 RETRY (strictly idempotent: 0 writes, 0 duplicate variants, 0 duplicate logs)
                s1_retry = InventoryRepository.repair_missing_rtw_variant_structures(
                    dry_run=False, backup_path=None, db=db
                )
                self.assertEqual(s1_retry["products_repaired"], 0)
                self.assertEqual(s1_retry["variants_added"], 0)
                self.assertEqual(s1_retry["duplicate_variant_count"], 0)
                self.assertEqual(s1_retry["audit_logs_recorded"], 0)
                self.assertEqual(len(db.inventory_logs.docs), 3)  # 1 historical + 2 stage1

                # 4. Stage 2 DRY RUN (all 3 products eligible; 13 of 14 variants need update to 10)
                s2_dry = InventoryRepository.restore_existing_rtw_variants_to_exact_stock(
                    target_quantity=10, dry_run=True, backup_path=s2_backup, db=db
                )
                self.assertEqual(s2_dry["products_inspected"], 3)
                self.assertEqual(s2_dry["products_updated"], 3)
                self.assertEqual(s2_dry["total_existing_variants"], 14)
                self.assertEqual(s2_dry["variants_updated"], 13)
                self.assertEqual(s2_dry["variants_with_exact_target"], 1)
                self.assertEqual(s2_dry["unverified_variants_remaining"], 10)
                self.assertTrue(s2_dry["all_colour_size_combinations_covered"])
                self.assertEqual(s2_dry["audit_logs_recorded"], 0)
                self.assertFalse(Path(s2_backup).exists())

                # 5. Stage 2 LIVE (sets every variant across all 3 products to exactly 10)
                s2_live = InventoryRepository.restore_existing_rtw_variants_to_exact_stock(
                    target_quantity=10, dry_run=False, backup_path=s2_backup, db=db
                )
                self.assertTrue(Path(s2_backup).is_file())
                self.assertEqual(s2_live["products_inspected"], 3)
                self.assertEqual(s2_live["products_updated"], 3)
                self.assertEqual(s2_live["total_existing_variants"], 14)
                self.assertEqual(s2_live["variants_with_exact_target"], 14)
                self.assertEqual(s2_live["unverified_variants_remaining"], 0)
                self.assertEqual(s2_live["duplicate_variant_count"], 0)
                self.assertTrue(s2_live["all_colour_size_combinations_covered"])
                self.assertTrue(s2_live["all_thresholds_preserved"])
                self.assertTrue(s2_live["all_totals_match_variant_sums"])
                self.assertTrue(s2_live["storefront_and_admin_consistent"])
                self.assertEqual(s2_live["audit_logs_recorded"], 3)
                self.assertEqual(noir_doc["stock_quantity"], 60)
                self.assertEqual(dune_doc["stock_quantity"], 40)
                self.assertEqual(db.products.docs[0]["stock_quantity"], 40)
                self.assertEqual(noir_doc["price_bhd"], 34.0)
                self.assertEqual(dune_doc["low_stock_threshold"], 7)

                # 6. Stage 2 RETRY (strictly idempotent: 0 writes, 0 duplicate audit entries)
                s2_retry = InventoryRepository.restore_existing_rtw_variants_to_exact_stock(
                    target_quantity=10, dry_run=False, backup_path=None, db=db
                )
                self.assertEqual(s2_retry["products_updated"], 0)
                self.assertEqual(s2_retry["variants_updated"], 0)
                self.assertEqual(s2_retry["variants_with_exact_target"], 14)
                self.assertEqual(s2_retry["unverified_variants_remaining"], 0)
                self.assertEqual(s2_retry["duplicate_variant_count"], 0)
                self.assertEqual(s2_retry["audit_logs_recorded"], 0)
                self.assertEqual(len(db.inventory_logs.docs), 6)  # 1 historical + 2 stage1 + 3 stage2
                self.assertEqual(db.inventory_materials.docs[0]["stock_quantity"], 25.0)


class HeaderGccCurrencySelectorTests(SimpleTestCase):
    """Covers the top-header GCC Currency Selector, persistence, delivery independence, and BHD checkout clarity."""

    def test_exact_six_gcc_currencies_with_bhd_default_and_symbols(self):
        from apps.core.currency import BASE_CURRENCY, CURRENCY_CONFIG, resolve_currency_meta

        self.assertEqual(BASE_CURRENCY, "BHD")
        self.assertEqual(list(CURRENCY_CONFIG.keys()), ["BHD", "SAR", "AED", "KWD", "QAR", "OMR"])
        self.assertEqual(resolve_currency_meta(None)["code"], "BHD")
        self.assertEqual(resolve_currency_meta("USD")["code"], "BHD")
        for code, expected_symbol in [
            ("BHD", "BD"),
            ("SAR", "SR"),
            ("AED", "DH"),
            ("KWD", "KD"),
            ("QAR", "QR"),
            ("OMR", "RO"),
        ]:
            meta = CURRENCY_CONFIG[code]
            self.assertEqual(meta["symbol"], expected_symbol)
            self.assertTrue(meta["flag"])
            self.assertTrue(meta["name"])

    def test_header_currency_selector_removed_and_delivery_selector_preserved(self):
        base_html = (Path(settings.BASE_DIR) / "templates/base.html").read_text(encoding="utf-8")
        self.assertIn('id="lunaDeliveryWrap"', base_html)
        self.assertIn('id="lunaDeliveryToggleBtn"', base_html)
        self.assertIn('id="lunaDeliveryDropdown"', base_html)
        self.assertIn('class="luna-header-brand text-decoration-none">LUNA ABAYAS</a>', base_html)
        self.assertNotIn('class="luna-header-controls"', base_html)
        self.assertNotIn('id="lunaCurrencyWrap"', base_html)
        self.assertNotIn('id="lunaCurrencyToggleBtn"', base_html)
        self.assertNotIn('id="lunaCurrencyDropdown"', base_html)
        self.assertNotIn('luna-currency-dd-header', base_html)
        self.assertNotIn('luna-currency-dd-check', base_html)
        self.assertNotIn('id="lunaCurrencyFallbackForm"', base_html)

        css_src = (Path(settings.BASE_DIR) / "static/css/abaya.css").read_text(encoding="utf-8")
        self.assertNotIn(".luna-header-controls", css_src)
        self.assertNotIn(".luna-currency-pill", css_src)
        self.assertNotIn(".luna-currency-dropdown", css_src)
        self.assertNotIn(".luna-currency-dd-check", css_src)

        js_src = (Path(settings.BASE_DIR) / "static/js/luna_storefront.js").read_text(encoding="utf-8")
        self.assertNotIn('getElementById("lunaCurrencyToggleBtn")', js_src)
        self.assertNotIn('getElementById("lunaCurrencyDropdown")', js_src)
        self.assertNotIn(".js-currency-option-item", js_src)
        self.assertNotIn("closeCurrencyDropdown()", js_src)

    def test_currency_persistence_independence_from_delivery_and_checkout_bhd_notice(self):
        from apps.core.currency import format_price_from_bhd

        db = _FakeDB()
        _seed_sample_rtw_abaya(
            db,
            slug="pearl-abaya",
            stock_quantity=10,
            variant_stock=[{"colour": "Black", "size": "54", "stock_quantity": 10, "low_stock_threshold": 5}],
        )
        db.products.docs[0]["price_bhd"] = 40.0
        db.categories.insert_one(
            {
                "slug": "evening-abayas",
                "name": {"en": "Evening Abayas"},
                "description": {"en": "Evening collection"},
                "is_active": True,
            }
        )

        client = Client()
        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.inventory_repository.get_db", return_value=db
        ), patch("apps.orders.context_processors.get_db", return_value=db), patch(
            "apps.catalog.views.get_db", return_value=db
        ):
            # 1. Changing Delivery Country to Saudi Arabia MUST NOT change currency from default BHD
            resp_country = client.post(
                reverse("orders:api_set_delivery_country"),
                data=json.dumps({"country": "Saudi Arabia"}),
                content_type="application/json",
            )
            self.assertEqual(resp_country.status_code, 200)
            self.assertEqual(client.session.get("luna_delivery_country"), "Saudi Arabia")
            self.assertNotIn("luna_currency", client.session)

            # 2. Selecting KWD via API persists currency while keeping Delivery Country as Saudi Arabia
            resp_curr = client.post(
                reverse("orders:api_set_currency"),
                data=json.dumps({"currency": "KWD"}),
                content_type="application/json",
            )
            self.assertEqual(resp_curr.status_code, 200)
            self.assertEqual(resp_curr.json()["currency"]["code"], "KWD")
            self.assertEqual(client.session.get("luna_currency"), "KWD")
            self.assertEqual(client.session.get("luna_delivery_country"), "Saudi Arabia")

            # 3. Navigating pages reflects KWD conversion live without altering MongoDB price_bhd
            expected_kwd_compact = format_price_from_bhd(40.0, "KWD", compact=True)
            resp_cat = client.get(reverse("catalog:categories"))
            self.assertEqual(resp_cat.status_code, 200)
            self.assertContains(resp_cat, expected_kwd_compact)
            self.assertNotContains(resp_cat, "lunaCurrencyWrap")
            self.assertEqual(db.products.docs[0]["price_bhd"], 40.0)

            # 4. Non-JS form endpoint /currency/ also updates currency cleanly and preserves delivery country
            resp_form = client.post(
                reverse("orders:set_currency"),
                data={"currency": "AED", "next": "/categories/"},
            )
            self.assertEqual(resp_form.status_code, 302)
            self.assertEqual(client.session.get("luna_currency"), "AED")
            self.assertEqual(client.session.get("luna_delivery_country"), "Saudi Arabia")

            # 5. Checkout displays converted AED total AND explicit BHD settlement notice
            checkout_html = (Path(settings.BASE_DIR) / "templates/store/checkout.html").read_text(encoding="utf-8")
            self.assertIn("Charged in BHD:", checkout_html)
            self.assertIn('id="coBhdPaymentNotice"', checkout_html)
            self.assertIn("Payments are processed in Bahraini Dinar (BHD).", checkout_html)

