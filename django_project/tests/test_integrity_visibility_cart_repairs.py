"""
Comprehensive regression tests for the 4 critical repairs in LUNA ABAYAS:
1. Duplicate Shila (14 -> 10) & Fabric inventory reconciliation + conflict flagging + unique index enforcement
2. Existing storefront abayas connected to Finished Abaya Inventory & Catalogue Audit without inventing stock
3. Strict separation of Storefront Visibility (is_published) vs Inventory Availability (SOLD OUT) + per-variant enforcement + restock recovery
4. Cart persistence & merge across Guest -> Proceed to Checkout -> Login/OTP -> Checkout + non-destructive pre-checkout validation
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.core.inventory_repository import (
    INITIAL_FABRIC_SPECS,
    INITIAL_SHILA_SPECS,
    InventoryRepository,
    compute_canonical_material_identity,
)
from apps.core.repositories import CartRepository, CatalogRepository


class _FakeInsertResult:
    def __init__(self, inserted_id):
        self.inserted_id = inserted_id


class _FakeUpdateResult:
    def __init__(self, modified_count=0, matched_count=0):
        self.modified_count = modified_count
        self.matched_count = matched_count


class _FakeDeleteResult:
    def __init__(self, deleted_count=0):
        self.deleted_count = deleted_count


class _FakeCursor(list):
    def sort(self, key_or_list, direction=1):
        if isinstance(key_or_list, list):
            for field, dr in reversed(key_or_list):
                super().sort(key=lambda d: str(d.get(field) or ""), reverse=(dr < 0))
        else:
            super().sort(key=lambda d: str(d.get(key_or_list) or ""), reverse=(direction < 0))
        return self

    def limit(self, n):
        return _FakeCursor(self[:n])


class _FakeCollection:
    """Minimal MongoDB-compatible in-memory collection for deterministic repository verification."""

    def __init__(self, name: str):
        self.name = name
        self.docs: list[dict] = []
        self.indexes: list[dict] = []
        self._seq = 1

    @staticmethod
    def _get_dotted(doc: dict, key: str):
        cur = doc
        for part in key.split("."):
            if isinstance(cur, dict):
                cur = cur.get(part)
            elif isinstance(cur, list) and part.isdigit():
                idx = int(part)
                cur = cur[idx] if 0 <= idx < len(cur) else None
            else:
                return None
        return cur

    @staticmethod
    def _set_dotted(doc: dict, key: str, value) -> None:
        parts = key.split(".")
        cur = doc
        for part in parts[:-1]:
            if isinstance(cur, list) and part.isdigit():
                cur = cur[int(part)]
            else:
                if part not in cur or not isinstance(cur[part], (dict, list)):
                    cur[part] = {}
                cur = cur[part]
        last = parts[-1]
        if isinstance(cur, list) and last.isdigit():
            cur[int(last)] = copy.deepcopy(value)
        elif isinstance(cur, dict):
            cur[last] = copy.deepcopy(value)

    @staticmethod
    def _inc_dotted(doc: dict, key: str, delta) -> None:
        parts = key.split(".")
        cur = doc
        for part in parts[:-1]:
            if isinstance(cur, list) and part.isdigit():
                cur = cur[int(part)]
            else:
                if part not in cur or not isinstance(cur[part], (dict, list)):
                    cur[part] = {}
                cur = cur[part]
        last = parts[-1]
        if isinstance(cur, list) and last.isdigit():
            idx = int(last)
            cur[idx] = (cur[idx] or 0) + delta
        elif isinstance(cur, dict):
            cur[last] = (cur.get(last) or 0) + delta

    def _matches(self, doc: dict, flt: dict | None) -> bool:
        import re as _re

        if not flt:
            return True
        for k, v in flt.items():
            if k == "$or":
                if not any(self._matches(doc, sub) for sub in v):
                    return False
                continue
            if k == "$and":
                if not all(self._matches(doc, sub) for sub in v):
                    return False
                continue
            cur = self._get_dotted(doc, k)
            if isinstance(v, _re.Pattern):
                if isinstance(cur, list):
                    if not any(v.search(str(item or "")) for item in cur):
                        return False
                elif not v.search(str(cur or "")):
                    return False
            elif isinstance(v, dict):
                for op, expected in v.items():
                    if op == "$ne" and cur == expected:
                        return False
                    elif op == "$in":
                        if isinstance(cur, list):
                            matched_in = False
                            for c_item in cur:
                                for e_item in expected:
                                    if isinstance(e_item, _re.Pattern):
                                        if e_item.search(str(c_item or "")):
                                            matched_in = True
                                            break
                                    elif c_item == e_item:
                                        matched_in = True
                                        break
                                if matched_in:
                                    break
                            if not matched_in:
                                return False
                        else:
                            matched_in = False
                            for e_item in expected:
                                if isinstance(e_item, _re.Pattern):
                                    if e_item.search(str(cur or "")):
                                        matched_in = True
                                        break
                                elif cur == e_item:
                                    matched_in = True
                                    break
                            if not matched_in:
                                return False
                    elif op == "$nin" and cur in expected:
                        return False
                    elif op == "$gt" and not (cur is not None and cur > expected):
                        return False
                    elif op == "$gte" and not (cur is not None and cur >= expected):
                        return False
                    elif op == "$lt" and not (cur is not None and cur < expected):
                        return False
                    elif op == "$lte" and not (cur is not None and cur <= expected):
                        return False
                    elif op == "$exists" and (cur is not None) != bool(expected):
                        return False
                    elif op == "$regex":
                        flags = _re.IGNORECASE if "i" in str(v.get("$options", "")) else 0
                        if not _re.search(expected, str(cur or ""), flags):
                            return False
            else:
                if isinstance(cur, list) and not isinstance(v, list):
                    if v not in cur:
                        return False
                elif cur != v:
                    return False
        return True

    def create_index(self, keys, **kwargs):
        self.indexes.append({"keys": keys, **kwargs})
        return kwargs.get("name", "idx")

    def find(self, flt=None, projection=None):
        matched = [copy.deepcopy(d) for d in self.docs if self._matches(d, flt)]
        return _FakeCursor(matched)

    def find_one(self, flt=None, projection=None):
        for d in self.docs:
            if self._matches(d, flt):
                return copy.deepcopy(d)
        return None

    def count_documents(self, flt=None):
        return sum(1 for d in self.docs if self._matches(d, flt))

    def insert_one(self, doc: dict):
        d = copy.deepcopy(doc)
        if "_id" not in d:
            d["_id"] = f"{self.name}_{self._seq}"
            self._seq += 1
        self.docs.append(d)
        return _FakeInsertResult(d["_id"])

    def _apply_update(self, d: dict, update: dict) -> None:
        if "$set" in update:
            for k, v in update["$set"].items():
                self._set_dotted(d, k, v)
        if "$inc" in update:
            for k, delta in update["$inc"].items():
                self._inc_dotted(d, k, delta)
        if "$push" in update:
            for k, val in update["$push"].items():
                existing = self._get_dotted(d, k)
                if not isinstance(existing, list):
                    existing = []
                    self._set_dotted(d, k, existing)
                existing.append(copy.deepcopy(val))
        if "$unset" in update:
            for k in update["$unset"]:
                d.pop(k, None)

    def update_one(self, flt: dict, update: dict, upsert: bool = False):
        for idx, d in enumerate(self.docs):
            if self._matches(d, flt):
                self._apply_update(d, update)
                self.docs[idx] = d
                return _FakeUpdateResult(1, 1)
        if upsert:
            new_doc = {}
            for k, v in (flt or {}).items():
                if not k.startswith("$") and not isinstance(v, dict):
                    new_doc[k] = copy.deepcopy(v)
            if "$setOnInsert" in update:
                for k, v in update["$setOnInsert"].items():
                    self._set_dotted(new_doc, k, v)
            self._apply_update(new_doc, update)
            self.insert_one(new_doc)
            return _FakeUpdateResult(1, 0)
        return _FakeUpdateResult(0, 0)

    def update_many(self, flt: dict, update: dict):
        count = 0
        for idx, d in enumerate(self.docs):
            if self._matches(d, flt):
                self._apply_update(d, update)
                self.docs[idx] = d
                count += 1
        return _FakeUpdateResult(count, count)

    def find_one_and_update(self, flt: dict, update: dict, upsert: bool = False, return_document=None):
        for idx, d in enumerate(self.docs):
            if self._matches(d, flt):
                before = copy.deepcopy(d)
                self._apply_update(d, update)
                self.docs[idx] = d
                if return_document is False or str(return_document) == "BEFORE":
                    return before
                return copy.deepcopy(d)
        if upsert:
            new_doc = {}
            for k, v in (flt or {}).items():
                if not k.startswith("$") and not isinstance(v, dict):
                    new_doc[k] = copy.deepcopy(v)
            if "$setOnInsert" in update:
                for k, v in update["$setOnInsert"].items():
                    self._set_dotted(new_doc, k, v)
            self._apply_update(new_doc, update)
            self.insert_one(new_doc)
            if return_document is False or str(return_document) == "BEFORE":
                return None
            return copy.deepcopy(new_doc)
        return None

    def delete_one(self, flt: dict):
        for idx, d in enumerate(self.docs):
            if self._matches(d, flt):
                self.docs.pop(idx)
                return _FakeDeleteResult(1)
        return _FakeDeleteResult(0)

    def delete_many(self, flt: dict):
        before = len(self.docs)
        self.docs = [d for d in self.docs if not self._matches(d, flt)]
        return _FakeDeleteResult(before - len(self.docs))


class _FakeDB:
    def __init__(self):
        self._cols: dict[str, _FakeCollection] = {}

    def __getattr__(self, name: str):
        if name not in self._cols:
            self._cols[name] = _FakeCollection(name)
        return self._cols[name]


class InventoryReconciliationTests(SimpleTestCase):
    """Repair 1: Duplicate Shila (14 -> 10) & Fabric reconciliation, history preservation, conflict flagging, unique index."""

    def test_duplicate_shila_and_fabric_reconciliation_preserves_stock_and_flags_conflicts(self):
        db = _FakeDB()
        now = datetime.now(timezone.utc)

        # Seed all 10 canonical Shila docs + 4 legacy duplicates (= 14 Shila records total)
        for spec in INITIAL_SHILA_SPECS:
            db.inventory_materials.insert_one(
                {
                    "material_key": spec["material_key"],
                    "category": "shila",
                    "material_type": "Shila",
                    "colour": spec["colour"],
                    "colour_id": spec.get("colour_id") or spec["material_key"].replace("shila-", ""),
                    "name": spec["name"],
                    "unit": "metres",
                    "stock_quantity": 0.0,
                    "low_stock_threshold": 5.0,
                    "created_at": now,
                    "updated_at": now,
                }
            )

        # 4 duplicate Shila records simulating legacy alias/key drift:
        # 1) Non-zero duplicate where canonical had 0 -> stock MUST be preserved (18.5 m)
        db.inventory_materials.insert_one(
            {
                "material_key": "shila-black",
                "category": "shila",
                "material_type": "Shila",
                "colour": "Black",
                "colour_id": "black",
                "name": "Black Shila",
                "unit": "metres",
                "stock_quantity": 18.5,
                "low_stock_threshold": 5.0,
                "supplier": "Manama Silk Co.",
                "created_at": now,
                "updated_at": now,
            }
        )
        db.material_purchases.insert_one({"material_key": "shila-black", "quantity_received": 18.5})
        db.material_stock_movements.insert_one({"material_key": "shila-black", "delta": 18.5})

        # 2) Two conflicting non-zero balances on Olive Green / Olive Sage -> MUST flag needs_admin_review!
        db.inventory_materials.update_one({"material_key": "shila-olive-green"}, {"$set": {"stock_quantity": 12.0}})
        db.inventory_materials.insert_one(
            {
                "material_key": "shila-olive-sage",
                "category": "shila",
                "material_type": "Shila",
                "colour": "Olive Sage",
                "colour_id": "olive-sage",
                "name": "Olive Sage Shila",
                "unit": "metres",
                "stock_quantity": 7.5,
                "low_stock_threshold": 5.0,
                "created_at": now,
                "updated_at": now,
            }
        )
        # 3 & 4) Zero-balance legacy duplicates for Slate Navy & Ivory White
        db.inventory_materials.insert_one(
            {
                "material_key": "shila-slate-navy",
                "category": "shila",
                "material_type": "Shila",
                "colour": "Slate Navy",
                "colour_id": "slate-navy",
                "name": "Slate Navy Shila",
                "unit": "metres",
                "stock_quantity": 0.0,
                "created_at": now,
                "updated_at": now,
            }
        )
        db.inventory_materials.insert_one(
            {
                "material_key": "shila-ivory-white",
                "category": "shila",
                "material_type": "Shila",
                "colour": "Ivory White",
                "colour_id": "ivory-white",
                "name": "Ivory White Shila",
                "unit": "metres",
                "stock_quantity": 0.0,
                "created_at": now,
                "updated_at": now,
            }
        )

        # Also add duplicate Crepe Black fabric records
        db.inventory_materials.insert_one(
            {
                "material_key": "fabric-crepe-black",
                "category": "fabric",
                "material_type": "Crepe",
                "colour": "Black",
                "name": "Crepe — Black",
                "unit": "metres",
                "stock_quantity": 0.0,
                "created_at": now,
                "updated_at": now,
            }
        )
        db.inventory_materials.insert_one(
            {
                "material_key": "crepe_black_legacy",
                "category": "fabric",
                "material_type": "Korean Crepe",
                "colour": "Midnight Black",
                "name": "Crepe — Midnight Black",
                "unit": "metres",
                "stock_quantity": 24.0,
                "created_at": now,
                "updated_at": now,
            }
        )

        self.assertEqual(db.inventory_materials.count_documents({"category": "shila"}), 14)

        with patch("apps.core.inventory_repository.get_db", return_value=db), patch(
            "apps.core.mongo.get_db", return_value=db
        ):
            report = InventoryRepository.reconcile_duplicate_materials(db=db, actor="Test")

        # Exactly 10 active independent Shila colours remain (4 duplicates archived non-destructively, zero docs deleted)
        self.assertEqual(
            db.inventory_materials.count_documents({"category": "shila", "is_archived_duplicate": {"$ne": True}}),
            10,
        )
        self.assertEqual(
            db.inventory_materials.count_documents({"category": "shila", "is_archived_duplicate": True}),
            4,
        )
        self.assertEqual(report["shila_count"], 10)
        self.assertEqual(report["duplicates_merged"], 5)

        # Black Shila preserved 18.5 m and re-linked purchases & movements
        black_shila = db.inventory_materials.find_one({"material_key": "shila-midnight-black"})
        self.assertIsNotNone(black_shila)
        self.assertAlmostEqual(black_shila["stock_quantity"], 18.5)
        self.assertEqual(db.material_purchases.find_one({})["material_key"], "shila-midnight-black")
        self.assertEqual(
            db.material_stock_movements.count_documents(
                {"material_key": "shila-midnight-black", "delta": 18.5}
            ),
            1,
        )
        self.assertEqual(
            db.material_stock_movements.count_documents(
                {"material_key": "shila-midnight-black", "movement_type": "reconciliation"}
            ),
            1,
        )

        # Olive Green Shila detected conflicting non-zero balances (12.0 vs 7.5) and flagged for admin review
        olive_shila = db.inventory_materials.find_one({"material_key": "shila-olive-green"})
        self.assertIsNotNone(olive_shila)
        self.assertTrue(olive_shila.get("needs_admin_review"))
        self.assertEqual(len(report["conflicts_flagged"]), 1)

        # Duplicate Crepe Black reconciled non-destructively and 24.0 m preserved
        self.assertEqual(
            db.inventory_materials.count_documents({"category": "fabric", "is_archived_duplicate": {"$ne": True}}),
            1,
        )
        self.assertEqual(report["fabric_count"], 1)
        crepe_black = db.inventory_materials.find_one({"material_key": "fabric-crepe-black"})
        self.assertAlmostEqual(crepe_black["stock_quantity"], 24.0)

        # Unique index on canonical_identity was enforced
        idx_names = [idx.get("name") for idx in db.inventory_materials.indexes]
        self.assertIn("idx_inv_mat_canonical_unique", idx_names)

        # Idempotent second run changes nothing
        with patch("apps.core.inventory_repository.get_db", return_value=db):
            report2 = InventoryRepository.reconcile_duplicate_materials(db=db, actor="Test")
        self.assertEqual(report2["duplicates_merged"], 0)
        self.assertEqual(compute_canonical_material_identity(crepe_black)["canonical_identity"], "fabric::crepe::black")


class FinishedAbayaConnectionAndVisibilityTests(SimpleTestCase):
    """Repairs 2 & 3: Connect existing storefront abayas without inventing stock, Catalogue Audit counts, Published vs SOLD OUT separation."""

    def test_connect_existing_abayas_without_inventing_stock_and_audit_counts(self):
        db = _FakeDB()
        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.inventory_repository.get_db", return_value=db
        ):
            res = CatalogRepository.connect_existing_storefront_catalogue(db=db, only_if_empty=True)
            self.assertGreater(res["connected_count"], 0)

            # Every connected abaya must have stock_quantity=None (never invented!) and is_published=True
            sample = db.products.find_one({})
            self.assertIsNone(sample["stock_quantity"])
            self.assertTrue(sample["stock_needs_review"])
            self.assertTrue(sample["is_published"])

            # Catalogue audit returns complete_count, flagged_count, and unverified_stock_count accurately
            audit = CatalogRepository.get_catalogue_audit_report()
            self.assertEqual(audit["total_products"], res["connected_count"])
            self.assertEqual(audit["unverified_stock_count"], res["connected_count"])
            self.assertIn("complete_count", audit)
            self.assertIn("flagged_count", audit)

            # Receiving stock confirms quantity and clears stock_needs_review without affecting visibility
            InventoryRepository.adjust_finished_abaya_stock(
                slug=sample["slug"],
                mode="receive",
                quantity=5,
                actor="Admin",
                reason="Initial confirmed stock count",
            )
            updated = db.products.find_one({"slug": sample["slug"]})
            self.assertEqual(updated["stock_quantity"], 5)
            self.assertFalse(updated.get("stock_needs_review"))
            self.assertTrue(updated["is_published"])

    def test_zero_stock_keeps_product_visible_and_marks_sold_out_until_restocked(self):
        db = _FakeDB()
        db.products.insert_one(
            {
                "slug": "noir-abaya",
                "name": {"en": "Noir"},
                "price_bhd": 36.0,
                "stock_quantity": 2,
                "is_published": True,
                "is_archived": False,
                "available_colours": [{"code": "black", "label": {"en": "Black"}, "hex": "#1E1D1C"}],
                "available_sizes": ["52", "54"],
                "variant_stock": [
                    {"colour": "Black", "size": "52", "stock_quantity": 0, "low_stock_threshold": 2},
                    {"colour": "Black", "size": "54", "stock_quantity": 2, "low_stock_threshold": 2},
                ],
            }
        )
        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.inventory_repository.get_db", return_value=db
        ):
            prod = db.products.find_one({"slug": "noir-abaya"})
            # Size 52 is SOLD OUT even though total product stock is 2
            avail_52 = CatalogRepository.compute_product_availability(prod, colour="Black", size="52")
            self.assertTrue(avail_52["is_published"])
            self.assertTrue(avail_52["in_stock"])
            self.assertFalse(avail_52["variant_in_stock"])
            self.assertFalse(avail_52["purchasable"])

            # Size 54 is purchasable
            avail_54 = CatalogRepository.compute_product_availability(prod, colour="Black", size="54")
            self.assertTrue(avail_54["purchasable"])

            # Reduce product stock to 0 -> MUST remain published/visible in query_products!
            CatalogRepository.update_product_stock("noir-abaya", 0, actor="Admin", reason="Sold last piece")
            zero_doc = db.products.find_one({"slug": "noir-abaya"})
            self.assertEqual(zero_doc["stock_quantity"], 0)
            self.assertTrue(zero_doc["is_published"])

            storefront_visible = CatalogRepository.query_products(only_available=True)
            self.assertEqual(len(storefront_visible), 1)
            self.assertEqual(storefront_visible[0]["slug"], "noir-abaya")

            avail_zero = CatalogRepository.compute_product_availability(zero_doc, colour="Black", size="54")
            self.assertTrue(avail_zero["is_published"])
            self.assertFalse(avail_zero["in_stock"])
            self.assertFalse(avail_zero["purchasable"])

            # Restocking automatically restores purchasability
            CatalogRepository.update_product_stock("noir-abaya", 4, actor="Admin", reason="Restock")
            restocked = db.products.find_one({"slug": "noir-abaya"})
            avail_restocked = CatalogRepository.compute_product_availability(restocked, colour="Black", size="54")
            self.assertTrue(avail_restocked["purchasable"])

            # Explicit admin unpublish hides the product from storefront
            CatalogRepository.toggle_product_published("noir-abaya", is_published=False)
            self.assertEqual(len(CatalogRepository.query_products(only_available=True)), 0)


class CartPersistenceAndValidationTests(SimpleTestCase):
    """Repair 4: Guest cart preserved across login/OTP merge without duplicates, and validated non-destructively before checkout."""

    def test_guest_cart_preserved_and_merged_without_duplicates_and_validated(self):
        db = _FakeDB()
        db.products.insert_one(
            {
                "_id": "prod_1",
                "slug": "noir-abaya",
                "name": {"en": "Noir"},
                "price_bhd": 36.0,
                "stock_quantity": 3,
                "is_published": True,
                "is_archived": False,
                "images": ["/assets/rtw/products/noor-abaya_black_front.jpg"],
                "material": "Crepe",
                "style": "Open Abaya",
                "sleeve_type": "Regular Sleeves",
                "available_colours": [{"code": "black", "label": {"en": "Black"}, "hex": "#1E1D1C"}],
                "available_sizes": ["54"],
            }
        )
        db.products.insert_one(
            {
                "_id": "prod_2",
                "slug": "velour-abaya",
                "name": {"en": "Velour"},
                "price_bhd": 44.0,
                "stock_quantity": 0,
                "is_published": True,
                "is_archived": False,
                "images": ["/assets/rtw/products/velour_black_front.jpg"],
                "material": "Velvet",
                "style": "Closed Abaya",
                "sleeve_type": "Regular Sleeves",
            }
        )

        # Guest adds Noir + a sold-out Velour item in guest session
        guest_items = [
            {
                "product_id": "prod_1",
                "slug": "noir-abaya",
                "name": "Noir",
                "size": "54",
                "colour": "Black",
                "quantity": 1,
                "unit_price_bhd": 36.0,
                "line_total_bhd": 36.0,
            },
            {
                "product_id": "prod_2",
                "slug": "velour-abaya",
                "name": "Velour",
                "size": "54",
                "colour": "Black",
                "quantity": 1,
                "unit_price_bhd": 44.0,
                "line_total_bhd": 44.0,
            },
        ]
        # Authenticated customer already had 1x Noir in their saved cart
        db.carts.insert_one(
            {
                "session_key": "cust_42",
                "customer_id": "42",
                "items": [copy.deepcopy(guest_items[0])],
                "wishlist_slugs": [],
            }
        )
        db.carts.insert_one(
            {
                "session_key": "guest_sess_abc",
                "customer_id": None,
                "items": copy.deepcopy(guest_items),
                "wishlist_slugs": ["noir-abaya"],
            }
        )

        with patch("apps.core.repositories.get_db", return_value=db), patch(
            "apps.core.inventory_repository.get_db", return_value=db
        ):
            merged_items = CartRepository.merge_guest_cart_into_customer(
                session_key="guest_sess_abc",
                customer_id="42",
                extra_guest_items=[copy.deepcopy(guest_items[0])],
            )
            # Both items preserved (no silent dropping of Velour!), Noir deduplicated cleanly
            self.assertEqual(len(merged_items), 2)
            noir_line = next(i for i in merged_items if i["slug"] == "noir-abaya")
            velour_line = next(i for i in merged_items if i["slug"] == "velour-abaya")
            self.assertEqual(noir_line["quantity"], 2)
            self.assertEqual(velour_line["quantity"], 1)

            # Non-destructive pre-checkout validation flags Velour as SOLD OUT without deleting it
            validation = CartRepository.validate_cart_items(merged_items, db=db)
            self.assertFalse(validation["valid"])
            self.assertEqual(len(validation["issues"]), 1)
            self.assertEqual(validation["issues"][0]["slug"], "velour-abaya")
            self.assertEqual(len(merged_items), 2)


class BackendHardeningRegressionTests(SimpleTestCase):
    """Verifies variant alias matching, missing-variant blocking, no GET reconciliation, and Shila validation."""

    def test_colour_alias_matching_and_missing_variant_blocking(self):
        prod = {
            "slug": "alias-abaya",
            "name": {"en": "Alias Abaya"},
            "price_bhd": 45.0,
            "stock_quantity": 5,
            "is_published": True,
            "is_archived": False,
            "variant_stock": [
                {"colour": "Black", "size": "54", "stock_quantity": 3, "low_stock_threshold": 1},
                {"colour": "Black", "size": "56", "stock_quantity": 0, "low_stock_threshold": 1},
            ],
        }
        # Synonym "Midnight Black" resolves cleanly to "Black" size 54 (stock 3 -> purchasable)
        avail_alias = CatalogRepository.compute_product_availability(prod, colour="Midnight Black", size="54")
        self.assertTrue(avail_alias["purchasable"])
        self.assertFalse(avail_alias["variant_missing_record"])
        self.assertEqual(avail_alias["variant_stock_quantity"], 3)

        # Synonym "Midnight Black" size 56 resolves to stock 0 -> SOLD OUT
        avail_zero = CatalogRepository.compute_product_availability(prod, colour="Midnight Black", size="56")
        self.assertFalse(avail_zero["purchasable"])
        self.assertFalse(avail_zero["variant_missing_record"])

        # Missing variant record (Size 58 not listed in variant_stock) MUST block purchase instead of falling through
        avail_missing = CatalogRepository.compute_product_availability(prod, colour="Black", size="58")
        self.assertFalse(avail_missing["purchasable"])
        self.assertTrue(avail_missing["variant_missing_record"])
        self.assertEqual(avail_missing["variant_stock_quantity"], 0)

    def test_ensure_initial_inventory_records_is_shila_only_and_skips_reconcile_by_default(self):
        db = _FakeDB()
        with patch("apps.core.inventory_repository.get_db", return_value=db), patch.object(
            InventoryRepository, "reconcile_duplicate_materials"
        ) as mock_reconcile:
            InventoryRepository.ensure_initial_inventory_records(db=db)
            mock_reconcile.assert_not_called()
            self.assertEqual(db.inventory_materials.count_documents({"category": "shila"}), 10)
            self.assertEqual(db.inventory_materials.count_documents({"category": "fabric"}), 0)

            # Updating a Shila stock balance is NEVER overwritten by subsequent calls
            db.inventory_materials.update_one(
                {"material_key": "shila-midnight-black"}, {"$set": {"stock_quantity": 14.5}}
            )
            InventoryRepository.ensure_initial_inventory_records(db=db)
            doc = db.inventory_materials.find_one({"material_key": "shila-midnight-black"})
            self.assertAlmostEqual(doc["stock_quantity"], 14.5)

    def test_shila_validation_enforces_exact_metres_without_silent_substitution(self):
        db = _FakeDB()
        with patch("apps.core.inventory_repository.get_db", return_value=db):
            InventoryRepository.ensure_initial_inventory_records(db=db)
            db.inventory_materials.update_one(
                {"material_key": "shila-deep-plum"}, {"$set": {"stock_quantity": 2.0}}
            )
            db.inventory_materials.update_one(
                {"material_key": "shila-sand-beige"}, {"$set": {"stock_quantity": 0.0}}
            )
            # 2.0m available >= 2.0m requested -> OK
            ok_res = InventoryRepository.validate_shila_requirement(
                colour_value="Deep Plum", length_value="2.0m", quantity=1, db=db
            )
            self.assertTrue(ok_res["ok"])
            self.assertEqual(ok_res["required_metres"], 2.0)

            # 2.0m available < 2.5m requested -> blocked
            short_res = InventoryRepository.validate_shila_requirement(
                colour_value="Deep Plum", length_value="2.5m", quantity=1, db=db
            )
            self.assertFalse(short_res["ok"])

            # Sold-out Sand Beige -> blocked (never silently substitutes another colour)
            sold_out_res = InventoryRepository.validate_shila_requirement(
                colour_value="Sand Beige", length_value="1.5m", quantity=1, db=db
            )
            self.assertFalse(sold_out_res["ok"])

            # Unrecognised colour -> blocked
            unknown_res = InventoryRepository.validate_shila_requirement(
                colour_value="Neon Lime", length_value="2.0m", quantity=1, db=db
            )
            self.assertFalse(unknown_res["ok"])

