"""
Repository / Document-Mapping Layer for `abaya_store` MongoDB Collections.

Provides server-authoritative data access, stock validation & atomic deduction,
safe stock restoration on cancellation, MongoDB-backed shopping carts, full admin
inventory/collection CRUD, MongoDB aggregation analytics, and RBAC admin accounts.
"""

from __future__ import annotations

import copy
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from bson import ObjectId
from django.contrib.auth.hashers import check_password, make_password
from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError

from .mongo import get_db, make_slug, parse_object_id


def round_bhd(value: float | Decimal | int | str) -> float:
    """Round currency values to 3 decimal places for Bahraini Dinars (BHD)."""
    dec = Decimal(str(value)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
    return float(dec)


LOW_STOCK_DEFAULT_THRESHOLD = 5


class CatalogRepository:
    """Full read/write operations for collections, categories, and abaya inventory."""

    # ------------------------------------------------------------------
    # Collections CRUD & Product Assignments
    # ------------------------------------------------------------------
    @staticmethod
    def list_active_collections() -> list[dict[str, Any]]:
        db = get_db()
        return list(
            db.collections.find({"is_active": True}).sort(
                [("display_order", ASCENDING), ("name.en", ASCENDING)]
            )
        )

    @staticmethod
    def list_featured_collections() -> list[dict[str, Any]]:
        """Return ONLY active collections explicitly marked as featured in MongoDB."""
        db = get_db()
        return list(
            db.collections.find({"is_active": True, "is_featured": True}).sort(
                [("display_order", ASCENDING), ("name.en", ASCENDING)]
            )
        )

    @staticmethod
    def list_all_collections_with_counts(
        *,
        search: str = "",
        status_filter: str = "all",
        featured_filter: str = "all",
    ) -> list[dict[str, Any]]:
        """List collections enriched with live MongoDB product counts, supporting search & filters."""
        db = get_db()
        counts_cursor = db.products.aggregate(
            [
                {"$match": {"is_archived": {"$ne": True}}},
                {"$group": {"_id": "$collection_id", "count": {"$sum": 1}}},
            ]
        )
        counts_map = {row["_id"]: row["count"] for row in counts_cursor}
        query: dict[str, Any] = {}
        if status_filter == "active":
            query["is_active"] = True
        elif status_filter == "inactive":
            query["is_active"] = False
        if featured_filter == "featured":
            query["is_featured"] = True
        elif featured_filter == "standard":
            query["is_featured"] = {"$ne": True}
        if search.strip():
            escaped = re.escape(search.strip())
            query["$or"] = [
                {"name.en": {"$regex": escaped, "$options": "i"}},
                {"name.ar": {"$regex": escaped, "$options": "i"}},
                {"slug": {"$regex": escaped, "$options": "i"}},
                {"description.en": {"$regex": escaped, "$options": "i"}},
            ]
        cols = list(db.collections.find(query).sort([("display_order", ASCENDING), ("name.en", ASCENDING)]))
        for col in cols:
            col["product_count"] = counts_map.get(col["_id"], 0)
            col.setdefault("is_featured", False)
            col.setdefault("banner_image", "")
            col.setdefault("cover_image", "")
        return cols

    @staticmethod
    def get_collection_by_slug(slug: str) -> dict[str, Any] | None:
        return get_db().collections.find_one({"slug": slug})

    @staticmethod
    def get_collection_by_id(collection_id: str | ObjectId) -> dict[str, Any] | None:
        oid = parse_object_id(collection_id)
        if not oid:
            return None
        return get_db().collections.find_one({"_id": oid})

    @staticmethod
    def create_collection(
        *,
        name_en: str,
        name_ar: str = "",
        slug: str = "",
        description_en: str = "",
        description_ar: str = "",
        display_order: int = 10,
        cover_image: str = "",
        banner_image: str = "",
        is_featured: bool = False,
        is_active: bool = True,
        show_in_shop_filters: bool = True,
    ) -> dict[str, Any]:
        db = get_db()
        clean_name = name_en.strip()
        if not clean_name:
            raise ValueError("Collection name is required.")
        resolved_slug = make_slug(slug or clean_name)
        if db.collections.find_one({"slug": resolved_slug}):
            raise ValueError(f"A collection with slug '{resolved_slug}' already exists.")
        now = datetime.now(timezone.utc)
        doc = {
            "slug": resolved_slug,
            "name": {"en": clean_name, "ar": (name_ar or clean_name).strip()},
            "description": {"en": description_en.strip(), "ar": description_ar.strip()},
            "display_order": int(display_order),
            "cover_image": cover_image.strip(),
            "banner_image": banner_image.strip(),
            "is_featured": bool(is_featured),
            "is_active": bool(is_active),
            "show_in_shop_filters": bool(show_in_shop_filters),
            "created_at": now,
            "updated_at": now,
        }
        res = db.collections.insert_one(doc)
        doc["_id"] = res.inserted_id
        return doc

    @staticmethod
    def update_collection(
        current_slug: str,
        *,
        name_en: str,
        name_ar: str = "",
        new_slug: str = "",
        description_en: str = "",
        description_ar: str = "",
        display_order: int = 10,
        cover_image: str | None = None,
        banner_image: str | None = None,
        is_featured: bool | None = None,
        is_active: bool = True,
        show_in_shop_filters: bool | None = None,
    ) -> dict[str, Any]:
        db = get_db()
        existing = db.collections.find_one({"slug": current_slug})
        if not existing:
            raise ValueError("Collection not found.")

        resolved_slug = make_slug(new_slug or current_slug)
        if resolved_slug != current_slug and db.collections.find_one({"slug": resolved_slug}):
            raise ValueError(f"Another collection already uses slug '{resolved_slug}'.")

        clean_name = name_en.strip()
        existing_name_ar = str((existing.get("name") or {}).get("ar") or "").strip()
        existing_desc_ar = str((existing.get("description") or {}).get("ar") or "").strip()
        update_fields: dict[str, Any] = {
            "slug": resolved_slug,
            "name": {"en": clean_name, "ar": (name_ar or existing_name_ar or clean_name).strip()},
            "description": {
                "en": description_en.strip(),
                "ar": description_ar.strip() if description_ar.strip() else existing_desc_ar,
            },
            "display_order": int(display_order),
            "is_active": bool(is_active),
            "updated_at": datetime.now(timezone.utc),
        }
        if cover_image is not None and cover_image != "":
            update_fields["cover_image"] = cover_image.strip()
        if banner_image is not None and banner_image != "":
            update_fields["banner_image"] = banner_image.strip()
        if is_featured is not None:
            update_fields["is_featured"] = bool(is_featured)
        if show_in_shop_filters is not None:
            update_fields["show_in_shop_filters"] = bool(show_in_shop_filters)

        db.collections.update_one({"_id": existing["_id"]}, {"$set": update_fields})
        return db.collections.find_one({"_id": existing["_id"]}) or existing

    @staticmethod
    def toggle_collection_active(slug: str) -> dict[str, Any] | None:
        db = get_db()
        col = db.collections.find_one({"slug": slug})
        if not col:
            return None
        new_state = not bool(col.get("is_active", True))
        return db.collections.find_one_and_update(
            {"_id": col["_id"]},
            {"$set": {"is_active": new_state, "updated_at": datetime.now(timezone.utc)}},
            return_document=ReturnDocument.AFTER,
        )

    @staticmethod
    def toggle_collection_featured(slug: str) -> dict[str, Any] | None:
        db = get_db()
        col = db.collections.find_one({"slug": slug})
        if not col:
            return None
        new_state = not bool(col.get("is_featured", False))
        return db.collections.find_one_and_update(
            {"_id": col["_id"]},
            {"$set": {"is_featured": new_state, "updated_at": datetime.now(timezone.utc)}},
            return_document=ReturnDocument.AFTER,
        )

    @staticmethod
    def get_collection_products(slug: str) -> list[dict[str, Any]]:
        """Return all non-archived abayas currently assigned to a collection."""
        db = get_db()
        col = db.collections.find_one({"slug": slug})
        if not col:
            return []
        cats_by_id = {c["_id"]: c for c in db.categories.find({})}
        docs = list(
            db.products.find({"collection_id": col["_id"], "is_archived": {"$ne": True}}).sort("name.en", ASCENDING)
        )
        for p in docs:
            cat = cats_by_id.get(p.get("category_id"))
            p["category_name"] = cat["name"]["en"] if cat else "Unassigned"
            stock_summary = CatalogRepository.compute_product_stock_summary(p)
            p["stock_quantity"] = stock_summary["stock_quantity"]
            p["stock_unverified"] = stock_summary["stock_unverified"]
            p["stock_status"] = stock_summary["stock_status"]
        return docs

    @staticmethod
    def assign_product_to_collection(product_slug: str, collection_slug: str) -> dict[str, Any]:
        """Assign or move an existing abaya into a collection without modifying stock, price, or images."""
        db = get_db()
        prod = db.products.find_one({"slug": str(product_slug or "").strip()})
        if not prod:
            raise ValueError("Selected abaya was not found.")
        col = db.collections.find_one({"slug": str(collection_slug or "").strip()})
        if not col:
            raise ValueError("Target collection was not found.")

        col_label = col["name"]["en"].replace(" Collection", "").strip()
        cat_doc = db.categories.find_one({"_id": prod.get("category_id")}) if prod.get("category_id") else None
        labels = [col_label]
        if cat_doc and cat_doc.get("name", {}).get("en"):
            cat_en = cat_doc["name"]["en"].strip()
            if cat_en and cat_en not in labels:
                labels.append(cat_en)

        review_reasons = []
        if not cat_doc:
            review_reasons.append("Missing valid category assignment")

        updated = db.products.find_one_and_update(
            {"_id": prod["_id"]},
            {
                "$set": {
                    "collection_id": col["_id"],
                    "category_labels": labels,
                    "needs_admin_review": bool(review_reasons),
                    "review_reasons": review_reasons,
                    "updated_at": datetime.now(timezone.utc),
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return updated or prod

    @staticmethod
    def remove_product_from_collection(product_slug: str) -> dict[str, Any]:
        """Remove an abaya from its collection WITHOUT deleting the product or altering its stock/price."""
        db = get_db()
        prod = db.products.find_one({"slug": str(product_slug or "").strip()})
        if not prod:
            raise ValueError("Selected abaya was not found.")
        cat_doc = db.categories.find_one({"_id": prod.get("category_id")}) if prod.get("category_id") else None
        labels = [cat_doc["name"]["en"].strip()] if cat_doc and cat_doc.get("name", {}).get("en") else []
        review_reasons = ["Unassigned from collection"]
        if not cat_doc:
            review_reasons.append("Missing valid category assignment")

        updated = db.products.find_one_and_update(
            {"_id": prod["_id"]},
            {
                "$set": {
                    "collection_id": None,
                    "category_labels": labels,
                    "needs_admin_review": True,
                    "review_reasons": review_reasons,
                    "updated_at": datetime.now(timezone.utc),
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return updated or prod

    @staticmethod
    def safe_delete_collection(slug: str) -> tuple[bool, str]:
        """
        Safely delete a collection ONLY if zero products reference it.
        If products belong to this collection, deactivate it instead so no products
        are ever orphaned or accidentally deleted.
        """
        db = get_db()
        col = db.collections.find_one({"slug": slug})
        if not col:
            return False, "Collection not found."

        linked_count = db.products.count_documents({"collection_id": col["_id"]})
        if linked_count > 0:
            db.collections.update_one(
                {"_id": col["_id"]},
                {"$set": {"is_active": False, "updated_at": datetime.now(timezone.utc)}},
            )
            return (
                False,
                f"Cannot delete '{col['name']['en']}' because {linked_count} product(s) belong to it. "
                "The collection has been safely deactivated instead.",
            )

        db.collections.delete_one({"_id": col["_id"]})
        return True, f"Deleted empty collection '{col['name']['en']}'."

    # ------------------------------------------------------------------
    # Categories CRUD & Product Assignments
    # ------------------------------------------------------------------
    @staticmethod
    def list_categories() -> list[dict[str, Any]]:
        db = get_db()
        return list(
            db.categories.find({"is_active": True}).sort([("name.en", ASCENDING)])
        )

    @staticmethod
    def list_all_categories_with_counts(
        *,
        search: str = "",
        status_filter: str = "all",
    ) -> list[dict[str, Any]]:
        """List categories enriched with live MongoDB product counts and filtering."""
        db = get_db()
        counts_cursor = db.products.aggregate(
            [
                {"$match": {"is_archived": {"$ne": True}}},
                {"$group": {"_id": "$category_id", "count": {"$sum": 1}}},
            ]
        )
        counts_map = {row["_id"]: row["count"] for row in counts_cursor}
        query: dict[str, Any] = {}
        if status_filter == "active":
            query["is_active"] = True
        elif status_filter == "inactive":
            query["is_active"] = False
        if search.strip():
            escaped = re.escape(search.strip())
            query["$or"] = [
                {"name.en": {"$regex": escaped, "$options": "i"}},
                {"name.ar": {"$regex": escaped, "$options": "i"}},
                {"slug": {"$regex": escaped, "$options": "i"}},
                {"description.en": {"$regex": escaped, "$options": "i"}},
            ]
        cats = list(db.categories.find(query).sort([("name.en", ASCENDING)]))
        for cat in cats:
            cat["product_count"] = counts_map.get(cat["_id"], 0)
            cat.setdefault("description", {"en": "", "ar": ""})
            cat.setdefault("image", "")
        return cats

    @staticmethod
    def get_category_by_slug(slug: str) -> dict[str, Any] | None:
        return get_db().categories.find_one({"slug": slug})

    @staticmethod
    def create_category(
        *,
        name_en: str,
        name_ar: str = "",
        slug: str = "",
        description_en: str = "",
        description_ar: str = "",
        image: str = "",
        is_active: bool = True,
    ) -> dict[str, Any]:
        db = get_db()
        clean_name = name_en.strip()
        if not clean_name:
            raise ValueError("Category name is required.")
        resolved_slug = make_slug(slug or clean_name)
        if db.categories.find_one({"slug": resolved_slug}):
            raise ValueError(f"A category with slug '{resolved_slug}' already exists.")
        if db.categories.find_one({"name.en": {"$regex": f"^{re.escape(clean_name)}$", "$options": "i"}}):
            raise ValueError(f"A category named '{clean_name}' already exists (duplicates are not allowed).")
        now = datetime.now(timezone.utc)
        doc = {
            "slug": resolved_slug,
            "name": {"en": clean_name, "ar": (name_ar or clean_name).strip()},
            "description": {"en": description_en.strip(), "ar": description_ar.strip()},
            "image": image.strip(),
            "is_active": bool(is_active),
            "created_at": now,
            "updated_at": now,
        }
        res = db.categories.insert_one(doc)
        doc["_id"] = res.inserted_id
        return doc

    @staticmethod
    def update_category(
        current_slug: str,
        *,
        name_en: str,
        name_ar: str = "",
        new_slug: str = "",
        description_en: str = "",
        description_ar: str = "",
        image: str | None = None,
        is_active: bool = True,
    ) -> dict[str, Any]:
        db = get_db()
        existing = db.categories.find_one({"slug": current_slug})
        if not existing:
            raise ValueError("Category not found.")
        clean_name = name_en.strip()
        if not clean_name:
            raise ValueError("Category name is required.")
        resolved_slug = make_slug(new_slug or current_slug)
        if resolved_slug != current_slug and db.categories.find_one({"slug": resolved_slug}):
            raise ValueError(f"Another category already uses slug '{resolved_slug}'.")
        dup_name = db.categories.find_one(
            {
                "_id": {"$ne": existing["_id"]},
                "name.en": {"$regex": f"^{re.escape(clean_name)}$", "$options": "i"},
            }
        )
        if dup_name:
            raise ValueError(f"Another category is already named '{clean_name}'.")
        existing_name_ar = str((existing.get("name") or {}).get("ar") or "").strip()
        existing_desc_ar = str((existing.get("description") or {}).get("ar") or "").strip()
        update_fields: dict[str, Any] = {
            "slug": resolved_slug,
            "name": {"en": clean_name, "ar": (name_ar or existing_name_ar or clean_name).strip()},
            "description": {
                "en": description_en.strip(),
                "ar": description_ar.strip() if description_ar.strip() else existing_desc_ar,
            },
            "is_active": bool(is_active),
            "updated_at": datetime.now(timezone.utc),
        }
        if image is not None and image != "":
            update_fields["image"] = image.strip()
        db.categories.update_one({"_id": existing["_id"]}, {"$set": update_fields})
        return db.categories.find_one({"_id": existing["_id"]}) or existing

    @staticmethod
    def get_category_products(slug: str) -> list[dict[str, Any]]:
        """Return all non-archived abayas currently assigned to a category."""
        db = get_db()
        cat = db.categories.find_one({"slug": slug})
        if not cat:
            return []
        cols_by_id = {c["_id"]: c for c in db.collections.find({})}
        docs = list(
            db.products.find({"category_id": cat["_id"], "is_archived": {"$ne": True}}).sort("name.en", ASCENDING)
        )
        for p in docs:
            col = cols_by_id.get(p.get("collection_id"))
            p["collection_name"] = col["name"]["en"] if col else "Unassigned"
            stock_summary = CatalogRepository.compute_product_stock_summary(p)
            p["stock_quantity"] = stock_summary["stock_quantity"]
            p["stock_unverified"] = stock_summary["stock_unverified"]
            p["stock_status"] = stock_summary["stock_status"]
        return docs

    @staticmethod
    def assign_product_to_category(product_slug: str, category_slug: str) -> dict[str, Any]:
        """Assign or reassign an existing abaya to a category without modifying stock, price, or images."""
        db = get_db()
        prod = db.products.find_one({"slug": str(product_slug or "").strip()})
        if not prod:
            raise ValueError("Selected abaya was not found.")
        cat = db.categories.find_one({"slug": str(category_slug or "").strip()})
        if not cat:
            raise ValueError("Target category was not found.")

        col_doc = db.collections.find_one({"_id": prod.get("collection_id")}) if prod.get("collection_id") else None
        labels: list[str] = []
        if col_doc and col_doc.get("name", {}).get("en"):
            labels.append(col_doc["name"]["en"].replace(" Collection", "").strip())
        cat_en = cat["name"]["en"].strip()
        if cat_en and cat_en not in labels:
            labels.append(cat_en)

        review_reasons = []
        if not col_doc:
            review_reasons.append("Missing valid collection assignment")

        updated = db.products.find_one_and_update(
            {"_id": prod["_id"]},
            {
                "$set": {
                    "category_id": cat["_id"],
                    "category_labels": labels,
                    "needs_admin_review": bool(review_reasons),
                    "review_reasons": review_reasons,
                    "updated_at": datetime.now(timezone.utc),
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return updated or prod

    @staticmethod
    def toggle_category_active(slug: str) -> dict[str, Any] | None:
        db = get_db()
        cat = db.categories.find_one({"slug": slug})
        if not cat:
            return None
        new_state = not bool(cat.get("is_active", True))
        return db.categories.find_one_and_update(
            {"_id": cat["_id"]},
            {"$set": {"is_active": new_state, "updated_at": datetime.now(timezone.utc)}},
            return_document=ReturnDocument.AFTER,
        )

    @staticmethod
    def safe_delete_category(slug: str) -> tuple[bool, str]:
        db = get_db()
        cat = db.categories.find_one({"slug": slug})
        if not cat:
            return False, "Category not found."
        linked_count = db.products.count_documents({"category_id": cat["_id"]})
        if linked_count > 0:
            db.categories.update_one(
                {"_id": cat["_id"]},
                {"$set": {"is_active": False, "updated_at": datetime.now(timezone.utc)}},
            )
            return (
                False,
                f"Cannot delete '{cat['name']['en']}' because {linked_count} product(s) belong to it. "
                "The category has been safely deactivated instead.",
            )
        db.categories.delete_one({"_id": cat["_id"]})
        return True, f"Deleted empty category '{cat['name']['en']}'."

    # ------------------------------------------------------------------
    # Existing Abaya Catalogue Audit, Availability & Non-Destructive Connection
    # ------------------------------------------------------------------
    @staticmethod
    def _product_name_en(prod: dict[str, Any]) -> str:
        raw = prod.get("name")
        if isinstance(raw, dict):
            return str(raw.get("en") or raw.get("ar") or prod.get("slug") or "Abaya")
        if raw:
            return str(raw)
        return str(prod.get("slug") or "Abaya")

    @staticmethod
    def compute_product_availability(
        prod: dict[str, Any] | None,
        *,
        colour: str = "",
        size: str = "",
    ) -> dict[str, Any]:
        """
        Strictly separate three independent states for every abaya:
          1. Published / Storefront Visibility (`is_published` & not `is_archived`)
          2. Variant-Specific Inventory Availability (`colour × Gulf size` verified `variant_stock`)
          3. Purchase Eligibility (`purchasable` ONLY when verified variant stock > 0)

        Finished abaya inventory is strictly variant-specific (`colour × Gulf size`):
          - An abaya is NEVER treated as available merely because aggregate `stock_quantity > 0`
            when verified per-variant stock rows are absent.
          - Legacy products with aggregate stock but no mapped verified variants are flagged
            (`stock_unverified = True`, `in_stock = False`, `purchasable = False`) for admin
            verification rather than inventing variant quantities.
        """
        if not prod:
            return {
                "is_published": False,
                "is_archived": True,
                "stock_unverified": False,
                "tracks_variants": True,
                "product_stock": 0,
                "in_stock": False,
                "variant_matched": False,
                "variant_missing_record": True,
                "variant_index": None,
                "variant_stock_qty": 0,
                "variant_in_stock": False,
                "purchasable": False,
                "status_label": "Unavailable",
            }
        is_archived = bool(prod.get("is_archived", False))
        is_published = (not is_archived) and bool(prod.get("is_published", True))
        raw_qty = prod.get("stock_quantity")
        legacy_aggregate_qty = 0 if raw_qty is None else max(0, int(raw_qty))

        variants = prod.get("variant_stock")
        has_variant_list = isinstance(variants, list) and len(variants) > 0
        verified_variants: list[tuple[int, dict[str, Any]]] = []
        if has_variant_list:
            for idx_v, v_row in enumerate(variants):
                if (
                    isinstance(v_row, dict)
                    and str(v_row.get("colour") or "").strip()
                    and str(v_row.get("size") or "").strip()
                    and v_row.get("stock_quantity") is not None
                    and not v_row.get("stock_unverified")
                ):
                    verified_variants.append((idx_v, v_row))

        has_verified_variants = len(verified_variants) > 0
        tracks_variants = True
        if has_verified_variants:
            known_v_qtys = [max(0, int(v.get("stock_quantity", 0))) for _, v in verified_variants]
            product_stock = sum(known_v_qtys)
            stock_unverified = False
            product_in_stock = any(q > 0 for q in known_v_qtys)
        else:
            # Strict variant mode: never fall back to general aggregate stock
            product_stock = 0
            stock_unverified = bool(
                legacy_aggregate_qty > 0
                or raw_qty is None
                or prod.get("stock_needs_review", False)
                or has_variant_list
            )
            product_in_stock = False

        variant_matched = False
        variant_missing_record = not has_verified_variants
        variant_index: int | None = None
        variant_stock_qty = 0
        variant_in_stock = False

        req_col = str(colour or "").strip().lower()
        req_size = str(size or "").strip().lower()
        if req_size.startswith("gulf "):
            req_size = req_size[len("gulf "):].strip()
        if req_size.startswith("size "):
            req_size = req_size[len("size "):].strip()
        is_custom_size = req_size.startswith("custom")

        if has_verified_variants and (req_col or req_size):
            if is_custom_size:
                # Ready-to-wear abayas strictly use verified Gulf size variants (no custom-size fallback)
                variant_matched = False
                variant_missing_record = True
                variant_stock_qty = 0
                variant_in_stock = False
            else:
                _COLOUR_SYNONYM_GROUPS = (
                    {"black", "midnight black", "obsidian", "jet black"},
                    {"beige", "sand beige", "warm taupe", "taupe", "cream beige"},
                    {"brown", "espresso brown", "mocha", "chocolate", "chocolate brown"},
                    {"grey", "gray", "cool grey", "stone grey", "slate grey", "charcoal"},
                    {"pink", "dusty rose", "blush", "rose"},
                    {"purple", "deep plum", "plum"},
                    {"burgundy", "burgundy wine", "wine", "maroon"},
                    {"blue", "slate navy", "navy", "midnight blue"},
                    {"green", "olive sage", "olive", "sage", "emerald"},
                    {"white", "ivory cream", "ivory", "off white"},
                )
                colour_aliases = {req_col} if req_col else set()
                for grp in _COLOUR_SYNONYM_GROUPS:
                    if req_col in grp:
                        colour_aliases.update(grp)
                for c_obj in prod.get("available_colours") or []:
                    if not isinstance(c_obj, dict):
                        continue
                    c_code = str(c_obj.get("code") or "").strip().lower()
                    c_en = str((c_obj.get("label") or {}).get("en") or "").strip().lower()
                    if req_col and (req_col in (c_code, c_en) or c_code in colour_aliases or c_en in colour_aliases):
                        if c_code:
                            colour_aliases.add(c_code)
                        if c_en:
                            colour_aliases.add(c_en)

                for idx_v, v_row in verified_variants:
                    v_col = str(v_row.get("colour") or "").strip().lower()
                    v_sz = str(v_row.get("size") or "").strip().lower()
                    if v_sz.startswith("gulf "):
                        v_sz = v_sz[5:].strip()
                    if v_sz.startswith("size "):
                        v_sz = v_sz[5:].strip()
                    col_match = (not req_col) or (v_col in colour_aliases)
                    sz_match = (not req_size) or (v_sz == req_size)
                    if col_match and sz_match:
                        variant_matched = True
                        variant_missing_record = False
                        variant_index = idx_v
                        variant_stock_qty = max(0, int(v_row.get("stock_quantity", 0)))
                        variant_in_stock = variant_stock_qty > 0
                        break

                if not variant_matched:
                    variant_missing_record = True
                    variant_stock_qty = 0
                    variant_in_stock = False
        elif has_verified_variants:
            variant_stock_qty = product_stock
            variant_in_stock = product_in_stock
            variant_missing_record = False

        if req_col or req_size:
            purchasable = is_published and has_verified_variants and variant_matched and variant_in_stock
        else:
            purchasable = is_published and has_verified_variants and product_in_stock

        if not is_published:
            status_label = "Unpublished"
        elif not purchasable:
            status_label = "SOLD OUT"
        else:
            status_label = "In Stock"

        return {
            "is_published": is_published,
            "is_archived": is_archived,
            "stock_unverified": stock_unverified,
            "tracks_variants": tracks_variants,
            "has_verified_variants": has_verified_variants,
            "legacy_aggregate_stock": legacy_aggregate_qty if not has_verified_variants else product_stock,
            "product_stock": product_stock,
            "in_stock": product_in_stock,
            "variant_matched": variant_matched,
            "variant_missing_record": variant_missing_record,
            "variant_index": variant_index,
            "variant_stock_qty": variant_stock_qty,
            "variant_in_stock": variant_in_stock,
            "purchasable": purchasable,
            "status_label": status_label,
        }

    @staticmethod
    def compute_product_stock_summary(prod: dict[str, Any] | None) -> dict[str, Any]:
        """
        Single authoritative finished-abaya stock summary shared by Inventory Listing,
        Inventory KPI Summary, Atelier Dashboard, Edit Form, Collection/Category Details,
        Storefront Availability, and Cart Validation.

        Total stock ALWAYS equals the exact sum of verified colour × Gulf size variant quantities
        (0 when verified variant rows are absent — never displaying stale legacy top-level counts).
        """
        avail = CatalogRepository.compute_product_availability(prod)
        raw_variants = (
            prod.get("variant_stock")
            if isinstance(prod, dict) and isinstance(prod.get("variant_stock"), list)
            else []
        )
        valid_variants = [
            v
            for v in raw_variants
            if isinstance(v, dict)
            and str(v.get("colour") or "").strip()
            and str(v.get("size") or "").strip()
        ]
        verified_variants: list[dict[str, Any]] = []
        low_variant_count = 0
        out_variant_count = 0
        variant_thresholds: set[int] = set()

        for v in valid_variants:
            raw_v_qty = v.get("stock_quantity")
            v_unverified = (raw_v_qty is None) or bool(v.get("stock_unverified", False))
            raw_v_thresh = v.get("low_stock_threshold")
            v_thresh = (
                LOW_STOCK_DEFAULT_THRESHOLD
                if raw_v_thresh in (None, "")
                else max(0, int(raw_v_thresh))
            )
            variant_thresholds.add(v_thresh)
            if v_unverified:
                out_variant_count += 1
                continue
            v_qty = max(0, int(raw_v_qty or 0))
            verified_variants.append(v)
            if v_qty <= 0:
                out_variant_count += 1
            elif v_thresh > 0 and v_qty <= v_thresh:
                low_variant_count += 1

        if len(variant_thresholds) == 1:
            only_t = next(iter(variant_thresholds))
            threshold_summary = f"≤ {only_t} / variant"
        elif len(variant_thresholds) > 1:
            threshold_summary = f"≤ {min(variant_thresholds)}–{max(variant_thresholds)} / variant"
        else:
            fallback_t = LOW_STOCK_DEFAULT_THRESHOLD
            if isinstance(prod, dict) and prod.get("low_stock_threshold") not in (None, ""):
                try:
                    fallback_t = max(0, int(prod.get("low_stock_threshold")))
                except (TypeError, ValueError):
                    fallback_t = LOW_STOCK_DEFAULT_THRESHOLD
            threshold_summary = f"≤ {fallback_t} / variant"

        stock_quantity = int(avail["product_stock"])
        stock_unverified = bool(avail["stock_unverified"])
        has_verified_variants = bool(avail["has_verified_variants"])

        if stock_unverified:
            stock_status = "unverified"
        elif not avail["in_stock"] or stock_quantity <= 0:
            stock_status = "out_of_stock"
        elif low_variant_count > 0:
            stock_status = "low_stock"
        else:
            stock_status = "in_stock"

        return {
            "stock_quantity": stock_quantity,
            "stock_unverified": stock_unverified,
            "has_verified_variants": has_verified_variants,
            "variant_count": len(valid_variants),
            "verified_variant_count": len(verified_variants),
            "low_stock_variant_count": low_variant_count,
            "out_of_stock_variant_count": out_variant_count,
            "variant_threshold_summary": threshold_summary,
            "stock_status": stock_status,
            "in_stock": bool(avail["in_stock"]),
            "purchasable": bool(avail["purchasable"]),
            "is_published": bool(avail["is_published"]),
            "status_label": str(avail["status_label"]),
        }

    @staticmethod
    def connect_existing_storefront_catalogue(db: Any = None, *, only_if_empty: bool = False) -> dict[str, Any]:
        """
        Non-destructively connect existing storefront catalogue abayas to MongoDB `products`
        (and their existing collections/categories) ONLY when those product records are missing:
          - NEVER resets, overwrites, duplicates, or replaces existing MongoDB product IDs,
            names, descriptions, prices, images, variants, or stock quantities.
          - When registering an existing storefront abaya that has no real MongoDB stock record yet,
            does NOT invent a stock quantity: stores `stock_quantity: None`, `stock_needs_review: True`,
            and associates its existing colour × size variants as unverified slots flagged for admin review.
          - Keeps every connected abaya published (`is_published: True`) so storefront visibility is preserved.
        """
        database = db if db is not None else get_db()
        existing_count = database.products.count_documents({"is_archived": {"$ne": True}})
        if only_if_empty and existing_count > 0:
            return {
                "connected_count": 0,
                "already_present_count": existing_count,
                "already_existing_count": existing_count,
                "total_products": existing_count,
                "skipped_because_non_empty": True,
            }

        # Load canonical existing storefront catalogue definitions from scripts/seed_abaya_store.py
        # Load the canonical existing storefront catalogue definitions directly from pure-data
        # storefront_catalogue_defs (zero seed execution, zero django.setup, zero invented stock).
        from .storefront_catalogue_defs import (
            EXISTING_STOREFRONT_CATEGORIES,
            EXISTING_STOREFRONT_COLLECTIONS,
            get_existing_storefront_products,
        )

        raw_collections = EXISTING_STOREFRONT_COLLECTIONS
        raw_categories = EXISTING_STOREFRONT_CATEGORIES
        raw_products = get_existing_storefront_products()
        now = datetime.now(timezone.utc)

        # Ensure existing collections & categories exist via $setOnInsert only (never overwrite existing)
        col_ids_by_slug: dict[str, ObjectId] = {}
        for c in raw_collections:
            existing_c = database.collections.find_one({"slug": c["slug"]})
            if existing_c:
                col_ids_by_slug[c["slug"]] = existing_c["_id"]
            else:
                doc = {**c, "created_at": now, "updated_at": now}
                res = database.collections.insert_one(doc)
                col_ids_by_slug[c["slug"]] = res.inserted_id

        cat_ids_by_slug: dict[str, ObjectId] = {}
        for cat in raw_categories:
            existing_cat = database.categories.find_one({"slug": cat["slug"]})
            if existing_cat:
                cat_ids_by_slug[cat["slug"]] = existing_cat["_id"]
            else:
                doc = {**cat, "created_at": now, "updated_at": now}
                res = database.categories.insert_one(doc)
                cat_ids_by_slug[cat["slug"]] = res.inserted_id

        connected = 0
        already_present = 0
        for p in raw_products:
            slug = str(p.get("slug") or "").strip()
            if not slug:
                continue
            existing_prod = database.products.find_one({"slug": slug}, {"_id": 1})
            if existing_prod:
                already_present += 1
                continue

            col_oid = col_ids_by_slug.get(p.get("collection_slug", ""))
            cat_oid = cat_ids_by_slug.get(p.get("category_slug", ""))
            avail_colours = p.get("available_colours") or []
            avail_sizes = p.get("available_sizes") or ["52", "54", "56", "58"]

            # Associate existing colour & size variants cleanly WITHOUT inventing stock quantities
            variant_slots: list[dict[str, Any]] = []
            for c_obj in avail_colours:
                c_label = (
                    str((c_obj.get("label") or {}).get("en") or c_obj.get("code") or "").strip()
                    if isinstance(c_obj, dict)
                    else str(c_obj).strip()
                )
                if not c_label:
                    continue
                for sz in avail_sizes:
                    sz_str = str(sz).strip()
                    if not sz_str:
                        continue
                    variant_slots.append(
                        {
                            "colour": c_label,
                            "size": sz_str,
                            "stock_quantity": None,
                            "stock_unverified": True,
                            "low_stock_threshold": LOW_STOCK_DEFAULT_THRESHOLD,
                        }
                    )

            review_reasons = [
                "Stock quantity unverified — please set actual finished stock in Atelier Admin"
            ]
            if not cat_oid:
                review_reasons.append("Missing valid category assignment")
            if not col_oid:
                review_reasons.append("Missing valid collection assignment")

            product_doc = {
                "slug": slug,
                "name": copy.deepcopy(p["name"]),
                "description": copy.deepcopy(p["description"]),
                "collection_id": col_oid,
                "category_id": cat_oid,
                "category_labels": list(p.get("category_labels") or []),
                "price_bhd": round_bhd(p["price_bhd"]),
                "stock_quantity": None,
                "stock_needs_review": True,
                "variant_stock": variant_slots,
                "low_stock_threshold": LOW_STOCK_DEFAULT_THRESHOLD,
                "is_published": True,
                "is_available": False,
                "is_archived": False,
                "is_best_seller": bool(p.get("is_best_seller", False)),
                "is_new_arrival": bool(p.get("is_new_arrival", False)),
                "is_customisable": bool(p.get("is_customisable", False)),
                "customisation_config": {
                    "allow_standard_sizes": True,
                    "allow_custom_measurements": True,
                    "allow_shila": True,
                    "allow_buttons": True,
                    "allow_notes": True,
                },
                "needs_admin_review": True,
                "review_reasons": review_reasons,
                "style": p.get("style", "Open Abaya"),
                "sleeve_type": p.get("sleeve_type", "Regular Sleeves"),
                "material": p.get("material", "Crepe"),
                "badge": p.get("badge", ""),
                "fabric_summary": copy.deepcopy(p.get("fabric_summary") or {"en": "", "ar": ""}),
                "available_sizes": list(avail_sizes),
                "available_colours": copy.deepcopy(avail_colours),
                "images": list(p.get("images") or []),
                "views": copy.deepcopy(p.get("views") or {}),
                "sales_count": 0,
                "created_at": now,
                "updated_at": now,
            }
            try:
                database.products.update_one(
                    {"slug": slug},
                    {"$setOnInsert": product_doc},
                    upsert=True,
                )
                connected += 1
            except DuplicateKeyError:
                already_present += 1

        total = database.products.count_documents({"is_archived": {"$ne": True}})
        return {
            "connected_count": connected,
            "already_present_count": already_present,
            "already_existing_count": already_present,
            "total_products": int(total),
            "skipped_because_non_empty": False,
        }

    @staticmethod
    def get_catalogue_audit_report(db: Any = None) -> dict[str, Any]:
        """
        Inspect all non-archived products in MongoDB and report exact category, collection,
        variant, and stock verification completeness without mutating or inventing any data.
        """
        database = db if db is not None else get_db()
        cols_by_id = {c["_id"]: c for c in database.collections.find({})}
        cats_by_id = {c["_id"]: c for c in database.categories.find({})}
        products = list(database.products.find({"is_archived": {"$ne": True}}))
        products.sort(key=lambda p: CatalogRepository._product_name_en(p).lower())

        assigned_cat = 0
        assigned_col = 0
        unverified_stock_count = 0
        incomplete: list[dict[str, Any]] = []
        needs_review: list[dict[str, Any]] = []

        for p in products:
            col = cols_by_id.get(p.get("collection_id"))
            cat = cats_by_id.get(p.get("category_id"))
            has_cat = cat is not None
            has_col = col is not None
            if has_cat:
                assigned_cat += 1
            if has_col:
                assigned_col += 1

            stock_summary = CatalogRepository.compute_product_stock_summary(p)
            stock_unverified = stock_summary["stock_unverified"]
            if stock_unverified:
                unverified_stock_count += 1

            reasons: list[str] = [str(r) for r in (p.get("review_reasons") or []) if str(r).strip()]
            if not has_cat and "Missing valid category assignment" not in reasons:
                reasons.append("Missing valid category assignment")
            if not has_col and "Missing valid collection assignment" not in reasons:
                reasons.append("Missing valid collection assignment")
            if stock_unverified and not any("stock quantity" in r.lower() for r in reasons):
                reasons.append("Stock quantity unverified — please set actual finished stock in Atelier Admin")

            row = {
                "slug": p.get("slug", ""),
                "name": CatalogRepository._product_name_en(p),
                "category_name": cat["name"]["en"] if cat else "",
                "collection_name": col["name"]["en"] if col else "",
                "has_category": has_cat,
                "has_collection": has_col,
                "is_published": bool(p.get("is_published", True)),
                "is_available": stock_summary["purchasable"],
                "stock_quantity": None if stock_unverified else stock_summary["stock_quantity"],
                "stock_unverified": stock_unverified,
                "variant_count": stock_summary["variant_count"],
                "reasons": reasons,
            }
            if not has_cat or not has_col:
                incomplete.append(row)
            if p.get("needs_admin_review") or not has_cat or not has_col or stock_unverified:
                needs_review.append(row)

        total_count = len(products)
        flagged_count = len(needs_review)
        complete_count = max(0, total_count - flagged_count)
        return {
            "total_products": total_count,
            "complete_count": complete_count,
            "flagged_count": flagged_count,
            "unverified_stock_count": unverified_stock_count,
            "assigned_to_category_count": assigned_cat,
            "assigned_to_collection_count": assigned_col,
            "incomplete_count": len(incomplete),
            "needs_review_count": flagged_count,
            "incomplete_assignments": incomplete,
            "needs_review_products": needs_review,
        }

    @staticmethod
    def audit_and_flag_catalogue(db: Any = None) -> dict[str, Any]:
        """
        Non-destructively verify every existing abaya's category, collection, visibility,
        variant links, and stock verification status:
          - If `products` is completely empty, connects unregistered storefront abayas
            with unverified stock (`stock_quantity: None`, flagged for admin review)
            without inventing any stock quantities.
          - For existing MongoDB products: NEVER duplicates, deletes, replaces IDs, or
            alters names/descriptions/prices/images/variants/existing stock values.
          - Preserves `is_published: True` when absent (never auto-hides 0-stock items).
          - Flags missing/unknown stock or missing category/collection for admin review.
        """
        database = db if db is not None else get_db()
        if database.products.count_documents({"is_archived": {"$ne": True}}) == 0:
            CatalogRepository.connect_existing_storefront_catalogue(db=database, only_if_empty=True)

        cols = list(database.collections.find({}))
        cats = list(database.categories.find({}))
        cols_by_id = {c["_id"]: c for c in cols}
        cats_by_id = {c["_id"]: c for c in cats}
        cols_by_key: dict[str, dict[str, Any]] = {}
        for c in cols:
            cols_by_key[str(c.get("slug") or "").lower()] = c
            en_name = str(c.get("name", {}).get("en") or "").strip().lower()
            if en_name:
                cols_by_key[en_name] = c
                cols_by_key[en_name.replace(" collection", "").strip()] = c

        now = datetime.now(timezone.utc)
        for prod in database.products.find({"is_archived": {"$ne": True}}):
            col_oid = prod.get("collection_id")
            cat_oid = prod.get("category_id")
            updates: dict[str, Any] = {}

            # Ensure explicit `is_published` exists (default True so existing products stay visible)
            if "is_published" not in prod:
                updates["is_published"] = True

            # Only backfill collection_id when category_labels unambiguously names an existing collection
            if col_oid not in cols_by_id:
                matched_col = None
                for lbl in prod.get("category_labels") or []:
                    key = str(lbl or "").strip().lower()
                    if key in cols_by_key:
                        matched_col = cols_by_key[key]
                        break
                    slug_key = make_slug(key)
                    if slug_key in cols_by_key:
                        matched_col = cols_by_key[slug_key]
                        break
                if matched_col is not None:
                    col_oid = matched_col["_id"]
                    updates["collection_id"] = col_oid

            stock_summary = CatalogRepository.compute_product_stock_summary(prod)
            stock_unverified = stock_summary["stock_unverified"]
            if stock_unverified and not prod.get("stock_needs_review"):
                updates["stock_needs_review"] = True

            reasons: list[str] = []
            if cat_oid not in cats_by_id:
                reasons.append("Missing valid category assignment")
            if col_oid not in cols_by_id:
                reasons.append("Missing valid collection assignment")
            if stock_unverified:
                reasons.append("Stock quantity unverified — please set actual finished stock in Atelier Admin")

            desired_flag = bool(reasons)
            if (
                updates
                or bool(prod.get("needs_admin_review", False)) != desired_flag
                or list(prod.get("review_reasons") or []) != reasons
            ):
                updates["needs_admin_review"] = desired_flag
                updates["review_reasons"] = reasons
                updates["updated_at"] = now
                database.products.update_one({"_id": prod["_id"]}, {"$set": updates})

        return CatalogRepository.get_catalogue_audit_report(db=database)

    @staticmethod
    def log_inventory_change(
        *,
        product_id: ObjectId,
        product_slug: str,
        product_name: str,
        previous_stock: int,
        new_stock: int,
        reason: str,
        actor: str = "System",
        order_number: str = "",
        movement_type: str = "",
        actor_id: str = "",
        notes: str = "",
        submission_token: str = "",
        inventory_type: str = "finished_abaya",
        variant_colour: str = "",
        variant_size: str = "",
        db: Any = None,
    ) -> dict[str, Any]:
        """Record an auditable, deduplicated inventory stock change in `abaya_store.inventory_logs`."""
        database = db if db is not None else get_db()
        clean_token = str(submission_token or "").strip()[:80]
        if clean_token:
            existing_log = database.inventory_logs.find_one({"submission_token": clean_token})
            if existing_log:
                return existing_log

        prev_int = int(previous_stock)
        new_int = int(new_stock)
        delta = new_int - prev_int
        clean_order = str(order_number or "").strip()
        resolved_type = str(movement_type or "").strip()
        if not resolved_type:
            if clean_order and delta < 0:
                resolved_type = "order_deduction"
            elif clean_order and delta > 0:
                resolved_type = "order_restoration"
            elif delta > 0:
                resolved_type = "manual_increase"
            elif delta < 0:
                resolved_type = "manual_decrease"
            else:
                resolved_type = "adjustment"

        log_doc: dict[str, Any] = {
            "product_id": product_id,
            "product_slug": product_slug,
            "product_name": product_name,
            "inventory_type": str(inventory_type or "finished_abaya").strip() or "finished_abaya",
            "movement_type": resolved_type,
            "previous_stock": prev_int,
            "new_stock": new_int,
            "delta": delta,
            "quantity_changed": abs(delta),
            "reason": str(reason or "").strip()[:160],
            "notes": str(notes or "").strip()[:500],
            "actor": str(actor or "System").strip()[:120],
            "actor_id": str(actor_id or "").strip()[:64],
            "order_number": clean_order,
            "created_at": datetime.now(timezone.utc),
        }
        if variant_colour:
            log_doc["variant_colour"] = str(variant_colour).strip()
        if variant_size:
            log_doc["variant_size"] = str(variant_size).strip()
        if clean_token:
            log_doc["submission_token"] = clean_token

        try:
            res = database.inventory_logs.insert_one(log_doc)
            log_doc["_id"] = res.inserted_id
        except DuplicateKeyError:
            if clean_token:
                existing_log = database.inventory_logs.find_one({"submission_token": clean_token})
                if existing_log:
                    return existing_log
            raise
        return log_doc

    @staticmethod
    def list_inventory_logs(product_id: ObjectId | None = None, limit: int = 30) -> list[dict[str, Any]]:
        db = get_db()
        query: dict[str, Any] = {"product_id": product_id} if product_id else {}
        return list(db.inventory_logs.find(query).sort("created_at", DESCENDING).limit(limit))

    # ------------------------------------------------------------------
    # Storefront & Admin Product Queries + CRUD
    # ------------------------------------------------------------------
    @staticmethod
    def _clean_flag_aligned_badge(raw_badge: Any, *, is_best_seller: bool, is_new_arrival: bool) -> str:
        """Preserve custom badges while clearing stale 'New' / 'Best Seller' text when the corresponding flag is unchecked."""
        badge = str(raw_badge or "").strip()
        low = badge.lower()
        if not is_new_arrival and low in ("new", "new arrival", "new arrivals"):
            return ""
        if not is_best_seller and low in ("best seller", "best sellers", "bestseller", "bestsellers"):
            return ""
        return badge

    @staticmethod
    def query_products(
        *,
        collection_slug: str | None = None,
        category_slug: str | None = None,
        colour: str | None = None,
        min_price: float | None = None,
        max_price: float | None = None,
        search_query: str | None = None,
        only_available: bool = False,
        in_stock_only: bool = False,
        best_sellers_only: bool = False,
        new_arrivals_only: bool = False,
        sort_by: str = "newest",
    ) -> list[dict[str, Any]]:
        """
        Query storefront products. Out-of-stock abayas ALWAYS remain visible on the storefront
        as long as `is_published != False` and `is_archived != True`.
        Pass `in_stock_only=True` only when explicitly filtering for in-stock items.

        IT7405 Task 3 (READ): Powers live storefront collection, category, price-range ($gte/$lte),
        colour, and search ($or regex) queries via `db.products.find(query).sort(sort_spec)`.
        """
        db = get_db()
        query: dict[str, Any] = {
            "is_archived": {"$ne": True},
            "is_published": {"$ne": False},
        }
        if best_sellers_only:
            query["is_best_seller"] = True
        if new_arrivals_only:
            query["is_new_arrival"] = True

        if collection_slug:
            col = db.collections.find_one({"slug": collection_slug})
            if not col:
                return []
            query["collection_id"] = col["_id"]

        if category_slug:
            cat = db.categories.find_one({"slug": category_slug})
            if not cat:
                return []
            query["category_id"] = cat["_id"]

        if colour:
            query["available_colours.code"] = colour

        if min_price is not None or max_price is not None:
            price_filter: dict[str, float] = {}
            if min_price is not None:
                price_filter["$gte"] = float(min_price)
            if max_price is not None:
                price_filter["$lte"] = float(max_price)
            query["price_bhd"] = price_filter

        if search_query and search_query.strip():
            escaped = re.escape(search_query.strip())
            query["$or"] = [
                {"name.en": {"$regex": escaped, "$options": "i"}},
                {"name.ar": {"$regex": escaped, "$options": "i"}},
                {"description.en": {"$regex": escaped, "$options": "i"}},
                {"material": {"$regex": escaped, "$options": "i"}},
                {"style": {"$regex": escaped, "$options": "i"}},
            ]

        sort_spec = [("sales_count", DESCENDING), ("created_at", DESCENDING)]
        if sort_by == "price_asc":
            sort_spec = [("price_bhd", ASCENDING)]
        elif sort_by == "price_desc":
            sort_spec = [("price_bhd", DESCENDING)]
        elif sort_by in ("best_sellers", "best_selling"):
            sort_spec = [("is_best_seller", DESCENDING), ("sales_count", DESCENDING), ("updated_at", DESCENDING)]
        elif sort_by == "newest":
            sort_spec = [("is_new_arrival", DESCENDING), ("created_at", DESCENDING), ("updated_at", DESCENDING)]

        docs = list(db.products.find(query).sort(sort_spec))
        if in_stock_only:
            docs = [p for p in docs if CatalogRepository.compute_product_availability(p)["in_stock"]]
        return docs

    @staticmethod
    def list_best_sellers(*, limit: int | None = None) -> list[dict[str, Any]]:
        """Return published, non-archived abayas explicitly marked `is_best_seller: True`."""
        db = get_db()
        query: dict[str, Any] = {
            "is_archived": {"$ne": True},
            "is_published": {"$ne": False},
            "is_best_seller": True,
        }
        inactive_cols = [c["_id"] for c in db.collections.find({"is_active": False}, {"_id": 1})]
        if inactive_cols:
            query["collection_id"] = {"$nin": inactive_cols}
        cursor = db.products.find(query).sort(
            [("updated_at", DESCENDING), ("sales_count", DESCENDING), ("created_at", DESCENDING)]
        )
        if limit is not None and limit > 0:
            cursor = cursor.limit(int(limit))
        return list(cursor)

    @staticmethod
    def list_new_arrivals(*, limit: int | None = None) -> list[dict[str, Any]]:
        """Return published, non-archived abayas explicitly marked `is_new_arrival: True`."""
        db = get_db()
        query: dict[str, Any] = {
            "is_archived": {"$ne": True},
            "is_published": {"$ne": False},
            "is_new_arrival": True,
        }
        inactive_cols = [c["_id"] for c in db.collections.find({"is_active": False}, {"_id": 1})]
        if inactive_cols:
            query["collection_id"] = {"$nin": inactive_cols}
        cursor = db.products.find(query).sort(
            [("updated_at", DESCENDING), ("created_at", DESCENDING)]
        )
        if limit is not None and limit > 0:
            cursor = cursor.limit(int(limit))
        return list(cursor)

    @staticmethod
    def filter_catalogue(
        *,
        categories: list[str] | None = None,
        collections: list[str] | None = None,
        styles: list[str] | None = None,
        sleeves: list[str] | None = None,
        colours: list[str] | None = None,
        materials: list[str] | None = None,
        custom_filters: dict[str, list[str]] | None = None,
        min_price: float | None = None,
        max_price: float | None = None,
        availability: list[str] | None = None,
        search_query: str | None = None,
        sort_by: str = "recommended",
        best_sellers_only: bool = False,
        new_arrivals_only: bool = False,
    ) -> list[dict[str, Any]]:
        db = get_db()
        # Out-of-stock published abayas MUST stay visible on the storefront;
        # only explicitly archived or unpublished (`is_published: False`) abayas are hidden.
        query: dict[str, Any] = {
            "is_archived": {"$ne": True},
            "is_published": {"$ne": False},
        }
        if best_sellers_only:
            query["is_best_seller"] = True
        if new_arrivals_only:
            query["is_new_arrival"] = True

        # Hide products belonging to inactive collections from public browsing
        inactive_cols = [c["_id"] for c in db.collections.find({"is_active": False}, {"_id": 1})]
        if inactive_cols:
            query["collection_id"] = {"$nin": inactive_cols}

        if collections:
            expanded_tokens: list[str] = []
            for c in collections:
                raw_c = str(c or "").strip()
                if not raw_c:
                    continue
                expanded_tokens.append(raw_c)
                s_c = make_slug(raw_c)
                if s_c:
                    expanded_tokens.append(s_c)
                    if s_c.endswith("-collection"):
                        expanded_tokens.append(s_c[: -len("-collection")])
                    else:
                        expanded_tokens.append(f"{s_c}-collection")
            col_regexes = [re.compile(f"^{re.escape(t)}", re.IGNORECASE) for t in set(expanded_tokens) if t]
            col_slugs = list({make_slug(t) for t in expanded_tokens if t})
            col_docs = list(
                db.collections.find(
                    {
                        "is_active": {"$ne": False},
                        "$or": [
                            {"name.en": {"$in": col_regexes}},
                            {"slug": {"$in": col_slugs}},
                        ],
                    }
                )
            )
            col_ids = [c["_id"] for c in col_docs]
            if col_ids:
                query["$and"] = query.get("$and", []) + [{"collection_id": {"$in": col_ids}}]
            else:
                return []

        if categories:
            # Match product category (slug/name) and keep legacy fallback if a collection label was passed
            regex_cats = [re.compile(f"^{re.escape(c.strip())}", re.IGNORECASE) for c in categories if str(c).strip()]
            slug_candidates = [make_slug(c) for c in categories if str(c).strip()]
            cat_docs = list(
                db.categories.find(
                    {
                        "$or": [
                            {"name.en": {"$in": regex_cats}},
                            {"slug": {"$in": slug_candidates}},
                        ]
                    }
                )
            )
            cat_ids = [c["_id"] for c in cat_docs]
            or_filters: list[dict[str, Any]] = []
            if cat_ids:
                or_filters.append({"category_id": {"$in": cat_ids}})
            # Backward-compatible fallback when a legacy link passes a collection name in ?category=
            if not cat_ids:
                col_docs = list(
                    db.collections.find(
                        {
                            "is_active": {"$ne": False},
                            "$or": [
                                {"name.en": {"$in": regex_cats}},
                                {"slug": {"$in": slug_candidates}},
                            ],
                        }
                    )
                )
                col_ids = [c["_id"] for c in col_docs]
                if col_ids:
                    or_filters.append({"collection_id": {"$in": col_ids}})
                or_filters.append({"category_labels": {"$in": categories}})
            if or_filters:
                query["$and"] = query.get("$and", []) + [{"$or": or_filters}]
            else:
                return []

        # Synchronize attribute, colour, and custom filter groups with ShopFiltersRepository
        # so explicit abaya assignments and auto product-field matching behave identically in Admin & Storefront.
        from .shop_filters_repository import ShopFiltersRepository

        slug_constrained_groups: list[tuple[str, list[str]]] = []
        if styles:
            slug_constrained_groups.append(("style", list(styles)))
        if sleeves:
            slug_constrained_groups.append(("sleeve", list(sleeves)))
        if colours:
            slug_constrained_groups.append(("colour", list(colours)))
        if materials:
            slug_constrained_groups.append(("material", list(materials)))
        for custom_key, custom_vals in (custom_filters or {}).items():
            if custom_vals:
                slug_constrained_groups.append((str(custom_key), list(custom_vals)))

        for grp_key, selected_vals in slug_constrained_groups:
            matched_slugs = ShopFiltersRepository.get_matching_product_slugs_for_filter(
                grp_key, selected_vals, db=db
            )
            if matched_slugs is not None:
                if not matched_slugs:
                    return []
                query["$and"] = query.get("$and", []) + [{"slug": {"$in": sorted(matched_slugs)}}]
                continue

            # Fallback direct product-field match only if filter group config is unavailable
            if grp_key == "style":
                style_regexes = [re.compile(f"^{re.escape(s.strip())}$", re.IGNORECASE) for s in selected_vals if str(s).strip()]
                if style_regexes:
                    query["$and"] = query.get("$and", []) + [{"style": {"$in": style_regexes}}]
            elif grp_key == "sleeve":
                sleeve_regexes = [re.compile(f"^{re.escape(s.strip())}$", re.IGNORECASE) for s in selected_vals if str(s).strip()]
                if sleeve_regexes:
                    query["$and"] = query.get("$and", []) + [{"sleeve_type": {"$in": sleeve_regexes}}]
            elif grp_key == "colour":
                colour_regexes = [re.compile(f"^{re.escape(c.strip())}$", re.IGNORECASE) for c in selected_vals if str(c).strip()]
                colour_codes = [make_slug(c) for c in selected_vals if str(c).strip()]
                query["$and"] = query.get("$and", []) + [
                    {
                        "$or": [
                            {"available_colours.label.en": {"$in": colour_regexes}},
                            {"available_colours.code": {"$in": colour_codes}},
                            {"available_colours.code": {"$in": [str(c).strip().lower() for c in selected_vals if str(c).strip()]}},
                        ]
                    }
                ]
            elif grp_key == "material":
                mat_regexes = [re.compile(f"^{re.escape(m.strip())}$", re.IGNORECASE) for m in selected_vals if str(m).strip()]
                if mat_regexes:
                    query["$and"] = query.get("$and", []) + [{"material": {"$in": mat_regexes}}]
            else:
                return []

        if min_price is not None or max_price is not None:
            price_filter: dict[str, float] = {}
            if min_price is not None:
                price_filter["$gte"] = float(min_price)
            if max_price is not None:
                price_filter["$lte"] = float(max_price)
            query["price_bhd"] = price_filter

        if search_query and search_query.strip():
            escaped = re.escape(search_query.strip())
            query["$and"] = query.get("$and", []) + [
                {
                    "$or": [
                        {"name.en": {"$regex": escaped, "$options": "i"}},
                        {"name.ar": {"$regex": escaped, "$options": "i"}},
                        {"description.en": {"$regex": escaped, "$options": "i"}},
                        {"fabric_summary.en": {"$regex": escaped, "$options": "i"}},
                        {"material": {"$regex": escaped, "$options": "i"}},
                        {"style": {"$regex": escaped, "$options": "i"}},
                    ]
                }
            ]

        sort_spec = [("is_best_seller", DESCENDING), ("sales_count", DESCENDING), ("created_at", DESCENDING)]
        if sort_by == "price_asc":
            sort_spec = [("price_bhd", ASCENDING)]
        elif sort_by == "price_desc":
            sort_spec = [("price_bhd", DESCENDING)]
        elif sort_by == "newest":
            sort_spec = [("is_new_arrival", DESCENDING), ("created_at", DESCENDING), ("updated_at", DESCENDING)]
        elif sort_by == "best_selling":
            sort_spec = [("is_best_seller", DESCENDING), ("sales_count", DESCENDING), ("updated_at", DESCENDING)]

        results = list(db.products.find(query).sort(sort_spec))
        if availability and len(availability) == 1:
            want_in_stock = availability[0] == "in_stock"
            results = [
                p for p in results
                if bool(CatalogRepository.compute_product_availability(p)["in_stock"]) == want_in_stock
            ]
        return results

    @staticmethod
    def list_admin_inventory(
        *,
        search: str = "",
        collection_slug: str = "",
        category_slug: str = "",
        stock_filter: str = "all",
        review_only: bool = False,
        include_archived: bool = False,
    ) -> list[dict[str, Any]]:
        """Admin inventory listing with search, collection/category filter, review filter, and stock state filter."""
        db = get_db()
        query: dict[str, Any] = {}
        if not include_archived:
            query["is_archived"] = {"$ne": True}

        if collection_slug:
            if collection_slug == "__unassigned__":
                query["collection_id"] = None
            else:
                col = db.collections.find_one({"slug": collection_slug})
                if col:
                    query["collection_id"] = col["_id"]

        if category_slug:
            if category_slug == "__unassigned__":
                query["category_id"] = None
            else:
                cat = db.categories.find_one({"slug": category_slug})
                if cat:
                    query["category_id"] = cat["_id"]

        if search.strip():
            escaped = re.escape(search.strip())
            search_or = [
                {"name.en": {"$regex": escaped, "$options": "i"}},
                {"name.ar": {"$regex": escaped, "$options": "i"}},
                {"slug": {"$regex": escaped, "$options": "i"}},
                {"material": {"$regex": escaped, "$options": "i"}},
                {"style": {"$regex": escaped, "$options": "i"}},
            ]
            if "$or" in query:
                query = {"$and": [query, {"$or": search_or}]}
            else:
                query["$or"] = search_or

        cols_by_id = {c["_id"]: c for c in db.collections.find({})}
        cats_by_id = {c["_id"]: c for c in db.categories.find({})}
        products = list(db.products.find(query).sort([("name.en", ASCENDING)]))
        result: list[dict[str, Any]] = []
        for prod in products:
            col = cols_by_id.get(prod.get("collection_id"))
            cat = cats_by_id.get(prod.get("category_id"))
            prod["collection_name"] = col["name"]["en"] if col else "Unassigned"
            prod["collection_slug"] = col["slug"] if col else ""
            prod["category_name"] = cat["name"]["en"] if cat else "Unassigned"
            prod["category_slug"] = cat["slug"] if cat else ""

            # Authoritative variant-level stock computation (identical to Dashboard, Edit Form & Storefront)
            summary = CatalogRepository.compute_product_stock_summary(prod)
            prod["is_published"] = summary["is_published"]
            prod["stock_quantity"] = summary["stock_quantity"]
            prod["stock_unverified"] = summary["stock_unverified"]
            prod["stock_quantity_display"] = (
                "Unverified" if summary["stock_unverified"] else str(summary["stock_quantity"])
            )
            prod["variant_count"] = summary["variant_count"]
            prod["low_stock_variant_count"] = summary["low_stock_variant_count"]
            prod["out_of_stock_variant_count"] = summary["out_of_stock_variant_count"]
            prod["variant_threshold_summary"] = summary["variant_threshold_summary"]
            prod["stock_status"] = summary["stock_status"]
            prod["purchasable"] = summary["purchasable"]

            if stock_filter == "out_of_stock" and prod["stock_status"] not in ("out_of_stock", "unverified"):
                continue
            elif stock_filter == "low_stock" and prod["stock_status"] != "low_stock":
                continue
            elif stock_filter == "in_stock" and prod["stock_status"] not in ("in_stock", "low_stock"):
                continue
            elif stock_filter == "unverified" and not prod["stock_unverified"]:
                continue

            missing_any = (col is None) or (cat is None) or summary["stock_unverified"]
            prod["needs_admin_review"] = bool(prod.get("needs_admin_review", False)) or missing_any
            if review_only and not prod["needs_admin_review"]:
                continue
            result.append(prod)

        result.sort(
            key=lambda p: (
                int(p.get("stock_quantity") or 0),
                CatalogRepository._product_name_en(p).lower(),
            )
        )
        return result

    @staticmethod
    def get_product_by_slug(slug: str) -> dict[str, Any] | None:
        return get_db().products.find_one({"slug": slug})

    @staticmethod
    def get_product_by_id(product_id: str | ObjectId) -> dict[str, Any] | None:
        oid = parse_object_id(product_id)
        if not oid:
            return None
        return get_db().products.find_one({"_id": oid})

    @staticmethod
    def resolve_product(
        *,
        product_id: str | ObjectId | None = None,
        slug: str | None = None,
        name: str | None = None,
        db: Any = None,
    ) -> dict[str, Any] | None:
        """
        Resolve a MongoDB product document cleanly whether referenced by ObjectId,
        canonical MongoDB slug (e.g. 'noir'), storefront asset key (e.g. 'noor-abaya'),
        or exact English product name (e.g. 'Noir').
        """
        db = db if db is not None else get_db()
        oid = parse_object_id(product_id)
        if oid:
            doc = db.products.find_one({"_id": oid})
            if doc:
                return doc

        clean_slug = str(slug or "").strip().lower()
        if clean_slug:
            doc = db.products.find_one({"slug": clean_slug})
            if doc:
                return doc
            # Match storefront legacy asset IDs (e.g. 'noor-abaya' -> '/assets/rtw/products/noor-abaya_...')
            asset_prefix = f"/assets/rtw/products/{re.escape(clean_slug)}_"
            doc = db.products.find_one({"images": {"$regex": f"^{asset_prefix}", "$options": "i"}})
            if doc:
                return doc

        clean_name = str(name or "").strip()
        if clean_name:
            name_slug = make_slug(clean_name)
            doc = db.products.find_one({"slug": name_slug})
            if doc:
                return doc
            doc = db.products.find_one(
                {"name.en": {"$regex": f"^{re.escape(clean_name)}$", "$options": "i"}}
            )
            if doc:
                return doc
        return None

    @staticmethod
    def _normalize_variant_stock(
        raw_variants: Any,
        default_threshold: int = LOW_STOCK_DEFAULT_THRESHOLD,
    ) -> list[dict[str, Any]]:
        if not isinstance(raw_variants, list):
            return []
        cleaned: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for row in raw_variants:
            if not isinstance(row, dict):
                continue
            colour = " ".join(str(row.get("colour") or "").strip().split())
            size = str(row.get("size") or "").strip()
            if size.lower().startswith("gulf "):
                size = size[5:].strip()
            if size.lower().startswith("size "):
                size = size[5:].strip()
            if not colour or not size:
                continue
            # Ignore unverified placeholder rows that have no confirmed integer stock
            raw_qty = row.get("stock_quantity") if "stock_quantity" in row else row.get("quantity")
            if row.get("stock_unverified") and raw_qty is None:
                continue
            key = (colour.lower(), size.lower())
            if key in seen:
                continue
            seen.add(key)
            qty = max(0, int(raw_qty or 0))
            raw_thresh = row.get("low_stock_threshold")
            if raw_thresh is None or raw_thresh == "":
                thresh = max(0, int(default_threshold))
            else:
                thresh = max(0, int(raw_thresh))
            cleaned.append(
                {
                    "colour": colour,
                    "size": size,
                    "stock_quantity": qty,
                    "stock_unverified": False,
                    "low_stock_threshold": thresh,
                }
            )
        return cleaned

    @staticmethod
    def normalize_colour_views(raw_colour_views: Any) -> dict[str, dict[str, str]]:
        """
        Normalize per-colour Front/Side/Back image mapping for MongoDB `products.colour_views`.
        Keys are canonical lowercase slugs (e.g. 'purple', 'midnight-black').
        Values are dicts containing only valid angle keys ('front', 'side', 'back') with safe
        image paths/URLs or explicit empty-string removal markers ('').
        """
        if not isinstance(raw_colour_views, dict):
            return {}
        safe_prefixes = ("/assets/", "/media/", "/static/", "https://", "http://")
        cleaned: dict[str, dict[str, str]] = {}
        for raw_key, raw_angles in raw_colour_views.items():
            if not isinstance(raw_angles, dict):
                continue
            key = make_slug(str(raw_key or "").strip())
            if not key or key == "item":
                key = str(raw_key or "").strip().lower()
            if not key:
                continue
            angle_map: dict[str, str] = {}
            for angle in ("front", "side", "back"):
                if angle not in raw_angles:
                    continue
                raw_val = raw_angles.get(angle)
                if raw_val is None:
                    continue
                val = str(raw_val).strip()
                if val == "":
                    # Explicit empty string indicates admin removed a colour-specific image
                    angle_map[angle] = ""
                elif any(val.lower().startswith(p) for p in safe_prefixes):
                    angle_map[angle] = val
            if angle_map:
                cleaned[key] = angle_map
        return cleaned

    @staticmethod
    def create_product(data: dict[str, Any]) -> dict[str, Any]:
        """
        IT7405 Task 3 (CREATE): Called by Atelier Admin (`/atelier-admin/inventory/new/`) to insert
        a new abaya document into `products` via `insert_one()`. Demonstrates referenced 1:N links
        (`collection_id`, `category_id` ObjectIds) alongside embedded arrays (`variant_stock`,
        `available_colours`) and embedded subdocuments (`name`, `views`, `colour_views`).
        """
        db = get_db()
        slug = make_slug(data.get("slug") or data["name_en"])
        if db.products.find_one({"slug": slug}):
            raise ValueError(f"A product with slug '{slug}' already exists.")

        col_oid = parse_object_id(data.get("collection_id"))
        cat_oid = parse_object_id(data.get("category_id"))
        col_doc = db.collections.find_one({"_id": col_oid}) if col_oid else None
        cat_doc = db.categories.find_one({"_id": cat_oid}) if cat_oid else None

        requested_published = bool(
            data["is_published"] if "is_published" in data else data.get("is_available", True)
        )
        if requested_published and not cat_doc:
            raise ValueError("Every published abaya must be assigned to a valid category.")

        raw_default_thresh = data.get("low_stock_threshold")
        default_thresh = (
            LOW_STOCK_DEFAULT_THRESHOLD
            if raw_default_thresh in (None, "")
            else max(0, int(raw_default_thresh))
        )
        variant_stock = CatalogRepository._normalize_variant_stock(data.get("variant_stock"), default_thresh)
        # Strictly compute total finished abaya stock from verified colour × Gulf size variants only
        stock_qty = sum(int(v["stock_quantity"]) for v in variant_stock) if variant_stock else 0
        stock_needs_review = len(variant_stock) == 0

        is_published = requested_published
        is_available = is_published and stock_qty > 0 and not stock_needs_review
        now = datetime.now(timezone.utc)

        cat_labels: list[str] = []
        if col_doc and col_doc.get("name", {}).get("en"):
            cat_labels.append(col_doc["name"]["en"].replace(" Collection", "").strip())
        if cat_doc and cat_doc.get("name", {}).get("en"):
            cat_en = cat_doc["name"]["en"].strip()
            if cat_en and cat_en not in cat_labels:
                cat_labels.append(cat_en)

        raw_views = data.get("views") if isinstance(data.get("views"), dict) else {}
        images = [img for img in data.get("images", []) if img]
        if not images and raw_views:
            images = [
                str(raw_views.get(k) or "").strip()
                for k in ("front", "side", "back")
                if str(raw_views.get(k) or "").strip()
            ]
        review_reasons: list[str] = []
        if not cat_doc:
            review_reasons.append("Missing valid category assignment")
        if not col_doc:
            review_reasons.append("Missing valid collection assignment")

        raw_cust_cfg = data.get("customisation_config") if isinstance(data.get("customisation_config"), dict) else {}
        customisation_config = {
            "allow_standard_sizes": bool(raw_cust_cfg.get("allow_standard_sizes", True)),
            "allow_custom_measurements": False,
            "allow_shila": bool(raw_cust_cfg.get("allow_shila", True)),
            "allow_buttons": bool(raw_cust_cfg.get("allow_buttons", True)),
            "allow_notes": False,
        }

        raw_colour_views = CatalogRepository.normalize_colour_views(data.get("colour_views"))

        doc = {
            "slug": slug,
            "name": {"en": data["name_en"].strip(), "ar": (data.get("name_ar") or data["name_en"]).strip()},
            "description": {
                "en": data.get("description_en", "").strip(),
                "ar": data.get("description_ar", "").strip(),
            },
            "collection_id": col_oid if col_doc else None,
            "category_id": cat_oid if cat_doc else None,
            "category_labels": cat_labels,
            "price_bhd": round_bhd(data["price_bhd"]),
            "original_price_bhd": (
                round_bhd(data["original_price_bhd"])
                if data.get("original_price_bhd") not in (None, "", 0, "0")
                and float(data["original_price_bhd"]) > float(data["price_bhd"])
                else None
            ),
            "stock_quantity": stock_qty,
            "stock_needs_review": stock_needs_review,
            "variant_stock": variant_stock,
            "low_stock_threshold": default_thresh,
            "is_published": is_published,
            "is_available": is_available,
            "is_archived": False,
            "is_best_seller": bool(data.get("is_best_seller", False)),
            "is_new_arrival": bool(data.get("is_new_arrival", False)),
            "is_customisable": bool(data.get("is_customisable", False)),
            "customisation_config": customisation_config,
            "needs_admin_review": bool(review_reasons),
            "review_reasons": review_reasons,
            "style": data.get("style", "Open Abaya").strip(),
            "sleeve_type": data.get("sleeve_type", "Regular Sleeves").strip(),
            "material": data.get("material", "Crepe").strip(),
            "badge": CatalogRepository._clean_flag_aligned_badge(
                data.get("badge", ""),
                is_best_seller=bool(data.get("is_best_seller", False)),
                is_new_arrival=bool(data.get("is_new_arrival", False)),
            ),
            "fabric_summary": {
                "en": f"{data.get('material', 'Crepe').strip()} · {data.get('style', 'Open Abaya').strip()}",
                "ar": data.get("fabric_summary_ar", "").strip(),
            },
            "available_sizes": data.get("available_sizes") or ["52", "54", "56", "58", "60"],
            "available_colours": data.get("available_colours") or [
                {"code": "black", "label": {"en": "Black"}, "hex": "#1E1D1C"}
            ],
            "images": images,
            "views": data.get("views") or {
                "front": images[0] if len(images) > 0 else "",
                "side": images[1] if len(images) > 1 else (images[0] if images else ""),
                "back": images[2] if len(images) > 2 else (images[0] if images else ""),
            },
            "sales_count": 0,
            "created_at": now,
            "updated_at": now,
        }
        if raw_colour_views:
            doc["colour_views"] = raw_colour_views
        res = db.products.insert_one(doc)
        doc["_id"] = res.inserted_id
        return doc

    @staticmethod
    def _summarize_variant_stock_diff(
        previous_variants: Any,
        new_variants: list[dict[str, Any]],
    ) -> str:
        """Build a concise audit summary of Colour × Gulf Size variant stock changes."""
        def _to_map(raw_rows: Any) -> dict[tuple[str, str], tuple[str, str, int]]:
            mapping: dict[tuple[str, str], tuple[str, str, int]] = {}
            if not isinstance(raw_rows, list):
                return mapping
            for row in raw_rows:
                if not isinstance(row, dict):
                    continue
                col = " ".join(str(row.get("colour") or "").strip().split())
                sz = str(row.get("size") or "").strip()
                if sz.lower().startswith("gulf "):
                    sz = sz[5:].strip()
                if sz.lower().startswith("size "):
                    sz = sz[5:].strip()
                if not col or not sz:
                    continue
                raw_q = row.get("stock_quantity")
                is_unv = (raw_q is None) or bool(row.get("stock_unverified", False))
                qty = 0 if is_unv else max(0, int(raw_q or 0))
                mapping[(col.lower(), sz.lower())] = (col, sz, qty)
            return mapping

        prev_map = _to_map(previous_variants)
        new_map = _to_map(new_variants)
        ordered_keys = list(new_map.keys()) + [k for k in prev_map.keys() if k not in new_map]
        changes: list[str] = []
        for k in ordered_keys:
            p_entry = prev_map.get(k)
            n_entry = new_map.get(k)
            prev_q = p_entry[2] if p_entry else 0
            new_q = n_entry[2] if n_entry else 0
            if prev_q == new_q:
                continue
            col_lbl = (n_entry or p_entry)[0]  # type: ignore[index]
            sz_lbl = (n_entry or p_entry)[1]  # type: ignore[index]
            diff = new_q - prev_q
            sign = "+" if diff > 0 else ""
            changes.append(f"{col_lbl} · Size {sz_lbl}: {prev_q} → {new_q} ({sign}{diff})")
        if len(changes) > 6:
            return " | ".join(changes[:6]) + f" (+{len(changes) - 6} more variants)"
        return " | ".join(changes)

    @staticmethod
    def update_product(
        current_slug: str,
        data: dict[str, Any],
        *,
        actor: str = "Atelier Admin",
        actor_id: str = "",
        reason: str = "",
        notes: str = "",
        submission_token: str = "",
    ) -> dict[str, Any]:
        """
        IT7405 Task 3 (UPDATE + AUDIT LOG INSERT): Called by Atelier Admin Edit Abaya
        (`/atelier-admin/inventory/<slug>/edit/`) to persist product details, pricing,
        colour-specific images, and variant stock via `db.products.update_one(...)`,
        and records an immutable movement entry in `db.inventory_logs` whenever the
        finished-abaya stock balance changes.
        """
        db = get_db()
        existing = db.products.find_one({"slug": current_slug})
        if not existing:
            raise ValueError("Product not found.")

        clean_token = str(submission_token or "").strip()[:80]
        if clean_token:
            existing_log = db.inventory_logs.find_one({"submission_token": clean_token})
            if existing_log:
                return existing

        prev_summary = CatalogRepository.compute_product_stock_summary(existing)
        previous_stock = int(prev_summary.get("stock_quantity") or 0)

        new_slug = make_slug(data.get("slug") or current_slug)
        if new_slug != current_slug and db.products.find_one({"slug": new_slug}):
            raise ValueError(f"Another product already uses slug '{new_slug}'.")

        if "collection_id" in data:
            col_oid = parse_object_id(data.get("collection_id"))
        else:
            col_oid = existing.get("collection_id")
        if "category_id" in data:
            cat_oid = parse_object_id(data.get("category_id"))
        else:
            cat_oid = existing.get("category_id")

        col_doc = db.collections.find_one({"_id": col_oid}) if col_oid else None
        cat_doc = db.categories.find_one({"_id": cat_oid}) if cat_oid else None

        if "is_published" in data:
            requested_published = bool(data.get("is_published"))
        elif "is_available" in data:
            requested_published = bool(data.get("is_available"))
        else:
            requested_published = bool(existing.get("is_published", True))
        if requested_published and not cat_doc:
            raise ValueError("Every published abaya must be assigned to a valid category.")

        raw_default_thresh = data.get("low_stock_threshold")
        default_thresh = (
            LOW_STOCK_DEFAULT_THRESHOLD
            if raw_default_thresh in (None, "")
            else max(0, int(raw_default_thresh))
        )
        if "variant_stock" in data:
            variant_stock = CatalogRepository._normalize_variant_stock(data.get("variant_stock"), default_thresh)
        else:
            variant_stock = CatalogRepository._normalize_variant_stock(existing.get("variant_stock") or [], default_thresh)

        # Strictly derive total stock from verified colour × Gulf size variant rows only
        if variant_stock:
            stock_qty = sum(int(v.get("stock_quantity") or 0) for v in variant_stock)
            stock_needs_review = False
        else:
            stock_qty = 0
            stock_needs_review = True
        is_published = requested_published
        is_available = is_published and stock_qty > 0 and not stock_needs_review

        cat_labels: list[str] = []
        if col_doc and col_doc.get("name", {}).get("en"):
            cat_labels.append(col_doc["name"]["en"].replace(" Collection", "").strip())
        if cat_doc and cat_doc.get("name", {}).get("en"):
            cat_en = cat_doc["name"]["en"].strip()
            if cat_en and cat_en not in cat_labels:
                cat_labels.append(cat_en)

        images = [img for img in data.get("images", []) if img] or list(existing.get("images", []))
        views = data.get("views") or existing.get("views") or {}
        if images:
            views = {
                "front": views.get("front") or images[0],
                "side": views.get("side") or (images[1] if len(images) > 1 else images[0]),
                "back": views.get("back") or (images[2] if len(images) > 2 else images[0]),
            }

        review_reasons: list[str] = []
        if not cat_doc:
            review_reasons.append("Missing valid category assignment")
        if not col_doc:
            review_reasons.append("Missing valid collection assignment")

        raw_cust_cfg = (
            data.get("customisation_config")
            if isinstance(data.get("customisation_config"), dict)
            else existing.get("customisation_config") or {}
        )
        customisation_config = {
            "allow_standard_sizes": bool(raw_cust_cfg.get("allow_standard_sizes", True)),
            "allow_custom_measurements": False,
            "allow_shila": bool(raw_cust_cfg.get("allow_shila", True)),
            "allow_buttons": bool(raw_cust_cfg.get("allow_buttons", True)),
            "allow_notes": False,
        }

        raw_orig_price = data.get("original_price_bhd", existing.get("original_price_bhd"))
        clean_orig_price = (
            round_bhd(raw_orig_price)
            if raw_orig_price not in (None, "", 0, "0") and float(raw_orig_price) > float(data["price_bhd"])
            else None
        )

        existing_desc_ar = str((existing.get("description") or {}).get("ar") or "").strip()
        provided_desc_ar = str(data.get("description_ar") or "").strip()
        updates = {
            "slug": new_slug,
            "name": {
                "en": data["name_en"].strip(),
                "ar": (data.get("name_ar") or existing.get("name", {}).get("ar") or data["name_en"]).strip(),
            },
            "description": {
                "en": data.get("description_en", "").strip(),
                "ar": provided_desc_ar if provided_desc_ar else existing_desc_ar,
            },
            "collection_id": col_oid if col_doc else None,
            "category_id": cat_oid if cat_doc else None,
            "category_labels": cat_labels,
            "price_bhd": round_bhd(data["price_bhd"]),
            "original_price_bhd": clean_orig_price,
            "stock_quantity": stock_qty,
            "stock_needs_review": stock_needs_review,
            "variant_stock": variant_stock,
            "low_stock_threshold": default_thresh,
            "is_published": is_published,
            "is_available": is_available,
            "is_best_seller": bool(data.get("is_best_seller", False)),
            "is_new_arrival": bool(data.get("is_new_arrival", False)),
            "customisation_config": customisation_config,
            "needs_admin_review": bool(review_reasons),
            "review_reasons": review_reasons,
            "style": data.get("style", existing.get("style", "Open Abaya")).strip(),
            "sleeve_type": data.get("sleeve_type", existing.get("sleeve_type", "Regular Sleeves")).strip(),
            "material": data.get("material", existing.get("material", "Crepe")).strip(),
            "badge": CatalogRepository._clean_flag_aligned_badge(
                data.get("badge", ""),
                is_best_seller=bool(data.get("is_best_seller", False)),
                is_new_arrival=bool(data.get("is_new_arrival", False)),
            ),
            "fabric_summary": {
                "en": f"{data.get('material', 'Crepe').strip()} · {data.get('style', 'Open Abaya').strip()}",
                "ar": existing.get("fabric_summary", {}).get("ar", ""),
            },
            "available_sizes": data.get("available_sizes") or existing.get("available_sizes") or ["52", "54", "56", "58"],
            "available_colours": data.get("available_colours") or existing.get("available_colours") or [],
            "images": images,
            "views": views,
            "updated_at": datetime.now(timezone.utc),
        }
        if "colour_views" in data:
            normalized_cv = CatalogRepository.normalize_colour_views(data.get("colour_views"))
            if normalized_cv or "colour_views" in existing:
                updates["colour_views"] = normalized_cv
        db.products.update_one({"_id": existing["_id"]}, {"$set": updates})
        updated_doc = db.products.find_one({"_id": existing["_id"]}) or existing

        delta = int(stock_qty) - previous_stock
        if delta != 0:
            m_type = "manual_increase" if delta > 0 else "manual_decrease"
            clean_reason = str(reason or "").strip() or (
                "Manual Stock Increase" if delta > 0 else "Manual Stock Decrease"
            )
            variant_diff = CatalogRepository._summarize_variant_stock_diff(
                existing.get("variant_stock") or [],
                variant_stock,
            )
            note_parts = [p for p in (str(notes or "").strip(), variant_diff) if p]
            CatalogRepository.log_inventory_change(
                product_id=existing["_id"],
                product_slug=new_slug,
                product_name=updates["name"]["en"],
                previous_stock=previous_stock,
                new_stock=int(stock_qty),
                reason=clean_reason,
                actor=actor,
                movement_type=m_type,
                actor_id=actor_id,
                notes=" · ".join(note_parts),
                submission_token=clean_token,
                db=db,
            )
        return updated_doc

    @staticmethod
    def toggle_product_published(slug: str, is_published: bool | None = None) -> dict[str, Any] | None:
        """
        Explicitly publish or unpublish an abaya on the storefront without altering its stock.
        """
        db = get_db()
        prod = db.products.find_one({"slug": slug})
        if not prod:
            return None
        current = bool(prod.get("is_published", True))
        target = (not current) if is_published is None else bool(is_published)
        avail = CatalogRepository.compute_product_availability(prod)
        has_stock = bool(avail["in_stock"])
        return db.products.find_one_and_update(
            {"_id": prod["_id"]},
            {
                "$set": {
                    "is_published": target,
                    "is_available": target and has_stock,
                    "updated_at": datetime.now(timezone.utc),
                }
            },
            return_document=ReturnDocument.AFTER,
        )

    @staticmethod
    def update_product_stock(
        slug: str,
        new_stock: int,
        is_available: bool | None = None,
        *,
        variant_colour: str = "",
        variant_size: str = "",
        is_published: bool | None = None,
        actor: str = "Atelier Admin",
        actor_id: str = "",
        reason: str = "Admin variant stock update",
        submission_token: str = "",
    ) -> dict[str, Any] | None:
        """
        Update stock for a SPECIFIC colour × Gulf size variant of a finished abaya.
        Rejects aggregate product-level stock updates that do not specify both colour and size.
        Recomputes aggregate `stock_quantity` from verified variants without auto-unpublishing.

        IT7405 Task 3 (UPDATE + AUDIT INSERT): Updates an individual embedded colour × Gulf-size
        element in `products.variant_stock` via `update_one($set)` and appends an immutable log
        record to `inventory_logs` via `insert_one()`.
        """
        v_col = str(variant_colour or "").strip()
        v_sz = str(variant_size or "").strip()
        if v_sz.lower().startswith("gulf "):
            v_sz = v_sz[5:].strip()
        if not v_col or not v_sz:
            raise ValueError(
                "Finished abaya stock updates require both a specific colour and Gulf size variant. "
                "Please edit the abaya's Colour × Size variant table."
            )

        db = get_db()
        qty = max(0, int(new_stock))
        prod = db.products.find_one({"slug": slug})
        if not prod:
            return None

        clean_token = str(submission_token or "").strip()[:80]
        if clean_token and db.inventory_logs.find_one({"submission_token": clean_token}):
            return prod

        prev_avail = CatalogRepository.compute_product_availability(prod)
        prev_total = int(prev_avail["product_stock"])
        default_thresh = max(1, int(prod.get("low_stock_threshold", LOW_STOCK_DEFAULT_THRESHOLD) or LOW_STOCK_DEFAULT_THRESHOLD))

        raw_variants = prod.get("variant_stock") if isinstance(prod.get("variant_stock"), list) else []
        updated_variants: list[dict[str, Any]] = []
        matched = False
        for row in raw_variants:
            if not isinstance(row, dict):
                continue
            r_col = str(row.get("colour") or "").strip()
            r_sz = str(row.get("size") or "").strip()
            if not r_col or not r_sz:
                continue
            r_copy = dict(row)
            if r_col.lower() == v_col.lower() and r_sz.lower() == v_sz.lower():
                r_copy["stock_quantity"] = qty
                r_copy["stock_unverified"] = False
                matched = True
            elif r_copy.get("stock_quantity") is None or r_copy.get("stock_unverified"):
                r_copy["stock_quantity"] = 0
                r_copy["stock_unverified"] = False
            updated_variants.append(r_copy)

        if not matched:
            updated_variants.append(
                {
                    "colour": v_col,
                    "size": v_sz,
                    "stock_quantity": qty,
                    "stock_unverified": False,
                    "low_stock_threshold": default_thresh,
                }
            )

        new_total = sum(max(0, int(v.get("stock_quantity") or 0)) for v in updated_variants)
        resolved_published = bool(prod.get("is_published", True)) if is_published is None else bool(is_published)
        resolved_avail = resolved_published and (new_total > 0)
        if is_available is not None:
            resolved_avail = resolved_published and bool(is_available) and (new_total > 0)
        remaining_reasons = [
            r
            for r in (prod.get("review_reasons") or [])
            if "stock quantity" not in str(r).lower()
        ]
        set_doc: dict[str, Any] = {
            "variant_stock": updated_variants,
            "stock_quantity": new_total,
            "stock_needs_review": False,
            "is_published": resolved_published,
            "is_available": resolved_avail,
            "review_reasons": remaining_reasons,
            "needs_admin_review": bool(remaining_reasons),
            "updated_at": datetime.now(timezone.utc),
        }

        updated = db.products.find_one_and_update(
            {"_id": prod["_id"]},
            {"$set": set_doc},
            return_document=ReturnDocument.AFTER,
        )
        if updated and new_total != prev_total:
            m_type = "manual_increase" if new_total > prev_total else "manual_decrease"
            resolved_reason = (
                "Manual Stock Increase"
                if (reason == "Admin variant stock update" and new_total > prev_total)
                else ("Manual Stock Decrease" if reason == "Admin variant stock update" else reason)
            )
            CatalogRepository.log_inventory_change(
                product_id=prod["_id"],
                product_slug=prod["slug"],
                product_name=CatalogRepository._product_name_en(prod),
                previous_stock=prev_total,
                new_stock=new_total,
                reason=resolved_reason,
                actor=actor,
                movement_type=m_type,
                actor_id=actor_id,
                notes=f"{v_col} · Size {v_sz} → {qty} pcs",
                submission_token=clean_token,
                variant_colour=v_col,
                variant_size=v_sz,
                db=db,
            )
        return updated

    @staticmethod
    def safe_delete_product(slug: str) -> tuple[bool, str]:
        """
        Archive product if it appears in historical orders (preserving order history);
        hard-delete only if it has never been ordered.
        """
        db = get_db()
        prod = db.products.find_one({"slug": slug})
        if not prod:
            return False, "Product not found."

        ordered_count = db.orders.count_documents({"items.product_slug": slug})
        if ordered_count > 0:
            db.products.update_one(
                {"_id": prod["_id"]},
                {
                    "$set": {
                        "is_archived": True,
                        "is_available": False,
                        "updated_at": datetime.now(timezone.utc),
                    }
                },
            )
            return (
                True,
                f"'{prod['name']['en']}' was archived (not permanently erased) because it appears in "
                f"{ordered_count} historical order(s).",
            )

        db.products.delete_one({"_id": prod["_id"]})
        return True, f"Permanently deleted '{prod['name']['en']}' from inventory."

    @staticmethod
    def calculate_customised_price(product: dict[str, Any], selections: dict[str, str]) -> dict[str, Any]:
        """Validate customer customisation selections and compute authoritative BHD price."""
        if not product.get("is_customisable"):
            raise ValueError("This product does not support personalisation.")

        base_price = round_bhd(product["price_bhd"])
        options_config = product.get("customisation_options", {})
        resolved_specs: dict[str, Any] = {}
        extra_charge = 0.0

        selected_colour = selections.get("colour")
        valid_colours = {c["code"]: c for c in options_config.get("colours", [])}
        if valid_colours and selected_colour:
            if selected_colour not in valid_colours:
                raise ValueError("Invalid colour selection for this product.")
            c_obj = valid_colours[selected_colour]
            resolved_specs["colour"] = {"code": c_obj["code"], "label": c_obj["label"], "hex": c_obj["hex"]}
            extra_charge += float(c_obj.get("price_delta_bhd", 0.0))

        selected_fabric = selections.get("fabric")
        valid_fabrics = {f["code"]: f for f in options_config.get("fabrics", [])}
        if valid_fabrics and selected_fabric:
            if selected_fabric not in valid_fabrics:
                raise ValueError("Invalid fabric selection for this product.")
            f_obj = valid_fabrics[selected_fabric]
            resolved_specs["fabric"] = {"code": f_obj["code"], "label": f_obj["label"]}
            extra_charge += float(f_obj.get("price_delta_bhd", 0.0))

        selected_size = selections.get("size") or "54"
        valid_sizes = product.get("available_sizes", ["52", "54", "56", "58", "60"])
        if selected_size not in valid_sizes:
            raise ValueError("Invalid abaya size selected.")
        resolved_specs["size"] = selected_size

        final_price = round_bhd(base_price + extra_charge)
        return {
            "base_price_bhd": base_price,
            "customisation_charge_bhd": round_bhd(extra_charge),
            "unit_price_bhd": final_price,
            "specifications": resolved_specs,
        }


class CartRepository:
    """MongoDB persistence for shopping carts and wishlists (`abaya_store.carts`)."""

    @staticmethod
    def _build_filter(customer_id: ObjectId | None, session_key: str) -> dict[str, Any]:
        if customer_id:
            return {"customer_id": customer_id}
        return {"session_key": session_key, "customer_id": None}

    @staticmethod
    def get_cart_doc(customer_id: ObjectId | None, session_key: str) -> dict[str, Any]:
        db = get_db()
        if customer_id:
            doc = db.carts.find_one({"customer_id": customer_id})
            if doc:
                return doc
            return {"customer_id": customer_id, "session_key": "", "items": [], "wishlist_slugs": []}
        if session_key:
            doc = db.carts.find_one({"session_key": session_key, "customer_id": None})
            if doc:
                return doc
        return {"customer_id": None, "session_key": session_key, "items": [], "wishlist_slugs": []}

    @staticmethod
    def get_cart_items(customer_id: ObjectId | None, session_key: str) -> list[dict[str, Any]]:
        doc = CartRepository.get_cart_doc(customer_id, session_key)
        return list(doc.get("items") or [])

    @staticmethod
    def save_cart_items(customer_id: ObjectId | None, session_key: str, items: list[dict[str, Any]]) -> None:
        if not customer_id and not session_key:
            return
        db = get_db()
        now = datetime.now(timezone.utc)
        filt = CartRepository._build_filter(customer_id, session_key)
        stored_session_key = "" if customer_id else session_key
        db.carts.update_one(
            filt,
            {
                "$set": {
                    "customer_id": customer_id,
                    "session_key": stored_session_key,
                    "items": items,
                    "updated_at": now,
                },
                "$setOnInsert": {"wishlist_slugs": [], "created_at": now},
            },
            upsert=True,
        )

    @staticmethod
    def _dedupe_slugs(raw_slugs: Any) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw in raw_slugs or []:
            clean = str(raw or "").strip()
            if clean and clean not in seen:
                seen.add(clean)
                out.append(clean)
        return out

    @staticmethod
    def get_wishlist_slugs(customer_id: ObjectId | None, session_key: str) -> list[str]:
        doc = CartRepository.get_cart_doc(customer_id, session_key)
        return CartRepository._dedupe_slugs(doc.get("wishlist_slugs") or [])

    @staticmethod
    def save_wishlist_slugs(customer_id: ObjectId | None, session_key: str, slugs: list[str]) -> None:
        if not customer_id and not session_key:
            return
        db = get_db()
        now = datetime.now(timezone.utc)
        cleaned = CartRepository._dedupe_slugs(slugs)
        filt = CartRepository._build_filter(customer_id, session_key)
        stored_session_key = "" if customer_id else session_key
        db.carts.update_one(
            filt,
            {
                "$set": {
                    "customer_id": customer_id,
                    "session_key": stored_session_key,
                    "wishlist_slugs": cleaned,
                    "updated_at": now,
                },
                "$setOnInsert": {"items": [], "created_at": now},
            },
            upsert=True,
        )

    @staticmethod
    def _rtw_variant_key(item: dict[str, Any]) -> tuple[str, str, str, bool, str, str, str, str]:
        return (
            str(item.get("product_id") or item.get("slug") or "").strip().lower(),
            str(item.get("size") or "54").strip().lower(),
            str(item.get("colour") or "Original").strip().lower(),
            bool(item.get("include_shila", False)),
            str(item.get("shila_size") or "").strip().lower(),
            str(item.get("shila_colour") or "").strip().lower(),
            str(item.get("buttons") or "Full Buttons").strip().lower(),
            str(item.get("notes") or "").strip(),
        )

    @staticmethod
    def _bespoke_signature(item: dict[str, Any]) -> str:
        spec = item.get("studio_spec")
        if not isinstance(spec, dict):
            return ""
        try:
            import json as _json

            return _json.dumps(
                {
                    "cut": (spec.get("cut") or {}).get("id"),
                    "fabric": (spec.get("fabric") or {}).get("id"),
                    "colour": (spec.get("colour") or {}).get("id"),
                    "sleeve": (spec.get("sleeve") or {}).get("id"),
                    "buttons": (spec.get("buttons") or {}).get("id"),
                    "sizing": spec.get("sizing"),
                    "shila": spec.get("shila"),
                    "decorativeDetails": spec.get("decorativeDetails"),
                    "atelierNotes": spec.get("atelierNotes", ""),
                },
                sort_keys=True,
                default=str,
            )
        except Exception:
            return ""

    @staticmethod
    def _normalize_incoming_cart_item(raw_item: dict[str, Any]) -> dict[str, Any] | None:
        """Normalize a cart item (from MongoDB guest cart or frontend snapshot) without dropping data."""
        if not isinstance(raw_item, dict):
            return None
        item = dict(raw_item)
        try:
            qty = max(1, min(20, int(item.get("quantity") or 1)))
        except (TypeError, ValueError):
            qty = 1

        if item.get("studio_spec") and isinstance(item.get("studio_spec"), dict):
            spec = item["studio_spec"]
            unit_p = round_bhd(
                float(
                    item.get("unit_price_bhd")
                    or (spec.get("breakdown") or {}).get("totalBhd")
                    or 0.0
                )
            )
            qty = min(10, qty)
            return {
                "product_id": "bespoke-atelier",
                "slug": "bespoke-atelier",
                "name": str(item.get("name") or spec.get("baseProductName") or "LUNA Bespoke Abaya"),
                "image": str(item.get("image") or spec.get("previewImage") or ""),
                "size": OrderRepository.resolve_order_item_size(item) or "Custom",
                "colour": str(item.get("colour") or (spec.get("colour") or {}).get("label") or "Original"),
                "fabric": str(item.get("fabric") or (spec.get("fabric") or {}).get("label") or "Crepe"),
                "cut": str(item.get("cut") or (spec.get("cut") or {}).get("label") or "A-line"),
                "sleeves": str(item.get("sleeves") or (spec.get("sleeve") or {}).get("label") or "Regular"),
                "is_customised": True,
                "quantity": qty,
                "unit_price_bhd": unit_p,
                "line_total_bhd": round_bhd(unit_p * qty),
                "studio_spec": spec,
            }

        rtw_details = item.get("rtw_details") if isinstance(item.get("rtw_details"), dict) else None
        rtw_shila = (rtw_details.get("shila") if rtw_details else None) or {}
        rtw_buttons = (rtw_details.get("buttons") if rtw_details else None) or {}
        include_shila = bool(item.get("include_shila") or rtw_shila.get("included"))
        shila_size = str(
            item.get("shila_size")
            or rtw_shila.get("sizeId")
            or rtw_shila.get("sizeLabel")
            or ("2.0m" if include_shila else "")
        ).strip()
        shila_colour = str(
            item.get("shila_colour")
            or rtw_shila.get("colourId")
            or rtw_shila.get("colourLabel")
            or ""
        ).strip()
        buttons_val = str(item.get("buttons") or rtw_buttons.get("label") or "Full Buttons").strip()
        notes_val = str(item.get("notes") or (rtw_details or {}).get("notes") or "").strip()[:300]
        colour_val = str(item.get("colour") or (rtw_details or {}).get("colourLabel") or "Original").strip()
        size_val = str(item.get("size") or (rtw_details or {}).get("standardSize") or "54").strip()
        slug_val = str(item.get("slug") or item.get("product_slug") or "").strip()
        prod_id_val = str(item.get("product_id") or "").strip()
        name_val = str(item.get("name") or item.get("product_name") or slug_val or "LUNA Abaya").strip()

        # Resolve against MongoDB to refresh authoritative ID/slug/price WITHOUT silently dropping unavailable items
        prod = CatalogRepository.resolve_product(product_id=prod_id_val, slug=slug_val, name=name_val)
        shila_price_by_len = {"1.5m": 2.0, "1.75m": 2.0, "2m": 3.0, "2.0m": 3.0, "2.5m": 4.0}
        shila_extra = shila_price_by_len.get(shila_size.lower(), 3.0) if include_shila else 0.0
        if prod:
            prod_id_val = str(prod["_id"])
            slug_val = str(prod.get("slug") or slug_val)
            name_val = CatalogRepository._product_name_en(prod)
            unit_p = round_bhd(float(prod.get("price_bhd") or 0.0) + shila_extra)
            fallback_img = prod["images"][0] if prod.get("images") else ""
        else:
            unit_p = round_bhd(float(item.get("unit_price_bhd") or 0.0))
            fallback_img = ""

        normalized: dict[str, Any] = {
            "product_id": prod_id_val or slug_val,
            "slug": slug_val or prod_id_val,
            "name": name_val,
            "image": str(item.get("image") or (rtw_details or {}).get("previewImage") or fallback_img),
            "size": size_val,
            "colour": colour_val,
            "fabric": str(item.get("fabric") or (rtw_details or {}).get("fabricLabel") or (prod.get("material") if prod else "Crepe")),
            "cut": str(item.get("cut") or (rtw_details or {}).get("cutLabel") or (prod.get("style") if prod else "Open Abaya")),
            "sleeves": str(item.get("sleeves") or (prod.get("sleeve_type") if prod else "Regular Sleeves")),
            "include_shila": include_shila,
            "shila_size": shila_size if include_shila else "",
            "shila_colour": shila_colour if include_shila else "",
            "buttons": buttons_val,
            "notes": notes_val,
            "is_customised": bool(item.get("is_customised", False)),
            "quantity": qty,
            "unit_price_bhd": unit_p,
            "line_total_bhd": round_bhd(unit_p * qty),
        }
        if rtw_details:
            normalized["rtw_details"] = rtw_details
        return normalized

    @staticmethod
    def merge_cart_item_lists(
        base_items: list[dict[str, Any]],
        incoming_items: list[dict[str, Any]],
        *,
        replace_matching: bool = False,
    ) -> list[dict[str, Any]]:
        """
        Merge `incoming_items` into `base_items` cleanly:
          - NEVER silently drops out-of-stock, unverified, or bespoke items.
          - Prevents duplicate lines for identical RTW variants or identical bespoke specs.
          - Refreshes authoritative backend product IDs, slugs, and unit prices when available.
        """
        merged: list[dict[str, Any]] = []
        for raw in base_items or []:
            norm = CartRepository._normalize_incoming_cart_item(raw)
            if norm:
                merged.append(norm)

        for raw_in in incoming_items or []:
            g_item = CartRepository._normalize_incoming_cart_item(raw_in)
            if not g_item:
                continue
            g_qty = int(g_item.get("quantity") or 1)

            if g_item.get("studio_spec"):
                g_sig = CartRepository._bespoke_signature(g_item)
                matched_bespoke = next(
                    (
                        entry
                        for entry in merged
                        if entry.get("studio_spec") and g_sig and CartRepository._bespoke_signature(entry) == g_sig
                    ),
                    None,
                )
                if matched_bespoke is not None:
                    if not replace_matching:
                        new_qty = min(10, int(matched_bespoke.get("quantity") or 1) + g_qty)
                        matched_bespoke["quantity"] = new_qty
                        matched_bespoke["line_total_bhd"] = round_bhd(
                            float(matched_bespoke.get("unit_price_bhd") or 0) * new_qty
                        )
                else:
                    merged.append(g_item)
                continue

            g_key = CartRepository._rtw_variant_key(g_item)
            matched_rtw = next(
                (
                    entry
                    for entry in merged
                    if not entry.get("studio_spec") and CartRepository._rtw_variant_key(entry) == g_key
                ),
                None,
            )
            if matched_rtw is not None:
                if not replace_matching:
                    new_qty = min(20, int(matched_rtw.get("quantity") or 1) + g_qty)
                    matched_rtw["quantity"] = new_qty
                    matched_rtw["line_total_bhd"] = round_bhd(
                        float(matched_rtw.get("unit_price_bhd") or 0) * new_qty
                    )
            else:
                merged.append(g_item)

        return merged

    @staticmethod
    def merge_items_into_customer_cart(
        customer_id: ObjectId,
        incoming_items: list[dict[str, Any]],
        incoming_wishlist: list[str] | None = None,
        *,
        replace_matching: bool = False,
    ) -> list[dict[str, Any]]:
        """Merge a list of guest cart items (e.g. client-recovered snapshot) into an authenticated customer's MongoDB cart."""
        if not customer_id:
            return []
        db = get_db()
        cust_doc = db.carts.find_one({"customer_id": customer_id})
        existing_items = [dict(it) for it in ((cust_doc or {}).get("items") or []) if isinstance(it, dict)]
        merged_items = CartRepository.merge_cart_item_lists(
            existing_items,
            incoming_items or [],
            replace_matching=replace_matching,
        )
        if merged_items or existing_items:
            CartRepository.save_cart_items(customer_id, "", merged_items)
        if incoming_wishlist:
            clean_wl = [str(s).strip() for s in incoming_wishlist if str(s).strip()]
            merged_wishlist = list(
                dict.fromkeys(list((cust_doc or {}).get("wishlist_slugs") or []) + clean_wl)
            )
            if merged_wishlist:
                CartRepository.save_wishlist_slugs(customer_id, "", merged_wishlist)
        return merged_items

    @staticmethod
    def merge_guest_cart_into_customer(
        session_key: str,
        customer_id: ObjectId,
        *,
        extra_guest_items: list[dict[str, Any]] | None = None,
        extra_guest_wishlist: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Safely merge the guest session's MongoDB cart (plus any unsynced client-recovered guest items)
        into the authenticated customer's MongoDB cart WITHOUT ever silently deleting cart items:
          - Deduplicates matching RTW variants and matching bespoke specs cleanly.
          - Preserves product IDs, quantities, variants, Shila choices, bespoke specs, and authoritative prices.
          - Atomically removes the temporary guest MongoDB cart doc only AFTER saving the customer cart.
        """
        if not customer_id:
            return []
        db = get_db()
        guest_doc = (
            db.carts.find_one({"session_key": session_key, "customer_id": None})
            if session_key
            else None
        )
        guest_items = list((guest_doc or {}).get("items") or [])
        guest_wishlist = [str(s).strip() for s in ((guest_doc or {}).get("wishlist_slugs") or []) if str(s).strip()]

        # Combine MongoDB guest items with any extra client-recovered items (deduplicating against each other first)
        combined_guest_items = CartRepository.merge_cart_item_lists(
            guest_items,
            extra_guest_items or [],
            replace_matching=True,
        )
        combined_wishlist = list(
            dict.fromkeys(
                guest_wishlist + [str(s).strip() for s in (extra_guest_wishlist or []) if str(s).strip()]
            )
        )

        if not combined_guest_items and not combined_wishlist:
            if guest_doc:
                db.carts.delete_one({"_id": guest_doc["_id"]})
            return CartRepository.get_cart_items(customer_id, "")

        merged_items = CartRepository.merge_items_into_customer_cart(
            customer_id,
            combined_guest_items,
            combined_wishlist,
            replace_matching=False,
        )
        if guest_doc:
            db.carts.delete_one({"_id": guest_doc["_id"]})
        return merged_items

    @staticmethod
    def resolve_rtw_shila_colour(
        item: dict[str, Any],
        *,
        fallback_abaya_colour: str = "",
    ) -> tuple[str, str]:
        """
        Resolve `(shila_colour_mode, target_shila_colour)` deterministically for an RTW cart/order item:
          - `choose-own-colour` (and aliases `custom`, `choose`, `choose_own`):
            returns ONLY the explicitly chosen Shila colour ("" if missing or `"__match__"`).
            NEVER falls back to the abaya colour.
          - `match`:
            ALWAYS returns the abaya's colour (NEVER `"__match__"` and NEVER a stale custom Shila colour).
          - Empty/legacy mode:
            uses explicit `shila_colour` if present and not `"__match__"`, otherwise falls back to abaya colour.
        """
        rtw_details = item.get("rtw_details") if isinstance(item.get("rtw_details"), dict) else {}
        rtw_shila = (rtw_details.get("shila") if isinstance(rtw_details, dict) else None) or {}
        raw_mode = str(item.get("shila_colour_mode") or rtw_shila.get("colourMode") or "").strip().lower()
        explicit_shila = str(
            item.get("shila_colour")
            or rtw_shila.get("colourId")
            or rtw_shila.get("colourLabel")
            or ""
        ).strip()
        abaya_colour = str(
            fallback_abaya_colour
            or item.get("colour")
            or (rtw_details.get("colourName") if isinstance(rtw_details, dict) else "")
            or (rtw_details.get("colourLabel") if isinstance(rtw_details, dict) else "")
            or ""
        ).strip()

        if raw_mode in ("choose-own-colour", "custom", "choose", "choose_own"):
            return "choose-own-colour", ("" if explicit_shila == "__match__" else explicit_shila)
        if raw_mode == "match":
            return "match", abaya_colour
        if explicit_shila and explicit_shila != "__match__":
            return "choose-own-colour", explicit_shila
        return "match", abaya_colour

    @staticmethod
    def validate_cart_items(items: list[dict[str, Any]], db: Any = None) -> dict[str, Any]:
        """
        Validate every cart item against live MongoDB product visibility, product & variant stock,
        Shila inventory, and authoritative prices WITHOUT modifying or deleting any cart item.
        """
        from .inventory_repository import InventoryRepository

        database = db if db is not None else get_db()
        issues: list[dict[str, Any]] = []
        product_qty_totals: dict[str, int] = {}
        variant_qty_totals: dict[tuple[str, int], int] = {}
        resolved_cache: dict[int, tuple[dict[str, Any] | None, dict[str, Any]]] = {}

        for idx, item in enumerate(items or []):
            if not isinstance(item, dict):
                continue
            qty = max(1, int(item.get("quantity") or 1))
            if item.get("studio_spec"):
                spec = item.get("studio_spec") or {}
                shila_spec = spec.get("shila") or {}
                if shila_spec.get("included"):
                    shila_col = (
                        shila_spec.get("colourId")
                        or shila_spec.get("colourLabel")
                        or (spec.get("colour") or {}).get("id")
                        or (spec.get("colour") or {}).get("label")
                        or ""
                    )
                    shila_len = shila_spec.get("id") or shila_spec.get("label") or "2m"
                    shila_res = InventoryRepository.validate_shila_requirement(
                        colour_value=str(shila_col),
                        length_value=str(shila_len),
                        quantity=qty,
                        db=database,
                    )
                    if not shila_res.get("ok"):
                        issues.append(
                            {
                                "index": idx,
                                "slug": str(item.get("slug") or ""),
                                "name": str(item.get("name") or "Bespoke Abaya"),
                                "code": "shila_unavailable",
                                "message": shila_res.get("error") or "Selected Shila colour is currently unavailable.",
                                "available_stock": 0,
                            }
                        )
                continue

            prod = CatalogRepository.resolve_product(
                product_id=item.get("product_id"),
                slug=str(item.get("slug") or ""),
                name=str(item.get("name") or ""),
                db=database,
            )
            avail = CatalogRepository.compute_product_availability(
                prod,
                colour=str(item.get("colour") or ""),
                size=str(item.get("size") or ""),
            )
            resolved_cache[idx] = (prod, avail)
            if prod:
                pid = str(prod["_id"])
                product_qty_totals[pid] = product_qty_totals.get(pid, 0) + qty
                if avail["variant_matched"] and avail["variant_index"] is not None:
                    vkey = (pid, int(avail["variant_index"]))
                    variant_qty_totals[vkey] = variant_qty_totals.get(vkey, 0) + qty

        for idx, item in enumerate(items or []):
            if not isinstance(item, dict) or item.get("studio_spec"):
                continue
            qty = max(1, int(item.get("quantity") or 1))
            prod, avail = resolved_cache.get(idx, (None, CatalogRepository.compute_product_availability(None)))
            display_name = str(item.get("name") or (CatalogRepository._product_name_en(prod) if prod else "Selected abaya"))

            item_slug = str((prod.get("slug") if prod else None) or item.get("slug") or "")

            if not prod or avail["is_archived"] or not avail["is_published"]:
                issues.append(
                    {
                        "index": idx,
                        "slug": item_slug,
                        "name": display_name,
                        "code": "unpublished",
                        "message": f"'{display_name}' is no longer available for purchase.",
                        "available_stock": 0,
                    }
                )
                continue

            pid = str(prod["_id"])
            if not avail.get("has_verified_variants") or avail.get("variant_missing_record") or not avail["variant_matched"]:
                issues.append(
                    {
                        "index": idx,
                        "slug": item_slug,
                        "name": display_name,
                        "code": "variant_sold_out",
                        "message": f"'{display_name}' ({item.get('colour')}, Size {item.get('size')}) is currently SOLD OUT.",
                        "available_stock": 0,
                    }
                )
                continue

            if avail["variant_matched"] and avail["variant_index"] is not None:
                v_stock = int(avail["variant_stock_qty"])
                v_requested = variant_qty_totals.get((pid, int(avail["variant_index"])), qty)
                if not avail["variant_in_stock"] or v_stock <= 0:
                    issues.append(
                        {
                            "index": idx,
                            "slug": item_slug,
                            "name": display_name,
                            "code": "variant_sold_out",
                            "message": f"'{display_name}' ({item.get('colour')}, Size {item.get('size')}) is SOLD OUT.",
                            "available_stock": 0,
                        }
                    )
                    continue
                if v_requested > v_stock:
                    issues.append(
                        {
                            "index": idx,
                            "slug": item_slug,
                            "name": display_name,
                            "code": "insufficient_variant_stock",
                            "message": f"Only {v_stock} unit(s) of '{display_name}' ({item.get('colour')}, Size {item.get('size')}) remain in stock.",
                            "available_stock": v_stock,
                        }
                    )
                    continue

            p_stock = int(avail["product_stock"])
            p_requested = product_qty_totals.get(pid, qty)
            if not avail["in_stock"] or p_stock <= 0:
                issues.append(
                    {
                        "index": idx,
                        "slug": item_slug,
                        "name": display_name,
                        "code": "sold_out",
                        "message": f"'{display_name}' is currently SOLD OUT.",
                        "available_stock": 0,
                    }
                )
                continue
            if p_requested > p_stock:
                issues.append(
                    {
                        "index": idx,
                        "slug": item_slug,
                        "name": display_name,
                        "code": "insufficient_stock",
                        "message": f"Only {p_stock} unit(s) of '{display_name}' remain in stock (requested {p_requested}).",
                        "available_stock": p_stock,
                    }
                )
                continue

            # Validate Shila stock ONLY if included on RTW item, respecting Choose Your Own Shila Colour strictly
            rtw_details = item.get("rtw_details") if isinstance(item.get("rtw_details"), dict) else None
            rtw_shila = (rtw_details.get("shila") if rtw_details else None) or {}
            if bool(item.get("include_shila") or rtw_shila.get("included")):
                _shila_mode, shila_col = CartRepository.resolve_rtw_shila_colour(item)
                shila_len = item.get("shila_size") or rtw_shila.get("sizeId") or rtw_shila.get("sizeLabel") or "2.0m"
                if not shila_col:
                    issues.append(
                        {
                            "index": idx,
                            "slug": item_slug,
                            "name": display_name,
                            "code": "shila_unavailable",
                            "message": "Please select an available Shila colour or choose Without Shila.",
                            "available_stock": 0,
                        }
                    )
                    continue
                shila_res = InventoryRepository.validate_shila_requirement(
                    colour_value=str(shila_col),
                    length_value=str(shila_len),
                    quantity=qty,
                    db=database,
                )
                if not shila_res.get("ok"):
                    issues.append(
                        {
                            "index": idx,
                            "slug": item_slug,
                            "name": display_name,
                            "code": "shila_unavailable",
                            "message": shila_res.get("error") or "Selected Shila colour is currently unavailable.",
                            "available_stock": 0,
                        }
                    )

        return {
            "valid": len(issues) == 0,
            "issues": issues,
        }


class OrderRepository:
    """
    Server-authoritative order creation, atomic stock deduction, safe cancellation
    stock restoration, ownership checks, admin filters, and MongoDB aggregation analytics.
    """

    # Canonical 4-stage customer tracking timeline (Cancelled is a separate terminal state)
    TRACKING_STAGES: tuple[str, ...] = (
        "Order Placed",
        "Processing",
        "Out for Delivery",
        "Delivered",
    )

    # Canonical Atelier Admin order statuses shared with storefront tracking
    ALLOWED_STATUSES = [
        "Pending",
        "Confirmed / Processing",
        "Out for Delivery",
        "Delivered",
        "Cancelled",
    ]

    # Map current and legacy MongoDB status values onto the canonical Admin statuses
    ADMIN_STATUS_ALIASES: dict[str, tuple[str, ...]] = {
        "Pending": ("pending", "order placed", "awaiting payment"),
        "Confirmed / Processing": (
            "confirmed / processing",
            "confirmed",
            "processing",
            "atelier tailoring",
            "preparing for delivery",
            "in progress",
            "awaiting fulfilment",
            "awaiting fulfillment",
        ),
        "Out for Delivery": ("out for delivery", "shipped", "dispatched"),
        "Delivered": ("delivered", "completed"),
        "Cancelled": ("cancelled", "canceled", "refunded"),
    }

    # Map current and legacy status values onto the 4-stage customer tracking timeline
    # (Pending -> Order Placed; Confirmed / Processing -> Processing; Cancelled -> separate terminal state)
    STAGE_STATUS_ALIASES: dict[str, tuple[str, ...]] = {
        "Order Placed": ("pending", "order placed", "awaiting payment"),
        "Processing": (
            "confirmed / processing",
            "confirmed",
            "processing",
            "atelier tailoring",
            "preparing for delivery",
            "in progress",
            "awaiting fulfilment",
            "awaiting fulfillment",
        ),
        "Out for Delivery": ("out for delivery", "shipped", "dispatched"),
        "Delivered": ("delivered", "completed"),
        "Cancelled": ("cancelled", "canceled", "refunded"),
    }

    # Forward-only state machine for Atelier Admin status transitions
    VALID_ADMIN_TRANSITIONS: dict[str, tuple[str, ...]] = {
        "Pending": ("Confirmed / Processing", "Out for Delivery", "Delivered", "Cancelled"),
        "Confirmed / Processing": ("Out for Delivery", "Delivered", "Cancelled"),
        "Out for Delivery": ("Delivered", "Cancelled"),
        "Delivered": (),
        "Cancelled": (),
    }

    # Automatic system-generated audit descriptions recorded in status_history
    SYSTEM_STATUS_NOTES: dict[str, str] = {
        "Pending": "Order marked as Pending atelier confirmation.",
        "Confirmed / Processing": "Order confirmed by atelier and moved to processing.",
        "Out for Delivery": "Order dispatched and is out for delivery.",
        "Delivered": "Order delivered to customer.",
        "Cancelled": "Order cancelled.",
    }

    # Centralized status classification shared across Dashboard KPIs, Order Management, and analytics
    IN_PROGRESS_STATUS_KEYS: frozenset[str] = frozenset(
        {
            "order placed",
            "pending",
            "confirmed",
            "confirmed / processing",
            "processing",
            "atelier tailoring",
            "preparing for delivery",
            "out for delivery",
            "shipped",
            "dispatched",
            "in progress",
            "awaiting payment",
            "awaiting fulfilment",
            "awaiting fulfillment",
        }
    )
    EXCLUDED_TERMINAL_STATUS_KEYS: frozenset[str] = frozenset(
        {
            "delivered",
            "completed",
            "cancelled",
            "canceled",
            "refunded",
        }
    )
    CANCELLED_STATUS_KEYS: frozenset[str] = frozenset({"cancelled", "canceled", "refunded"})

    @staticmethod
    def normalize_status_key(status: Any) -> str:
        return " ".join(str(status or "").strip().lower().split())

    @classmethod
    def get_admin_status_label(cls, status: Any) -> str:
        """Map any current or historical status to its canonical Atelier Admin status."""
        key = cls.normalize_status_key(status)
        for admin_label, aliases in cls.ADMIN_STATUS_ALIASES.items():
            if key in aliases:
                return admin_label
        return "Pending"

    @classmethod
    def get_canonical_status_label(cls, status: Any) -> str:
        """Map any current or historical status to its Customer Tracking stage (or Cancelled)."""
        key = cls.normalize_status_key(status)
        for canonical, aliases in cls.STAGE_STATUS_ALIASES.items():
            if key in aliases:
                return canonical
        return "Order Placed"

    @classmethod
    def get_allowed_next_statuses(cls, current_status: Any) -> list[str]:
        """Return valid selectable Admin statuses (current status + allowed forward/terminal transitions)."""
        current_admin = cls.get_admin_status_label(current_status)
        next_opts = list(cls.VALID_ADMIN_TRANSITIONS.get(current_admin, ()))
        return [current_admin] + [st for st in next_opts if st != current_admin]

    @classmethod
    def get_tracking_stage_index(cls, status: Any) -> int:
        """Return 0..3 for the 4 active tracking stages, or -1 for Cancelled/Refunded."""
        canonical = cls.get_canonical_status_label(status)
        if canonical == "Cancelled":
            return -1
        try:
            return cls.TRACKING_STAGES.index(canonical)
        except ValueError:
            return 0

    @classmethod
    def is_in_progress_status(cls, status: Any) -> bool:
        key = cls.normalize_status_key(status)
        if not key or key in cls.EXCLUDED_TERMINAL_STATUS_KEYS:
            return False
        return key in cls.IN_PROGRESS_STATUS_KEYS

    @classmethod
    def is_cancelled_status(cls, status: Any) -> bool:
        return cls.normalize_status_key(status) in cls.CANCELLED_STATUS_KEYS

    @classmethod
    def is_terminal_excluded_status(cls, status: Any) -> bool:
        return cls.normalize_status_key(status) in cls.EXCLUDED_TERMINAL_STATUS_KEYS

    @staticmethod
    def _extract_spec_label(val: Any) -> str:
        """Safely extract a human-readable label from a dict, string, or scalar spec field."""
        if isinstance(val, dict):
            for key in ("label", "en", "name", "title", "value", "id"):
                candidate = val.get(key)
                if candidate not in (None, "") and not isinstance(candidate, (dict, list)):
                    text = str(candidate).strip()
                    if text:
                        return text
            return ""
        if val in (None, "") or isinstance(val, list):
            return ""
        return str(val).strip()

    @classmethod
    def _extract_sizing_label(cls, sizing_obj: Any) -> str:
        """Safely resolve a display size from a sizing dict (e.g. `{mode, gulfSize, unit}`) or scalar."""
        if isinstance(sizing_obj, dict):
            mode = str(sizing_obj.get("mode") or sizing_obj.get("type") or "").strip().lower()
            unit = str(sizing_obj.get("unit") or sizing_obj.get("measurement_unit") or "cm").strip() or "cm"
            if mode == "custom":
                return f"Custom ({unit})"
            for key in ("gulfSize", "gulf_size", "standardSize", "standard_size", "size", "label", "value"):
                raw_val = sizing_obj.get(key)
                if raw_val not in (None, "") and not isinstance(raw_val, (dict, list)):
                    text = str(raw_val).strip()
                    if text:
                        if text.isdigit():
                            return f"Gulf {text}"
                        return text
            meas = sizing_obj.get("measurements")
            if isinstance(meas, dict) and any(v not in (None, "", 0) for v in meas.values()):
                return f"Custom ({unit})"
            return ""
        if sizing_obj in (None, "") or isinstance(sizing_obj, list):
            return ""
        return str(sizing_obj).strip()

    @classmethod
    def resolve_order_item_size(cls, item: dict[str, Any] | None) -> str:
        """
        Safely resolve an order or cart item's size across Ready-to-Wear and historical Bespoke formats:
          - `item["size"]` (string, int, or nested dict)
          - `item["sizing"]["gulfSize"]` / `sizing["mode"] == "custom"` (historical Bespoke top-level sizing)
          - `item["customisation_specs"]["size"]` / `["sizing"]["gulfSize"]` / `["rtw_details"]["standardSize"]`
          - `item["studio_spec"]["sizing"]["gulfSize"]` / `item["customisation_spec"]["sizing"]["gulfSize"]`
          - Legacy keys: `gulfSize`, `gulf_size`, `standardSize`, `customSize`, `rtw_details.standardSize`, `raw_selections.size`
        Returns empty string when unavailable (never raises KeyError/AttributeError).
        """
        if not isinstance(item, dict):
            return ""

        raw_size = item.get("size")
        if isinstance(raw_size, dict):
            extracted = cls._extract_sizing_label(raw_size)
            if extracted:
                return extracted
        elif raw_size not in (None, "") and not isinstance(raw_size, list):
            text = str(raw_size).strip()
            if text:
                return text

        # Historical Bespoke top-level `sizing` (e.g. `{"gulfSize": 56}`)
        top_sizing = cls._extract_sizing_label(item.get("sizing"))
        if top_sizing:
            return top_sizing

        # Spec containers (`customisation_specs`, `studio_spec`, `customisation_spec`)
        for spec_key in ("customisation_specs", "studio_spec", "customisation_spec"):
            spec_obj = item.get(spec_key)
            if not isinstance(spec_obj, dict):
                continue
            spec_size = spec_obj.get("size")
            if isinstance(spec_size, dict):
                extracted = cls._extract_sizing_label(spec_size)
                if extracted:
                    return extracted
            elif spec_size not in (None, "") and not isinstance(spec_size, list):
                text = str(spec_size).strip()
                if text:
                    return text
            spec_sizing = cls._extract_sizing_label(spec_obj.get("sizing"))
            if spec_sizing:
                return spec_sizing
            for gulf_key in ("gulfSize", "gulf_size", "standardSize", "standard_size", "customSize", "custom_size"):
                g_val = spec_obj.get(gulf_key)
                if g_val not in (None, "") and not isinstance(g_val, (dict, list)):
                    g_text = str(g_val).strip()
                    if g_text:
                        return f"Gulf {g_text}" if (gulf_key.lower().startswith("gulf") and g_text.isdigit()) else g_text
            rtw_det = spec_obj.get("rtw_details")
            if isinstance(rtw_det, dict):
                for rtw_key in ("standardSize", "size", "gulfSize"):
                    r_val = rtw_det.get(rtw_key)
                    if r_val not in (None, "") and not isinstance(r_val, (dict, list)):
                        r_text = str(r_val).strip()
                        if r_text:
                            return r_text
            if str(spec_obj.get("size_mode") or "").strip().lower() == "custom":
                unit = str(spec_obj.get("measurement_unit") or "cm").strip() or "cm"
                return f"Custom ({unit})"
            spec_meas = spec_obj.get("custom_measurements")
            if isinstance(spec_meas, dict) and any(v not in (None, "", 0) for v in spec_meas.values()):
                unit = str(spec_obj.get("measurement_unit") or "cm").strip() or "cm"
                return f"Custom ({unit})"

        # Top-level legacy size keys
        for legacy_key in ("gulfSize", "gulf_size", "standardSize", "standard_size", "customSize", "custom_size"):
            l_val = item.get(legacy_key)
            if l_val not in (None, "") and not isinstance(l_val, (dict, list)):
                l_text = str(l_val).strip()
                if l_text:
                    return f"Gulf {l_text}" if (legacy_key.lower().startswith("gulf") and l_text.isdigit()) else l_text

        for nested_key in ("rtw_details", "raw_selections"):
            nested = item.get(nested_key)
            if isinstance(nested, dict):
                for sub_key in ("standardSize", "size", "gulfSize"):
                    n_val = nested.get(sub_key)
                    if n_val not in (None, "") and not isinstance(n_val, (dict, list)):
                        n_text = str(n_val).strip()
                        if n_text:
                            return n_text

        if str(item.get("size_mode") or "").strip().lower() == "custom":
            unit = str(item.get("measurement_unit") or "cm").strip() or "cm"
            return f"Custom ({unit})"
        top_meas = item.get("custom_measurements")
        if isinstance(top_meas, dict) and any(v not in (None, "", 0) for v in top_meas.values()):
            unit = str(item.get("measurement_unit") or "cm").strip() or "cm"
            return f"Custom ({unit})"

        return ""

    @classmethod
    def normalize_order_item(cls, raw_item: Any) -> dict[str, Any]:
        """
        Return a backward-compatible, template-safe shallow copy of an order item
        (in-memory only — NEVER modifies MongoDB records) supporting both Ready-to-Wear
        and historical LUNA Bespoke Studio order structures.
        """
        item = dict(raw_item) if isinstance(raw_item, dict) else {}
        raw_specs = item.get("customisation_specs")
        if not isinstance(raw_specs, dict):
            raw_specs = (
                item.get("studio_spec")
                if isinstance(item.get("studio_spec"), dict)
                else (item.get("customisation_spec") if isinstance(item.get("customisation_spec"), dict) else {})
            )
        specs: dict[str, Any] = dict(raw_specs) if isinstance(raw_specs, dict) else {}
        rtw_details = item.get("rtw_details") if isinstance(item.get("rtw_details"), dict) else (
            specs.get("rtw_details") if isinstance(specs.get("rtw_details"), dict) else {}
        )

        raw_name = item.get("product_name")
        if isinstance(raw_name, dict):
            name_en = str(raw_name.get("en") or item.get("name_en") or item.get("name") or specs.get("designName") or "LUNA Abaya").strip() or "LUNA Abaya"
        elif raw_name not in (None, ""):
            name_en = str(raw_name).strip() or "LUNA Abaya"
        else:
            name_en = str(item.get("name_en") or item.get("name") or specs.get("designName") or "LUNA Abaya").strip() or "LUNA Abaya"

        resolved_size = cls.resolve_order_item_size(item)
        display_colour = (
            cls._extract_spec_label(item.get("colour"))
            or cls._extract_spec_label(specs.get("colour"))
            or cls._extract_spec_label(rtw_details.get("colourLabel") or rtw_details.get("colourName"))
            or "Original"
        )
        display_fabric = (
            cls._extract_spec_label(item.get("fabric"))
            or cls._extract_spec_label(specs.get("fabric"))
            or cls._extract_spec_label(rtw_details.get("fabricLabel"))
            or "Crepe"
        )
        display_cut = (
            cls._extract_spec_label(item.get("cut"))
            or cls._extract_spec_label(specs.get("cut"))
            or cls._extract_spec_label(rtw_details.get("cutLabel"))
            or ""
        )

        # Preserve image across RTW and historical Bespoke snapshots
        angle_imgs = specs.get("angleImages") if isinstance(specs.get("angleImages"), dict) else {}
        resolved_image = str(
            item.get("image")
            or item.get("image_url")
            or item.get("previewImage")
            or specs.get("previewImage")
            or angle_imgs.get("front")
            or rtw_details.get("previewImage")
            or ""
        ).strip()

        # Resolve Shila summary across both RTW (`include_shila`) and historical Bespoke (`shila.included`)
        shila_summary = ""
        if specs.get("include_shila") or item.get("include_shila"):
            s_col = str(specs.get("shila_colour") or item.get("shila_colour") or "Matched").strip() or "Matched"
            s_len = str(specs.get("shila_size") or item.get("shila_size") or "2.0m").strip() or "2.0m"
            shila_summary = f"{s_col} ({s_len})"
        else:
            shila_obj = specs.get("shila") if isinstance(specs.get("shila"), dict) else (
                item.get("shila") if isinstance(item.get("shila"), dict) else None
            )
            if isinstance(shila_obj, dict) and shila_obj.get("included"):
                shila_summary = str(shila_obj.get("label") or shila_obj.get("id") or "Included").strip()

        try:
            qty = max(1, int(item.get("quantity") or 1))
        except (TypeError, ValueError):
            qty = 1

        pricing_obj = specs.get("pricing") if isinstance(specs.get("pricing"), dict) else {}
        raw_unit = item.get("unit_price_bhd")
        if raw_unit in (None, ""):
            raw_unit = item.get("price_bhd")
        if raw_unit in (None, ""):
            raw_unit = pricing_obj.get("totalBhd")
        try:
            unit_price = float(raw_unit or 0.0)
        except (TypeError, ValueError):
            unit_price = 0.0

        raw_line = item.get("line_total_bhd")
        try:
            line_total = float(raw_line) if raw_line not in (None, "") else round_bhd(unit_price * qty)
        except (TypeError, ValueError):
            line_total = round_bhd(unit_price * qty)

        is_bespoke = bool(
            item.get("is_bespoke")
            or item.get("product_slug") == "bespoke-atelier"
            or specs.get("studioVersion")
            or isinstance(item.get("sizing"), dict)
            or isinstance(specs.get("sizing"), dict)
        )

        item["name_en"] = name_en
        item["display_name"] = name_en
        item["size"] = resolved_size
        item["display_size"] = resolved_size or "Not specified"
        item["colour"] = display_colour if (not item.get("colour") or isinstance(item.get("colour"), dict)) else str(item.get("colour"))
        item["display_colour"] = display_colour
        item["fabric"] = display_fabric if (not item.get("fabric") or isinstance(item.get("fabric"), dict)) else str(item.get("fabric"))
        item["display_fabric"] = display_fabric
        if display_cut and (not item.get("cut") or isinstance(item.get("cut"), dict)):
            item["cut"] = display_cut
        item["display_cut"] = display_cut
        item["image"] = resolved_image
        item["shila_summary"] = shila_summary
        item["quantity"] = qty
        item["unit_price_bhd"] = unit_price
        item["line_total_bhd"] = line_total
        item["is_bespoke"] = is_bespoke
        item["customisation_specs"] = specs
        return item

    @staticmethod
    def normalize_order_doc(doc: dict[str, Any]) -> dict[str, Any]:
        """Ensure canonical `customer_snapshot`, normalized items (RTW & legacy Bespoke), and workflow stage fields exist."""
        snapshot = doc.get("customer_snapshot") or doc.get("customer_info") or {}
        if not isinstance(snapshot, dict):
            snapshot = {}
        doc["customer_snapshot"] = snapshot
        doc["customer_info"] = snapshot
        raw_status = str(doc.get("status") or "Pending").strip() or "Pending"
        doc["status"] = raw_status
        doc["admin_status"] = OrderRepository.get_admin_status_label(raw_status)
        doc["customer_stage"] = OrderRepository.get_canonical_status_label(raw_status)
        doc["is_cancelled"] = OrderRepository.is_cancelled_status(raw_status)
        normalized_items = [
            OrderRepository.normalize_order_item(item)
            for item in (doc.get("items") or [])
        ]
        doc["items"] = normalized_items
        doc["item_count"] = sum(max(1, int(it.get("quantity", 1) or 1)) for it in normalized_items)
        for money_key in ("subtotal_bhd", "delivery_charge_bhd", "total_bhd"):
            if doc.get(money_key) in (None, ""):
                doc[money_key] = 0.0
        return doc

    @staticmethod
    def group_unique_orders(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        grouped: dict[str, dict[str, Any]] = {}
        order_keys: list[str] = []
        for raw_doc in docs:
            doc = OrderRepository.normalize_order_doc(dict(raw_doc))
            order_no = str(doc.get("order_number") or "").strip()
            key = order_no.upper() if order_no else str(doc.get("_id", ""))
            if key not in grouped:
                grouped[key] = doc
                order_keys.append(key)
        return [grouped[k] for k in order_keys]

    @staticmethod
    def create_order(
        *,
        customer_id: ObjectId,
        customer_snapshot: dict[str, Any],
        cart_items: list[dict[str, Any]],
        delivery_method: str,
        payment_method: str,
        delivery_fee_bhd: float,
        free_threshold_bhd: float,
        checkout_token: str | None = None,
    ) -> dict[str, Any]:
        """
        IT7405 Task 3 (CHECKOUT CREATE + ATOMIC STOCK UPDATE): Triggered during live checkout
        (`/checkout/`). Atomically deducts purchased colour × Gulf-size stock via
        `products.find_one_and_update(..., {"$inc": ...})` (rolling back on shortage) and inserts
        an immutable order document into `orders` via `insert_one()`, embedding `customer_snapshot`,
        line `items`, and `status_history` while referencing `customer_id` (1:N).
        """
        db = get_db()

        # Idempotent duplicate-submission guard
        if checkout_token:
            existing_order = db.orders.find_one(
                {"customer_id": customer_id, "checkout_token": checkout_token}
            )
            if existing_order:
                return OrderRepository.normalize_order_doc(existing_order)

        if not cart_items:
            raise ValueError("Cannot place an order with an empty cart.")

        from .inventory_repository import InventoryRepository

        now = datetime.now(timezone.utc)
        order_number = f"LUNA-{now.strftime('%Y%m%d')}-{str(ObjectId())[-6:].upper()}"
        actor_label = str((customer_snapshot or {}).get("full_name") or "Customer").strip()[:120]

        verified_items: list[dict[str, Any]] = []
        deducted_stock: list[dict[str, Any]] = []
        deduction_audit: list[dict[str, Any]] = []
        shila_deductions: list[dict[str, Any]] = []
        subtotal = 0.0

        def _rollback_all_deductions() -> None:
            for rec in deducted_stock:
                rollback_oid = rec["product_id"]
                rollback_qty = rec["quantity"]
                v_idx = rec.get("variant_index")
                inc_doc: dict[str, Any] = {"stock_quantity": rollback_qty, "sales_count": -rollback_qty}
                if v_idx is not None:
                    inc_doc[f"variant_stock.{v_idx}.stock_quantity"] = rollback_qty
                db.products.update_one(
                    {"_id": rollback_oid},
                    {"$inc": inc_doc, "$set": {"is_available": True}},
                )
            for s_idx, s_rec in enumerate(shila_deductions):
                InventoryRepository.restore_shila_stock_for_order(
                    material_key=s_rec["material_key"],
                    metres=s_rec["metres"],
                    order_number=order_number,
                    actor="System Rollback",
                    submission_token=f"rollback-shila-{order_number}-{s_idx}",
                    reason="Checkout rollback Shila stock restore",
                    db=db,
                )

        try:
            for item_idx, raw_entry in enumerate(cart_items):
                entry = dict(raw_entry or {})
                try:
                    qty = int(entry.get("quantity", 1))
                except (TypeError, ValueError) as exc:
                    raise ValueError("Item quantity must be a whole number between 1 and 20.") from exc
                if qty < 1 or qty > 20:
                    raise ValueError("Item quantity must be between 1 and 20.")

                # Accept both canonical (`studio_spec`) and storefront (`customisation_spec`) keys
                studio_spec = entry.get("studio_spec") or entry.get("customisation_spec")

                # Custom-Tailored Abaya (Django Custom Tailoring Studio)
                if studio_spec and isinstance(studio_spec, dict):
                    from apps.catalog.studio_catalog import compute_authoritative_studio_spec

                    auth_spec = compute_authoritative_studio_spec(studio_spec)
                    pricing = auth_spec["pricing"]
                    unit_price = round_bhd(float(pricing["totalBhd"]))
                    line_total = round_bhd(unit_price * qty)

                    shila_spec = auth_spec.get("shila") or {}
                    if shila_spec.get("included"):
                        req_shila_colour = (
                            shila_spec.get("colourId")
                            or (auth_spec.get("colour") or {}).get("label")
                            or ""
                        )
                        req_shila_len = str(shila_spec.get("id") or "2.0m")
                        val_res = InventoryRepository.validate_shila_requirement(
                            colour_value=str(req_shila_colour),
                            length_value=req_shila_len,
                            quantity=qty,
                            db=db,
                        )
                        if not val_res["ok"]:
                            raise ValueError(val_res["error"])
                        s_token = f"order-shila-{checkout_token or order_number}-{item_idx}"
                        InventoryRepository.deduct_shila_stock_for_order(
                            material_key=val_res["material_key"],
                            metres=val_res["required_metres"],
                            order_number=order_number,
                            actor=actor_label,
                            submission_token=s_token,
                            notes=f"Custom Tailored Shila ({val_res['colour_label']} · {req_shila_len} × {qty})",
                            db=db,
                        )
                        shila_deductions.append(
                            {
                                "material_key": val_res["material_key"],
                                "colour_label": val_res["colour_label"],
                                "length_id": req_shila_len,
                                "quantity": qty,
                                "metres": val_res["required_metres"],
                                "item_index": item_idx,
                            }
                        )

                    subtotal = round_bhd(subtotal + line_total)
                    design_name = str(entry.get("name") or auth_spec.get("designName") or "Custom Tailored Abaya")
                    sizing_info = auth_spec.get("sizing") or {}
                    size_label = (
                        f"Custom ({sizing_info.get('unit', 'cm')})"
                        if sizing_info.get("mode") == "custom"
                        else f"Gulf {sizing_info.get('gulfSize', '54')}"
                    )
                    verified_items.append(
                        {
                            "product_id": None,
                            "product_slug": "bespoke-atelier",
                            "name_en": design_name,
                            "product_name": {"en": design_name, "ar": design_name},
                            "image": auth_spec.get("previewImage") or str(entry.get("image") or ""),
                            "colour": (auth_spec.get("colour") or {}).get("label", "Burgundy Wine"),
                            "fabric": (auth_spec.get("fabric") or {}).get("label", "Japanese Crepe"),
                            "cut": (auth_spec.get("cut") or {}).get("label", "A-Line Silhouette"),
                            "sleeves": (auth_spec.get("sleeve") or {}).get("label", "Classic Tailored Sleeve"),
                            "size": size_label,
                            "variant_index": None,
                            "quantity": qty,
                            "description": "Custom tailored abaya crafted to specification in the LUNA Bahrain Atelier.",
                            "is_customised": True,
                            "is_bespoke": True,
                            "base_price_bhd": round_bhd(float(pricing["baseBhd"])),
                            "customisation_charge_bhd": round_bhd(unit_price - float(pricing["baseBhd"])),
                            "unit_price_bhd": unit_price,
                            "line_total_bhd": line_total,
                            "customisation_specs": auth_spec,
                        }
                    )
                    continue

                # Ready-to-Wear / Catalogue product — resolve canonical doc then ATOMIC stock check & deduction
                raw_slug = str(entry.get("slug") or entry.get("product_slug") or "").strip()
                raw_name = str(entry.get("name") or entry.get("product_name") or "").strip()
                resolved_prod = CatalogRepository.resolve_product(
                    product_id=entry.get("product_id"),
                    slug=raw_slug,
                    name=raw_name,
                )
                if not resolved_prod:
                    raise ValueError(f"'{raw_name or raw_slug or 'Selected abaya'}' could not be found in inventory.")
                if resolved_prod.get("is_archived"):
                    prod_title = (
                        resolved_prod["name"]["en"]
                        if isinstance(resolved_prod.get("name"), dict)
                        else str(resolved_prod.get("name") or "Selected abaya")
                    )
                    raise ValueError(f"'{prod_title}' is no longer available.")

                raw_sel = entry.get("raw_selections", {}) or {}
                rtw_details = entry.get("rtw_details") if isinstance(entry.get("rtw_details"), dict) else None
                rtw_shila = (rtw_details or {}).get("shila") if isinstance((rtw_details or {}).get("shila"), dict) else {}
                rtw_buttons = (rtw_details or {}).get("buttons") if isinstance((rtw_details or {}).get("buttons"), dict) else {}

                default_colour = (
                    resolved_prod["available_colours"][0]["label"]["en"]
                    if resolved_prod.get("available_colours")
                    else "Original"
                )
                snapshot_colour = (
                    entry.get("colour")
                    or (rtw_details or {}).get("colourName")
                    or (rtw_details or {}).get("colourLabel")
                    or raw_sel.get("colour")
                    or default_colour
                )
                snapshot_size = str(entry.get("size") or raw_sel.get("size") or "54").strip()

                # Strict variant-specific stock enforcement: NEVER deduct aggregate-only stock without a verified variant
                avail_check = CatalogRepository.compute_product_availability(
                    resolved_prod,
                    colour=str(snapshot_colour),
                    size=str(snapshot_size),
                )
                matched_variant_idx: int | None = (
                    avail_check["variant_index"]
                    if (avail_check.get("has_verified_variants") and avail_check.get("variant_matched"))
                    else None
                )
                if matched_variant_idx is None or avail_check.get("variant_missing_record") or not avail_check.get("purchasable"):
                    prod_title = CatalogRepository._product_name_en(resolved_prod)
                    raise ValueError(
                        f"'{prod_title}' ({snapshot_colour}, Size {snapshot_size}) is currently SOLD OUT."
                    )

                prod_query: dict[str, Any] = {
                    "_id": resolved_prod["_id"],
                    "is_published": {"$ne": False},
                    "is_archived": {"$ne": True},
                    "stock_needs_review": {"$ne": True},
                    f"variant_stock.{matched_variant_idx}.stock_quantity": {"$gte": qty},
                }
                prod_inc: dict[str, Any] = {
                    "stock_quantity": -qty,
                    "sales_count": qty,
                    f"variant_stock.{matched_variant_idx}.stock_quantity": -qty,
                }

                # Atomic conditional decrement prevents race-condition overselling
                product = db.products.find_one_and_update(
                    prod_query,
                    {
                        "$inc": prod_inc,
                        "$set": {"updated_at": datetime.now(timezone.utc)},
                    },
                    return_document=ReturnDocument.AFTER,
                )
                if not product:
                    check_doc = db.products.find_one({"_id": resolved_prod["_id"]})
                    prod_title = (
                        CatalogRepository._product_name_en(check_doc)
                        if check_doc
                        else raw_name or "Selected abaya"
                    )
                    if check_doc and (check_doc.get("is_archived") or check_doc.get("is_published") is False):
                        raise ValueError(f"'{prod_title}' is no longer available for purchase.")
                    if matched_variant_idx is not None and check_doc and isinstance(check_doc.get("variant_stock"), list):
                        raw_v = check_doc["variant_stock"][matched_variant_idx].get("stock_quantity")
                        v_avail = 0 if raw_v is None else int(raw_v)
                        if v_avail <= 0:
                            raise ValueError(
                                f"'{prod_title}' ({snapshot_colour}, Size {snapshot_size}) is currently SOLD OUT."
                            )
                        if v_avail < qty:
                            raise ValueError(
                                f"Only {v_avail} unit(s) of '{prod_title}' ({snapshot_colour}, Size {snapshot_size}) remain in stock."
                            )
                    raise ValueError(
                        f"'{prod_title}' ({snapshot_colour}, Size {snapshot_size}) is currently SOLD OUT."
                    )

                # Recompute aggregate stock_quantity strictly from verified variants after atomic deduction
                recomputed_avail = CatalogRepository.compute_product_availability(product)
                after_stock = int(recomputed_avail["product_stock"])
                db.products.update_one(
                    {"_id": product["_id"]},
                    {
                        "$set": {
                            "stock_quantity": after_stock,
                            "is_available": bool(product.get("is_published", True)) and after_stock > 0,
                        }
                    },
                )

                deducted_stock.append(
                    {
                        "product_id": product["_id"],
                        "quantity": qty,
                        "variant_index": matched_variant_idx,
                        "variant_colour": snapshot_colour,
                        "variant_size": snapshot_size,
                    }
                )
                deduction_audit.append(
                    {
                        "product_id": product["_id"],
                        "product_slug": product.get("slug", ""),
                        "product_name": (
                            product["name"]["en"]
                            if isinstance(product.get("name"), dict)
                            else str(product.get("name", "Abaya"))
                        ),
                        "previous_stock": after_stock + qty,
                        "new_stock": after_stock,
                    }
                )

                snapshot_fabric = (
                    entry.get("fabric")
                    or (rtw_details or {}).get("fabricLabel")
                    or raw_sel.get("fabric")
                    or product.get("material", "Crepe")
                )
                snapshot_cut = (
                    entry.get("cut")
                    or (rtw_details or {}).get("cutLabel")
                    or product.get("style", "Open Abaya")
                )
                snapshot_sleeves = (
                    entry.get("sleeves") or raw_sel.get("sleeve_style") or product.get("sleeve_type", "Regular Sleeves")
                )
                snapshot_image = (
                    entry.get("image")
                    or entry.get("image_url")
                    or (rtw_details or {}).get("previewImage")
                    or (product["images"][0] if product.get("images") else "")
                )
                snapshot_desc = (
                    product.get("description", {}).get("en", "")
                    if isinstance(product.get("description"), dict)
                    else str(product.get("description") or "")
                )
                include_shila = bool(entry.get("include_shila") or rtw_shila.get("included"))
                shila_size = str(entry.get("shila_size") or rtw_shila.get("sizeId") or rtw_shila.get("sizeLabel") or "")
                buttons_label = str(entry.get("buttons") or rtw_buttons.get("label") or "")
                notes_text = ""

                # Validate & deduct Shila metres strictly from Shila Inventory by Colour ONLY when Shila is included
                shila_colour_resolved_label = ""
                if include_shila:
                    _resolved_shila_mode, req_shila_colour = CartRepository.resolve_rtw_shila_colour(
                        entry,
                        fallback_abaya_colour=str(
                            (rtw_details or {}).get("colourName")
                            or (rtw_details or {}).get("colourLabel")
                            or snapshot_colour
                            or ""
                        ),
                    )
                    if not req_shila_colour:
                        raise ValueError("Please select an available Shila colour or choose Without Shila.")
                    req_shila_len = rtw_shila.get("sizeId") or shila_size or "2.0m"
                    val_res = InventoryRepository.validate_shila_requirement(
                        colour_value=req_shila_colour,
                        length_value=req_shila_len,
                        quantity=qty,
                        db=db,
                    )
                    if not val_res["ok"]:
                        raise ValueError(val_res["error"])
                    s_token = f"order-shila-{checkout_token or order_number}-{item_idx}"
                    InventoryRepository.deduct_shila_stock_for_order(
                        material_key=val_res["material_key"],
                        metres=val_res["required_metres"],
                        order_number=order_number,
                        actor=actor_label,
                        submission_token=s_token,
                        notes=f"RTW Shila ({val_res['colour_label']} · {req_shila_len} × {qty})",
                        db=db,
                    )
                    shila_colour_resolved_label = val_res["colour_label"]
                    shila_deductions.append(
                        {
                            "material_key": val_res["material_key"],
                            "colour_label": val_res["colour_label"],
                            "length_id": str(req_shila_len),
                            "quantity": qty,
                            "metres": val_res["required_metres"],
                            "item_index": item_idx,
                        }
                    )

                shila_extra = 3.0 if include_shila else 0.0
                unit_price = round_bhd(float(product["price_bhd"]) + shila_extra)
                line_total = round_bhd(unit_price * qty)
                subtotal = round_bhd(subtotal + line_total)

                name_en = (
                    product["name"]["en"] if isinstance(product.get("name"), dict) else str(product.get("name", "Abaya"))
                )
                custom_meas = entry.get("custom_measurements") if isinstance(entry.get("custom_measurements"), dict) else None
                size_mode = str(entry.get("size_mode") or ("custom" if custom_meas else "standard"))
                meas_unit = str(entry.get("measurement_unit") or "cm")
                spec_payload: dict[str, Any] = {
                    "size": snapshot_size,
                    "size_mode": size_mode,
                    "measurement_unit": meas_unit,
                    "custom_measurements": custom_meas or {},
                    "colour": snapshot_colour,
                    "fabric": snapshot_fabric,
                    "cut": snapshot_cut,
                    "sleeves": snapshot_sleeves,
                    "include_shila": include_shila,
                    "shila_size": shila_size,
                    "shila_colour": shila_colour_resolved_label,
                    "shila_colour_mode": str(entry.get("shila_colour_mode") or "match"),
                    "buttons": buttons_label,
                    "notes": notes_text,
                    "mode": "Ready-to-Wear",
                }
                if rtw_details:
                    spec_payload["rtw_details"] = rtw_details

                verified_items.append(
                    {
                        "product_id": product["_id"],
                        "product_slug": product["slug"],
                        "name_en": name_en,
                        "product_name": product["name"],
                        "image": snapshot_image,
                        "colour": snapshot_colour,
                        "fabric": snapshot_fabric,
                        "cut": snapshot_cut,
                        "sleeves": snapshot_sleeves,
                        "size": snapshot_size,
                        "size_mode": size_mode,
                        "measurement_unit": meas_unit,
                        "custom_measurements": custom_meas or {},
                        "variant_index": matched_variant_idx,
                        "quantity": qty,
                        "description": snapshot_desc,
                        "is_customised": bool(custom_meas or entry.get("is_customised") or entry.get("is_custom")),
                        "is_bespoke": False,
                        "base_price_bhd": round_bhd(product["price_bhd"]),
                        "customisation_charge_bhd": round_bhd(shila_extra),
                        "unit_price_bhd": unit_price,
                        "line_total_bhd": line_total,
                        "customisation_specs": spec_payload,
                    }
                )
        except Exception:
            _rollback_all_deductions()
            raise

        actual_delivery = (
            0.0 if (delivery_method == "pickup" or subtotal >= free_threshold_bhd) else round_bhd(delivery_fee_bhd)
        )
        final_total = round_bhd(subtotal + actual_delivery)
        total_item_count = sum(max(1, int(it.get("quantity", 1) or 1)) for it in verified_items)

        # Normalise & validate order contact phone to canonical E.164
        safe_snapshot = dict(customer_snapshot or {})
        raw_snap_phone = str(safe_snapshot.get("phone") or "").strip()
        if raw_snap_phone:
            from .phone_validation import PhoneValidationError, validate_gcc_mobile_number

            try:
                v_snap = validate_gcc_mobile_number(
                    raw_snap_phone, safe_snapshot.get("phone_country") or None
                )
                safe_snapshot["phone"] = v_snap["e164"]
                safe_snapshot["phone_country"] = v_snap["country_iso"]
            except PhoneValidationError as exc:
                _rollback_all_deductions()
                raise ValueError(str(exc)) from exc

        payment_lower = str(payment_method or "").strip().lower()
        payment_status = (
            "Pending Payment (Cash on Delivery)"
            if payment_lower in ("cod", "cash on delivery")
            else "Pending Payment Confirmation"
        )

        order_doc = {
            "order_number": order_number,
            "customer_id": customer_id,
            "customer_snapshot": safe_snapshot,
            "customer_info": safe_snapshot,  # Backward-compatible mirror
            "items": verified_items,
            "item_count": total_item_count,
            "subtotal_bhd": subtotal,
            "delivery_method": delivery_method,
            "delivery_charge_bhd": actual_delivery,
            "total_bhd": final_total,
            "payment_method": payment_method,
            "payment_status": payment_status,
            "status": "Pending",
            "stock_deducted": bool(deducted_stock),
            "stock_restored": False,
            "shila_deductions": shila_deductions,
            "shila_stock_deducted": bool(shila_deductions),
            "shila_stock_restored": False,
            "status_history": [
                {
                    "status": "Pending",
                    "updated_at": now,
                    "actor": "System",
                    "note": "Order placed by customer (Pending atelier confirmation).",
                }
            ],
            "internal_notes": [],
            "created_at": now,
            "updated_at": now,
        }
        if checkout_token:
            order_doc["checkout_token"] = checkout_token

        try:
            result = db.orders.insert_one(order_doc)
            order_doc["_id"] = result.inserted_id
        except DuplicateKeyError:
            _rollback_all_deductions()
            if checkout_token:
                existing_dup = db.orders.find_one(
                    {"customer_id": customer_id, "checkout_token": checkout_token}
                )
                if existing_dup:
                    return OrderRepository.normalize_order_doc(existing_dup)
            raise ValueError("This order was already submitted. Please check your order history.")

        # Record exact per-deduction inventory audit trail
        for audit in deduction_audit:
            CatalogRepository.log_inventory_change(
                product_id=audit["product_id"],
                product_slug=audit["product_slug"],
                product_name=audit["product_name"],
                previous_stock=audit["previous_stock"],
                new_stock=audit["new_stock"],
                reason="Order checkout deduction",
                actor=safe_snapshot.get("full_name", "Customer"),
                order_number=order_number,
            )

        return OrderRepository.normalize_order_doc(order_doc)

    @staticmethod
    def get_customer_orders(customer_id: ObjectId) -> list[dict[str, Any]]:
        """
        IT7405 Task 3 (READ — INDEXED ORDER HISTORY): Powers `/account/?section=orders`.
        Queries `db.orders.find({"customer_id": customer_id}).sort("created_at", DESCENDING)`,
        directly supported by compound index `idx_orders_customer_recent` (Task 2 Analysis B).
        """
        db = get_db()
        docs = list(db.orders.find({"customer_id": customer_id}).sort("created_at", DESCENDING))
        return OrderRepository.group_unique_orders(docs)

    @staticmethod
    def list_all_orders(
        *,
        search: str = "",
        status: str = "",
        order_type: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        db = get_db()
        query: dict[str, Any] = {}
        if status and status in OrderRepository.ALLOWED_STATUSES:
            aliases = OrderRepository.ADMIN_STATUS_ALIASES.get(status, (status.lower(),))
            regex_pattern = "|".join(f"^{re.escape(a)}$" for a in aliases)
            query["status"] = {"$regex": regex_pattern, "$options": "i"}
        if order_type == "bespoke":
            query["$or"] = [
                {"items.is_bespoke": True},
                {"items.customisation_specs.studioVersion": {"$exists": True}},
            ]
        elif order_type == "rtw":
            query["items.is_bespoke"] = {"$ne": True}
            query["items.customisation_specs.studioVersion"] = {"$exists": False}

        if search.strip():
            escaped = re.escape(search.strip())
            search_or = [
                {"order_number": {"$regex": escaped, "$options": "i"}},
                {"customer_snapshot.full_name": {"$regex": escaped, "$options": "i"}},
                {"customer_snapshot.phone": {"$regex": escaped, "$options": "i"}},
                {"customer_info.full_name": {"$regex": escaped, "$options": "i"}},
                {"customer_info.phone": {"$regex": escaped, "$options": "i"}},
                {"items.name_en": {"$regex": escaped, "$options": "i"}},
            ]
            if "$or" in query:
                query = {"$and": [query, {"$or": search_or}]}
            else:
                query["$or"] = search_or

        docs = list(db.orders.find(query).sort("created_at", DESCENDING).limit(limit))
        return OrderRepository.group_unique_orders(docs)

    @staticmethod
    def get_order_by_number(order_number: str) -> dict[str, Any] | None:
        doc = get_db().orders.find_one({"order_number": order_number})
        return OrderRepository.normalize_order_doc(doc) if doc else None

    @staticmethod
    def get_customer_order_by_number(order_number: str, customer_id: ObjectId) -> dict[str, Any] | None:
        """Enforces customer ownership so users cannot view another customer's order."""
        doc = get_db().orders.find_one({"order_number": order_number, "customer_id": customer_id})
        return OrderRepository.normalize_order_doc(doc) if doc else None

    @staticmethod
    def update_order_status(
        order_number: str,
        new_status: str,
        *,
        note: str = "",
        actor: str = "Atelier Admin",
    ) -> tuple[bool, str]:
        """
        IT7405 Task 3 (UPDATE — WORKFLOW & AUDIT TRAIL): Called by Atelier Admin Order Detail
        (`/atelier-admin/orders/<order_number>/`) to transition order status via `update_one()`
        using `$set` (status, timestamps) and `$push` (appending to embedded `status_history`),
        plus atomic `$inc` stock restoration when an order is cancelled.
        """
        if new_status not in OrderRepository.ALLOWED_STATUSES:
            raise ValueError(f"Unsupported order status: {new_status}")

        db = get_db()
        order = db.orders.find_one({"order_number": order_number})
        if not order:
            return False, "Order not found."

        raw_current_status = order.get("status", "Pending")
        current_admin = OrderRepository.get_admin_status_label(raw_current_status)
        if current_admin == "Cancelled" and new_status != "Cancelled":
            return False, "Cancelled orders cannot be reopened because stock has already been finalised."
        if current_admin == "Delivered" and new_status == "Cancelled":
            return False, "Delivered orders cannot be cancelled."
        if current_admin == "Delivered" and new_status != "Delivered":
            return False, "Delivered orders are complete and cannot be moved back to an earlier status."
        if current_admin == new_status and raw_current_status == new_status and not note.strip():
            return True, f"Order {order_number} is already in '{new_status}' status."
        if current_admin != new_status and new_status not in OrderRepository.VALID_ADMIN_TRANSITIONS.get(current_admin, ()):
            return False, f"Cannot move order from '{current_admin}' back to '{new_status}'."

        now = datetime.now(timezone.utc)
        restored_note = ""

        # Safe single-use finished-abaya stock restoration (including matching variant stock)
        if (
            new_status == "Cancelled"
            and order.get("stock_deducted", False) is True
            and not order.get("stock_restored", False)
        ):
            marked = db.orders.find_one_and_update(
                {"_id": order["_id"], "stock_deducted": True, "stock_restored": {"$ne": True}},
                {"$set": {"stock_restored": True, "updated_at": now}},
                return_document=ReturnDocument.AFTER,
            )
            if marked:
                restored_units = 0
                for item in order.get("items") or []:
                    if item.get("is_bespoke") or item.get("product_slug") == "bespoke-atelier":
                        continue
                    qty = max(0, int(item.get("quantity", 0)))
                    prod_oid = parse_object_id(item.get("product_id"))
                    if prod_oid and qty > 0:
                        existing_prod = db.products.find_one(
                            {"_id": prod_oid},
                            {"sales_count": 1, "variant_stock": 1, "available_colours": 1, "is_published": 1, "is_archived": 1, "slug": 1},
                        )
                        cur_sales = int((existing_prod or {}).get("sales_count", 0) or 0)
                        sales_dec = min(qty, max(0, cur_sales))
                        inc_restore: dict[str, Any] = {"stock_quantity": qty, "sales_count": -sales_dec}
                        v_idx = item.get("variant_index")
                        if (
                            v_idx is None
                            and existing_prod
                            and isinstance(existing_prod.get("variant_stock"), list)
                        ):
                            v_match = CatalogRepository.compute_product_availability(
                                existing_prod,
                                colour=str(item.get("colour") or ""),
                                size=str(item.get("size") or ""),
                            )
                            if v_match.get("variant_matched") and v_match.get("variant_index") is not None:
                                v_idx = v_match["variant_index"]
                        if (
                            v_idx is not None
                            and existing_prod
                            and isinstance(existing_prod.get("variant_stock"), list)
                            and 0 <= int(v_idx) < len(existing_prod["variant_stock"])
                        ):
                            inc_restore[f"variant_stock.{int(v_idx)}.stock_quantity"] = qty
                        updated_prod = db.products.find_one_and_update(
                            {"_id": prod_oid},
                            {
                                "$inc": inc_restore,
                                "$set": {"updated_at": now},
                            },
                            return_document=ReturnDocument.AFTER,
                        )
                        if updated_prod:
                            recomputed = CatalogRepository.compute_product_availability(updated_prod)
                            new_qty = int(recomputed["product_stock"])
                            restored_avail = bool(updated_prod.get("is_published", True)) and new_qty > 0
                            db.products.update_one(
                                {"_id": prod_oid},
                                {"$set": {"stock_quantity": new_qty, "is_available": restored_avail}},
                            )
                            CatalogRepository.log_inventory_change(
                                product_id=prod_oid,
                                product_slug=updated_prod.get("slug", item.get("product_slug", "")),
                                product_name=item.get("name_en", ""),
                                previous_stock=max(0, new_qty - qty),
                                new_stock=new_qty,
                                reason="Order cancellation stock restore",
                                actor=actor,
                                order_number=order_number,
                            )
                        restored_units += qty
                if restored_units > 0:
                    restored_note += f" Restored {restored_units} item(s) back to inventory."

        # Safe single-use Shila stock restoration on cancellation
        if (
            new_status == "Cancelled"
            and order.get("shila_stock_deducted", False) is True
            and not order.get("shila_stock_restored", False)
        ):
            marked_shila = db.orders.find_one_and_update(
                {"_id": order["_id"], "shila_stock_deducted": True, "shila_stock_restored": {"$ne": True}},
                {"$set": {"shila_stock_restored": True, "updated_at": now}},
                return_document=ReturnDocument.AFTER,
            )
            if marked_shila:
                from .inventory_repository import InventoryRepository

                restored_metres = 0.0
                for s_idx, s_rec in enumerate(order.get("shila_deductions") or []):
                    mkey = str(s_rec.get("material_key") or "").strip()
                    metres = float(s_rec.get("metres", 0.0) or 0.0)
                    if mkey and metres > 0:
                        InventoryRepository.restore_shila_stock_for_order(
                            material_key=mkey,
                            metres=metres,
                            order_number=order_number,
                            actor=actor,
                            submission_token=f"cancel-shila-{order_number}-{s_idx}",
                            reason="Order cancellation Shila stock restore",
                            db=db,
                        )
                        restored_metres += metres
                if restored_metres > 0:
                    restored_note += f" Restored {round(restored_metres, 3)} m of Shila inventory."

        base_note = note.strip() or OrderRepository.SYSTEM_STATUS_NOTES.get(
            new_status, f"Status changed to {new_status}."
        )
        history_entry = {
            "status": new_status,
            "updated_at": now,
            "actor": actor,
            "note": base_note + restored_note,
        }
        db.orders.update_one(
            {"_id": order["_id"]},
            {
                "$set": {"status": new_status, "updated_at": now},
                "$push": {"status_history": history_entry},
            },
        )
        return True, f"Order {order_number} updated to {new_status}.{restored_note}"

    @staticmethod
    def cancel_customer_order(
        order_number: str,
        customer_id: ObjectId,
        *,
        reason: str = "Cancelled by customer",
    ) -> tuple[bool, str]:
        """Allow an authenticated customer to cancel their own Pending order safely."""
        order = OrderRepository.get_customer_order_by_number(order_number, customer_id)
        if not order:
            return False, "Order not found."
        raw_status = order.get("status", "Pending")
        admin_status = OrderRepository.get_admin_status_label(raw_status)
        if admin_status == "Cancelled":
            return False, "This order is already cancelled."
        if admin_status != "Pending":
            stage_label = OrderRepository.get_canonical_status_label(raw_status)
            return False, f"Orders in '{stage_label}' status can no longer be cancelled online. Please contact WhatsApp Support."
        actor = (order.get("customer_snapshot") or {}).get("full_name") or "Customer"
        return OrderRepository.update_order_status(order_number, "Cancelled", note=reason, actor=actor)

    @staticmethod
    def add_internal_note(order_number: str, note_text: str, *, actor: str = "Atelier Admin") -> bool:
        if not note_text.strip():
            return False
        db = get_db()
        now = datetime.now(timezone.utc)
        res = db.orders.update_one(
            {"order_number": order_number},
            {
                "$set": {"updated_at": now},
                "$push": {
                    "internal_notes": {
                        "text": note_text.strip(),
                        "author": actor,
                        "created_at": now,
                    }
                },
            },
        )
        return res.modified_count == 1

    @staticmethod
    def get_dashboard_analytics() -> dict[str, Any]:
        """Compute live Dashboard KPIs & distributions directly from MongoDB orders & variant inventory."""
        db = get_db()

        # Classify every real MongoDB order using centralized OrderRepository status helpers
        all_orders = list(db.orders.find({}, {"status": 1, "total_bhd": 1, "items": 1}))
        total_orders = len(all_orders)
        active_revenue_bhd = 0.0
        cancelled_count = 0
        pending_in_progress_count = 0
        bespoke_orders = 0
        status_buckets: dict[str, dict[str, Any]] = {}

        for o in all_orders:
            raw_status = str(o.get("status") or "Pending").strip() or "Pending"
            display_status = OrderRepository.get_admin_status_label(raw_status)
            order_total = float(o.get("total_bhd") or 0.0)

            if OrderRepository.is_cancelled_status(raw_status):
                cancelled_count += 1
            else:
                active_revenue_bhd += order_total

            if OrderRepository.is_in_progress_status(raw_status):
                pending_in_progress_count += 1

            bucket = status_buckets.setdefault(display_status, {"count": 0, "revenue": 0.0})
            bucket["count"] += 1
            bucket["revenue"] += order_total

            for it in o.get("items") or []:
                if isinstance(it, dict) and (
                    it.get("is_bespoke")
                    or (isinstance(it.get("customisation_specs"), dict) and it["customisation_specs"].get("studioVersion"))
                ):
                    bespoke_orders += 1
                    break

        status_breakdown = [
            {
                "status": st,
                "count": status_buckets.get(st, {}).get("count", 0),
                "revenue_bhd": round_bhd(status_buckets.get(st, {}).get("revenue", 0.0)),
            }
            for st in OrderRepository.ALLOWED_STATUSES
        ]

        # Strict variant-derived Inventory metrics (identical to Inventory Listing & Summary)
        active_products = list(db.products.find({"is_archived": {"$ne": True}}))
        active_products_count = len(active_products)
        low_stock_products_all: list[dict[str, Any]] = []
        out_of_stock_products_all: list[dict[str, Any]] = []
        for p in active_products:
            summary = CatalogRepository.compute_product_stock_summary(p)
            p_copy = dict(p)
            p_copy["stock_quantity"] = summary["stock_quantity"]
            p_copy["stock_unverified"] = summary["stock_unverified"]
            p_copy["low_stock_variant_count"] = summary["low_stock_variant_count"]
            p_copy["stock_status"] = summary["stock_status"]
            if summary["stock_status"] in ("out_of_stock", "unverified"):
                out_of_stock_products_all.append(p_copy)
            elif summary["stock_status"] == "low_stock":
                low_stock_products_all.append(p_copy)

        low_stock_products_all.sort(key=lambda x: (int(x.get("stock_quantity", 0)), CatalogRepository._product_name_en(x).lower()))
        out_of_stock_products_all.sort(key=lambda x: CatalogRepository._product_name_en(x).lower())

        total_customers = db.customers.count_documents({})
        active_collections_count = db.collections.count_documents({"is_active": True})
        recent_orders = OrderRepository.list_all_orders(limit=8)

        return {
            "total_orders": total_orders,
            "active_revenue_bhd": round_bhd(active_revenue_bhd),
            "pending_orders_count": pending_in_progress_count,
            "cancelled_orders_count": cancelled_count,
            "bespoke_orders_count": bespoke_orders,
            "active_products_count": active_products_count,
            "low_stock_count": len(low_stock_products_all),
            "out_of_stock_count": len(out_of_stock_products_all),
            "total_customers": total_customers,
            "active_collections_count": active_collections_count,
            "status_breakdown": status_breakdown,
            "low_stock_products": low_stock_products_all[:10],
            "out_of_stock_products": out_of_stock_products_all[:10],
            "recent_orders": recent_orders,
        }


class CustomerRepository:
    """Canonical MongoDB persistence for storefront customers (`abaya_store.customers`)."""

    SAFE_PROJECTION = {"password_hash": 0}

    @staticmethod
    def find_by_phone(phone_e164: str) -> dict[str, Any] | None:
        """
        IT7405 Task 3 (READ WITH PROJECTION): Looks up a customer by indexed `phone_digits`
        using `SAFE_PROJECTION` (`password_hash: 0`) so credential hashes never leave MongoDB.
        """
        db = get_db()
        cleaned = "".join(ch for ch in phone_e164 if ch.isdigit())
        if not cleaned:
            return None
        return db.customers.find_one({"phone_digits": cleaned}, CustomerRepository.SAFE_PROJECTION)

    @staticmethod
    def find_by_email(email: str) -> dict[str, Any] | None:
        db = get_db()
        norm_email = (email or "").strip().lower()
        if not norm_email:
            return None
        return db.customers.find_one({"email": norm_email}, CustomerRepository.SAFE_PROJECTION)

    @staticmethod
    def get_by_id(customer_id: str | ObjectId) -> dict[str, Any] | None:
        """IT7405 Task 3 (READ BY ObjectId): Retrieves the authenticated customer profile safely."""
        oid = parse_object_id(customer_id)
        if not oid:
            return None
        return get_db().customers.find_one({"_id": oid}, CustomerRepository.SAFE_PROJECTION)

    @staticmethod
    def register_customer(
        *,
        full_name: str,
        email: str,
        phone_display: str,
        password: str,
        referral_code: str = "",
        phone_country: str | None = None,
    ) -> dict[str, Any]:
        """
        Register a storefront customer with a PBKDF2 hashed password (strictly role='customer').
        IT7405 Task 3 (CREATE): Called from `/account/signup/` (and `/api/auth/signup/`) to insert
        a customer profile document into `customers` via `insert_one()` (with embedded `addresses`
        and `saved_cards` arrays).
        """
        from .phone_validation import PhoneValidationError, validate_gcc_mobile_number

        db = get_db()
        norm_email = (email or "").strip().lower()
        if not norm_email or "@" not in norm_email:
            raise ValueError("Please enter a valid email address.")
        if not password or len(password) < 8:
            raise ValueError("Password must be at least 8 characters long.")

        try:
            validated_phone = validate_gcc_mobile_number(phone_display, phone_country)
        except PhoneValidationError as exc:
            raise ValueError(str(exc)) from exc

        canonical_phone = validated_phone["e164"]
        cleaned = validated_phone["phone_digits"]
        resolved_country = validated_phone["country_iso"]

        if db.customers.find_one({"email": norm_email}):
            raise ValueError("An account with this email address already exists. Please sign in.")
        if db.admin_users.find_one({"email": norm_email}):
            raise ValueError("Unable to register with this email address.")
        if cleaned and db.customers.find_one({"phone_digits": cleaned, "password_hash": {"$exists": True, "$ne": ""}}):
            raise ValueError("An account with this mobile number already exists. Please sign in.")

        now = datetime.now(timezone.utc)
        password_hash = make_password(password)

        # Upgrade an existing guest customer record matched by phone if it had no password yet
        guest_existing = db.customers.find_one({"phone_digits": cleaned}) if cleaned else None
        if guest_existing and not guest_existing.get("password_hash"):
            db.customers.update_one(
                {"_id": guest_existing["_id"]},
                {
                    "$set": {
                        "full_name": full_name.strip() or guest_existing.get("full_name", "LUNA Member"),
                        "email": norm_email,
                        "phone": canonical_phone,
                        "phone_digits": cleaned,
                        "phone_country": resolved_country,
                        "password_hash": password_hash,
                        "role": "customer",
                        "is_active": True,
                        "referral_code": referral_code.strip(),
                        "updated_at": now,
                    }
                },
            )
            return db.customers.find_one({"_id": guest_existing["_id"]}, CustomerRepository.SAFE_PROJECTION) or guest_existing

        doc: dict[str, Any] = {
            "full_name": full_name.strip() or "LUNA Member",
            "email": norm_email,
            "phone": canonical_phone,
            "phone_digits": cleaned,
            "phone_country": resolved_country,
            "password_hash": password_hash,
            "role": "customer",
            "is_active": True,
            "referral_code": referral_code.strip(),
            "country": validated_phone["country_name"],
            "delivery_location": "",
            "currency": "BHD",
            "language": "en",
            "default_size": "54",
            "order_alerts": True,
            "collection_alerts": True,
            "addresses": [],
            "wallet_balance_bhd": 0.0,
            "saved_cards": [],
            "wallet_transactions": [],
            "last_login_at": now,
            "created_at": now,
            "updated_at": now,
        }

        res = db.customers.insert_one(doc)
        doc["_id"] = res.inserted_id
        doc.pop("password_hash", None)
        return doc

    @staticmethod
    def authenticate_customer(email: str, raw_password: str) -> dict[str, Any] | None:
        """Verify customer email + password against MongoDB `customers` (PBKDF2)."""
        if not email or not raw_password:
            return None
        db = get_db()
        norm_email = email.strip().lower()
        # Never authenticate an account whose email belongs to `admin_users` as an ordinary customer
        if AdminUserRepository.find_by_identifier(norm_email):
            return None
        cust_doc = db.customers.find_one({"email": norm_email})
        if not cust_doc:
            cust_doc = db.customers.find_one(
                {"email": {"$regex": f"^{re.escape(norm_email)}$", "$options": "i"}}
            )
        if not cust_doc:
            return None
        if cust_doc.get("is_active") is False:
            return None
        pw_hash = cust_doc.get("password_hash", "")
        if not pw_hash or not check_password(raw_password, pw_hash):
            return None

        now = datetime.now(timezone.utc)
        db.customers.update_one({"_id": cust_doc["_id"]}, {"$set": {"last_login_at": now}})
        cust_doc["last_login_at"] = now
        cust_doc.pop("password_hash", None)
        return cust_doc

    @staticmethod
    def upsert_customer(
        *,
        full_name: str,
        email: str,
        phone_display: str,
        referral_code: str = "",
        phone_country: str | None = None,
    ) -> dict[str, Any]:
        from .phone_validation import PhoneValidationError, validate_gcc_mobile_number

        db = get_db()
        try:
            validated_phone = validate_gcc_mobile_number(phone_display, phone_country)
        except PhoneValidationError as exc:
            raise ValueError(str(exc)) from exc

        canonical_phone = validated_phone["e164"]
        cleaned = validated_phone["phone_digits"]
        resolved_country = validated_phone["country_iso"]

        now = datetime.now(timezone.utc)
        existing = db.customers.find_one({"phone_digits": cleaned})
        if existing:
            # Never allow unauthenticated guest checkout to overwrite a registered customer's profile
            if existing.get("password_hash"):
                db.customers.update_one({"_id": existing["_id"]}, {"$set": {"updated_at": now}})
                return db.customers.find_one({"_id": existing["_id"]}, CustomerRepository.SAFE_PROJECTION) or existing
            norm_email = (email or "").strip().lower()
            update_doc: dict[str, Any] = {
                "full_name": full_name or existing.get("full_name", "LUNA Member"),
                "phone": canonical_phone,
                "phone_digits": cleaned,
                "phone_country": resolved_country,
                "updated_at": now,
            }
            if norm_email and not db.customers.find_one({"email": norm_email, "_id": {"$ne": existing["_id"]}}):
                update_doc["email"] = norm_email
            db.customers.update_one({"_id": existing["_id"]}, {"$set": update_doc})
            return db.customers.find_one({"_id": existing["_id"]}, CustomerRepository.SAFE_PROJECTION) or existing

        norm_email = (email or "").strip().lower()
        if norm_email and db.customers.find_one({"email": norm_email}):
            norm_email = ""  # Avoid colliding with an existing registered account's unique email index

        doc = {
            "full_name": full_name or "LUNA Member",
            "email": norm_email,
            "phone": canonical_phone,
            "phone_digits": cleaned,
            "phone_country": resolved_country,
            "role": "customer",
            "referral_code": referral_code,
            "country": validated_phone["country_name"],
            "delivery_location": "",
            "currency": "BHD",
            "language": "en",
            "default_size": "54",
            "order_alerts": True,
            "collection_alerts": True,
            "addresses": [],
            "wallet_balance_bhd": 0.0,
            "saved_cards": [],
            "wallet_transactions": [],
            "created_at": now,
            "updated_at": now,
        }
        res = db.customers.insert_one(doc)
        doc["_id"] = res.inserted_id
        return doc

    @staticmethod
    def update_customer(customer_id: ObjectId, updates: dict[str, Any]) -> None:
        from .phone_validation import PhoneValidationError, validate_gcc_mobile_number

        db = get_db()
        # Never permit privilege escalation from customer profile updates
        safe_updates = {k: v for k, v in updates.items() if k not in ("role", "is_staff", "is_superuser", "password_hash")}

        if "email" in safe_updates and str(safe_updates["email"] or "").strip():
            norm_email = str(safe_updates["email"]).strip().lower()
            if db.customers.find_one({"email": norm_email, "_id": {"$ne": customer_id}}):
                raise ValueError("This email address is already registered to another account.")
            if db.admin_users.find_one({"email": norm_email}):
                raise ValueError("This email address cannot be used for a customer profile.")
            safe_updates["email"] = norm_email

        if "phone" in safe_updates and str(safe_updates["phone"] or "").strip():
            try:
                v_phone = validate_gcc_mobile_number(
                    str(safe_updates["phone"]),
                    safe_updates.get("phone_country") or None,
                )
                if db.customers.find_one({"phone_digits": v_phone["phone_digits"], "_id": {"$ne": customer_id}}):
                    raise ValueError("This mobile number is already linked to another account.")
                safe_updates["phone"] = v_phone["e164"]
                safe_updates["phone_digits"] = v_phone["phone_digits"]
                safe_updates["phone_country"] = v_phone["country_iso"]
            except PhoneValidationError as exc:
                raise ValueError(str(exc)) from exc

        if isinstance(safe_updates.get("addresses"), list):
            normalised_addresses = []
            for addr in safe_updates["addresses"]:
                if not isinstance(addr, dict):
                    continue
                addr_copy = {
                    k: v
                    for k, v in addr.items()
                    if k not in ("_id", "customer_id", "owner_id")
                }
                if str(addr_copy.get("phone") or "").strip():
                    try:
                        v_addr = validate_gcc_mobile_number(
                            str(addr_copy["phone"]),
                            addr_copy.get("phone_country") or None,
                        )
                        addr_copy["phone"] = v_addr["e164"]
                        addr_copy["phone_country"] = v_addr["country_iso"]
                    except PhoneValidationError as exc:
                        raise ValueError(str(exc)) from exc
                normalised_addresses.append(addr_copy)
            safe_updates["addresses"] = normalised_addresses

        safe_updates["updated_at"] = datetime.now(timezone.utc)
        try:
            db.customers.update_one({"_id": customer_id}, {"$set": safe_updates})
        except DuplicateKeyError as exc:
            raise ValueError("The updated email or mobile number is already in use by another account.") from exc

    @staticmethod
    def _clean_address_entry(structured_address: dict[str, Any]) -> dict[str, Any]:
        """Strip any client-supplied ownership keys and return a clean address copy."""
        return {
            k: v
            for k, v in dict(structured_address or {}).items()
            if k not in ("_id", "customer_id", "owner_id")
        }

    @staticmethod
    def get_saved_addresses(customer_id: str | ObjectId) -> list[dict[str, Any]]:
        """
        Retrieve saved addresses strictly for the authenticated customer's MongoDB `_id`.
        Always returns a fresh list copy; never reads session or other customers' records.
        """
        oid = parse_object_id(customer_id)
        if not oid:
            return []
        db = get_db()
        cust = db.customers.find_one({"_id": oid}, {"addresses": 1})
        if not cust:
            return []
        raw_addresses = cust.get("addresses") or []
        return [dict(addr) for addr in raw_addresses if isinstance(addr, dict)]

    @staticmethod
    def upsert_saved_address(customer_id: str | ObjectId, structured_address: dict[str, Any]) -> list[dict[str, Any]]:
        """
        Save a structured delivery address onto the authenticated customer's `customers.addresses`
        array strictly scoped by `{"_id": oid}` without creating duplicates.
        Preserves all existing saved addresses and assigns a unique `address_id` to new entries.
        """
        from .addresses import address_dedup_key, format_structured_address

        oid = parse_object_id(customer_id)
        if not oid:
            raise ValueError("A valid authenticated customer ID is required to save an address.")

        existing = CustomerRepository.get_saved_addresses(oid)
        entry = CustomerRepository._clean_address_entry(structured_address)
        entry["formatted_address"] = str(entry.get("formatted_address") or "").strip() or format_structured_address(entry)
        entry.setdefault("label", "Delivery Address")
        # Never allow callers to inject another customer's address_id when creating/upserting
        entry.pop("address_id", None)
        new_key = address_dedup_key(entry)

        matched_idx = None
        for idx, addr in enumerate(existing):
            if isinstance(addr, dict) and address_dedup_key(addr) == new_key:
                matched_idx = idx
                break

        if matched_idx is not None:
            merged = dict(existing[matched_idx])
            existing_id = str(merged.get("address_id") or "").strip()
            merged.update({k: v for k, v in entry.items() if v not in ("", None)})
            merged["address_id"] = existing_id or uuid.uuid4().hex
            existing[matched_idx] = merged
        else:
            entry["address_id"] = uuid.uuid4().hex
            existing.append(entry)

        CustomerRepository.update_customer(oid, {"addresses": existing})
        return CustomerRepository.get_saved_addresses(oid)

    @staticmethod
    def update_saved_address(
        customer_id: str | ObjectId,
        structured_address: dict[str, Any],
        *,
        address_id: str | None = None,
        index: int | None = None,
    ) -> tuple[bool, list[dict[str, Any]]]:
        """
        Update an existing saved address ONLY if it belongs to `customer_id`.
        Rejects cross-account `address_id` values or out-of-range indices without mutating data.
        """
        from .addresses import format_structured_address

        oid = parse_object_id(customer_id)
        if not oid:
            return False, []

        existing = CustomerRepository.get_saved_addresses(oid)
        target_idx: int | None = None
        clean_target_id = str(address_id or "").strip()

        if clean_target_id:
            for idx, addr in enumerate(existing):
                if str(addr.get("address_id") or "").strip() == clean_target_id:
                    target_idx = idx
                    break
        elif index is not None and 0 <= index < len(existing):
            target_idx = index

        if target_idx is None:
            return False, existing

        preserved_id = str(existing[target_idx].get("address_id") or "").strip() or uuid.uuid4().hex
        entry = CustomerRepository._clean_address_entry(structured_address)
        entry["formatted_address"] = str(entry.get("formatted_address") or "").strip() or format_structured_address(entry)
        entry.setdefault("label", "Delivery Address")
        entry["address_id"] = preserved_id
        existing[target_idx] = entry

        CustomerRepository.update_customer(oid, {"addresses": existing})
        return True, CustomerRepository.get_saved_addresses(oid)

    @staticmethod
    def delete_saved_address(
        customer_id: str | ObjectId,
        *,
        address_id: str | None = None,
        index: int | None = None,
    ) -> tuple[bool, list[dict[str, Any]]]:
        """
        Delete an existing saved address ONLY if it belongs to `customer_id`.
        Rejects cross-account `address_id` values or out-of-range indices without mutating data.
        """
        oid = parse_object_id(customer_id)
        if not oid:
            return False, []

        existing = CustomerRepository.get_saved_addresses(oid)
        target_idx: int | None = None
        clean_target_id = str(address_id or "").strip()

        if clean_target_id:
            for idx, addr in enumerate(existing):
                if str(addr.get("address_id") or "").strip() == clean_target_id:
                    target_idx = idx
                    break
        elif index is not None and 0 <= index < len(existing):
            target_idx = index

        if target_idx is None:
            return False, existing

        existing.pop(target_idx)
        CustomerRepository.update_customer(oid, {"addresses": existing})
        return True, CustomerRepository.get_saved_addresses(oid)

    @staticmethod
    def list_customers_with_stats(search: str = "", limit: int = 200) -> list[dict[str, Any]]:
        """List customers for Admin Dashboard with live order counts & spend (no secrets exposed)."""
        db = get_db()
        query: dict[str, Any] = {}
        if search.strip():
            escaped = re.escape(search.strip())
            query["$or"] = [
                {"full_name": {"$regex": escaped, "$options": "i"}},
                {"email": {"$regex": escaped, "$options": "i"}},
                {"phone": {"$regex": escaped, "$options": "i"}},
            ]

        customers = list(
            db.customers.find(query, CustomerRepository.SAFE_PROJECTION)
            .sort("created_at", DESCENDING)
            .limit(limit)
        )
        cust_ids = [c["_id"] for c in customers]
        stats_map: dict[ObjectId, dict[str, Any]] = {}
        if cust_ids:
            agg = db.orders.aggregate(
                [
                    {"$match": {"customer_id": {"$in": cust_ids}}},
                    {
                        "$group": {
                            "_id": "$customer_id",
                            "order_count": {"$sum": 1},
                            "total_spent_bhd": {
                                "$sum": {"$cond": [{"$ne": ["$status", "Cancelled"]}, "$total_bhd", 0]}
                            },
                            "last_order_at": {"$max": "$created_at"},
                        }
                    },
                ]
            )
            stats_map = {row["_id"]: row for row in agg}

        for cust in customers:
            st = stats_map.get(cust["_id"], {})
            cust["order_count"] = st.get("order_count", 0)
            cust["total_spent_bhd"] = round_bhd(st.get("total_spent_bhd", 0.0))
            cust["last_order_at"] = st.get("last_order_at")
        return customers


class AdminUserRepository:
    """
    Strictly separate MongoDB RBAC collection (`abaya_store.admin_users`) for
    Atelier Administrators. Passwords are stored exclusively as PBKDF2-SHA256
    hashes using Django's `make_password` / `check_password`.
    """

    ALLOWED_ROLES = ("super_admin", "atelier_admin", "store_admin", "inventory_manager", "staff")

    @staticmethod
    def find_by_identifier(identifier: str, *, include_hash: bool = False) -> dict[str, Any] | None:
        """Locate an `admin_users` record by email or username (exact lowercase or case-insensitive)."""
        ident = (identifier or "").strip().lower()
        if not ident:
            return None
        db = get_db()
        projection = None if include_hash else {"password_hash": 0}
        doc = db.admin_users.find_one({"$or": [{"username": ident}, {"email": ident}]}, projection)
        if doc:
            return doc
        ci_regex = {"$regex": f"^{re.escape(ident)}$", "$options": "i"}
        return db.admin_users.find_one({"$or": [{"username": ci_regex}, {"email": ci_regex}]}, projection)

    @staticmethod
    def create_or_update_admin(
        *,
        username: str,
        email: str,
        full_name: str,
        password: str,
        role: str = "super_admin",
        is_active: bool = True,
    ) -> dict[str, Any]:
        if role not in AdminUserRepository.ALLOWED_ROLES:
            raise ValueError(f"Invalid admin role: {role}")
        db = get_db()
        now = datetime.now(timezone.utc)
        norm_username = username.strip().lower()
        norm_email = email.strip().lower()
        password_hash = make_password(password)

        existing = db.admin_users.find_one({"$or": [{"username": norm_username}, {"email": norm_email}]})
        if existing:
            db.admin_users.update_one(
                {"_id": existing["_id"]},
                {
                    "$set": {
                        "username": norm_username,
                        "email": norm_email,
                        "full_name": full_name.strip(),
                        "password_hash": password_hash,
                        "role": role,
                        "is_active": bool(is_active),
                        "updated_at": now,
                    }
                },
            )
            doc = db.admin_users.find_one({"_id": existing["_id"]}, {"password_hash": 0})
            return doc or {}

        doc = {
            "username": norm_username,
            "email": norm_email,
            "full_name": full_name.strip(),
            "password_hash": password_hash,
            "role": role,
            "is_active": bool(is_active),
            "last_login_at": None,
            "created_at": now,
            "updated_at": now,
        }
        res = db.admin_users.insert_one(doc)
        doc["_id"] = res.inserted_id
        doc.pop("password_hash", None)
        return doc

    @staticmethod
    def authenticate_admin(identifier: str, raw_password: str) -> dict[str, Any] | None:
        """Verify admin username/email + password against MongoDB `admin_users` (PBKDF2)."""
        if not identifier or not raw_password:
            return None
        db = get_db()
        admin_doc = AdminUserRepository.find_by_identifier(identifier, include_hash=True)
        if not admin_doc:
            return None
        if admin_doc.get("is_active") is not True:
            return None
        if admin_doc.get("role") not in AdminUserRepository.ALLOWED_ROLES:
            return None
        pw_hash = admin_doc.get("password_hash", "")
        if not pw_hash or not check_password(raw_password, pw_hash):
            return None

        now = datetime.now(timezone.utc)
        db.admin_users.update_one({"_id": admin_doc["_id"]}, {"$set": {"last_login_at": now}})
        admin_doc["last_login_at"] = now
        admin_doc.pop("password_hash", None)
        return admin_doc

    @staticmethod
    def get_admin_by_id(admin_id: str | ObjectId | None) -> dict[str, Any] | None:
        oid = parse_object_id(admin_id)
        if not oid:
            return None
        return get_db().admin_users.find_one(
            {"_id": oid, "is_active": True, "role": {"$in": list(AdminUserRepository.ALLOWED_ROLES)}},
            {"password_hash": 0},
        )


class UnifiedAuthRepository:
    """
    Single server-side credential resolver for the unified LUNA Sign-In form.
    Checks MongoDB `admin_users` first (active + authorised role). If an identifier
    belongs to `admin_users`, it is NEVER authenticated as an ordinary customer.
    Never reveals whether an invalid email belongs to an admin or customer account.
    """

    @staticmethod
    def authenticate(identifier: str, raw_password: str) -> dict[str, Any] | None:
        ident = (identifier or "").strip().lower()
        if not ident or not raw_password:
            return None

        # 1. Administrator verification against `admin_users`
        if AdminUserRepository.find_by_identifier(ident):
            admin_doc = AdminUserRepository.authenticate_admin(ident, raw_password)
            if admin_doc:
                return {
                    "account_type": "admin",
                    "role": admin_doc.get("role", "atelier_admin"),
                    "user": admin_doc,
                }
            # Identifier belongs to `admin_users` (wrong password or inactive) — NEVER fall through to customer
            return None

        # 2. Customer verification against `customers`
        cust_doc = CustomerRepository.authenticate_customer(ident, raw_password)
        if cust_doc:
            return {
                "account_type": "customer",
                "role": "customer",
                "user": cust_doc,
            }

        return None


class CustomDesignRepository:
    """MongoDB persistence for customer saved Custom Tailoring designs (`custom_designs`)."""

    @staticmethod
    def save_design(
        *,
        customer_id: ObjectId | None,
        session_key: str,
        raw_spec: dict[str, Any],
        design_name: str = "",
    ) -> dict[str, Any]:
        from apps.catalog.studio_catalog import compute_authoritative_studio_spec

        auth_spec = compute_authoritative_studio_spec(raw_spec)
        if design_name.strip():
            auth_spec["designName"] = design_name.strip()[:80]
        now = datetime.now(timezone.utc)
        doc: dict[str, Any] = {
            "customer_id": customer_id,
            "session_key": session_key or "",
            "name": auth_spec["designName"],
            "spec": auth_spec,
            "preview_image": auth_spec["previewImage"],
            "total_bhd": auth_spec["pricing"]["totalBhd"],
            "created_at": now,
            "updated_at": now,
        }
        res = get_db().custom_designs.insert_one(doc)
        doc["_id"] = res.inserted_id
        return doc

    @staticmethod
    def list_designs(
        customer_id: ObjectId | None,
        session_key: str = "",
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        if not customer_id and not session_key:
            return []
        query: dict[str, Any] = {"customer_id": customer_id} if customer_id else {"session_key": session_key, "customer_id": None}
        docs = list(get_db().custom_designs.find(query).sort("created_at", DESCENDING).limit(limit))
        for d in docs:
            d["id"] = str(d["_id"])
        return docs

    @staticmethod
    def get_design_for_owner(
        design_id: str | ObjectId,
        customer_id: ObjectId | None,
        session_key: str = "",
    ) -> dict[str, Any] | None:
        oid = parse_object_id(design_id)
        if not oid or (not customer_id and not session_key):
            return None
        query: dict[str, Any] = {"_id": oid}
        if customer_id:
            query["$or"] = [{"customer_id": customer_id}, {"session_key": session_key, "customer_id": None}]
        else:
            query["session_key"] = session_key
            query["customer_id"] = None
        doc = get_db().custom_designs.find_one(query)
        if doc:
            doc["id"] = str(doc["_id"])
        return doc

    @staticmethod
    def delete_design_for_owner(
        design_id: str | ObjectId,
        customer_id: ObjectId | None,
        session_key: str = "",
    ) -> bool:
        oid = parse_object_id(design_id)
        if not oid or (not customer_id and not session_key):
            return False
        query: dict[str, Any] = {"_id": oid}
        if customer_id:
            query["$or"] = [{"customer_id": customer_id}, {"session_key": session_key, "customer_id": None}]
        else:
            query["session_key"] = session_key
            query["customer_id"] = None
        res = get_db().custom_designs.delete_one(query)
        return res.deleted_count > 0

    @staticmethod
    def claim_guest_designs_for_customer(session_key: str, customer_id: ObjectId | None) -> int:
        if not session_key or not customer_id:
            return 0
        res = get_db().custom_designs.update_many(
            {"session_key": session_key, "customer_id": None},
            {"$set": {"customer_id": customer_id, "updated_at": datetime.now(timezone.utc)}},
        )
        return int(res.modified_count)



