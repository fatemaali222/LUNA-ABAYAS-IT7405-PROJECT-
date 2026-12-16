"""
Shop Filters Management Repository (`shop_filter_groups` collection in MongoDB `abaya_store`).

Maintains strict separation between three distinct systems:
  1. Categories (`db.categories`)   : Classify actual product types.
  2. Collections (`db.collections`) : Group abayas into curated collections & occasions.
  3. Shop Filters (`db.shop_filter_groups`) : Control storefront sidebar filter visibility,
     labels, display order, expanded/collapsed state, and control types WITHOUT duplicating
     categories/collections or mutating/deleting underlying product records.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from pymongo import ASCENDING

from .mongo import get_db, make_slug

ALLOWED_CONTROL_TYPES = (
    "checkbox",
    "colour_swatch",
    "price_range",
    "availability",
)

GROUP_ALLOWED_CONTROLS: dict[str, tuple[str, ...]] = {
    "categories": ("checkbox",),
    "collections": ("checkbox",),
    "style": ("checkbox",),
    "sleeve": ("checkbox",),
    "colour": ("colour_swatch", "checkbox"),
    "material": ("checkbox",),
    "price": ("price_range",),
    "availability": ("availability", "checkbox"),
}

CUSTOM_GROUP_ALLOWED_CONTROLS: tuple[str, ...] = ("checkbox", "colour_swatch")

RESERVED_FILTER_PARAMS: frozenset[str] = frozenset(
    {
        "q",
        "sort",
        "page",
        "min_price",
        "max_price",
        "price",
        "category",
        "categories",
        "collection",
        "collections",
        "style",
        "sleeve",
        "colour",
        "material",
        "availability",
    }
)

DEFAULT_COLOUR_HEX_MAP: dict[str, str] = {
    "black": "#1E1D1C",
    "midnight black": "#1E1D1C",
    "white": "#F3EFEA",
    "ivory cream": "#F3EFEA",
    "ivory": "#F3EFEA",
    "beige": "#DCCAB4",
    "sand beige": "#DCCAB4",
    "warm taupe": "#A89687",
    "brown": "#593D2F",
    "espresso brown": "#4A3228",
    "grey": "#84858A",
    "gray": "#84858A",
    "pink": "#C695A1",
    "dusty rose": "#C695A1",
    "purple": "#502636",
    "deep plum": "#502636",
    "plum": "#502636",
    "burgundy": "#651D37",
    "burgundy wine": "#651D37",
    "blue": "#273B59",
    "deep blue": "#273B59",
    "navy": "#273B59",
    "green": "#364B3A",
    "olive green": "#556046",
}

DEFAULT_ATTRIBUTE_SUGGESTIONS: dict[str, list[str]] = {
    "style": [
        "Open Abaya",
        "Closed Abaya",
        "Kimono",
        "Butterfly",
        "Straight Cut",
        "Flared Abaya",
    ],
    "sleeve": [
        "Regular Sleeves",
        "Wide Sleeves",
        "Bell Sleeves",
        "Cuffed Sleeves",
    ],
    "material": [
        "Crepe",
        "Linen",
        "Chiffon",
        "Satin",
        "Nida",
        "Velvet",
        "Wool Blend",
    ],
    "colour": [
        "Black",
        "White",
        "Beige",
        "Brown",
        "Grey",
        "Pink",
        "Purple",
        "Burgundy",
        "Blue",
        "Green",
    ],
}

INITIAL_FILTER_GROUP_SPECS: list[dict[str, Any]] = [
    {
        "group_key": "categories",
        "label": "Categories",
        "description": "Linked to product types in Categories Management.",
        "source_type": "categories",
        "param_name": "category",
        "product_field": "category_id",
        "control_type": "checkbox",
        "display_order": 1,
        "is_active": True,
        "is_expanded_default": True,
        "supports_custom_options": False,
        "options": [],
    },
    {
        "group_key": "collections",
        "label": "Occasions / Collections",
        "description": "Linked to existing Collections (e.g., Winter, University, Wedding, Eid, Ramadan).",
        "source_type": "collections",
        "param_name": "collection",
        "product_field": "collection_id",
        "control_type": "checkbox",
        "display_order": 2,
        "is_active": True,
        "is_expanded_default": True,
        "supports_custom_options": False,
        "options": [],
    },
    {
        "group_key": "style",
        "label": "Abaya Style",
        "description": "Derived from real product styles plus any custom style options added by Admin.",
        "source_type": "product_attribute",
        "param_name": "style",
        "product_field": "style",
        "control_type": "checkbox",
        "display_order": 3,
        "is_active": True,
        "is_expanded_default": True,
        "supports_custom_options": True,
        "options": [],
    },
    {
        "group_key": "sleeve",
        "label": "Sleeves",
        "description": "Derived from real product sleeve styles plus any custom sleeve options.",
        "source_type": "product_attribute",
        "param_name": "sleeve",
        "product_field": "sleeve_type",
        "control_type": "checkbox",
        "display_order": 4,
        "is_active": True,
        "is_expanded_default": True,
        "supports_custom_options": True,
        "options": [],
    },
    {
        "group_key": "colour",
        "label": "Colours",
        "description": "Derived from real product colour variants with visual colour swatches.",
        "source_type": "product_colours",
        "param_name": "colour",
        "product_field": "available_colours",
        "control_type": "colour_swatch",
        "display_order": 5,
        "is_active": True,
        "is_expanded_default": True,
        "supports_custom_options": True,
        "options": [],
    },
    {
        "group_key": "material",
        "label": "Materials",
        "description": "Derived from real product fabrics & materials plus any custom material options.",
        "source_type": "product_attribute",
        "param_name": "material",
        "product_field": "material",
        "control_type": "checkbox",
        "display_order": 6,
        "is_active": True,
        "is_expanded_default": True,
        "supports_custom_options": True,
        "options": [],
    },
    {
        "group_key": "price",
        "label": "Price Range (BHD)",
        "description": "Uses real product prices for minimum and maximum BHD filtering.",
        "source_type": "price_range",
        "param_name": "price",
        "product_field": "price_bhd",
        "control_type": "price_range",
        "display_order": 7,
        "is_active": True,
        "is_expanded_default": True,
        "supports_custom_options": False,
        "options": [],
    },
    {
        "group_key": "availability",
        "label": "Availability",
        "description": "Uses live product availability and inventory quantities (never contradicts stock).",
        "source_type": "availability",
        "param_name": "availability",
        "product_field": "stock_quantity",
        "control_type": "availability",
        "display_order": 8,
        "is_active": True,
        "is_expanded_default": True,
        "supports_custom_options": False,
        "options": [
            {
                "option_key": "in_stock",
                "value": "in_stock",
                "label": "In Stock",
                "display_order": 1,
                "is_active": True,
                "show_when_empty": True,
                "is_custom": False,
            },
            {
                "option_key": "out_of_stock",
                "value": "out_of_stock",
                "label": "Out of Stock",
                "display_order": 2,
                "is_active": True,
                "show_when_empty": True,
                "is_custom": False,
            },
        ],
    },
]

_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _normalize_option_key(value: str) -> str:
    return make_slug(str(value or "").strip())


def _clean_hex(raw_hex: str | None, fallback_name: str = "") -> str:
    candidate = str(raw_hex or "").strip()
    if _HEX_RE.match(candidate):
        return candidate.upper()
    return DEFAULT_COLOUR_HEX_MAP.get(str(fallback_name or "").strip().lower(), "#4B3B40")


def _is_product_in_stock(product: dict[str, Any]) -> bool:
    from .repositories import CatalogRepository

    return bool(CatalogRepository.compute_product_availability(product)["in_stock"])


def _clean_assigned_slugs(raw_slugs: Any) -> list[str]:
    """Deduplicate and normalize product slugs assigned explicitly to a filter option."""
    if not raw_slugs:
        return []
    if isinstance(raw_slugs, str):
        raw_iter = [part.strip() for part in raw_slugs.split(",")]
    elif isinstance(raw_slugs, (list, tuple, set)):
        raw_iter = list(raw_slugs)
    else:
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_iter:
        slug = str(item or "").strip()
        low = slug.lower()
        if not slug or low in seen:
            continue
        seen.add(low)
        cleaned.append(slug)
    return cleaned


def _extract_product_colours(product: dict[str, Any]) -> list[tuple[str, str]]:
    """Return list of `(colour_label, hex_code)` tuples from a product document."""
    results: list[tuple[str, str]] = []
    seen: set[str] = set()
    for entry in product.get("available_colours") or []:
        if isinstance(entry, dict):
            raw_lbl = entry.get("label")
            if isinstance(raw_lbl, dict):
                label = str(raw_lbl.get("en") or entry.get("code") or "").strip()
            else:
                label = str(raw_lbl or entry.get("code") or "").strip()
            raw_hex = str(entry.get("hex") or "").strip()
        else:
            label = str(entry or "").strip()
            raw_hex = ""
        if not label:
            continue
        key = label.lower()
        if key in seen:
            continue
        seen.add(key)
        results.append((label, _clean_hex(raw_hex, label)))
    return results


class ShopFiltersRepository:
    """MongoDB-native repository for storefront Shop Filters Management."""

    @staticmethod
    def ensure_default_filter_groups(db: Any = None) -> None:
        """
        Non-destructively ensure all 8 canonical Shop Filter groups exist in
        `db.shop_filter_groups` using `$setOnInsert`. Never overwrites admin edits.
        """
        database = db if db is not None else get_db()
        now = datetime.now(timezone.utc)
        for spec in INITIAL_FILTER_GROUP_SPECS:
            doc = dict(spec)
            doc["options"] = [dict(o) for o in spec.get("options", [])]
            doc["created_at"] = now
            doc["updated_at"] = now
            database.shop_filter_groups.update_one(
                {"group_key": spec["group_key"]},
                {"$setOnInsert": doc},
                upsert=True,
            )

    @staticmethod
    def get_group_doc(group_key: str, db: Any = None) -> dict[str, Any] | None:
        database = db if db is not None else get_db()
        ShopFiltersRepository.ensure_default_filter_groups(db=database)
        clean_key = str(group_key or "").strip().lower()
        if not clean_key:
            return None
        return database.shop_filter_groups.find_one({"group_key": clean_key})

    @staticmethod
    def create_filter_group(
        *,
        label: str,
        description: str = "",
        control_type: str = "checkbox",
        display_order: int | None = None,
        is_active: bool = True,
        is_expanded_default: bool = True,
        db: Any = None,
    ) -> dict[str, Any]:
        """
        Create a new custom Shop Filter group (e.g. 'Occasion Fit', 'Embellishment', 'Season Edit')
        whose options match abayas via explicit Admin abaya assignment.
        """
        database = db if db is not None else get_db()
        ShopFiltersRepository.ensure_default_filter_groups(db=database)

        clean_label = str(label or "").strip()[:80]
        if len(clean_label) < 2:
            raise ValueError("Filter group name must be at least 2 characters.")

        group_key = make_slug(clean_label)
        if not group_key or group_key in RESERVED_FILTER_PARAMS:
            raise ValueError(
                f"The filter group key '{group_key or clean_label}' is reserved by an existing built-in filter. "
                "Please choose a distinct group name."
            )

        if database.shop_filter_groups.find_one({"$or": [{"group_key": group_key}, {"param_name": group_key}]}):
            raise ValueError(f"A filter group with key '{group_key}' already exists.")

        clean_control = str(control_type or "checkbox").strip()
        if clean_control not in CUSTOM_GROUP_ALLOWED_CONTROLS:
            raise ValueError(
                f"Control type '{clean_control}' is not supported for custom filter groups. "
                f"Allowed: {', '.join(CUSTOM_GROUP_ALLOWED_CONTROLS)}."
            )

        if display_order is None:
            existing_groups = list(database.shop_filter_groups.find({}, {"display_order": 1}))
            max_order = max((int(g.get("display_order", 0) or 0) for g in existing_groups), default=8)
            resolved_order = max_order + 1
        else:
            resolved_order = max(0, min(999, int(display_order)))

        now = datetime.now(timezone.utc)
        doc = {
            "group_key": group_key,
            "label": clean_label,
            "description": str(description or "").strip()[:240]
            or "Custom filter group matched via explicit abaya assignment in Atelier Admin.",
            "source_type": "custom_assignment",
            "param_name": group_key,
            "product_field": "",
            "control_type": clean_control,
            "display_order": resolved_order,
            "is_active": bool(is_active),
            "is_expanded_default": bool(is_expanded_default),
            "supports_custom_options": True,
            "supports_product_assignment": True,
            "is_custom_group": True,
            "options": [],
            "created_at": now,
            "updated_at": now,
        }
        database.shop_filter_groups.insert_one(doc)
        return ShopFiltersRepository.get_filter_group_detail(group_key, db=database) or doc

    @staticmethod
    def _load_live_catalog_snapshot(db: Any) -> dict[str, Any]:
        """Load non-archived products, categories, and collections for live option derivation."""
        collections_all = list(db.collections.find({}).sort([("display_order", ASCENDING), ("name.en", ASCENDING)]))
        categories_all = list(db.categories.find({}).sort([("name.en", ASCENDING)]))

        active_col_ids = {c["_id"] for c in collections_all if c.get("is_active", True)}
        inactive_col_ids = {c["_id"] for c in collections_all if not c.get("is_active", True)}

        all_products = list(db.products.find({"is_archived": {"$ne": True}}))
        # Storefront-visible products exclude unpublished products and products in inactive collections
        visible_products = [
            p
            for p in all_products
            if p.get("is_published", True) is not False and p.get("collection_id") not in inactive_col_ids
        ]

        return {
            "collections_all": collections_all,
            "collections_active": [c for c in collections_all if c.get("is_active", True)],
            "active_col_ids": active_col_ids,
            "categories_all": categories_all,
            "categories_active": [c for c in categories_all if c.get("is_active", True)],
            "products": visible_products,
            "all_products": all_products,
        }

    @staticmethod
    def _option_matching_product_slugs(
        group_doc: dict[str, Any],
        option_meta: dict[str, Any],
        visible_products: list[dict[str, Any]],
    ) -> list[str]:
        """
        Single unambiguous matching rule (zero conflict between auto & explicit matching):
          - If group is `custom_assignment` OR option `assignment_mode == "explicit"`:
            ONLY explicitly assigned storefront-visible abayas match this option.
          - Otherwise (`assignment_mode == "auto"`):
            Storefront-visible abayas match automatically via the option's product field value.
        """
        source_type = str(group_doc.get("source_type") or "product_attribute")
        mode = (
            "explicit"
            if source_type == "custom_assignment"
            else str(option_meta.get("assignment_mode") or "auto").strip().lower()
        )
        if mode == "explicit":
            assigned_set = {s.lower() for s in _clean_assigned_slugs(option_meta.get("assigned_product_slugs"))}
            if not assigned_set:
                return []
            return [
                str(p.get("slug") or "")
                for p in visible_products
                if str(p.get("slug") or "").lower() in assigned_set
            ]

        target_value = str(option_meta.get("value") or "").strip()
        target_key = _normalize_option_key(target_value)
        if not target_key:
            return []

        matched: list[str] = []
        if source_type == "product_attribute":
            field_name = str(group_doc.get("product_field") or group_doc.get("group_key") or "")
            for p in visible_products:
                raw_val = str(p.get(field_name) or "").strip()
                if raw_val and _normalize_option_key(raw_val) == target_key:
                    slug = str(p.get("slug") or "")
                    if slug:
                        matched.append(slug)
        elif source_type == "product_colours":
            for p in visible_products:
                colour_keys = {_normalize_option_key(lbl) for lbl, _ in _extract_product_colours(p)}
                for c_entry in p.get("available_colours") or []:
                    if isinstance(c_entry, dict) and c_entry.get("code"):
                        colour_keys.add(_normalize_option_key(str(c_entry["code"])))
                if target_key in colour_keys:
                    slug = str(p.get("slug") or "")
                    if slug:
                        matched.append(slug)
        return matched

    @staticmethod
    def _resolve_group(
        group_doc: dict[str, Any],
        snapshot: dict[str, Any],
        *,
        for_storefront: bool,
    ) -> dict[str, Any]:
        gkey = str(group_doc["group_key"])
        source_type = str(group_doc.get("source_type") or "product_attribute")
        stored_opts = group_doc.get("options") if isinstance(group_doc.get("options"), list) else []
        overrides_by_key: dict[str, dict[str, Any]] = {}
        for idx, raw_opt in enumerate(stored_opts):
            if not isinstance(raw_opt, dict):
                continue
            okey = str(raw_opt.get("option_key") or _normalize_option_key(raw_opt.get("value", ""))).strip()
            if not okey:
                continue
            entry = dict(raw_opt)
            entry.setdefault("display_order", (idx + 1) * 10)
            overrides_by_key[okey] = entry

        products = snapshot["products"]
        resolved_options: list[dict[str, Any]] = []
        price_bounds: dict[str, float] | None = None

        if source_type == "categories":
            cat_counts: dict[Any, int] = {}
            for p in products:
                cid = p.get("category_id")
                if cid is not None:
                    cat_counts[cid] = cat_counts.get(cid, 0) + 1

            cat_source = snapshot["categories_active"] if for_storefront else snapshot["categories_all"]
            for idx, cat in enumerate(cat_source):
                cslug = str(cat.get("slug") or "")
                cname = str((cat.get("name") or {}).get("en") or cslug).strip()
                okey = _normalize_option_key(cslug or cname)
                ov = overrides_by_key.get(okey, {})
                cat_is_active = bool(cat.get("is_active", True))
                opt_active = bool(ov.get("is_active", True)) and cat_is_active
                p_count = int(cat_counts.get(cat["_id"], 0))
                show_when_empty = bool(ov.get("show_when_empty", False))
                resolved_options.append(
                    {
                        "option_key": okey,
                        "value": cslug,
                        "underlying_label": cname,
                        "label": str(ov.get("label") or cname).strip() or cname,
                        "linked_entity_type": "category",
                        "linked_entity_id": str(cat["_id"]),
                        "linked_entity_slug": cslug,
                        "linked_entity_active": cat_is_active,
                        "product_count": p_count,
                        "display_order": int(ov.get("display_order", (idx + 1) * 10)),
                        "is_active": opt_active,
                        "filter_enabled": bool(ov.get("is_active", True)),
                        "show_when_empty": show_when_empty,
                        "is_custom": False,
                        "colour_hex": "",
                    }
                )

        elif source_type == "collections":
            col_counts: dict[Any, int] = {}
            for p in products:
                col_id = p.get("collection_id")
                if col_id is not None:
                    col_counts[col_id] = col_counts.get(col_id, 0) + 1

            col_source = snapshot["collections_active"] if for_storefront else snapshot["collections_all"]
            for idx, col in enumerate(col_source):
                cslug = str(col.get("slug") or "")
                cname = str((col.get("name") or {}).get("en") or cslug).strip()
                clean_default_label = cname.replace(" Collection", "").strip() or cname
                okey = _normalize_option_key(cslug or cname)
                ov = overrides_by_key.get(okey, {})
                col_is_active = bool(col.get("is_active", True))
                # Respect collection's `show_in_shop_filters` default if no explicit override saved
                default_enabled = bool(col.get("show_in_shop_filters", True))
                filter_enabled = bool(ov["is_active"]) if "is_active" in ov else default_enabled
                opt_active = filter_enabled and col_is_active
                p_count = int(col_counts.get(col["_id"], 0))
                show_when_empty = bool(ov.get("show_when_empty", False))
                resolved_options.append(
                    {
                        "option_key": okey,
                        "value": cslug,
                        "underlying_label": cname,
                        "label": str(ov.get("label") or clean_default_label).strip() or clean_default_label,
                        "linked_entity_type": "collection",
                        "linked_entity_id": str(col["_id"]),
                        "linked_entity_slug": cslug,
                        "linked_entity_active": col_is_active,
                        "product_count": p_count,
                        "display_order": int(ov.get("display_order", (idx + 1) * 10)),
                        "is_active": opt_active,
                        "filter_enabled": filter_enabled,
                        "show_when_empty": show_when_empty,
                        "is_custom": False,
                        "colour_hex": "",
                    }
                )

        elif source_type == "product_attribute":
            field_name = str(group_doc.get("product_field") or gkey)
            derived_values: dict[str, dict[str, Any]] = {}
            for p in products:
                raw_val = str(p.get(field_name) or "").strip()
                if not raw_val:
                    continue
                okey = _normalize_option_key(raw_val)
                if okey not in derived_values:
                    derived_values[okey] = {"value": raw_val, "count": 0}
                derived_values[okey]["count"] += 1

            # Combine derived product values + admin-configured options (no duplicates)
            ordered_keys: list[str] = []
            seen_keys: set[str] = set()
            for okey, ov in sorted(overrides_by_key.items(), key=lambda kv: (int(kv[1].get("display_order", 100)), kv[0])):
                if okey in derived_values or ov.get("is_custom") or ov.get("assignment_mode") == "explicit":
                    ordered_keys.append(okey)
                    seen_keys.add(okey)
            for okey in sorted(derived_values.keys()):
                if okey not in seen_keys:
                    ordered_keys.append(okey)
                    seen_keys.add(okey)

            for idx, okey in enumerate(ordered_keys):
                ov = overrides_by_key.get(okey, {})
                derived = derived_values.get(okey)
                raw_val = str((derived or {}).get("value") or ov.get("value") or "").strip()
                if not raw_val:
                    continue
                assignment_mode = (
                    "explicit" if str(ov.get("assignment_mode") or "auto").strip().lower() == "explicit" else "auto"
                )
                assigned_slugs = _clean_assigned_slugs(ov.get("assigned_product_slugs")) if assignment_mode == "explicit" else []
                matching_slugs = ShopFiltersRepository._option_matching_product_slugs(
                    group_doc,
                    {
                        "value": raw_val,
                        "assignment_mode": assignment_mode,
                        "assigned_product_slugs": assigned_slugs,
                    },
                    products,
                )
                resolved_options.append(
                    {
                        "option_key": okey,
                        "value": raw_val,
                        "underlying_label": raw_val,
                        "label": str(ov.get("label") or raw_val).strip() or raw_val,
                        "linked_entity_type": "product_attribute",
                        "linked_entity_id": "",
                        "linked_entity_slug": okey,
                        "linked_entity_active": True,
                        "product_count": len(matching_slugs),
                        "display_order": int(ov.get("display_order", (idx + 1) * 10)),
                        "is_active": bool(ov.get("is_active", True)),
                        "filter_enabled": bool(ov.get("is_active", True)),
                        "show_when_empty": bool(ov.get("show_when_empty", False)),
                        "is_custom": bool(ov.get("is_custom", False)) and derived is None,
                        "colour_hex": "",
                        "assignment_mode": assignment_mode,
                        "assigned_product_slugs": assigned_slugs,
                        "matching_product_slugs": matching_slugs,
                    }
                )

        elif source_type == "product_colours":
            derived_colours: dict[str, dict[str, Any]] = {}
            for p in products:
                for col_lbl, col_hex in _extract_product_colours(p):
                    okey = _normalize_option_key(col_lbl)
                    if okey not in derived_colours:
                        derived_colours[okey] = {"value": col_lbl, "hex": col_hex, "count": 0}
                    derived_colours[okey]["count"] += 1

            ordered_keys = []
            seen_keys = set()
            for okey, ov in sorted(overrides_by_key.items(), key=lambda kv: (int(kv[1].get("display_order", 100)), kv[0])):
                if okey in derived_colours or ov.get("is_custom") or ov.get("assignment_mode") == "explicit":
                    ordered_keys.append(okey)
                    seen_keys.add(okey)
            for okey in sorted(derived_colours.keys()):
                if okey not in seen_keys:
                    ordered_keys.append(okey)
                    seen_keys.add(okey)

            for idx, okey in enumerate(ordered_keys):
                ov = overrides_by_key.get(okey, {})
                derived = derived_colours.get(okey)
                raw_val = str((derived or {}).get("value") or ov.get("value") or "").strip()
                if not raw_val:
                    continue
                assignment_mode = (
                    "explicit" if str(ov.get("assignment_mode") or "auto").strip().lower() == "explicit" else "auto"
                )
                assigned_slugs = _clean_assigned_slugs(ov.get("assigned_product_slugs")) if assignment_mode == "explicit" else []
                matching_slugs = ShopFiltersRepository._option_matching_product_slugs(
                    group_doc,
                    {
                        "value": raw_val,
                        "assignment_mode": assignment_mode,
                        "assigned_product_slugs": assigned_slugs,
                    },
                    products,
                )
                hex_val = _clean_hex(ov.get("colour_hex") or (derived or {}).get("hex"), raw_val)
                resolved_options.append(
                    {
                        "option_key": okey,
                        "value": raw_val,
                        "underlying_label": raw_val,
                        "label": str(ov.get("label") or raw_val).strip() or raw_val,
                        "linked_entity_type": "product_colour",
                        "linked_entity_id": "",
                        "linked_entity_slug": okey,
                        "linked_entity_active": True,
                        "product_count": len(matching_slugs),
                        "display_order": int(ov.get("display_order", (idx + 1) * 10)),
                        "is_active": bool(ov.get("is_active", True)),
                        "filter_enabled": bool(ov.get("is_active", True)),
                        "show_when_empty": bool(ov.get("show_when_empty", False)),
                        "is_custom": bool(ov.get("is_custom", False)) and derived is None,
                        "colour_hex": hex_val,
                        "assignment_mode": assignment_mode,
                        "assigned_product_slugs": assigned_slugs,
                        "matching_product_slugs": matching_slugs,
                    }
                )

        elif source_type == "custom_assignment":
            ordered_items = sorted(
                overrides_by_key.items(),
                key=lambda kv: (int(kv[1].get("display_order", 100)), str(kv[1].get("label") or kv[0]).lower()),
            )
            for idx, (okey, ov) in enumerate(ordered_items):
                raw_val = str(ov.get("value") or okey).strip()
                lbl = str(ov.get("label") or raw_val).strip() or raw_val
                assigned_slugs = _clean_assigned_slugs(ov.get("assigned_product_slugs"))
                matching_slugs = ShopFiltersRepository._option_matching_product_slugs(
                    group_doc,
                    {
                        "value": raw_val,
                        "assignment_mode": "explicit",
                        "assigned_product_slugs": assigned_slugs,
                    },
                    products,
                )
                hex_val = (
                    _clean_hex(ov.get("colour_hex"), lbl)
                    if str(group_doc.get("control_type") or "checkbox") == "colour_swatch"
                    else ""
                )
                resolved_options.append(
                    {
                        "option_key": okey,
                        "value": raw_val,
                        "underlying_label": lbl,
                        "label": lbl,
                        "linked_entity_type": "custom_assignment",
                        "linked_entity_id": "",
                        "linked_entity_slug": okey,
                        "linked_entity_active": True,
                        "product_count": len(matching_slugs),
                        "display_order": int(ov.get("display_order", (idx + 1) * 10)),
                        "is_active": bool(ov.get("is_active", True)),
                        "filter_enabled": bool(ov.get("is_active", True)),
                        "show_when_empty": bool(ov.get("show_when_empty", False)),
                        "is_custom": True,
                        "colour_hex": hex_val,
                        "assignment_mode": "explicit",
                        "assigned_product_slugs": assigned_slugs,
                        "matching_product_slugs": matching_slugs,
                    }
                )

        elif source_type == "price_range":
            prices = [float(p.get("price_bhd", 0.0) or 0.0) for p in products if float(p.get("price_bhd", 0.0) or 0.0) > 0]
            min_bhd = round(min(prices), 2) if prices else 0.0
            max_bhd = round(max(prices), 2) if prices else 0.0
            price_bounds = {"min_bhd": min_bhd, "max_bhd": max_bhd}

        elif source_type == "availability":
            in_stock_count = sum(1 for p in products if _is_product_in_stock(p))
            out_stock_count = sum(1 for p in products if not _is_product_in_stock(p))
            canonical_avail = [
                ("in_stock", "In Stock", in_stock_count, 1),
                ("out_of_stock", "Out of Stock", out_stock_count, 2),
            ]
            for val, default_lbl, cnt, default_ord in canonical_avail:
                ov = overrides_by_key.get(val, {})
                resolved_options.append(
                    {
                        "option_key": val,
                        "value": val,
                        "underlying_label": default_lbl,
                        "label": str(ov.get("label") or default_lbl).strip() or default_lbl,
                        "linked_entity_type": "inventory_availability",
                        "linked_entity_id": "",
                        "linked_entity_slug": val,
                        "linked_entity_active": True,
                        "product_count": cnt,
                        "display_order": int(ov.get("display_order", default_ord)),
                        "is_active": bool(ov.get("is_active", True)),
                        "filter_enabled": bool(ov.get("is_active", True)),
                        "show_when_empty": bool(ov.get("show_when_empty", True)),
                        "is_custom": False,
                        "colour_hex": "",
                    }
                )

        resolved_options.sort(key=lambda o: (int(o.get("display_order", 100)), str(o.get("label", "")).lower()))

        visible_options = [
            o
            for o in resolved_options
            if o["is_active"] and (o["product_count"] > 0 or o["show_when_empty"])
        ]

        output_options = visible_options if for_storefront else resolved_options
        allowed_controls = (
            CUSTOM_GROUP_ALLOWED_CONTROLS
            if source_type == "custom_assignment"
            else GROUP_ALLOWED_CONTROLS.get(gkey, ("checkbox",))
        )
        return {
            "group_key": gkey,
            "label": str(group_doc.get("label") or gkey.title()).strip(),
            "description": str(group_doc.get("description") or "").strip(),
            "source_type": source_type,
            "product_field": str(group_doc.get("product_field") or ""),
            "param_name": str(group_doc.get("param_name") or gkey),
            "control_type": str(group_doc.get("control_type") or "checkbox"),
            "allowed_controls": list(allowed_controls),
            "display_order": int(group_doc.get("display_order", 10)),
            "is_active": bool(group_doc.get("is_active", True)),
            "is_expanded_default": bool(group_doc.get("is_expanded_default", True)),
            "supports_custom_options": bool(group_doc.get("supports_custom_options", False))
            or source_type == "custom_assignment",
            "supports_product_assignment": source_type in ("product_attribute", "product_colours", "custom_assignment"),
            "is_custom_group": source_type == "custom_assignment",
            "options": output_options,
            "total_options_count": len(resolved_options),
            "visible_options_count": len(visible_options),
            "price_bounds": price_bounds,
        }

    @staticmethod
    def list_filter_groups(*, for_storefront: bool = False, db: Any = None) -> list[dict[str, Any]]:
        database = db if db is not None else get_db()
        ShopFiltersRepository.ensure_default_filter_groups(db=database)
        snapshot = ShopFiltersRepository._load_live_catalog_snapshot(database)
        raw_groups = list(database.shop_filter_groups.find({}).sort([("display_order", ASCENDING), ("group_key", ASCENDING)]))
        resolved: list[dict[str, Any]] = []
        for gdoc in raw_groups:
            if for_storefront and not bool(gdoc.get("is_active", True)):
                continue
            item = ShopFiltersRepository._resolve_group(gdoc, snapshot, for_storefront=for_storefront)
            # On storefront, skip option-based groups that currently have zero displayable options
            if for_storefront and item["source_type"] != "price_range" and not item["options"]:
                continue
            resolved.append(item)
        resolved.sort(key=lambda g: (int(g["display_order"]), g["group_key"]))
        return resolved

    @staticmethod
    def get_filter_group_detail(group_key: str, *, for_storefront: bool = False, db: Any = None) -> dict[str, Any] | None:
        database = db if db is not None else get_db()
        gdoc = ShopFiltersRepository.get_group_doc(group_key, db=database)
        if not gdoc:
            return None
        snapshot = ShopFiltersRepository._load_live_catalog_snapshot(database)
        return ShopFiltersRepository._resolve_group(gdoc, snapshot, for_storefront=for_storefront)

    @staticmethod
    def get_storefront_payload(db: Any = None) -> dict[str, Any]:
        """Return JSON-ready payload for `/api/shop-filters/` and `categories_view`."""
        database = db if db is not None else get_db()
        groups = ShopFiltersRepository.list_filter_groups(for_storefront=True, db=database)
        price_bounds = {"min_bhd": 0.0, "max_bhd": 0.0}
        for g in groups:
            if g.get("price_bounds"):
                price_bounds = g["price_bounds"]
                break
        if price_bounds["max_bhd"] == 0.0:
            snapshot = ShopFiltersRepository._load_live_catalog_snapshot(database)
            prices = [float(p.get("price_bhd", 0.0) or 0.0) for p in snapshot["products"] if float(p.get("price_bhd", 0.0) or 0.0) > 0]
            if prices:
                price_bounds = {"min_bhd": round(min(prices), 2), "max_bhd": round(max(prices), 2)}
        return {
            "ok": True,
            "live": True,
            "groups": groups,
            "price_bounds": price_bounds,
        }

    @staticmethod
    def get_dynamic_product_attribute_choices(db: Any = None) -> dict[str, list[tuple[str, str]]]:
        """
        Return `(value, value)` choice lists for `ProductForm` (style, sleeve_type, material)
        combining canonical defaults, existing product values, and admin-added Shop Filter options.
        """
        database = db if db is not None else get_db()
        ShopFiltersRepository.ensure_default_filter_groups(db=database)
        groups = {g["group_key"]: g for g in ShopFiltersRepository.list_filter_groups(for_storefront=False, db=database)}

        result: dict[str, list[tuple[str, str]]] = {}
        for gkey in ("style", "sleeve", "material"):
            seen: set[str] = set()
            ordered: list[tuple[str, str]] = []
            for base_val in DEFAULT_ATTRIBUTE_SUGGESTIONS.get(gkey, []):
                k = base_val.lower()
                if k not in seen:
                    seen.add(k)
                    ordered.append((base_val, base_val))
            grp = groups.get(gkey)
            if grp:
                for opt in grp.get("options", []):
                    val = str(opt.get("value") or "").strip()
                    if val and val.lower() not in seen:
                        seen.add(val.lower())
                        ordered.append((val, val))
            result[gkey] = ordered
        return result

    @staticmethod
    def update_group_settings(
        group_key: str,
        *,
        label: str,
        display_order: int,
        control_type: str,
        is_active: bool,
        is_expanded_default: bool,
        description: str | None = None,
        db: Any = None,
    ) -> dict[str, Any]:
        database = db if db is not None else get_db()
        gdoc = ShopFiltersRepository.get_group_doc(group_key, db=database)
        if not gdoc:
            raise ValueError("Filter group not found.")

        clean_label = str(label or "").strip()[:80]
        if not clean_label:
            raise ValueError("Filter group label is required.")

        allowed_controls = (
            CUSTOM_GROUP_ALLOWED_CONTROLS
            if str(gdoc.get("source_type") or "") == "custom_assignment"
            else GROUP_ALLOWED_CONTROLS.get(gdoc["group_key"], ("checkbox",))
        )
        clean_control = str(control_type or "").strip()
        if clean_control not in allowed_controls:
            raise ValueError(
                f"Control type '{clean_control}' is not supported for '{gdoc['label']}'. "
                f"Allowed: {', '.join(allowed_controls)}."
            )

        clean_order = max(0, min(999, int(display_order)))
        update_fields: dict[str, Any] = {
            "label": clean_label,
            "display_order": clean_order,
            "control_type": clean_control,
            "is_active": bool(is_active),
            "is_expanded_default": bool(is_expanded_default),
            "updated_at": datetime.now(timezone.utc),
        }
        if description is not None:
            update_fields["description"] = str(description).strip()[:240]

        database.shop_filter_groups.update_one({"_id": gdoc["_id"]}, {"$set": update_fields})
        return ShopFiltersRepository.get_filter_group_detail(gdoc["group_key"], db=database) or {}

    @staticmethod
    def toggle_group_active(group_key: str, db: Any = None) -> dict[str, Any]:
        database = db if db is not None else get_db()
        gdoc = ShopFiltersRepository.get_group_doc(group_key, db=database)
        if not gdoc:
            raise ValueError("Filter group not found.")
        next_active = not bool(gdoc.get("is_active", True))
        database.shop_filter_groups.update_one(
            {"_id": gdoc["_id"]},
            {"$set": {"is_active": next_active, "updated_at": datetime.now(timezone.utc)}},
        )
        return ShopFiltersRepository.get_filter_group_detail(gdoc["group_key"], db=database) or {}

    @staticmethod
    def reorder_group(group_key: str, direction: str, db: Any = None) -> None:
        database = db if db is not None else get_db()
        ShopFiltersRepository.ensure_default_filter_groups(db=database)
        groups = list(database.shop_filter_groups.find({}).sort([("display_order", ASCENDING), ("group_key", ASCENDING)]))
        idx = next((i for i, g in enumerate(groups) if g["group_key"] == group_key), None)
        if idx is None:
            raise ValueError("Filter group not found.")
        target_idx = idx - 1 if direction == "up" else idx + 1
        if target_idx < 0 or target_idx >= len(groups):
            return
        groups[idx], groups[target_idx] = groups[target_idx], groups[idx]
        now = datetime.now(timezone.utc)
        for new_pos, g in enumerate(groups, start=1):
            database.shop_filter_groups.update_one(
                {"_id": g["_id"]},
                {"$set": {"display_order": new_pos, "updated_at": now}},
            )

    @staticmethod
    def _upsert_option_override(
        group_doc: dict[str, Any],
        option_entry: dict[str, Any],
        db: Any,
    ) -> None:
        existing = [dict(o) for o in (group_doc.get("options") or []) if isinstance(o, dict)]
        okey = option_entry["option_key"]
        replaced = False
        for idx, item in enumerate(existing):
            if str(item.get("option_key") or "") == okey:
                existing[idx] = option_entry
                replaced = True
                break
        if not replaced:
            existing.append(option_entry)
        db.shop_filter_groups.update_one(
            {"_id": group_doc["_id"]},
            {"$set": {"options": existing, "updated_at": datetime.now(timezone.utc)}},
        )

    @staticmethod
    def add_option(
        group_key: str,
        *,
        label: str,
        value: str = "",
        colour_hex: str = "",
        display_order: int | None = None,
        show_when_empty: bool = False,
        assigned_product_slugs: list[str] | None = None,
        assignment_mode: str | None = None,
        db: Any = None,
    ) -> dict[str, Any]:
        """
        Add a custom option to an attribute, colour, or custom filter group (never duplicates
        categories, collections, or availability values). Supports explicit abaya assignment.
        """
        database = db if db is not None else get_db()
        detail = ShopFiltersRepository.get_filter_group_detail(group_key, db=database)
        gdoc = ShopFiltersRepository.get_group_doc(group_key, db=database)
        if not detail or not gdoc:
            raise ValueError("Filter group not found.")

        if not detail["supports_custom_options"]:
            raise ValueError(
                f"Options in '{detail['label']}' are linked directly to existing store records "
                "and cannot be manually duplicated here."
            )

        clean_label = str(label or "").strip()[:80]
        if not clean_label:
            raise ValueError("Option display label is required.")

        source_type = str(gdoc.get("source_type") or "product_attribute")
        clean_value = (
            _normalize_option_key(value or clean_label)
            if source_type == "custom_assignment"
            else str(value or clean_label).strip()[:80]
        )
        okey = _normalize_option_key(clean_value)
        if not okey:
            raise ValueError("Option value must contain alphanumeric characters.")

        existing_keys = {o["option_key"] for o in detail["options"]}
        if okey in existing_keys:
            raise ValueError(f"Filter option '{clean_label}' already exists in '{detail['label']}'.")

        cleaned_slugs = _clean_assigned_slugs(assigned_product_slugs)
        if source_type == "custom_assignment":
            resolved_mode = "explicit"
            resolved_slugs = cleaned_slugs
        else:
            req_mode = str(assignment_mode or "").strip().lower()
            if req_mode == "explicit" or (not req_mode and cleaned_slugs):
                resolved_mode = "explicit"
                resolved_slugs = cleaned_slugs
            else:
                resolved_mode = "auto"
                resolved_slugs = []

        use_swatch = gdoc["group_key"] == "colour" or str(gdoc.get("control_type") or "") == "colour_swatch"
        max_order = max((int(o["display_order"]) for o in detail["options"]), default=0)
        resolved_order = max(0, min(999, int(display_order))) if display_order is not None else (max_order + 10)
        entry = {
            "option_key": okey,
            "value": clean_value,
            "label": clean_label,
            "display_order": resolved_order,
            "is_active": True,
            "show_when_empty": bool(show_when_empty),
            "is_custom": True,
            "colour_hex": _clean_hex(colour_hex, clean_label) if use_swatch else "",
            "assignment_mode": resolved_mode,
            "assigned_product_slugs": resolved_slugs,
        }
        ShopFiltersRepository._upsert_option_override(gdoc, entry, database)
        return entry

    @staticmethod
    def edit_option(
        group_key: str,
        option_key: str,
        *,
        label: str,
        display_order: int,
        is_active: bool,
        show_when_empty: bool,
        colour_hex: str = "",
        assigned_product_slugs: list[str] | None = None,
        assignment_mode: str | None = None,
        db: Any = None,
    ) -> dict[str, Any]:
        """
        Edit the storefront filter presentation (display label, order, visibility, swatch hex)
        and optional explicit abaya assignment for an option.
        NEVER modifies underlying product attributes, categories, or collections!
        """
        database = db if db is not None else get_db()
        detail = ShopFiltersRepository.get_filter_group_detail(group_key, db=database)
        gdoc = ShopFiltersRepository.get_group_doc(group_key, db=database)
        if not detail or not gdoc:
            raise ValueError("Filter group not found.")

        target = next((o for o in detail["options"] if o["option_key"] == option_key), None)
        if not target:
            raise ValueError("Filter option not found.")

        clean_label = str(label or "").strip()[:80]
        if not clean_label:
            raise ValueError("Option label cannot be empty.")

        source_type = str(gdoc.get("source_type") or "product_attribute")
        use_swatch = gdoc["group_key"] == "colour" or str(gdoc.get("control_type") or "") == "colour_swatch"

        entry: dict[str, Any] = {
            "option_key": target["option_key"],
            "value": target["value"],  # Immutable link to underlying category/collection/product value!
            "label": clean_label,
            "display_order": max(0, min(999, int(display_order))),
            "is_active": bool(is_active),
            "show_when_empty": bool(show_when_empty),
            "is_custom": bool(target.get("is_custom", False)),
            "colour_hex": (
                _clean_hex(colour_hex or target.get("colour_hex"), target["value"])
                if use_swatch
                else ""
            ),
        }

        if source_type == "custom_assignment":
            entry["assignment_mode"] = "explicit"
            entry["assigned_product_slugs"] = (
                _clean_assigned_slugs(assigned_product_slugs)
                if assigned_product_slugs is not None
                else _clean_assigned_slugs(target.get("assigned_product_slugs"))
            )
        elif source_type in ("product_attribute", "product_colours"):
            req_mode = str(assignment_mode or "").strip().lower()
            if req_mode in ("auto", "explicit"):
                resolved_mode = req_mode
            else:
                resolved_mode = str(target.get("assignment_mode") or "auto")
            entry["assignment_mode"] = resolved_mode
            if resolved_mode == "explicit":
                entry["assigned_product_slugs"] = (
                    _clean_assigned_slugs(assigned_product_slugs)
                    if assigned_product_slugs is not None
                    else _clean_assigned_slugs(target.get("assigned_product_slugs"))
                )
            else:
                entry["assigned_product_slugs"] = []

        ShopFiltersRepository._upsert_option_override(gdoc, entry, database)

        # Keep collection's convenience flag in sync without modifying collection name/slug/products
        if gdoc["group_key"] == "collections" and target.get("linked_entity_slug"):
            database.collections.update_one(
                {"slug": target["linked_entity_slug"]},
                {"$set": {"show_in_shop_filters": bool(is_active)}},
            )
        return entry

    @staticmethod
    def toggle_option_active(group_key: str, option_key: str, db: Any = None) -> dict[str, Any]:
        database = db if db is not None else get_db()
        detail = ShopFiltersRepository.get_filter_group_detail(group_key, db=database)
        if not detail:
            raise ValueError("Filter group not found.")
        target = next((o for o in detail["options"] if o["option_key"] == option_key), None)
        if not target:
            raise ValueError("Filter option not found.")
        next_active = not bool(target["filter_enabled"])
        return ShopFiltersRepository.edit_option(
            group_key,
            option_key,
            label=target["label"],
            display_order=target["display_order"],
            is_active=next_active,
            show_when_empty=target["show_when_empty"],
            colour_hex=target.get("colour_hex", ""),
            assigned_product_slugs=target.get("assigned_product_slugs"),
            assignment_mode=target.get("assignment_mode"),
            db=database,
        )

    @staticmethod
    def remove_or_deactivate_option(group_key: str, option_key: str, db: Any = None) -> tuple[str, str]:
        """
        Safely remove a custom unused option OR deactivate a linked/in-use option.
        NEVER deletes or modifies underlying products, categories, collections, or attributes.
        Returns `(action_taken, message)`.
        """
        database = db if db is not None else get_db()
        detail = ShopFiltersRepository.get_filter_group_detail(group_key, db=database)
        gdoc = ShopFiltersRepository.get_group_doc(group_key, db=database)
        if not detail or not gdoc:
            raise ValueError("Filter group not found.")
        target = next((o for o in detail["options"] if o["option_key"] == option_key), None)
        if not target:
            raise ValueError("Filter option not found.")

        p_count = int(target.get("product_count", 0))
        is_custom_unused = bool(target.get("is_custom", False)) and p_count == 0
        if is_custom_unused:
            remaining = [
                o
                for o in (gdoc.get("options") or [])
                if isinstance(o, dict) and str(o.get("option_key") or "") != option_key
            ]
            database.shop_filter_groups.update_one(
                {"_id": gdoc["_id"]},
                {"$set": {"options": remaining, "updated_at": datetime.now(timezone.utc)}},
            )
            return (
                "removed",
                f"Removed unused custom filter option '{target['label']}' from '{detail['label']}'. No products were affected.",
            )

        # Linked or product-backed option: deactivate safely instead of deleting underlying data
        ShopFiltersRepository.edit_option(
            group_key,
            option_key,
            label=target["label"],
            display_order=target["display_order"],
            is_active=False,
            show_when_empty=target["show_when_empty"],
            colour_hex=target.get("colour_hex", ""),
            assigned_product_slugs=target.get("assigned_product_slugs"),
            assignment_mode=target.get("assignment_mode"),
            db=database,
        )
        if p_count > 0:
            return (
                "deactivated",
                f"Deactivated filter option '{target['label']}' (linked to {p_count} abaya(s)). "
                "It is now hidden from storefront filters, and all underlying product records remain intact.",
            )
        return (
            "deactivated",
            f"Deactivated filter option '{target['label']}' from storefront filters without altering store records.",
        )

    @staticmethod
    def reorder_option(group_key: str, option_key: str, direction: str, db: Any = None) -> None:
        database = db if db is not None else get_db()
        detail = ShopFiltersRepository.get_filter_group_detail(group_key, db=database)
        gdoc = ShopFiltersRepository.get_group_doc(group_key, db=database)
        if not detail or not gdoc:
            raise ValueError("Filter group not found.")

        opts = list(detail["options"])
        idx = next((i for i, o in enumerate(opts) if o["option_key"] == option_key), None)
        if idx is None:
            raise ValueError("Filter option not found.")
        target_idx = idx - 1 if direction == "up" else idx + 1
        if target_idx < 0 or target_idx >= len(opts):
            return
        opts[idx], opts[target_idx] = opts[target_idx], opts[idx]

        persisted: list[dict[str, Any]] = []
        for pos, o in enumerate(opts, start=1):
            row: dict[str, Any] = {
                "option_key": o["option_key"],
                "value": o["value"],
                "label": o["label"],
                "display_order": pos * 10,
                "is_active": bool(o["filter_enabled"]),
                "show_when_empty": bool(o["show_when_empty"]),
                "is_custom": bool(o.get("is_custom", False)),
                "colour_hex": o.get("colour_hex", ""),
            }
            if detail.get("supports_product_assignment"):
                row["assignment_mode"] = str(o.get("assignment_mode") or "auto")
                row["assigned_product_slugs"] = _clean_assigned_slugs(o.get("assigned_product_slugs"))
            persisted.append(row)
        database.shop_filter_groups.update_one(
            {"_id": gdoc["_id"]},
            {"$set": {"options": persisted, "updated_at": datetime.now(timezone.utc)}},
        )

    @staticmethod
    def get_matching_product_slugs_for_filter(
        group_key: str,
        selected_values: list[str],
        *,
        db: Any = None,
    ) -> set[str] | None:
        """
        Resolve exact matching storefront-visible product slugs for the selected values of
        any attribute, colour, or custom filter group — guaranteeing Admin counts and
        Storefront filtering obey the exact same matching rule.
        """
        if not selected_values:
            return None
        database = db if db is not None else get_db()
        detail = ShopFiltersRepository.get_filter_group_detail(group_key, for_storefront=False, db=database)
        if not detail or not detail.get("is_active", True):
            return None
        if detail.get("source_type") not in ("product_attribute", "product_colours", "custom_assignment"):
            return None

        option_lookup: dict[str, dict[str, Any]] = {}
        for opt in detail.get("options", []):
            if not opt.get("is_active", True):
                continue
            for alias in (opt.get("value", ""), opt.get("option_key", ""), opt.get("label", "")):
                norm = str(alias or "").strip().lower()
                if norm:
                    option_lookup[norm] = opt
                    slug_norm = _normalize_option_key(norm)
                    if slug_norm:
                        option_lookup[slug_norm] = opt

        matched_slugs: set[str] = set()
        matched_any_option = False
        for raw_val in selected_values:
            text = str(raw_val or "").strip()
            if not text:
                continue
            opt = option_lookup.get(text.lower()) or option_lookup.get(_normalize_option_key(text))
            if opt is not None:
                matched_any_option = True
                for s in opt.get("matching_product_slugs") or []:
                    if s:
                        matched_slugs.add(str(s))

        if not matched_any_option:
            if detail.get("source_type") == "custom_assignment":
                return set()
            return None
        return matched_slugs

    @staticmethod
    def validate_filter_params(
        *,
        categories: list[str] | None = None,
        collections: list[str] | None = None,
        styles: list[str] | None = None,
        sleeves: list[str] | None = None,
        colours: list[str] | None = None,
        materials: list[str] | None = None,
        min_price: float | str | None = None,
        max_price: float | str | None = None,
        availability: list[str] | None = None,
        query_params: Any = None,
        db: Any = None,
    ) -> dict[str, Any]:
        """
        Backend validation & canonical normalisation for storefront filter parameters
        (including Admin-created custom filter groups).
        """
        database = db if db is not None else get_db()
        groups = {g["group_key"]: g for g in ShopFiltersRepository.list_filter_groups(for_storefront=False, db=database)}

        def _match_allowed(group_key: str, raw_vals: list[str] | None, *, fallback_passthrough: bool = False) -> list[str]:
            if not raw_vals:
                return []
            grp = groups.get(group_key)
            if not grp or not grp.get("is_active", True):
                return []
            lookup: dict[str, str] = {}
            for opt in grp.get("options", []):
                if not opt.get("is_active", True):
                    continue
                canonical = str(opt["value"])
                raw_aliases = [
                    canonical,
                    opt.get("option_key", ""),
                    opt.get("label", ""),
                    opt.get("underlying_label", ""),
                    opt.get("linked_entity_slug", ""),
                ]
                for alias in raw_aliases:
                    norm = str(alias or "").strip().lower()
                    if not norm:
                        continue
                    lookup[norm] = canonical
                    slug_norm = _normalize_option_key(norm)
                    if slug_norm:
                        lookup[slug_norm] = canonical
                    if group_key == "collections":
                        if norm.endswith(" collection"):
                            short_lbl = norm[: -len(" collection")].strip()
                            if short_lbl:
                                lookup[short_lbl] = canonical
                                lookup[_normalize_option_key(short_lbl)] = canonical
                        if slug_norm.endswith("-collection"):
                            short_slug = slug_norm[: -len("-collection")].strip("-")
                            if short_slug:
                                lookup[short_slug] = canonical
            cleaned: list[str] = []
            seen: set[str] = set()
            for rv in raw_vals:
                text = str(rv or "").strip()
                if not text:
                    continue
                low = text.lower()
                slugged = _normalize_option_key(text)
                short_slugged = slugged[: -len("-collection")] if slugged.endswith("-collection") else slugged
                resolved = (
                    lookup.get(low)
                    or lookup.get(slugged)
                    or lookup.get(short_slugged)
                    or lookup.get(f"{short_slugged}-collection")
                )
                if resolved:
                    if resolved not in seen:
                        seen.add(resolved)
                        cleaned.append(resolved)
                elif fallback_passthrough:
                    if text not in seen:
                        seen.add(text)
                        cleaned.append(text)
            return cleaned

        raw_cat_list = [str(v).strip() for v in (categories or []) if str(v).strip()]
        raw_col_list = [str(v).strip() for v in (collections or []) if str(v).strip()]
        valid_cats = _match_allowed("categories", raw_cat_list)
        matched_cat_keys = {v.lower() for v in valid_cats}
        unmatched_cat_inputs = [
            v for v in raw_cat_list if v.lower() not in matched_cat_keys and _normalize_option_key(v) not in matched_cat_keys
        ]
        valid_cols = _match_allowed("collections", raw_col_list + unmatched_cat_inputs)
        valid_styles = _match_allowed("style", styles)
        valid_sleeves = _match_allowed("sleeve", sleeves)
        valid_colours = _match_allowed("colour", colours)
        valid_materials = _match_allowed("material", materials)

        # Validate custom filter groups (e.g. ?occasion-fit=formal)
        valid_custom_filters: dict[str, list[str]] = {}
        if query_params is not None:
            for gkey, grp in groups.items():
                if grp.get("source_type") != "custom_assignment" or not grp.get("is_active", True):
                    continue
                pname = str(grp.get("param_name") or gkey)
                if hasattr(query_params, "getlist"):
                    raw_cvals = query_params.getlist(pname)
                elif isinstance(query_params, dict):
                    val = query_params.get(pname)
                    raw_cvals = list(val) if isinstance(val, (list, tuple)) else ([val] if val else [])
                else:
                    raw_cvals = []
                matched_cvals = _match_allowed(gkey, raw_cvals)
                if matched_cvals:
                    valid_custom_filters[pname] = matched_cvals

        # Availability strictly restricted to real inventory states (`in_stock`, `out_of_stock`)
        avail_grp = groups.get("availability")
        valid_avail: list[str] = []
        if avail_grp and avail_grp.get("is_active", True):
            active_avail_keys = {o["value"] for o in avail_grp.get("options", []) if o.get("is_active", True)}
            for av in availability or []:
                clean_av = str(av or "").strip().lower()
                if clean_av in ("in_stock", "out_of_stock") and clean_av in active_avail_keys and clean_av not in valid_avail:
                    valid_avail.append(clean_av)

        def _parse_price(raw: float | str | None) -> float | None:
            if raw is None or str(raw).strip() == "":
                return None
            try:
                val = float(str(raw).strip())
            except (TypeError, ValueError):
                return None
            if val < 0 or val > 100_000:
                return None
            return round(val, 3)

        price_grp = groups.get("price")
        if price_grp and price_grp.get("is_active", True):
            parsed_min = _parse_price(min_price)
            parsed_max = _parse_price(max_price)
            if parsed_min is not None and parsed_max is not None and parsed_min > parsed_max:
                parsed_min, parsed_max = parsed_max, parsed_min
        else:
            parsed_min = None
            parsed_max = None

        return {
            "categories": valid_cats,
            "collections": valid_cols,
            "styles": valid_styles,
            "sleeves": valid_sleeves,
            "colours": valid_colours,
            "materials": valid_materials,
            "custom_filters": valid_custom_filters,
            "min_price": parsed_min,
            "max_price": parsed_max,
            "availability": valid_avail,
        }
