"""
MongoDB Connection Manager & Canonical Index Definitions for `abaya_store`.

All LUNA Abayas business collections live natively in MongoDB via PyMongo:
  - `customers`   : Registered storefront customer profiles & preferences
  - `admin_users` : Separate RBAC administrator accounts (PBKDF2 hashed passwords)
  - `collections` : Seasonal / curated storefront collections (1:N with products)
  - `categories`  : Garment categories (1:N with products)
  - `products`    : Ready-to-wear & customisable abayas with stock control
  - `carts`       : Persistent shopping carts & wishlists (guest & customer)
  - `orders`      : Immutable order snapshots, status history, & internal notes
"""

from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ASCENDING, DESCENDING, TEXT, MongoClient
from pymongo.database import Database
from pymongo.errors import PyMongoError

logger = logging.getLogger(__name__)
BAHRAIN_TZ = ZoneInfo("Asia/Bahrain")


def _get_mongo_config() -> tuple[str, str]:
    """Read MongoDB URI and database name from Django settings or environment."""
    try:
        from django.conf import settings

        if settings.configured:
            return (
                getattr(settings, "MONGODB_URI", "mongodb://127.0.0.1:27017/"),
                getattr(settings, "MONGODB_DB_NAME", "abaya_store"),
            )
    except Exception:
        pass
    return (
        os.environ.get("MONGODB_URI", "mongodb://127.0.0.1:27017/"),
        os.environ.get("MONGODB_DB_NAME", "abaya_store"),
    )


@lru_cache(maxsize=1)
def get_mongo_client() -> MongoClient:
    """
    Return a cached thread-safe PyMongo MongoClient instance (UTC-aware datetimes).
    IT7405 Task 3: Single shared PyMongo connection pool used by all live LUNA ABAYAS
    repositories so Django views query MongoDB directly without SQLite.
    """
    uri, _ = _get_mongo_config()
    return MongoClient(uri, serverSelectionTimeoutMS=5000, tz_aware=True, tzinfo=timezone.utc)


def get_db() -> Database:
    """
    Return the production `abaya_store` MongoDB database handle.
    IT7405 Task 3: Powers all live storefront and Atelier Admin CRUD operations.
    (Note: The isolated Task 2 lab script NEVER calls get_db(); it targets `abaya_store_task2_lab`.)
    """
    _, db_name = _get_mongo_config()
    return get_mongo_client()[db_name]


def ping_mongodb() -> dict[str, Any]:
    """Verify live MongoDB connectivity and return server metadata."""
    client = get_mongo_client()
    client.admin.command("ping")
    info = client.server_info()
    _, db_name = _get_mongo_config()
    return {
        "ok": True,
        "database": db_name,
        "server_version": info.get("version", "unknown"),
    }


def parse_object_id(value: str | ObjectId | None) -> ObjectId | None:
    """Safely convert a string to a BSON ObjectId; returns None if invalid."""
    if value is None:
        return None
    if isinstance(value, ObjectId):
        return value
    try:
        return ObjectId(str(value))
    except (InvalidId, TypeError):
        return None


def make_slug(value: str) -> str:
    """Create a URL-safe lowercase slug from an English title or identifier."""
    cleaned = re.sub(r"[^a-zA-Z0-9\s-]", "", (value or "").strip().lower())
    cleaned = re.sub(r"[\s_-]+", "-", cleaned).strip("-")
    return cleaned or f"item-{str(ObjectId())[-6:]}"


def ensure_utc_aware(value: Any) -> Any:
    """
    Ensure any naive MongoDB UTC datetime is explicitly tagged with UTC tzinfo.
    Already timezone-aware datetimes are returned unchanged to prevent double conversion.
    """
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    return value


def to_bahrain_datetime(value: Any) -> datetime | None:
    """Convert a UTC (naive or aware) datetime into Bahrain local time (Asia/Bahrain, UTC+3)."""
    if not isinstance(value, datetime):
        return None
    return ensure_utc_aware(value).astimezone(BAHRAIN_TZ)


def format_bahrain_datetime(value: Any, fmt: str = "%d %b %Y, %I:%M %p") -> str:
    """Format a datetime in Bahrain local time (Asia/Bahrain, UTC+3)."""
    bh_dt = to_bahrain_datetime(value)
    if bh_dt is None:
        return str(value or "")
    return bh_dt.strftime(fmt)


def serialize_doc(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    """Convert BSON ObjectIds recursively into strings and normalize datetimes as UTC-aware."""
    if doc is None:
        return None
    output: dict[str, Any] = {}
    for key, val in doc.items():
        if isinstance(val, ObjectId):
            output[key] = str(val)
        elif isinstance(val, datetime):
            output[key] = ensure_utc_aware(val)
        elif isinstance(val, list):
            output[key] = [
                serialize_doc(item)
                if isinstance(item, dict)
                else (
                    str(item)
                    if isinstance(item, ObjectId)
                    else (ensure_utc_aware(item) if isinstance(item, datetime) else item)
                )
                for item in val
            ]
        elif isinstance(val, dict):
            output[key] = serialize_doc(val)
        else:
            output[key] = val
    return output


def ensure_indexes(db: Database | None = None) -> dict[str, list[str]]:
    """
    Create canonical production and coursework query-analysis indexes across `abaya_store`.
    Safe to call repeatedly (idempotent in MongoDB).
    """
    database = db or get_db()
    created: dict[str, list[str]] = {}

    # 1. Customers (canonical storefront customer collection)
    created["customers"] = [
        database.customers.create_index([("phone_digits", ASCENDING)], unique=True, sparse=True, name="idx_customers_phone_unique"),
        database.customers.create_index(
            [("email", ASCENDING)],
            unique=True,
            partialFilterExpression={"email": {"$type": "string", "$gt": ""}},
            name="idx_customers_email_unique",
        ),
        database.customers.create_index([("created_at", DESCENDING)], name="idx_customers_created"),
    ]

    # 2. Admin Users (strictly separate RBAC collection for Atelier Admin Dashboard)
    created["admin_users"] = [
        database.admin_users.create_index([("username", ASCENDING)], unique=True, name="idx_admins_username_unique"),
        database.admin_users.create_index([("email", ASCENDING)], unique=True, name="idx_admins_email_unique"),
        database.admin_users.create_index([("role", ASCENDING), ("is_active", ASCENDING)], name="idx_admins_role_active"),
    ]

    # 3. Collections & Categories
    created["collections"] = [
        database.collections.create_index([("slug", ASCENDING)], unique=True, name="idx_collections_slug_unique"),
        database.collections.create_index(
            [("is_active", ASCENDING), ("display_order", ASCENDING)],
            name="idx_collections_active_order",
        ),
        database.collections.create_index(
            [("is_active", ASCENDING), ("is_featured", DESCENDING), ("display_order", ASCENDING)],
            name="idx_collections_featured_order",
        ),
    ]
    created["categories"] = [
        database.categories.create_index([("slug", ASCENDING)], unique=True, name="idx_categories_slug_unique"),
        database.categories.create_index(
            [("is_active", ASCENDING), ("name.en", ASCENDING)],
            name="idx_categories_active_name",
        ),
    ]

    # 4. Products (collection/category filters, stock alerts, audit review, & bilingual text search)
    created["products"] = [
        database.products.create_index([("slug", ASCENDING)], unique=True, name="idx_products_slug_unique"),
        database.products.create_index(
            [("sku", ASCENDING)],
            unique=True,
            partialFilterExpression={"sku": {"$type": "string", "$gt": ""}},
            name="idx_products_sku_unique",
        ),
        database.products.create_index(
            [("collection_id", ASCENDING), ("is_available", ASCENDING), ("price_bhd", ASCENDING)],
            name="idx_products_collection_avail_price",
        ),
        # IT7405 Task 2 Analysis A & Task 3: Compound index supporting storefront category + price range
        # filtering with ascending price sort (IXSCAN instead of COLLSCAN + in-memory SORT).
        database.products.create_index(
            [("category_id", ASCENDING), ("price_bhd", ASCENDING)],
            name="idx_products_category_price",
        ),
        database.products.create_index(
            [("category_id", ASCENDING), ("is_available", ASCENDING)],
            name="idx_products_category_avail",
        ),
        database.products.create_index(
            [("is_archived", ASCENDING), ("stock_quantity", ASCENDING)],
            name="idx_products_stock_level",
        ),
        database.products.create_index(
            [("is_archived", ASCENDING), ("needs_admin_review", ASCENDING)],
            name="idx_products_needs_review",
        ),
        database.products.create_index(
            [
                ("name.en", TEXT),
                ("name.ar", TEXT),
                ("description.en", TEXT),
                ("fabric_summary.en", TEXT),
                ("material", TEXT),
                ("style", TEXT),
            ],
            name="idx_products_text_search",
        ),
    ]

    # 5. Carts (persisted in MongoDB by customer_id or guest session_key)
    created["carts"] = [
        database.carts.create_index([("customer_id", ASCENDING)], sparse=True, name="idx_carts_customer_id"),
        database.carts.create_index([("session_key", ASCENDING)], sparse=True, name="idx_carts_session_key"),
        database.carts.create_index([("updated_at", DESCENDING)], name="idx_carts_updated_at"),
    ]

    # 6. Orders (unique order_number, customer history, admin status filter, checkout deduplication)
    created["orders"] = [
        database.orders.create_index([("order_number", ASCENDING)], unique=True, name="idx_orders_number_unique"),
        # IT7405 Task 2 Analysis B & Task 3: Compound index supporting customer order history
        # queries (/account/?section=orders) filtered by customer_id and sorted newest-first.
        database.orders.create_index(
            [("customer_id", ASCENDING), ("created_at", DESCENDING)],
            name="idx_orders_customer_recent",
        ),
        database.orders.create_index(
            [("status", ASCENDING), ("created_at", DESCENDING)],
            name="idx_orders_status_recent",
        ),
        database.orders.create_index(
            [("customer_id", ASCENDING), ("checkout_token", ASCENDING)],
            unique=True,
            partialFilterExpression={"checkout_token": {"$type": "string", "$gt": ""}},
            name="idx_orders_checkout_dedup",
        ),
        database.orders.create_index(
            [("shila_stock_deducted", ASCENDING), ("shila_stock_restored", ASCENDING)],
            name="idx_orders_shila_stock_flags",
        ),
    ]

    # 8. Inventory Audit Logs (finished abaya stock updates, receipts, deductions, restorations)
    created["inventory_logs"] = [
        database.inventory_logs.create_index([("product_id", ASCENDING), ("created_at", DESCENDING)], name="idx_inv_logs_product"),
        database.inventory_logs.create_index([("created_at", DESCENDING)], name="idx_inv_logs_recent"),
        database.inventory_logs.create_index(
            [("submission_token", ASCENDING)],
            unique=True,
            partialFilterExpression={"submission_token": {"$type": "string", "$gt": ""}},
            name="idx_inv_logs_submission_token",
        ),
    ]

    # 9. Raw Materials Inventory (fabrics by colour, embellishments & independent Shila colours)
    created["inventory_materials"] = [
        database.inventory_materials.create_index([("material_key", ASCENDING)], unique=True, name="idx_inv_mat_key_unique"),
        database.inventory_materials.create_index([("category", ASCENDING), ("material_type", ASCENDING), ("colour", ASCENDING)], name="idx_inv_mat_cat_type_colour"),
        database.inventory_materials.create_index([("stock_quantity", ASCENDING)], name="idx_inv_mat_stock"),
    ]
    canonical_idx_name = ensure_inventory_canonical_unique_index(database)
    if canonical_idx_name:
        created["inventory_materials"].append(canonical_idx_name)

    # 10. Material Purchases & Receipts (immutable receipt ledger per purchase event)
    created["material_purchases"] = [
        database.material_purchases.create_index([("material_id", ASCENDING), ("purchase_date", DESCENDING), ("created_at", DESCENDING)], name="idx_mat_purch_material"),
        database.material_purchases.create_index([("created_at", DESCENDING)], name="idx_mat_purch_recent"),
        database.material_purchases.create_index(
            [("submission_token", ASCENDING)],
            unique=True,
            partialFilterExpression={"submission_token": {"$type": "string", "$gt": ""}},
            name="idx_mat_purch_submission_token",
        ),
    ]

    # 11. Material Stock Movements (full audit trail for purchases & manual adjustments)
    created["material_stock_movements"] = [
        database.material_stock_movements.create_index([("material_id", ASCENDING), ("created_at", DESCENDING)], name="idx_mat_mov_material"),
        database.material_stock_movements.create_index([("material_category", ASCENDING), ("created_at", DESCENDING)], name="idx_mat_mov_category"),
        database.material_stock_movements.create_index([("created_at", DESCENDING)], name="idx_mat_mov_recent"),
        database.material_stock_movements.create_index(
            [("submission_token", ASCENDING)],
            unique=True,
            partialFilterExpression={"submission_token": {"$type": "string", "$gt": ""}},
            name="idx_mat_mov_submission_token",
        ),
    ]

    # 11. Shop Filters Management (storefront sidebar filter configuration)
    created["shop_filter_groups"] = [
        database.shop_filter_groups.create_index([("group_key", ASCENDING)], unique=True, name="idx_shop_filter_groups_key_unique"),
        database.shop_filter_groups.create_index([("is_active", ASCENDING), ("display_order", ASCENDING)], name="idx_shop_filter_groups_order"),
    ]

    return created


def ensure_inventory_canonical_unique_index(db: Database | None = None) -> str | None:
    """
    Create a MongoDB-level unique partial index on `inventory_materials.canonical_identity`
    so duplicate Shila colours or duplicate fabric-and-colour records cannot be inserted.
    Safe to call repeatedly; returns None only if legacy duplicate documents have not yet
    been reconciled (reconciliation calls this again right after merging duplicates).
    """
    database = db if db is not None else get_db()
    try:
        return database.inventory_materials.create_index(
            [("canonical_identity", ASCENDING)],
            unique=True,
            partialFilterExpression={"canonical_identity": {"$type": "string", "$gt": ""}},
            name="idx_inv_mat_canonical_unique",
        )
    except PyMongoError as exc:
        logger.warning("Deferred canonical_identity unique index creation: %s", exc)
        return None


