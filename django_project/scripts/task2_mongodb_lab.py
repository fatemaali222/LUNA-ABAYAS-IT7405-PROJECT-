#!/usr/bin/env python3
"""
IT7405 Coursework Task 2 — Isolated MongoDB Demonstration & Query Analysis Lab.

Target Database: `abaya_store_task2_lab` (STRICTLY ISOLATED FROM PRODUCTION `abaya_store`)

Safety Guarantees:
  1. NEVER connects to, queries, modifies, indexes, or deletes data in the live
     production database (`abaya_store`), and NEVER imports `apps.core.mongo.get_db()`.
  2. Fails safely with `RuntimeError` if `MONGODB_URI` is missing/invalid or if any
     URI path or environment configuration points to `abaya_store` (or any database
     other than `abaya_store_task2_lab`).
  3. Uses synthetic records ONLY, uniquely tagged with `lab_tag` and `lab_run_id`.
  4. Cleans up strictly by `{"lab_tag": LAB_TAG}` inside `abaya_store_task2_lab` in a
     `finally` block — never performs broad `{}` deletes and never drops databases.
  5. Produces 100% genuine MongoDB `explain("executionStats")` outputs comparing a true
     unindexed `COLLSCAN` (after dropping conflicting indexes in `abaya_store_task2_lab`)
     against a true indexed `IXSCAN` (after creating the compound index in
     `abaya_store_task2_lab`) across 160 synthetic products and 160 synthetic orders,
     with explicit runtime validation of the actual winning execution stages.

Requirements Demonstrated (IT7405 Official Brief — Task 2):
  0. Connection verification (`ping`), server version, and isolated database identity
  1. CREATE: `insert_one()` and `insert_many()`
  2. READ: `find_one()`, `find()`, equality matching, projections, sorting, multiple
     conditions, `$and`, `$or`, `$nin`, `$gt`, `$lt`, `$elemMatch`, and `$exists`
     (including `$exists: False`)
  3. UPDATE & REPLACE: `update_one()` (`$inc`, `$set`, `$push`), `update_many()`,
     and `replace_one()` (demonstration-only full-document replacement)
  4. BSON DATA TYPES, EMBEDDING vs REFERENCING, CARDINALITY (1:1 & 1:N), AND MAPPING
     TO REAL LUNA ABAYAS APPLICATION REPOSITORIES
  5. RELEVANT MONGODB INDEXES created and inspected via `index_information()`
  6. TWO GENUINE `explain("executionStats")` ANALYSES (unindexed `COLLSCAN` vs
     indexed `IXSCAN`):
       - Analysis A (`products`): filter `category_id` + `price_bhd` range, sort
         `price_bhd` ascending (`idx_products_category_price`)
       - Analysis B (`orders`): filter `customer_id`, sort `created_at` descending
         (`idx_orders_customer_recent`)
  7. DELETE: `delete_one()` and `delete_many()` strictly scoped to tagged synthetic
     lab records inside `abaya_store_task2_lab`

Usage (run manually from `django_project/` inside your activated `.venv`):
    python scripts/task2_mongodb_lab.py
    # Optional: export full structured JSON results for your IT7405 report
    python scripts/task2_mongodb_lab.py --output task2_lab_output.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from bson import ObjectId
from pymongo import ASCENDING, DESCENDING, MongoClient


# ==============================================================================
# STRICT DATABASE ISOLATION CONSTANTS
# ==============================================================================
LAB_DB_NAME = "abaya_store_task2_lab"
PRODUCTION_DB_NAMES = frozenset({"abaya_store"})
LAB_TAG = "it7405-task2-isolated-lab"
LAB_COLLECTIONS = (
    "collections",
    "categories",
    "products",
    "customers",
    "carts",
    "orders",
)

DJANGO_PROJECT_DIR = Path(__file__).resolve().parent.parent
DOTENV_PATH = DJANGO_PROJECT_DIR / ".env"


# ==============================================================================
# SAFE CONFIGURATION LOADING & ISOLATION GUARDS
# ==============================================================================
def _load_dotenv_values(dotenv_path: Path) -> dict[str, str]:
    """Read key=value pairs from `.env` without modifying process environment."""
    values: dict[str, str] = {}
    if not dotenv_path.is_file():
        return values
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            values[key] = value
    return values


def resolve_isolated_lab_config(
    env: dict[str, str] | None = None,
    dotenv_path: Path | None = DOTENV_PATH,
) -> tuple[str, str]:
    """
    Resolve and validate `(mongodb_uri, db_name)` for the isolated Task 2 lab.

    Raises `RuntimeError` immediately if:
      - `MONGODB_URI` is missing, empty, or does not use `mongodb://` / `mongodb+srv://`.
      - The URI path explicitly targets `abaya_store` or any database other than
        `abaya_store_task2_lab`.
      - `TASK2_LAB_DB_NAME` (if provided) points to `abaya_store` or anything other
        than `abaya_store_task2_lab`.
    """
    dotenv_values = _load_dotenv_values(dotenv_path) if dotenv_path is not None else {}
    effective_env = dict(os.environ) if env is None else dict(env)

    uri = (
        effective_env.get("TASK2_MONGODB_URI")
        or effective_env.get("MONGODB_URI")
        or dotenv_values.get("TASK2_MONGODB_URI")
        or dotenv_values.get("MONGODB_URI")
        or ""
    ).strip()

    if not uri:
        raise RuntimeError(
            "SAFETY ABORT: MONGODB_URI is missing. Configure MONGODB_URI in "
            "django_project/.env (for example: mongodb://127.0.0.1:27017/) before "
            "running the isolated Task 2 lab."
        )

    if not (uri.startswith("mongodb://") or uri.startswith("mongodb+srv://")):
        raise RuntimeError(
            "SAFETY ABORT: MONGODB_URI must start with 'mongodb://' or 'mongodb+srv://'."
        )

    parsed = urlparse(uri)
    uri_db_name = parsed.path.lstrip("/").split("/", 1)[0].strip()
    if uri_db_name:
        if uri_db_name.lower() in PRODUCTION_DB_NAMES:
            raise RuntimeError(
                f"SAFETY ABORT: MONGODB_URI points to production database '{uri_db_name}'. "
                f"Task 2 lab must ONLY target '{LAB_DB_NAME}'. Set TASK2_MONGODB_URI "
                f"without a production database path (or pointing to '{LAB_DB_NAME}')."
            )
        if uri_db_name != LAB_DB_NAME:
            raise RuntimeError(
                f"SAFETY ABORT: MONGODB_URI specifies database '{uri_db_name}', "
                f"which is not the dedicated lab database '{LAB_DB_NAME}'. "
                "Remove the database name from MONGODB_URI or set TASK2_MONGODB_URI to "
                f"target '{LAB_DB_NAME}'."
            )

    requested_db = (
        effective_env.get("TASK2_LAB_DB_NAME")
        or dotenv_values.get("TASK2_LAB_DB_NAME")
        or LAB_DB_NAME
    ).strip()

    if requested_db.lower() in PRODUCTION_DB_NAMES or requested_db != LAB_DB_NAME:
        raise RuntimeError(
            f"SAFETY ABORT: Target database '{requested_db}' is forbidden. "
            f"Task 2 lab is locked strictly to '{LAB_DB_NAME}'."
        )

    return uri, LAB_DB_NAME


def _assert_isolated_db(db: Any) -> None:
    """Hard runtime assertion invoked before every write, index op, or cleanup."""
    db_name = getattr(db, "name", "")
    if db_name != LAB_DB_NAME or db_name.lower() in PRODUCTION_DB_NAMES:
        raise RuntimeError(
            f"SAFETY ABORT: Refusing to execute Task 2 operation on database "
            f"'{db_name}'. Only '{LAB_DB_NAME}' is permitted."
        )


def _connect_isolated_lab_db() -> tuple[MongoClient, Any]:
    """Open a dedicated PyMongo connection strictly to `abaya_store_task2_lab`."""
    uri, db_name = resolve_isolated_lab_config()
    client = MongoClient(
        uri,
        serverSelectionTimeoutMS=5000,
        tz_aware=True,
        tzinfo=timezone.utc,
    )
    db = client[db_name]
    _assert_isolated_db(db)
    return client, db


def _cleanup_tagged_lab_records(db: Any, lab_run_id: str | None = None) -> dict[str, int]:
    """
    Delete ONLY synthetic documents tagged with `LAB_TAG` inside `abaya_store_task2_lab`.
    Never performs unfiltered `{}` deletes and never touches production `abaya_store`.
    """
    _assert_isolated_db(db)
    cleanup_filter: dict[str, Any] = {"lab_tag": LAB_TAG}
    if lab_run_id:
        cleanup_filter["lab_run_id"] = lab_run_id

    deleted_counts: dict[str, int] = {}
    for col_name in LAB_COLLECTIONS:
        res = db[col_name].delete_many(cleanup_filter)
        deleted_counts[col_name] = int(res.deleted_count)
    return deleted_counts


# ==============================================================================
# EXPLAIN("executionStats") HELPERS
# ==============================================================================
def _extract_plan_details(
    winning_plan: dict[str, Any],
    execution_stages: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Walk MongoDB's `winningPlan` tree (with `executionStages` fallback for MongoDB 7/8
    SBE plans) to extract pipeline stages, primary scan stage (`COLLSCAN` or `IXSCAN`),
    index name, and whether an in-memory `SORT` stage occurred.
    """
    stages: list[str] = []
    index_used: str | None = None
    has_in_memory_sort = False
    primary_scan_stage: str | None = None

    def _walk(node: Any) -> None:
        nonlocal index_used, has_in_memory_sort, primary_scan_stage
        if not isinstance(node, dict):
            return
        stage = node.get("stage")
        if stage:
            idx = node.get("indexName")
            stages.append(f"{stage}({idx})" if idx else str(stage))
            if stage == "SORT":
                has_in_memory_sort = True
            if stage in ("COLLSCAN", "IXSCAN"):
                primary_scan_stage = str(stage)
            if idx and index_used is None:
                index_used = str(idx)
        for child_key in ("queryPlan", "inputStage", "outerStage", "innerStage", "thenStage", "elseStage"):
            if child_key in node:
                _walk(node[child_key])
        for child in node.get("inputStages", []) or []:
            _walk(child)

    _walk(winning_plan)
    if primary_scan_stage is None and isinstance(execution_stages, dict):
        _walk(execution_stages)

    return {
        "pipelineStages": stages,
        "executionStage": primary_scan_stage or (stages[-1] if stages else None),
        "indexUsed": index_used,
        "inMemorySortRequired": has_in_memory_sort,
    }


def _summarize_explain(explain_doc: dict[str, Any]) -> dict[str, Any]:
    """Extract genuine MongoDB `queryPlanner` + `executionStats` metrics without fabricating values."""
    planner = explain_doc.get("queryPlanner", {})
    stats = explain_doc.get("executionStats", {})
    winning_plan = planner.get("winningPlan", {})
    execution_stages = stats.get("executionStages")
    plan_details = _extract_plan_details(winning_plan, execution_stages=execution_stages)

    return {
        "executionSuccess": stats.get("executionSuccess"),
        "winningPlan": winning_plan,
        "pipelineStages": plan_details["pipelineStages"],
        "executionStage": plan_details["executionStage"],
        "indexUsed": plan_details["indexUsed"],
        "inMemorySortRequired": plan_details["inMemorySortRequired"],
        "nReturned": stats.get("nReturned"),
        "totalKeysExamined": stats.get("totalKeysExamined"),
        "totalDocsExamined": stats.get("totalDocsExamined"),
        "executionTimeMillis": stats.get("executionTimeMillis"),
    }


def _verify_explain_stage(
    step_label: str,
    summary: dict[str, Any],
    *,
    expected_stage: str,
    expected_index_name: str | None = None,
) -> dict[str, Any]:
    """
    Immediately inspect a single genuine `explain("executionStats")` summary and verify
    whether MongoDB's actual winning plan selected `expected_stage` (`COLLSCAN` or `IXSCAN`)
    and `expected_index_name` (`None` for unindexed `COLLSCAN`, or the exact index name for
    `IXSCAN`). Never alters or fabricates any reported statistic.
    """
    issues: list[str] = []
    actual_success = summary.get("executionSuccess")
    actual_stage = summary.get("executionStage")
    actual_index = summary.get("indexUsed")

    if actual_success is not True:
        issues.append(f"executionSuccess={actual_success!r} (expected True)")
    if actual_stage != expected_stage:
        issues.append(
            f"actual executionStage={actual_stage!r} != expected {expected_stage!r} "
            f"(pipelineStages={summary.get('pipelineStages')})"
        )
    if expected_index_name is None:
        if actual_index is not None:
            issues.append(f"actual indexUsed={actual_index!r} (expected None for COLLSCAN)")
    else:
        if actual_index != expected_index_name:
            issues.append(
                f"actual indexUsed={actual_index!r} != expected {expected_index_name!r}"
            )

    return {
        "step": step_label,
        "passed": len(issues) == 0,
        "expected_stage": expected_stage,
        "actual_stage": actual_stage,
        "expected_index": expected_index_name,
        "actual_index": actual_index,
        "pipeline_stages": summary.get("pipelineStages"),
        "issues": issues,
    }


def _validate_explain_comparison(
    analysis_label: str,
    expected_index_name: str,
    unindexed_summary: dict[str, Any],
    indexed_summary: dict[str, Any],
    unindexed_check: dict[str, Any],
    indexed_check: dict[str, Any],
) -> dict[str, Any]:
    """
    Combine the two independent per-call stage checks (`COLLSCAN` before indexing,
    `IXSCAN` on `expected_index_name` after indexing) with cross-run consistency checks
    (`nReturned > 0`, identical `nReturned`, strictly fewer `totalDocsExamined`).

    Returns a complete validation report WITHOUT raising prematurely so callers can emit
    the genuine MongoDB results first before failing if validation did not pass.
    """
    errors: list[str] = []
    if not unindexed_check["passed"]:
        errors.extend(f"[Unindexed] {msg}" for msg in unindexed_check["issues"])
    if not indexed_check["passed"]:
        errors.extend(f"[Indexed] {msg}" for msg in indexed_check["issues"])

    n_unindexed = unindexed_summary.get("nReturned")
    n_indexed = indexed_summary.get("nReturned")
    if not isinstance(n_indexed, int) or n_indexed <= 0:
        errors.append(f"Expected positive nReturned from query, got {n_indexed!r}.")
    elif n_unindexed != n_indexed:
        errors.append(
            f"Result count mismatch between unindexed ({n_unindexed}) and indexed ({n_indexed}) runs."
        )

    docs_unindexed = unindexed_summary.get("totalDocsExamined")
    docs_indexed = indexed_summary.get("totalDocsExamined")
    if (
        isinstance(docs_unindexed, int)
        and isinstance(docs_indexed, int)
        and not (docs_indexed < docs_unindexed)
    ):
        errors.append(
            f"Expected indexed totalDocsExamined ({docs_indexed}) to be strictly less than "
            f"unindexed totalDocsExamined ({docs_unindexed})."
        )

    return {
        "analysis": analysis_label,
        "validated": len(errors) == 0,
        "unindexed_check": unindexed_check,
        "indexed_check": indexed_check,
        "unindexed_stage_confirmed": unindexed_summary.get("executionStage"),
        "indexed_stage_confirmed": indexed_summary.get("executionStage"),
        "expected_index_confirmed": indexed_summary.get("indexUsed"),
        "nReturned_consistent": n_indexed if n_unindexed == n_indexed else None,
        "totalDocsExamined_before": docs_unindexed,
        "totalDocsExamined_after": docs_indexed,
        "docs_examined_saved": (
            docs_unindexed - docs_indexed
            if isinstance(docs_unindexed, int) and isinstance(docs_indexed, int)
            else None
        ),
        "errors": errors,
    }


def _run_explain_execution_stats(
    db: Any,
    collection_name: str,
    query_filter: dict[str, Any],
    sort_spec: list[tuple[str, int]],
) -> dict[str, Any]:
    """
    Execute MongoDB's natural query planner via `db.command("explain", ...,
    verbosity="executionStats")` WITHOUT forcing `$natural` or manual hints so the
    before/after index comparison is 100% authentic.
    """
    _assert_isolated_db(db)
    find_command = {
        "find": collection_name,
        "filter": query_filter,
        "sort": dict(sort_spec),
    }
    return db.command("explain", find_command, verbosity="executionStats")


def _drop_conflicting_indexes_for_fields(
    db: Any,
    collection_name: str,
    target_fields: set[str],
) -> list[str]:
    """
    Drop any non-`_id_` index inside `abaya_store_task2_lab` whose key specification
    references `target_fields`, ensuring the unindexed baseline truly executes a
    natural `COLLSCAN` with no competing index left over from earlier lab runs.
    """
    _assert_isolated_db(db)
    dropped: list[str] = []
    existing = db[collection_name].index_information()
    for index_name, meta in existing.items():
        if index_name == "_id_":
            continue
        key_fields = {k for k, _ in (meta.get("key") or [])}
        if key_fields & target_fields:
            db[collection_name].drop_index(index_name)
            dropped.append(index_name)
    return dropped


# ==============================================================================
# MAIN IT7405 TASK 2 LAB EXECUTION
# ==============================================================================
def run_task2_lab() -> dict[str, Any]:
    """Run every IT7405 Task 2 requirement against isolated `abaya_store_task2_lab`."""
    client, db = _connect_isolated_lab_db()
    lab_run_id = f"run-{uuid.uuid4().hex[:10]}"
    now = datetime.now(timezone.utc)
    results: dict[str, Any] = {}

    def emit(section_key: str, heading: str, payload: Any) -> None:
        results[section_key] = payload
        print(f"\n{'=' * 78}")
        print(heading)
        print(f"{'=' * 78}")
        print(json.dumps(payload, indent=2, default=str, ensure_ascii=False))

    try:
        # Remove any stale tagged records left over from a previously interrupted lab run
        _cleanup_tagged_lab_records(db)

        # ----------------------------------------------------------------------
        # 0. CONNECTION VERIFICATION & ISOLATION CONFIRMATION
        # ----------------------------------------------------------------------
        ping_res = client.admin.command("ping")
        build_info = client.admin.command("buildInfo")
        emit(
            "0_connection_and_isolation",
            "0. MONGODB CONNECTION & ISOLATED LAB DATABASE IDENTIFICATION",
            {
                "ping_ok": bool(ping_res.get("ok")),
                "mongodb_version": build_info.get("version"),
                "connected_database": db.name,
                "production_database_untouched": "abaya_store",
                "lab_tag": LAB_TAG,
                "lab_run_id": lab_run_id,
            },
        )

        # ----------------------------------------------------------------------
        # 1. CREATE — insert_one() AND insert_many()
        # ----------------------------------------------------------------------
        _assert_isolated_db(db)
        col_insert = db.collections.insert_one(
            {
                "slug": f"lab-eid-capsule-{lab_run_id}",
                "name": {"en": "Eid Capsule (Synthetic Lab)"},
                "description": {"en": "Synthetic collection for IT7405 Task 2."},
                "display_order": 1,
                "is_featured": True,
                "is_active": True,
                "lab_tag": LAB_TAG,
                "lab_run_id": lab_run_id,
                "created_at": now,
                "updated_at": now,
            }
        )
        lab_collection_id = col_insert.inserted_id

        cat_insert = db.categories.insert_one(
            {
                "slug": f"lab-evening-abayas-{lab_run_id}",
                "name": {"en": "Evening Abayas (Synthetic Lab)"},
                "is_active": True,
                "lab_tag": LAB_TAG,
                "lab_run_id": lab_run_id,
                "created_at": now,
                "updated_at": now,
            }
        )
        lab_category_id = cat_insert.inserted_id

        cust_insert = db.customers.insert_one(
            {
                "full_name": "Noura Mohammed (Synthetic Lab)",
                "email": f"noura.{lab_run_id}@example.test",
                "phone": "+973 3300 1001",
                "phone_digits": f"9733300{lab_run_id[-4:]}",
                "role": "customer",
                "country": "Bahrain",
                "currency": "BHD",
                "language": "en",
                "addresses": [
                    {
                        "label": "Home",
                        "city": "Riffa",
                        "block": "912",
                        "road": "1204",
                        "is_default": True,
                    }
                ],
                "lab_tag": LAB_TAG,
                "lab_run_id": lab_run_id,
                "created_at": now,
                "updated_at": now,
            }
        )
        lab_customer_id = cust_insert.inserted_id

        # Referenced relationship: customers -> carts (application-managed 1:1 per logged-in
        # customer via CartRepository upsert on customer_id; not enforced by a unique DB index)
        cart_insert = db.carts.insert_one(
            {
                "customer_id": lab_customer_id,
                "session_key": f"lab-session-{lab_run_id}",
                "items": [
                    {
                        "product_slug": f"lab-mirage-velvet-{lab_run_id}",
                        "size": "54",
                        "colour": "Deep Plum",
                        "quantity": 1,
                        "include_shila": True,
                        "shila_addon_bhd": 3.0,
                    }
                ],
                "wishlist_slugs": [f"lab-sahar-linen-{lab_run_id}"],
                "lab_tag": LAB_TAG,
                "lab_run_id": lab_run_id,
                "updated_at": now,
            }
        )

        slug_one = f"lab-mirage-velvet-{lab_run_id}"
        slug_two = f"lab-sahar-linen-{lab_run_id}"
        slug_three = f"lab-noor-crepe-{lab_run_id}"

        prod_one_insert = db.products.insert_one(
            {
                "slug": slug_one,
                "sku": f"LAB-SKU-001-{lab_run_id}",
                "name": {"en": "Mirage Velvet Abaya"},
                "collection_id": lab_collection_id,
                "category_id": lab_category_id,
                "price_bhd": 55.000,
                "stock_quantity": 20,
                "low_stock_threshold": 5,
                "is_available": True,
                "is_published": True,
                "is_archived": False,
                "style": "Bisht",
                "material": "Velvet",
                "available_sizes": ["52", "54", "56"],
                "available_colours": [
                    {"code": "deep-plum", "label": {"en": "Deep Plum"}, "hex": "#502636"},
                    {"code": "black", "label": {"en": "Midnight Black"}, "hex": "#181818"},
                ],
                "variant_stock": [
                    {"colour": "Deep Plum", "size": "52", "stock_quantity": 10, "low_stock_threshold": 5},
                    {"colour": "Midnight Black", "size": "54", "stock_quantity": 10, "low_stock_threshold": 5},
                ],
                "views": {
                    "front": "/static/images/products/placeholder-front.jpg",
                    "side": "/static/images/products/placeholder-side.jpg",
                    "back": "/static/images/products/placeholder-back.jpg",
                },
                "tags": ["winter", "evening"],
                "lab_tag": LAB_TAG,
                "lab_run_id": lab_run_id,
                "created_at": now,
                "updated_at": now,
            }
        )

        prod_many_insert = db.products.insert_many(
            [
                {
                    "slug": slug_two,
                    "sku": f"LAB-SKU-002-{lab_run_id}",
                    "name": {"en": "Sahar Linen Abaya"},
                    "collection_id": lab_collection_id,
                    "category_id": lab_category_id,
                    "price_bhd": 38.500,
                    "stock_quantity": 12,
                    "low_stock_threshold": 4,
                    "is_available": True,
                    "is_published": True,
                    "is_archived": False,
                    "style": "Open Abaya",
                    "material": "Linen",
                    "available_sizes": ["52", "54", "58"],
                    "available_colours": [
                        {"code": "sand", "label": {"en": "Sand Beige"}, "hex": "#C8B6A2"},
                    ],
                    "variant_stock": [
                        {"colour": "Sand Beige", "size": "52", "stock_quantity": 12, "low_stock_threshold": 4},
                    ],
                    "tags": ["summer", "daily"],
                    "lab_tag": LAB_TAG,
                    "lab_run_id": lab_run_id,
                    "created_at": now,
                    "updated_at": now,
                },
                {
                    "slug": slug_three,
                    "sku": f"LAB-SKU-003-{lab_run_id}",
                    "name": {"en": "Noor Crepe Abaya"},
                    "collection_id": lab_collection_id,
                    "category_id": lab_category_id,
                    "price_bhd": 68.000,
                    "stock_quantity": 3,
                    "low_stock_threshold": 5,
                    "is_available": True,
                    "is_published": True,
                    "is_archived": False,
                    "style": "Cloche",
                    "material": "Crepe",
                    "available_sizes": ["54", "56"],
                    "available_colours": [
                        {"code": "olive", "label": {"en": "Olive Green"}, "hex": "#5E6B52"},
                    ],
                    "variant_stock": [
                        {"colour": "Olive Green", "size": "54", "stock_quantity": 3, "low_stock_threshold": 5},
                    ],
                    # Intentionally omits `seasonal_discount_bhd` and `tags` to demonstrate `$exists`
                    "lab_tag": LAB_TAG,
                    "lab_run_id": lab_run_id,
                    "created_at": now,
                    "updated_at": now,
                },
            ]
        )

        emit(
            "1_create_operations",
            "1. CREATE — insert_one() AND insert_many()",
            {
                "insert_one_collection_id": col_insert.inserted_id,
                "insert_one_category_id": cat_insert.inserted_id,
                "insert_one_customer_id": lab_customer_id,
                "insert_one_cart_id": cart_insert.inserted_id,
                "insert_one_product_id": prod_one_insert.inserted_id,
                "insert_many_product_ids": prod_many_insert.inserted_ids,
            },
        )

        # ----------------------------------------------------------------------
        # 2. READ — Equality, Projection, Sorting, Multi-Condition,
        #    $and, $or, $nin, $gt, $lt, $elemMatch, and $exists
        # ----------------------------------------------------------------------
        base_scope = {"lab_tag": LAB_TAG, "lab_run_id": lab_run_id}

        read_equality_projection = db.products.find_one(
            {"slug": slug_one, **base_scope},
            {"_id": 0, "slug": 1, "name.en": 1, "price_bhd": 1, "stock_quantity": 1},
        )
        read_multi_cond_sorted = list(
            db.products.find(
                {**base_scope, "is_available": True, "is_published": True},
                {"_id": 0, "slug": 1, "name.en": 1, "price_bhd": 1, "stock_quantity": 1},
            ).sort("price_bhd", ASCENDING)
        )
        read_and_gt_lt = list(
            db.products.find(
                {
                    "$and": [
                        base_scope,
                        {"price_bhd": {"$gt": 35.0, "$lt": 60.0}},
                    ]
                },
                {"_id": 0, "slug": 1, "price_bhd": 1},
            )
        )
        read_or = list(
            db.products.find(
                {
                    **base_scope,
                    "$or": [
                        {"material": "Velvet"},
                        {"stock_quantity": {"$lt": 5}},
                    ],
                },
                {"_id": 0, "slug": 1, "material": 1, "stock_quantity": 1},
            )
        )
        read_nin = list(
            db.products.find(
                {**base_scope, "style": {"$nin": ["Bisht", "Cloche"]}},
                {"_id": 0, "slug": 1, "style": 1},
            )
        )
        read_elem_match_colour = list(
            db.products.find(
                {
                    **base_scope,
                    "available_colours": {
                        "$elemMatch": {"code": "deep-plum", "hex": "#502636"}
                    },
                },
                {"_id": 0, "slug": 1, "available_colours": 1},
            )
        )
        read_elem_match_variant = list(
            db.products.find(
                {
                    **base_scope,
                    "variant_stock": {
                        "$elemMatch": {"colour": "Deep Plum", "size": "52", "stock_quantity": {"$gt": 5}}
                    },
                },
                {"_id": 0, "slug": 1, "variant_stock": 1},
            )
        )
        read_exists_false = list(
            db.products.find(
                {**base_scope, "seasonal_discount_bhd": {"$exists": False}},
                {"_id": 0, "slug": 1, "name.en": 1},
            )
        )
        read_exists_true = list(
            db.products.find(
                {**base_scope, "tags": {"$exists": True}},
                {"_id": 0, "slug": 1, "tags": 1},
            )
        )

        emit(
            "2_read_operations",
            "2. READ — Equality, Projection, Sort, $and, $or, $nin, $gt/$lt, $elemMatch, $exists",
            {
                "find_one_equality_and_projection": read_equality_projection,
                "find_multi_condition_sorted_price_asc": read_multi_cond_sorted,
                "and_with_gt_and_lt": read_and_gt_lt,
                "or_velvet_or_low_stock": read_or,
                "nin_excluding_bisht_and_cloche": read_nin,
                "elemMatch_embedded_available_colours": read_elem_match_colour,
                "elemMatch_embedded_variant_stock": read_elem_match_variant,
                "exists_false_missing_seasonal_discount_count": len(read_exists_false),
                "exists_false_slugs": [doc["slug"] for doc in read_exists_false],
                "exists_true_with_tags": read_exists_true,
            },
        )

        # ----------------------------------------------------------------------
        # 3. UPDATE (update_one with $inc/$set/$push, update_many) & REPLACE
        # ----------------------------------------------------------------------
        _assert_isolated_db(db)
        update_one_res = db.products.update_one(
            {"slug": slug_one, **base_scope, "stock_quantity": {"$gte": 2}},
            {
                "$inc": {"stock_quantity": -2},
                "$set": {"price_bhd": 59.000, "updated_at": datetime.now(timezone.utc)},
                "$push": {"tags": "limited-edition"},
            },
        )
        update_many_res = db.products.update_many(
            {**base_scope, "price_bhd": {"$lt": 65.0}},
            {"$set": {"seasonal_discount_bhd": 2.000}},
        )
        # Demonstration-only full-document replacement (in production, LUNA ABAYAS uses
        # targeted `$set` / `$inc` updates to avoid overwriting variant stock).
        replace_one_res = db.products.replace_one(
            {"slug": slug_three, **base_scope},
            {
                "slug": slug_three,
                "sku": f"LAB-SKU-003-{lab_run_id}",
                "name": {"en": "Noor Crepe Abaya (Revised Lab Edition)"},
                "collection_id": lab_collection_id,
                "category_id": lab_category_id,
                "price_bhd": 64.500,
                "stock_quantity": 10,
                "low_stock_threshold": 5,
                "is_available": True,
                "is_published": True,
                "is_archived": False,
                "style": "Cloche",
                "material": "Japanese Crepe",
                "available_sizes": ["52", "54", "56"],
                "available_colours": [
                    {"code": "olive", "label": {"en": "Olive Green"}, "hex": "#5E6B52"},
                ],
                "variant_stock": [
                    {"colour": "Olive Green", "size": "54", "stock_quantity": 10, "low_stock_threshold": 5},
                ],
                "lab_tag": LAB_TAG,
                "lab_run_id": lab_run_id,
                "created_at": now,
                "updated_at": datetime.now(timezone.utc),
            },
        )
        updated_doc_check = db.products.find_one(
            {"slug": slug_one, **base_scope},
            {"_id": 0, "slug": 1, "price_bhd": 1, "stock_quantity": 1, "tags": 1, "seasonal_discount_bhd": 1},
        )

        emit(
            "3_update_and_replace",
            "3. UPDATE (update_one: $inc/$set/$push, update_many) & REPLACE (replace_one)",
            {
                "update_one_matched": update_one_res.matched_count,
                "update_one_modified": update_one_res.modified_count,
                "update_one_resulting_doc": updated_doc_check,
                "update_many_matched": update_many_res.matched_count,
                "update_many_modified": update_many_res.modified_count,
                "replace_one_matched": replace_one_res.matched_count,
                "replace_one_modified": replace_one_res.modified_count,
            },
        )

        # ----------------------------------------------------------------------
        # 4. BSON DATA TYPES (PYTHON vs BSON), DATA MODELLING & REAL APP MAPPING
        # ----------------------------------------------------------------------
        inspected_prod = db.products.find_one({"slug": slug_one, **base_scope}) or {}
        bson_type_rows = list(
            db.products.aggregate(
                [
                    {"$match": {"slug": slug_one, **base_scope}},
                    {
                        "$project": {
                            "_id": 0,
                            "_id_bson": {"$type": "$_id"},
                            "collection_id_bson": {"$type": "$collection_id"},
                            "slug_bson": {"$type": "$slug"},
                            "price_bhd_bson": {"$type": "$price_bhd"},
                            "stock_quantity_bson": {"$type": "$stock_quantity"},
                            "is_available_bson": {"$type": "$is_available"},
                            "created_at_bson": {"$type": "$created_at"},
                            "name_bson": {"$type": "$name"},
                            "available_sizes_bson": {"$type": "$available_sizes"},
                            "variant_stock_bson": {"$type": "$variant_stock"},
                        }
                    },
                ]
            )
        )
        server_bson_types = bson_type_rows[0] if bson_type_rows else {}

        emit(
            "4_bson_types_and_data_modelling",
            "4. BSON DATA TYPES (PYTHON vs BSON STORAGE), EMBEDDING vs REFERENCING & CARDINALITY",
            {
                "live_field_type_inspection": {
                    "_id": {
                        "python_runtime_type": type(inspected_prod.get("_id")).__name__,
                        "mongodb_bson_storage_type": server_bson_types.get("_id_bson", "objectId"),
                    },
                    "collection_id": {
                        "python_runtime_type": type(inspected_prod.get("collection_id")).__name__,
                        "mongodb_bson_storage_type": server_bson_types.get("collection_id_bson", "objectId"),
                    },
                    "slug": {
                        "python_runtime_type": type(inspected_prod.get("slug")).__name__,
                        "mongodb_bson_storage_type": server_bson_types.get("slug_bson", "string"),
                    },
                    "price_bhd": {
                        "python_runtime_type": type(inspected_prod.get("price_bhd")).__name__,
                        "mongodb_bson_storage_type": server_bson_types.get("price_bhd_bson", "double"),
                    },
                    "stock_quantity": {
                        "python_runtime_type": type(inspected_prod.get("stock_quantity")).__name__,
                        "mongodb_bson_storage_type": server_bson_types.get("stock_quantity_bson", "int"),
                    },
                    "is_available": {
                        "python_runtime_type": type(inspected_prod.get("is_available")).__name__,
                        "mongodb_bson_storage_type": server_bson_types.get("is_available_bson", "bool"),
                    },
                    "created_at": {
                        "python_runtime_type": type(inspected_prod.get("created_at")).__name__,
                        "mongodb_bson_storage_type": server_bson_types.get("created_at_bson", "date"),
                    },
                    "name": {
                        "python_runtime_type": type(inspected_prod.get("name")).__name__,
                        "mongodb_bson_storage_type": server_bson_types.get("name_bson", "object"),
                    },
                    "available_sizes": {
                        "python_runtime_type": type(inspected_prod.get("available_sizes")).__name__,
                        "mongodb_bson_storage_type": server_bson_types.get("available_sizes_bson", "array"),
                    },
                    "variant_stock": {
                        "python_runtime_type": type(inspected_prod.get("variant_stock")).__name__,
                        "mongodb_bson_storage_type": server_bson_types.get("variant_stock_bson", "array"),
                    },
                },
                "bson_data_types_explained": [
                    {
                        "bson_type": "ObjectId (BSON `objectId`, 12-byte identifier)",
                        "python_type": "bson.objectid.ObjectId",
                        "fields_in_luna_abayas": ["_id", "collection_id", "category_id", "customer_id", "product_id"],
                        "why_used": "Globally unique, compact primary keys and cross-collection references with an embedded creation timestamp.",
                    },
                    {
                        "bson_type": "String (BSON `string`, UTF-8)",
                        "python_type": "str",
                        "fields_in_luna_abayas": ["slug", "sku", "order_number", "status", "phone_digits", "name.en", "available_sizes[]"],
                        "why_used": "Stores URL slugs, English UTF-8 product titles and descriptions, SKUs, workflow status labels, and normalized GCC phone digits.",
                    },
                    {
                        "bson_type": "Double (BSON `double`, 64-bit IEEE 754 floating-point)",
                        "python_type": "float",
                        "fields_in_luna_abayas": ["price_bhd", "subtotal_bhd", "delivery_charge_bhd", "total_bhd", "inventory_materials.stock_quantity (metres)"],
                        "why_used": "Represents Bahraini Dinar (BHD, 3-decimal) monetary amounts for range queries ($gte/$lte) and fractional Shila fabric lengths in metres.",
                    },
                    {
                        "bson_type": "Integer — Int32 / Int64 (BSON `int` 32-bit signed; BSON `long` 64-bit signed when outside ±2,147,483,647)",
                        "python_type": "int (Python arbitrary-precision int serialized by PyMongo as BSON `int` / Int32 for normal counts, or `long` / Int64 via bson.Int64 / >32-bit values)",
                        "fields_in_luna_abayas": ["stock_quantity (finished units)", "low_stock_threshold", "variant_stock[].stock_quantity", "order.items[].quantity", "collections.display_order", "sales_count"],
                        "why_used": "Exact whole-number counts supporting atomic `$inc` stock deductions/restorations and numeric collection ordering.",
                    },
                    {
                        "bson_type": "Boolean (BSON `bool`)",
                        "python_type": "bool",
                        "fields_in_luna_abayas": ["is_available", "is_published", "is_archived", "is_featured", "stock_deducted", "include_shila"],
                        "why_used": "Compact true/false state flags for storefront visibility, featured collections, Shila add-on toggles, and idempotent stock deduction guards.",
                    },
                    {
                        "bson_type": "Date (BSON `date`, 64-bit UTC milliseconds since Unix epoch)",
                        "python_type": "datetime.datetime (timezone-aware UTC via tz_aware=True)",
                        "fields_in_luna_abayas": ["created_at", "updated_at", "status_history[].updated_at"],
                        "why_used": "Enables chronological sorting and compound indexing (e.g. idx_orders_customer_recent) across timezones before converting to Asia/Bahrain for display.",
                    },
                    {
                        "bson_type": "Embedded Document (BSON `object`)",
                        "python_type": "dict",
                        "fields_in_luna_abayas": ["name.{en}", "views.{front,side,back}", "colour_views.<colour>", "orders.customer_snapshot"],
                        "why_used": "Co-locates tightly coupled 1:1 sub-structures inside the parent document so a single read returns structured labels, imagery, or immutable checkout details.",
                    },
                    {
                        "bson_type": "Array — scalar & array of embedded documents (BSON `array`)",
                        "python_type": "list (list[str] or list[dict])",
                        "fields_in_luna_abayas": ["available_sizes", "tags", "available_colours", "variant_stock", "order.items", "status_history", "customers.addresses"],
                        "why_used": "Stores bounded multi-valued attributes and nested line items directly inside their aggregate root, queried atomically with `$elemMatch` and `$push`.",
                    },
                ],
                "relationships_and_cardinality": {
                    "one_to_one_embedded": [
                        "products (1) -> views.{front,side,back} (1) and name.{en} (1) (strictly 1:1 co-located metadata read with every product)",
                        "orders (1) -> customer_snapshot (1) (immutable 1:1 snapshot of recipient name, phone, and address captured at checkout)",
                    ],
                    "non_enforced_referenced_cart_relationship": [
                        (
                            "customers -> carts via carts.customer_id: NOT a database-enforced 1:1 "
                            "relationship. In `apps/core/mongo.py`, `idx_carts_customer_id` is a "
                            "non-unique sparse index (`sparse=True`, without `unique=True`). "
                            "`CartRepository.save_cart_items()` and `save_wishlist_slugs()` intend "
                            "one active cart per signed-in customer via application-level "
                            "`update_one({'customer_id': customer_id}, ..., upsert=True)` and "
                            "`merge_guest_cart_into_customer()`, while anonymous guest carts store "
                            "`customer_id: None` keyed by `session_key`. Because MongoDB does not "
                            "enforce uniqueness on `carts.customer_id`, multiple cart documents for "
                            "the same customer_id are technically possible at the database layer "
                            "(strict 1:1 enforcement would require auditing production `carts` for "
                            "duplicates before adding a partial unique index on ObjectId customer_id)."
                        ),
                    ],
                    "one_to_many_referenced": [
                        "collections (1) -> products (N) via products.collection_id",
                        "categories (1) -> products (N) via products.category_id",
                        "customers (1) -> orders (N) via orders.customer_id (orders grow unboundedly over time)",
                    ],
                    "one_to_many_embedded": [
                        "orders (1) -> items (N) & status_history (N) (preserves immutable price/colour/size/Shila snapshot at checkout)",
                        "products (1) -> variant_stock (N) & available_colours (N) (loaded atomically on product detail & storefront cards)",
                        "customers (1) -> addresses (N) (bounded delivery book read in one query during checkout)",
                    ],
                },
                "real_website_repository_cross_reference": {
                    "product_create_and_edit": "apps/core/repositories.py -> CatalogRepository.create_product(), update_product()",
                    "product_storefront_catalogue_and_queries": "apps/core/repositories.py -> CatalogRepository.filter_catalogue() (/categories/) & CatalogRepository.query_products() (/ & /products/<slug>/)",
                    "variant_stock_updates": "apps/core/repositories.py -> CatalogRepository.update_product_stock() & apps/core/inventory_repository.py -> InventoryRepository.adjust_finished_abaya_stock() (writes audit logs to inventory_logs)",
                    "customer_registration_and_lookup": "apps/core/repositories.py -> CustomerRepository.register_customer(), authenticate_customer(), find_by_phone(), find_by_email(), get_by_id()",
                    "cart_persistence_and_merge": "apps/core/repositories.py -> CartRepository.get_cart_doc(), save_cart_items(), merge_guest_cart_into_customer()",
                    "order_checkout_history_and_status": "apps/core/repositories.py -> OrderRepository.create_order(), get_customer_orders(), update_order_status()",
                },
            },
        )

        # ----------------------------------------------------------------------
        # 5. RELEVANT MONGODB INDEXES IN ISOLATED LAB DATABASE
        # ----------------------------------------------------------------------
        _assert_isolated_db(db)
        db.products.create_index([("slug", ASCENDING)], unique=True, name="idx_products_slug_unique")
        db.products.create_index(
            [("collection_id", ASCENDING), ("is_available", ASCENDING), ("price_bhd", ASCENDING)],
            name="idx_products_collection_avail_price",
        )
        db.products.create_index(
            [("category_id", ASCENDING), ("price_bhd", ASCENDING)],
            name="idx_products_category_price",
        )
        db.customers.create_index(
            [("phone_digits", ASCENDING)],
            unique=True,
            sparse=True,
            name="idx_customers_phone_unique",
        )
        db.carts.create_index([("customer_id", ASCENDING)], sparse=True, name="idx_carts_customer_id")
        db.orders.create_index([("order_number", ASCENDING)], unique=True, name="idx_orders_number_unique")
        db.orders.create_index(
            [("customer_id", ASCENDING), ("created_at", DESCENDING)],
            name="idx_orders_customer_recent",
        )

        lab_index_inventory = {
            cname: list(db[cname].index_information().keys())
            for cname in ("products", "customers", "carts", "orders")
        }
        emit(
            "5_relevant_indexes",
            "5. RELEVANT MONGODB INDEXES CREATED IN `abaya_store_task2_lab`",
            {
                "indexes_by_collection": lab_index_inventory,
                "index_justifications": {
                    "idx_products_slug_unique": "Enforces unique storefront product URLs and supports O(log n) lookup on /products/<slug>/.",
                    "idx_products_collection_avail_price": "Supports collection catalogue pages filtering by collection_id and is_available with price sorting.",
                    "idx_products_category_price": "Directly supports Analysis A and CatalogRepository.query_products() / filter_catalogue() by matching category_id equality first and traversing price_bhd in ascending index order (eliminating COLLSCAN and blocking in-memory SORT).",
                    "idx_customers_phone_unique": "Enforces unique normalized GCC customer phone numbers and speeds up login/OTP lookups.",
                    "idx_carts_customer_id": "Non-unique sparse index speeding up cart lookup by customer_id while allowing anonymous guest carts with customer_id=None.",
                    "idx_orders_number_unique": "Enforces unique human-readable order numbers and accelerates order tracking queries.",
                    "idx_orders_customer_recent": "Directly supports Analysis B and OrderRepository.get_customer_orders() on /account/ by matching customer_id equality and returning orders pre-sorted by created_at descending without an in-memory SORT.",
                },
            },
        )

        # ----------------------------------------------------------------------
        # 6A. GENUINE EXPLAIN("executionStats") #1 — PRODUCTS (COLLSCAN vs IXSCAN)
        # ----------------------------------------------------------------------
        # Seed 160 synthetic products across 8 synthetic categories (20 per category)
        # with prices spanning 25.000–95.000 BHD (~4% selectivity for target filter)
        # so unindexed COLLSCAN vs indexed IXSCAN is unmistakable to the query planner.
        _assert_isolated_db(db)
        bench_category_ids = [lab_category_id] + [ObjectId() for _ in range(7)]
        target_category_id = bench_category_ids[1]

        synthetic_products_batch: list[dict[str, Any]] = []
        for idx in range(160):
            cat_ref = bench_category_ids[idx % len(bench_category_ids)]
            price_val = round(25.0 + ((idx * 7) % 71), 3)  # 25.000 to 95.000 BHD
            synthetic_products_batch.append(
                {
                    "slug": f"lab-bench-abaya-{lab_run_id}-{idx:03d}",
                    "sku": f"LAB-BENCH-{lab_run_id}-{idx:03d}",
                    "name": {"en": f"Lab Benchmark Abaya #{idx + 1}"},
                    "collection_id": lab_collection_id,
                    "category_id": cat_ref,
                    "price_bhd": price_val,
                    "stock_quantity": 10,
                    "low_stock_threshold": 5,
                    "is_available": True,
                    "is_published": True,
                    "is_archived": False,
                    "style": "Open Abaya" if idx % 2 == 0 else "Bisht",
                    "material": "Crepe",
                    "lab_tag": LAB_TAG,
                    "lab_run_id": lab_run_id,
                    "created_at": now - timedelta(hours=idx),
                    "updated_at": now,
                }
            )
        db.products.insert_many(synthetic_products_batch)

        # Matches the exact storefront visibility + category + price-range + ascending-price sort
        # query pattern in `CatalogRepository.query_products()` (and the category/price/sort filter
        # path in `CatalogRepository.filter_catalogue()` on `/categories/`).
        query_a_filter = {
            "is_archived": {"$ne": True},
            "is_published": {"$ne": False},
            "category_id": target_category_id,
            "price_bhd": {"$gte": 35.0, "$lte": 55.0},
        }
        query_a_sort = [("price_bhd", ASCENDING)]

        # Step 1: Drop any index referencing category_id or price_bhd in `abaya_store_task2_lab`
        # so the natural query planner genuinely evaluates an unindexed collection scan.
        dropped_a_indexes = _drop_conflicting_indexes_for_fields(
            db, "products", {"category_id", "price_bhd"}
        )
        raw_explain_a_unindexed = _run_explain_execution_stats(
            db, "products", query_a_filter, query_a_sort
        )
        summary_a_unindexed = _summarize_explain(raw_explain_a_unindexed)
        check_a_unindexed = _verify_explain_stage(
            "Analysis A — Unindexed baseline",
            summary_a_unindexed,
            expected_stage="COLLSCAN",
            expected_index_name=None,
        )

        # Step 2: Create the compound index in `abaya_store_task2_lab` and re-run explain
        db.products.create_index(
            [("category_id", ASCENDING), ("price_bhd", ASCENDING)],
            name="idx_products_category_price",
        )
        raw_explain_a_indexed = _run_explain_execution_stats(
            db, "products", query_a_filter, query_a_sort
        )
        summary_a_indexed = _summarize_explain(raw_explain_a_indexed)
        check_a_indexed = _verify_explain_stage(
            "Analysis A — Indexed run",
            summary_a_indexed,
            expected_stage="IXSCAN",
            expected_index_name="idx_products_category_price",
        )

        # Combine both independent stage checks and cross-run consistency verification
        validation_a = _validate_explain_comparison(
            analysis_label="Analysis A (products: visibility + category_id + price_bhd range/sort)",
            expected_index_name="idx_products_category_price",
            unindexed_summary=summary_a_unindexed,
            indexed_summary=summary_a_indexed,
            unindexed_check=check_a_unindexed,
            indexed_check=check_a_indexed,
        )

        # Restore companion collection/price index after Analysis A completes
        db.products.create_index(
            [("collection_id", ASCENDING), ("is_available", ASCENDING), ("price_bhd", ASCENDING)],
            name="idx_products_collection_avail_price",
        )

        emit(
            "6a_explain_products_category_price",
            "6A. EXPLAIN('executionStats') #1 — products (storefront visibility + category_id + price_bhd range/sort)",
            {
                "dataset_size_in_lab_products": db.products.count_documents({"lab_tag": LAB_TAG}),
                "dropped_indexes_before_unindexed_run": dropped_a_indexes,
                "query_filter": {
                    "is_archived": {"$ne": True},
                    "is_published": {"$ne": False},
                    "category_id": str(target_category_id),
                    "price_bhd": {"$gte": 35.0, "$lte": 55.0},
                },
                "sort": {"price_bhd": 1},
                "supporting_index": "idx_products_category_price (category_id: 1, price_bhd: 1)",
                "without_index_actual": summary_a_unindexed,
                "with_index_actual": summary_a_indexed,
                "stage_validation": validation_a,
                "real_website_usage": (
                    "Exact storefront query pattern from `apps/core/repositories.py` -> "
                    "`CatalogRepository.query_products()` (`is_archived != True`, `is_published != False`, "
                    "`category_id`, `price_bhd` `$gte`/`$lte`, sorted by `price_bhd` ascending) and "
                    "the category + price + Low-to-High sort path of `CatalogRepository.filter_catalogue()` on `/categories/`."
                ),
                "observed_result_summary": (
                    f"Unindexed stage={summary_a_unindexed['executionStage']} "
                    f"(index={summary_a_unindexed['indexUsed']}, "
                    f"inMemorySort={summary_a_unindexed['inMemorySortRequired']}, "
                    f"docsExamined={summary_a_unindexed['totalDocsExamined']}, "
                    f"nReturned={summary_a_unindexed['nReturned']}) vs "
                    f"Indexed stage={summary_a_indexed['executionStage']} "
                    f"(index={summary_a_indexed['indexUsed']}, "
                    f"inMemorySort={summary_a_indexed['inMemorySortRequired']}, "
                    f"keysExamined={summary_a_indexed['totalKeysExamined']}, "
                    f"docsExamined={summary_a_indexed['totalDocsExamined']}, "
                    f"nReturned={summary_a_indexed['nReturned']})."
                ),
                "execution_plan_explanation": {
                    "execution_plan_before_index": (
                        f"Without a supporting index, MongoDB executed {summary_a_unindexed['executionStage']} "
                        f"(stages: {summary_a_unindexed['pipelineStages']}; "
                        f"inMemorySortRequired={summary_a_unindexed['inMemorySortRequired']})."
                    ),
                    "execution_plan_after_index": (
                        f"With idx_products_category_price, MongoDB executed {summary_a_indexed['executionStage']} "
                        f"(stages: {summary_a_indexed['pipelineStages']}; "
                        f"inMemorySortRequired={summary_a_indexed['inMemorySortRequired']})."
                    ),
                    "index_used": {
                        "before": summary_a_unindexed["indexUsed"],
                        "after": summary_a_indexed["indexUsed"],
                    },
                    "documents_examined": {
                        "before": summary_a_unindexed["totalDocsExamined"],
                        "after": summary_a_indexed["totalDocsExamined"],
                        "keys_examined_after": summary_a_indexed["totalKeysExamined"],
                        "documents_returned": summary_a_indexed["nReturned"],
                        "documents_saved": validation_a["docs_examined_saved"],
                    },
                    "how_index_supports_query": (
                        "The compound key (category_id: 1, price_bhd: 1) narrows directly to the target "
                        "category equality predicate first and then walks the B-tree slice for "
                        "35.0 <= price_bhd <= 55.0 already ordered by price_bhd ascending, avoiding "
                        "both a full collection scan and an in-memory SORT stage."
                    ),
                },
            },
        )
        if not validation_a["validated"]:
            raise RuntimeError(
                "EXPLAIN STAGE VALIDATION FAILED for Analysis A (see actual MongoDB output above): "
                + " | ".join(validation_a["errors"])
            )

        # ----------------------------------------------------------------------
        # 6B. GENUINE EXPLAIN("executionStats") #2 — ORDERS (COLLSCAN vs IXSCAN)
        # ----------------------------------------------------------------------
        # Seed 160 synthetic orders across 10 synthetic customers (16 orders each = 10% selectivity)
        _assert_isolated_db(db)
        bench_customer_ids = [lab_customer_id] + [ObjectId() for _ in range(9)]
        target_customer_id = bench_customer_ids[0]

        synthetic_orders_batch: list[dict[str, Any]] = []
        statuses = ("Pending", "Confirmed / Processing", "Out for Delivery", "Delivered")
        for idx in range(160):
            cust_ref = bench_customer_ids[idx % len(bench_customer_ids)]
            created_ts = now - timedelta(hours=idx * 3)
            synthetic_orders_batch.append(
                {
                    "order_number": f"LAB-ORD-{lab_run_id}-{idx:04d}",
                    "customer_id": cust_ref,
                    "customer_snapshot": {
                        "full_name": f"Lab Customer #{(idx % 10) + 1}",
                        "phone": f"+973 3300 10{(idx % 10) + 1:02d}",
                    },
                    "items": [
                        {
                            "product_slug": slug_one,
                            "name_en": "Mirage Velvet Abaya",
                            "colour": "Deep Plum",
                            "size": "54",
                            "quantity": 1,
                            "unit_price_bhd": 59.0,
                            "include_shila": idx % 2 == 0,
                            "line_total_bhd": 62.0 if idx % 2 == 0 else 59.0,
                        }
                    ],
                    "item_count": 1,
                    "subtotal_bhd": 62.0 if idx % 2 == 0 else 59.0,
                    "delivery_charge_bhd": 0.0,
                    "total_bhd": 62.0 if idx % 2 == 0 else 59.0,
                    "status": statuses[idx % len(statuses)],
                    "status_history": [
                        {"status": "Pending", "updated_at": created_ts, "actor": "System"}
                    ],
                    "lab_tag": LAB_TAG,
                    "lab_run_id": lab_run_id,
                    "created_at": created_ts,
                    "updated_at": created_ts,
                }
            )
        db.orders.insert_many(synthetic_orders_batch)

        # Matches `OrderRepository.get_customer_orders()` verbatim:
        # `db.orders.find({"customer_id": customer_id}).sort("created_at", DESCENDING)`
        query_b_filter = {"customer_id": target_customer_id}
        query_b_sort = [("created_at", DESCENDING)]

        # Step 1: Drop any index referencing customer_id or created_at in `abaya_store_task2_lab`
        # so the natural query planner genuinely evaluates an unindexed collection scan.
        dropped_b_indexes = _drop_conflicting_indexes_for_fields(
            db, "orders", {"customer_id", "created_at"}
        )
        raw_explain_b_unindexed = _run_explain_execution_stats(
            db, "orders", query_b_filter, query_b_sort
        )
        summary_b_unindexed = _summarize_explain(raw_explain_b_unindexed)
        check_b_unindexed = _verify_explain_stage(
            "Analysis B — Unindexed baseline",
            summary_b_unindexed,
            expected_stage="COLLSCAN",
            expected_index_name=None,
        )

        # Step 2: Create the compound index in `abaya_store_task2_lab` and re-run explain
        db.orders.create_index(
            [("customer_id", ASCENDING), ("created_at", DESCENDING)],
            name="idx_orders_customer_recent",
        )
        raw_explain_b_indexed = _run_explain_execution_stats(
            db, "orders", query_b_filter, query_b_sort
        )
        summary_b_indexed = _summarize_explain(raw_explain_b_indexed)
        check_b_indexed = _verify_explain_stage(
            "Analysis B — Indexed run",
            summary_b_indexed,
            expected_stage="IXSCAN",
            expected_index_name="idx_orders_customer_recent",
        )

        # Combine both independent stage checks and cross-run consistency verification
        validation_b = _validate_explain_comparison(
            analysis_label="Analysis B (orders: customer_id sorted by created_at DESC)",
            expected_index_name="idx_orders_customer_recent",
            unindexed_summary=summary_b_unindexed,
            indexed_summary=summary_b_indexed,
            unindexed_check=check_b_unindexed,
            indexed_check=check_b_indexed,
        )

        emit(
            "6b_explain_orders_customer_recent",
            "6B. EXPLAIN('executionStats') #2 — orders (customer_id sorted by created_at DESC)",
            {
                "dataset_size_in_lab_orders": db.orders.count_documents({"lab_tag": LAB_TAG}),
                "dropped_indexes_before_unindexed_run": dropped_b_indexes,
                "query_filter": {"customer_id": str(target_customer_id)},
                "sort": {"created_at": -1},
                "supporting_index": "idx_orders_customer_recent (customer_id: 1, created_at: -1)",
                "without_index_actual": summary_b_unindexed,
                "with_index_actual": summary_b_indexed,
                "stage_validation": validation_b,
                "real_website_usage": (
                    "Exact customer order-history query from `apps/core/repositories.py` -> "
                    "`OrderRepository.get_customer_orders()` on `/account/` "
                    "(`db.orders.find({'customer_id': customer_id}).sort('created_at', DESCENDING)`)."
                ),
                "observed_result_summary": (
                    f"Unindexed stage={summary_b_unindexed['executionStage']} "
                    f"(index={summary_b_unindexed['indexUsed']}, "
                    f"inMemorySort={summary_b_unindexed['inMemorySortRequired']}, "
                    f"docsExamined={summary_b_unindexed['totalDocsExamined']}, "
                    f"nReturned={summary_b_unindexed['nReturned']}) vs "
                    f"Indexed stage={summary_b_indexed['executionStage']} "
                    f"(index={summary_b_indexed['indexUsed']}, "
                    f"inMemorySort={summary_b_indexed['inMemorySortRequired']}, "
                    f"keysExamined={summary_b_indexed['totalKeysExamined']}, "
                    f"docsExamined={summary_b_indexed['totalDocsExamined']}, "
                    f"nReturned={summary_b_indexed['nReturned']})."
                ),
                "execution_plan_explanation": {
                    "execution_plan_before_index": (
                        f"Without a supporting index, MongoDB executed {summary_b_unindexed['executionStage']} "
                        f"(stages: {summary_b_unindexed['pipelineStages']}; "
                        f"inMemorySortRequired={summary_b_unindexed['inMemorySortRequired']})."
                    ),
                    "execution_plan_after_index": (
                        f"With idx_orders_customer_recent, MongoDB executed {summary_b_indexed['executionStage']} "
                        f"(stages: {summary_b_indexed['pipelineStages']}; "
                        f"inMemorySortRequired={summary_b_indexed['inMemorySortRequired']})."
                    ),
                    "index_used": {
                        "before": summary_b_unindexed["indexUsed"],
                        "after": summary_b_indexed["indexUsed"],
                    },
                    "documents_examined": {
                        "before": summary_b_unindexed["totalDocsExamined"],
                        "after": summary_b_indexed["totalDocsExamined"],
                        "keys_examined_after": summary_b_indexed["totalKeysExamined"],
                        "documents_returned": summary_b_indexed["nReturned"],
                        "documents_saved": validation_b["docs_examined_saved"],
                    },
                    "how_index_supports_query": (
                        "The compound key (customer_id: 1, created_at: -1) locates only the target "
                        "customer's order entries and reads them already sorted newest-first by "
                        "created_at descending, avoiding both a full collection scan and an in-memory SORT."
                    ),
                },
            },
        )
        if not validation_b["validated"]:
            raise RuntimeError(
                "EXPLAIN STAGE VALIDATION FAILED for Analysis B (see actual MongoDB output above): "
                + " | ".join(validation_b["errors"])
            )

        # ----------------------------------------------------------------------
        # 7. DELETE — delete_one() AND delete_many() ON TAGGED LAB RECORDS ONLY
        # ----------------------------------------------------------------------
        _assert_isolated_db(db)
        del_one_prod = db.products.delete_one({"slug": slug_one, **base_scope})
        del_many_prods = db.products.delete_many(base_scope)
        del_many_orders = db.orders.delete_many(base_scope)
        del_one_cart = db.carts.delete_one({"customer_id": lab_customer_id, **base_scope})
        del_one_cust = db.customers.delete_one({"_id": lab_customer_id, **base_scope})
        del_one_cat = db.categories.delete_one({"_id": lab_category_id, **base_scope})
        del_one_col = db.collections.delete_one({"_id": lab_collection_id, **base_scope})

        emit(
            "7_delete_operations",
            "7. DELETE — delete_one() AND delete_many() (Tagged Synthetic Lab Records Only)",
            {
                "delete_one_product": del_one_prod.deleted_count,
                "delete_many_remaining_lab_products": del_many_prods.deleted_count,
                "delete_many_lab_orders": del_many_orders.deleted_count,
                "delete_one_lab_cart": del_one_cart.deleted_count,
                "delete_one_lab_customer": del_one_cust.deleted_count,
                "delete_one_lab_category": del_one_cat.deleted_count,
                "delete_one_lab_collection": del_one_col.deleted_count,
            },
        )
        return results
    finally:
        # Guaranteed cleanup of any tagged lab records even if an error occurs mid-run
        try:
            _cleanup_tagged_lab_records(db, lab_run_id=lab_run_id)
        finally:
            client.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the isolated IT7405 Task 2 MongoDB lab against "
            f"`{LAB_DB_NAME}` (never touches production `abaya_store`)."
        )
    )
    parser.add_argument(
        "--output",
        default="",
        help="Optional path to write the full genuine JSON output for report evidence.",
    )
    args = parser.parse_args()

    results = run_task2_lab()
    if args.output:
        dest = Path(args.output)
        dest.write_text(
            json.dumps(results, indent=2, default=str, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"\nSaved genuine Task 2 lab JSON output to: {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
