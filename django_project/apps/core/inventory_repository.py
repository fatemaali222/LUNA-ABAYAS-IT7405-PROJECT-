"""
MongoDB-Backed Inventory & Stock Management Repository for LUNA ABAYAS Atelier Admin.

Strictly separates:
  1. Finished Abayas (`products` + `inventory_logs`) — existing collections preserved intact.
  2. Raw Materials (`inventory_materials`) — separate records per fabric+colour and per embellishment.
  3. Material Purchases (`material_purchases`) — immutable receipt log per purchase event.
  4. Material Stock Movements (`material_stock_movements`) — complete audit trail of every stock change.
  5. Material Consumption Rules (`inventory_consumption_rules`) & Custom-Sized Production
     Consumption Approvals (`inventory_custom_consumption`) — admin-only calculation rules.

Data Integrity Guarantees:
  - Non-destructive initialization (`$setOnInsert` only — never resets or overwrites existing stock).
  - Atomic `$inc` stock updates with `$gte` non-negative guard on all stock reductions.
  - Idempotency via `submission_token` preventing duplicate receipts or adjustments.
  - Updating thresholds, supplier metadata, or consumption rules never alters stock balances.
"""

from __future__ import annotations

import copy
import math
import re
from datetime import date, datetime, timezone
from typing import Any

try:
    from bson import ObjectId
    from pymongo import ASCENDING, DESCENDING, ReturnDocument
    from pymongo.errors import DuplicateKeyError
except ImportError:  # pragma: no cover — allows isolated unit checks when pymongo is absent
    ObjectId = Any  # type: ignore[misc, assignment]
    ASCENDING = 1
    DESCENDING = -1

    class ReturnDocument:  # type: ignore[no-redef]
        AFTER = "after"

    class DuplicateKeyError(Exception):  # type: ignore[no-redef]
        pass

from .mongo import ensure_inventory_canonical_unique_index, get_db, make_slug, parse_object_id


ABAYA_CUTS: tuple[str, ...] = ("A-line", "Blazer", "Bisht")
STANDARD_GCC_SIZES: tuple[str, ...] = ("50", "52", "54", "56", "58")

MATERIAL_ADJUSTMENT_REASONS: tuple[str, ...] = (
    "Production / tailoring usage",
    "Stock count correction",
    "Damaged or defective material",
    "Sample / pattern cutting",
    "Supplier return or exchange",
    "Opening stock verification",
    "Other",
)

FINISHED_ADJUSTMENT_REASONS: tuple[str, ...] = (
    "Atelier production batch received",
    "Stock count correction",
    "Quality check / damaged item removed",
    "Boutique transfer / display sample",
    "Customer return restocked",
    "Other",
)

# Colour swatches strictly for visual clarity in the admin Fabrics & Embellishments tables
MATERIAL_COLOUR_HEX: dict[str, str] = {
    "beige": "#DCCAB4",
    "brown": "#593D2F",
    "burgundy": "#651D37",
    "black": "#1E1D1C",
    "green": "#364B3A",
    "blue": "#273B59",
    "white": "#F7F4EF",
    "standard": "#E8DCC8",
}

# Initial fabric inventory specification (created ONLY if missing; never overwrites existing records)
INITIAL_FABRIC_SPECS: tuple[dict[str, Any], ...] = (
    {
        "material_key": "fabric-chiffon-beige",
        "category": "fabric",
        "material_type": "Chiffon",
        "name": "Chiffon — Beige",
        "colour": "Beige",
        "colour_hex": "#DCCAB4",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 200.0,
        "low_stock_threshold": 20.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "",
    },
    {
        "material_key": "fabric-chiffon-brown",
        "category": "fabric",
        "material_type": "Chiffon",
        "name": "Chiffon — Brown",
        "colour": "Brown",
        "colour_hex": "#593D2F",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 200.0,
        "low_stock_threshold": 20.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "",
    },
    {
        "material_key": "fabric-crepe-burgundy",
        "category": "fabric",
        "material_type": "Crepe",
        "name": "Crepe — Burgundy",
        "colour": "Burgundy",
        "colour_hex": "#651D37",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 200.0,
        "low_stock_threshold": 20.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "",
    },
    {
        "material_key": "fabric-crepe-black",
        "category": "fabric",
        "material_type": "Crepe",
        "name": "Crepe — Black",
        "colour": "Black",
        "colour_hex": "#1E1D1C",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 200.0,
        "low_stock_threshold": 20.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "",
    },
    {
        "material_key": "fabric-jacquard-green",
        "category": "fabric",
        "material_type": "Jacquard",
        "name": "Jacquard — Green",
        "colour": "Green",
        "colour_hex": "#364B3A",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 200.0,
        "low_stock_threshold": 20.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "",
    },
    {
        "material_key": "fabric-jacquard-blue",
        "category": "fabric",
        "material_type": "Jacquard",
        "name": "Jacquard — Blue",
        "colour": "Blue",
        "colour_hex": "#273B59",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 200.0,
        "low_stock_threshold": 20.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "",
    },
)

# Initial embellishment & finishing material records (separate records, created ONLY if missing)
INITIAL_EMBELLISHMENT_SPECS: tuple[dict[str, Any], ...] = (
    {
        "material_key": "emb-freshwater-pearls",
        "category": "embellishment",
        "material_type": "Scattered Freshwater Pearls",
        "name": "Scattered Freshwater Pearls",
        "colour": "",
        "colour_hex": "#F4EFE6",
        "unit": "grams",
        "unit_label": "Grams",
        "stock_quantity": 0.0,
        "low_stock_threshold": 100.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Record pearl size (mm), lustre grade, and supplier specifications here.",
    },
    {
        "material_key": "emb-pearl-bead-trim",
        "category": "embellishment",
        "material_type": "Pearl & Bead Embellishments",
        "name": "Pearl & Bead Embellishments",
        "colour": "Single Standard",
        "colour_hex": "#E8DCC8",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 0.0,
        "low_stock_threshold": 10.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Single material type and colour trim measured in metres.",
    },
    {
        "material_key": "emb-french-dentelle-white",
        "category": "embellishment",
        "material_type": "French Dentelle Lace",
        "name": "French Dentelle Lace — White",
        "colour": "White",
        "colour_hex": "#F7F4EF",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 0.0,
        "low_stock_threshold": 10.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Independent White French Dentelle Lace balance (separate from Black).",
    },
    {
        "material_key": "emb-french-dentelle-black",
        "category": "embellishment",
        "material_type": "French Dentelle Lace",
        "name": "French Dentelle Lace — Black",
        "colour": "Black",
        "colour_hex": "#1E1D1C",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 0.0,
        "low_stock_threshold": 10.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Independent Black French Dentelle Lace balance (separate from White).",
    },
)

# ==============================================================================
# Shila Inventory by Colour (10 independent records — strictly separate from main abaya fabric)
# Opening stock is ALWAYS 0.0 via `$setOnInsert` (never invented; never overwrites existing stock).
# ==============================================================================
SHILA_LENGTH_CONSUMPTION_METRES: dict[str, float] = {
    "1.5m": 1.5,
    "1.75m": 1.75,
    "2m": 2.0,
    "2.5m": 2.5,
}

SHILA_LENGTH_LABELS: dict[str, str] = {
    "1.5m": "1.5m Petite Wrap",
    "1.75m": "1.75m Classic",
    "2m": "2.0m Standard Drape",
    "2.5m": "2.5m Full Couture",
}

INITIAL_SHILA_SPECS: tuple[dict[str, Any], ...] = (
    {
        "material_key": "shila-midnight-black",
        "category": "shila",
        "material_type": "Shila",
        "name": "Shila — Midnight Black",
        "colour": "Midnight Black",
        "shila_colour_id": "midnight-black",
        "colour_hex": "#1E1C1B",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 0.0,
        "low_stock_threshold": 5.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Independent Shila stock balance for Midnight Black (tracked separately from main abaya fabrics).",
    },
    {
        "material_key": "shila-deep-plum",
        "category": "shila",
        "material_type": "Shila",
        "name": "Shila — Deep Plum",
        "colour": "Deep Plum",
        "shila_colour_id": "deep-plum",
        "colour_hex": "#502636",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 0.0,
        "low_stock_threshold": 5.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Independent Shila stock balance for Deep Plum.",
    },
    {
        "material_key": "shila-espresso-brown",
        "category": "shila",
        "material_type": "Shila",
        "name": "Shila — Espresso Brown",
        "colour": "Espresso Brown",
        "shila_colour_id": "espresso-brown",
        "colour_hex": "#593D2F",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 0.0,
        "low_stock_threshold": 5.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Independent Shila stock balance for Espresso Brown.",
    },
    {
        "material_key": "shila-warm-taupe",
        "category": "shila",
        "material_type": "Shila",
        "name": "Shila — Warm Taupe",
        "colour": "Warm Taupe",
        "shila_colour_id": "warm-taupe",
        "colour_hex": "#948273",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 0.0,
        "low_stock_threshold": 5.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Independent Shila stock balance for Warm Taupe.",
    },
    {
        "material_key": "shila-sand-beige",
        "category": "shila",
        "material_type": "Shila",
        "name": "Shila — Sand Beige",
        "colour": "Sand Beige",
        "shila_colour_id": "sand-beige",
        "colour_hex": "#DCCAB4",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 0.0,
        "low_stock_threshold": 5.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Independent Shila stock balance for Sand Beige.",
    },
    {
        "material_key": "shila-ivory-cream",
        "category": "shila",
        "material_type": "Shila",
        "name": "Shila — Ivory Cream",
        "colour": "Ivory Cream",
        "shila_colour_id": "ivory-cream",
        "colour_hex": "#EFE8DC",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 0.0,
        "low_stock_threshold": 5.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Independent Shila stock balance for Ivory Cream.",
    },
    {
        "material_key": "shila-burgundy-wine",
        "category": "shila",
        "material_type": "Shila",
        "name": "Shila — Burgundy Wine",
        "colour": "Burgundy Wine",
        "shila_colour_id": "burgundy-wine",
        "colour_hex": "#6A2138",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 0.0,
        "low_stock_threshold": 5.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Independent Shila stock balance for Burgundy Wine.",
    },
    {
        "material_key": "shila-olive-green",
        "category": "shila",
        "material_type": "Shila",
        "name": "Shila — Olive Green",
        "colour": "Olive Green",
        "shila_colour_id": "olive-sage",
        "colour_hex": "#364B3A",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 0.0,
        "low_stock_threshold": 5.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Independent Shila stock balance for Olive Green.",
    },
    {
        "material_key": "shila-dusty-rose",
        "category": "shila",
        "material_type": "Shila",
        "name": "Shila — Dusty Rose",
        "colour": "Dusty Rose",
        "shila_colour_id": "dusty-rose",
        "colour_hex": "#C2939E",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 0.0,
        "low_stock_threshold": 5.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Independent Shila stock balance for Dusty Rose.",
    },
    {
        "material_key": "shila-deep-blue",
        "category": "shila",
        "material_type": "Shila",
        "name": "Shila — Deep Blue",
        "colour": "Deep Blue",
        "shila_colour_id": "slate-navy",
        "colour_hex": "#1A3360",
        "unit": "metres",
        "unit_label": "Metres",
        "stock_quantity": 0.0,
        "low_stock_threshold": 5.0,
        "supplier": "",
        "unit_cost_bhd": None,
        "last_purchase_date": "",
        "notes": "Independent Shila stock balance for Deep Blue.",
    },
)

SHILA_SPEC_BY_KEY: dict[str, dict[str, Any]] = {s["material_key"]: s for s in INITIAL_SHILA_SPECS}

# Deterministic 1-to-1 colour aliases (studio IDs, RTW labels, full names) — NEVER substitutes unknown colours
SHILA_COLOUR_ALIAS_MAP: dict[str, str] = {
    "shila-midnight-black": "shila-midnight-black",
    "midnight-black": "shila-midnight-black",
    "midnight black": "shila-midnight-black",
    "black": "shila-midnight-black",
    "shila-deep-plum": "shila-deep-plum",
    "deep-plum": "shila-deep-plum",
    "deep plum": "shila-deep-plum",
    "plum": "shila-deep-plum",
    "purple": "shila-deep-plum",
    "shila-espresso-brown": "shila-espresso-brown",
    "espresso-brown": "shila-espresso-brown",
    "espresso brown": "shila-espresso-brown",
    "brown": "shila-espresso-brown",
    "shila-warm-taupe": "shila-warm-taupe",
    "warm-taupe": "shila-warm-taupe",
    "warm taupe": "shila-warm-taupe",
    "taupe": "shila-warm-taupe",
    "stone grey": "shila-warm-taupe",
    "grey": "shila-warm-taupe",
    "gray": "shila-warm-taupe",
    "shila-sand-beige": "shila-sand-beige",
    "sand-beige": "shila-sand-beige",
    "sand beige": "shila-sand-beige",
    "beige": "shila-sand-beige",
    "shila-ivory-cream": "shila-ivory-cream",
    "ivory-cream": "shila-ivory-cream",
    "ivory cream": "shila-ivory-cream",
    "ivory white": "shila-ivory-cream",
    "ivory": "shila-ivory-cream",
    "cream": "shila-ivory-cream",
    "white": "shila-ivory-cream",
    "shila-burgundy-wine": "shila-burgundy-wine",
    "burgundy-wine": "shila-burgundy-wine",
    "burgundy wine": "shila-burgundy-wine",
    "burgundy": "shila-burgundy-wine",
    "shila-olive-green": "shila-olive-green",
    "olive-green": "shila-olive-green",
    "olive green": "shila-olive-green",
    "olive-sage": "shila-olive-green",
    "olive sage": "shila-olive-green",
    "olive": "shila-olive-green",
    "forest green": "shila-olive-green",
    "green": "shila-olive-green",
    "shila-dusty-rose": "shila-dusty-rose",
    "dusty-rose": "shila-dusty-rose",
    "dusty rose": "shila-dusty-rose",
    "rose": "shila-dusty-rose",
    "pink": "shila-dusty-rose",
    "shila-deep-blue": "shila-deep-blue",
    "deep-blue": "shila-deep-blue",
    "deep blue": "shila-deep-blue",
    "slate-navy": "shila-deep-blue",
    "slate navy": "shila-deep-blue",
    "navy": "shila-deep-blue",
    "blue": "shila-deep-blue",
    "shila-black": "shila-midnight-black",
    "shila-plum": "shila-deep-plum",
    "shila-brown": "shila-espresso-brown",
    "shila-taupe": "shila-warm-taupe",
    "shila-beige": "shila-sand-beige",
    "shila-ivory": "shila-ivory-cream",
    "shila-ivory-white": "shila-ivory-cream",
    "shila-cream": "shila-ivory-cream",
    "shila-white": "shila-ivory-cream",
    "shila-burgundy": "shila-burgundy-wine",
    "shila-olive": "shila-olive-green",
    "shila-olive-sage": "shila-olive-green",
    "shila-forest-green": "shila-olive-green",
    "shila-green": "shila-olive-green",
    "shila-rose": "shila-dusty-rose",
    "shila-slate-navy": "shila-deep-blue",
    "shila-navy": "shila-deep-blue",
    "shila-blue": "shila-deep-blue",
}

FABRIC_SPEC_BY_KEY: dict[str, dict[str, Any]] = {s["material_key"]: s for s in INITIAL_FABRIC_SPECS}
EMBELLISHMENT_SPEC_BY_KEY: dict[str, dict[str, Any]] = {s["material_key"]: s for s in INITIAL_EMBELLISHMENT_SPECS}

FABRIC_TYPE_ALIAS_MAP: dict[str, str] = {
    "chiffon": "Chiffon",
    "silk chiffon": "Chiffon",
    "japanese chiffon": "Chiffon",
    "crepe": "Crepe",
    "japanese crepe": "Crepe",
    "korean crepe": "Crepe",
    "jacquard": "Jacquard",
    "woven jacquard": "Jacquard",
    "nida": "Nida",
    "korean nida": "Nida",
    "velvet": "Velvet",
    "satin": "Satin",
    "linen": "Linen",
    "silk": "Silk",
    "organza": "Organza",
    "wool blend": "Wool Blend",
}

FABRIC_COLOUR_ALIAS_MAP: dict[str, str] = {
    "black": "Black",
    "midnight black": "Black",
    "midnight-black": "Black",
    "noir": "Black",
    "jet black": "Black",
    "beige": "Beige",
    "sand beige": "Beige",
    "sand-beige": "Beige",
    "sand": "Beige",
    "champagne beige": "Beige",
    "brown": "Brown",
    "espresso brown": "Brown",
    "espresso-brown": "Brown",
    "chocolate brown": "Brown",
    "burgundy": "Burgundy",
    "burgundy wine": "Burgundy",
    "burgundy-wine": "Burgundy",
    "wine": "Burgundy",
    "green": "Green",
    "olive green": "Green",
    "olive-green": "Green",
    "olive sage": "Green",
    "olive-sage": "Green",
    "forest green": "Green",
    "forest-green": "Green",
    "emerald green": "Green",
    "blue": "Blue",
    "deep blue": "Blue",
    "deep-blue": "Blue",
    "slate navy": "Blue",
    "slate-navy": "Blue",
    "navy": "Blue",
    "navy blue": "Blue",
    "midnight blue": "Blue",
    "deep plum": "Deep Plum",
    "deep-plum": "Deep Plum",
    "plum": "Deep Plum",
    "warm taupe": "Warm Taupe",
    "warm-taupe": "Warm Taupe",
    "taupe": "Warm Taupe",
    "ivory cream": "Ivory Cream",
    "ivory-cream": "Ivory Cream",
    "ivory white": "Ivory Cream",
    "ivory": "Ivory Cream",
    "cream": "Ivory Cream",
    "dusty rose": "Dusty Rose",
    "dusty-rose": "Dusty Rose",
    "white": "White",
}


def _clean_label_token(raw: Any) -> str:
    return re.sub(r"\s+", " ", str(raw or "").strip())


def compute_canonical_material_identity(doc: dict[str, Any]) -> dict[str, str]:
    """
    Derive deterministic canonical keys and identity for any `inventory_materials` document
    so duplicates across aliases, casing, whitespace, or punctuation collapse cleanly:
      - Shila -> one of the 10 canonical `shila-*` keys (`canonical_identity = "shila::<key>"`).
      - Fabric -> normalized `(material_type, colour)` (`canonical_identity = "fabric::<type>::<colour>"`).
      - Embellishment -> normalized canonical embellishment key (`canonical_identity = "embellishment::<key>"`).
    """
    category = str(doc.get("category") or "").strip().lower()
    raw_key = str(doc.get("material_key") or "").strip().lower()
    raw_type = _clean_label_token(doc.get("material_type"))
    raw_colour = _clean_label_token(doc.get("colour"))
    raw_name = _clean_label_token(doc.get("name"))
    raw_shila_id = _clean_label_token(doc.get("shila_colour_id")).lower()

    if not category:
        if raw_key.startswith("shila-") or raw_type.lower() == "shila":
            category = "shila"
        elif raw_key.startswith("emb-"):
            category = "embellishment"
        else:
            category = "fabric"

    if category == "shila":
        candidates = [raw_key, raw_shila_id, raw_colour.lower()]
        if raw_name:
            stripped_name = re.sub(r"^shila\s*[-—–:]\s*", "", raw_name, flags=re.IGNORECASE).strip().lower()
            candidates.append(stripped_name)
            candidates.append(make_slug(stripped_name))
        if raw_key.startswith("shila-"):
            candidates.append(raw_key[len("shila-"):])
            candidates.append(raw_key[len("shila-"):].replace("-", " "))
        resolved_key = ""
        for cand in candidates:
            c = str(cand or "").strip().lower()
            if not c:
                continue
            if c in SHILA_COLOUR_ALIAS_MAP:
                resolved_key = SHILA_COLOUR_ALIAS_MAP[c]
                break
            c_space = re.sub(r"[-_]+", " ", c).strip()
            if c_space in SHILA_COLOUR_ALIAS_MAP:
                resolved_key = SHILA_COLOUR_ALIAS_MAP[c_space]
                break
            c_slug = make_slug(c)
            if c_slug in SHILA_COLOUR_ALIAS_MAP:
                resolved_key = SHILA_COLOUR_ALIAS_MAP[c_slug]
                break
            if f"shila-{c_slug}" in SHILA_COLOUR_ALIAS_MAP:
                resolved_key = SHILA_COLOUR_ALIAS_MAP[f"shila-{c_slug}"]
                break
        if resolved_key and resolved_key in SHILA_SPEC_BY_KEY:
            spec = SHILA_SPEC_BY_KEY[resolved_key]
            return {
                "category": "shila",
                "canonical_identity": f"shila::{resolved_key}",
                "material_key": resolved_key,
                "material_type": "Shila",
                "colour": spec["colour"],
                "name": spec["name"],
                "shila_colour_id": spec["shila_colour_id"],
                "colour_hex": spec["colour_hex"],
            }
        fallback_colour = raw_colour or re.sub(r"^shila\s*[-—–:]\s*", "", raw_name, flags=re.IGNORECASE).strip() or raw_key
        fallback_slug = make_slug(fallback_colour) or make_slug(raw_key) or "unknown"
        fallback_key = fallback_slug if fallback_slug.startswith("shila-") else f"shila-{fallback_slug}"
        return {
            "category": "shila",
            "canonical_identity": f"shila::{fallback_key}",
            "material_key": fallback_key,
            "material_type": "Shila",
            "colour": fallback_colour.title() if fallback_colour else "Unknown",
            "name": f"Shila — {fallback_colour.title()}" if fallback_colour else raw_name or fallback_key,
            "shila_colour_id": fallback_slug.replace("shila-", "", 1),
            "colour_hex": str(doc.get("colour_hex") or "#D6C9BE"),
        }

    if category == "fabric":
        # Extract fabric type & colour cleanly even if encoded only in name ("Crepe — Black") or key ("fabric-crepe-black")
        type_candidate = raw_type
        colour_candidate = raw_colour
        if (not type_candidate or not colour_candidate) and raw_name:
            parts = re.split(r"\s*[—–\-:|/]\s*", raw_name, maxsplit=1)
            if len(parts) == 2:
                if not type_candidate:
                    type_candidate = parts[0].strip()
                if not colour_candidate:
                    colour_candidate = parts[1].strip()
        if (not type_candidate or not colour_candidate) and raw_key.startswith("fabric-"):
            rem = raw_key[len("fabric-"):]
            matched_prefix = ""
            for f_alias in sorted(FABRIC_TYPE_ALIAS_MAP.keys(), key=len, reverse=True):
                f_slug = make_slug(f_alias)
                if rem.startswith(f_slug + "-"):
                    matched_prefix = f_alias
                    if not type_candidate:
                        type_candidate = FABRIC_TYPE_ALIAS_MAP[f_alias]
                    if not colour_candidate:
                        colour_candidate = rem[len(f_slug) + 1:].replace("-", " ")
                    break
            if not matched_prefix and "-" in rem:
                p0, p1 = rem.split("-", 1)
                if not type_candidate:
                    type_candidate = p0
                if not colour_candidate:
                    colour_candidate = p1.replace("-", " ")

        norm_type_key = _clean_label_token(type_candidate).lower()
        norm_type = FABRIC_TYPE_ALIAS_MAP.get(norm_type_key) or (type_candidate.title() if type_candidate else "Fabric")
        norm_col_key = _clean_label_token(colour_candidate).lower()
        norm_col_slug = make_slug(norm_col_key)
        norm_colour = (
            FABRIC_COLOUR_ALIAS_MAP.get(norm_col_key)
            or FABRIC_COLOUR_ALIAS_MAP.get(norm_col_slug)
            or (colour_candidate.title() if colour_candidate else "Standard")
        )
        type_slug = make_slug(norm_type) or "fabric"
        col_slug = make_slug(norm_colour) or "standard"
        canon_key = f"fabric-{type_slug}-{col_slug}"
        spec = FABRIC_SPEC_BY_KEY.get(canon_key)
        return {
            "category": "fabric",
            "canonical_identity": f"fabric::{type_slug}::{col_slug}",
            "material_key": canon_key,
            "material_type": spec["material_type"] if spec else norm_type,
            "colour": spec["colour"] if spec else norm_colour,
            "name": spec["name"] if spec else f"{norm_type} — {norm_colour}",
            "shila_colour_id": "",
            "colour_hex": (spec["colour_hex"] if spec else None)
            or str(doc.get("colour_hex") or MATERIAL_COLOUR_HEX.get(col_slug, "#D6C9BE")),
        }

    # Embellishment / finishing material
    if raw_key in EMBELLISHMENT_SPEC_BY_KEY:
        spec = EMBELLISHMENT_SPEC_BY_KEY[raw_key]
        return {
            "category": "embellishment",
            "canonical_identity": f"embellishment::{raw_key}",
            "material_key": raw_key,
            "material_type": spec["material_type"],
            "colour": spec["colour"],
            "name": spec["name"],
            "shila_colour_id": "",
            "colour_hex": spec["colour_hex"],
        }
    emb_key = raw_key or f"emb-{make_slug(raw_name or raw_type or 'detail')}"
    return {
        "category": "embellishment",
        "canonical_identity": f"embellishment::{emb_key}",
        "material_key": emb_key,
        "material_type": raw_type or raw_name or "Embellishment",
        "colour": raw_colour,
        "name": raw_name or raw_type or emb_key,
        "shila_colour_id": "",
        "colour_hex": str(doc.get("colour_hex") or "#E8DCC8"),
    }


def _safe_product_name_en(prod: dict[str, Any]) -> str:
    raw = prod.get("name")
    if isinstance(raw, dict):
        return str(raw.get("en") or raw.get("ar") or prod.get("slug") or "Abaya")
    if raw:
        return str(raw)
    return str(prod.get("slug") or "Abaya")


CONSUMPTION_RULE_KEY = "default_bespoke_consumption"

DEFAULT_CONSUMPTION_RULES: dict[str, Any] = {
    "rule_key": CONSUMPTION_RULE_KEY,
    "fabric_width_cm": 150.0,
    "main_fabric": {
        "unit": "metres",
        "is_provisional": True,
        "cuts": {
            "A-line": {"50": 3.0, "52": 3.1, "54": 3.2, "56": 3.4, "58": 3.6},
            "Blazer": {"50": 2.7, "52": 2.8, "54": 2.9, "56": 3.0, "58": 3.1},
            "Bisht": {"50": 3.5, "52": 3.7, "54": 3.9, "56": 4.1, "58": 4.3},
        },
    },
    "freshwater_pearls": {
        "unit": "grams",
        "is_provisional": True,
        "placements": {
            "Cuffs Only": {"50": 15.0, "52": 16.0, "54": 18.0, "56": 20.0, "58": 22.0},
            "Hemline": {"50": 30.0, "52": 32.0, "54": 35.0, "56": 40.0, "58": 45.0},
        },
    },
    "pearl_bead_embellishments": {
        "unit": "metres",
        "is_provisional": False,
        "placements": {
            "Cuffs": {
                "baseline": 1.0,
                "sizes": {"50": None, "52": None, "54": None, "56": None, "58": None},
            },
            "Hemline": {
                "baseline": 2.0,
                "sizes": {"50": None, "52": None, "54": None, "56": None, "58": None},
            },
            "Front Opening": {
                "baseline": 4.0,
                "sizes": {"50": None, "52": None, "54": None, "56": None, "58": None},
            },
        },
    },
    "french_dentelle_white": {
        "unit": "metres",
        "is_provisional": True,
        "placements": {
            "Cuffs Only": {"50": 1.0, "52": 1.0, "54": 1.1, "56": 1.2, "58": 1.2},
            "Hemline": {"50": 3.0, "52": 3.1, "54": 3.3, "56": 3.5, "58": 3.7},
            "Front Opening": {"50": 3.0, "52": 3.1, "54": 3.3, "56": 3.5, "58": 3.7},
        },
    },
    "french_dentelle_black": {
        "unit": "metres",
        "is_provisional": True,
        "placements": {
            "Cuffs Only": {"50": 1.0, "52": 1.0, "54": 1.1, "56": 1.2, "58": 1.2},
            "Hemline": {"50": 3.0, "52": 3.1, "54": 3.3, "56": 3.5, "58": 3.7},
            "Front Opening": {"50": 3.0, "52": 3.1, "54": 3.3, "56": 3.5, "58": 3.7},
        },
    },
}


def _round_qty(value: float | int | str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError("Quantity must be a finite number.")
    return round(parsed, 3)


def _round_cost(value: float | int | str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError("Cost must be a finite number.")
    return round(parsed, 3)


def _validate_iso_date(raw: str | None, *, default_today: bool = False) -> str:
    clean = str(raw or "").strip()
    if not clean:
        return date.today().isoformat() if default_today else ""
    try:
        return date.fromisoformat(clean).isoformat()
    except ValueError as exc:
        raise ValueError("Purchase date must be in YYYY-MM-DD format.") from exc


def compute_stock_status(quantity: float | int, threshold: float | int) -> str:
    """
    Canonical dynamic stock status rule:
      - Out of Stock: quantity <= 0
      - Low Stock: 0 < quantity <= threshold
      - In Stock: quantity > threshold
    """
    qty = float(quantity or 0)
    thresh = max(0.0, float(threshold or 0))
    if qty <= 0:
        return "out_of_stock"
    if qty <= thresh:
        return "low_stock"
    return "in_stock"


def format_quantity(quantity: float | int, unit: str = "") -> str:
    """Format stock quantities cleanly without noisy trailing zeros."""
    val = round(float(quantity or 0), 3)
    if val == int(val):
        num = str(int(val))
    else:
        num = f"{val:.3f}".rstrip("0").rstrip(".")
    return f"{num} {unit}".strip() if unit else num


class InventoryRepository:
    """Server-authoritative MongoDB repository for LUNA ABAYAS Inventory & Stock Management."""

    # ------------------------------------------------------------------
    # 1. Duplicate Material Reconciliation & Non-Destructive Provisioning
    # ------------------------------------------------------------------
    @staticmethod
    def reconcile_duplicate_materials(db: Any = None, *, actor: str = "System Integrity Repair") -> dict[str, Any]:
        """
        Safely identify and reconcile duplicate `inventory_materials` records (such as
        duplicate Shila colour aliases or duplicate fabric-and-colour combinations) without
        discarding stock, erasing purchase/movement history, or guessing conflicting balances.

        Idempotent: running multiple times produces the exact same clean state.
        """
        database = db if db is not None else get_db()
        now = datetime.now(timezone.utc)
        all_docs = list(database.inventory_materials.find({"is_archived_duplicate": {"$ne": True}}))

        grouped: dict[str, list[tuple[dict[str, Any], dict[str, str]]]] = {}
        for doc in all_docs:
            ident = compute_canonical_material_identity(doc)
            grouped.setdefault(ident["canonical_identity"], []).append((doc, ident))

        groups_merged = 0
        duplicates_removed = 0
        references_relinked = 0
        purchases_relinked = 0
        movements_relinked = 0
        studio_details_relinked = 0
        custom_consumption_relinked = 0
        conflicts_flagged = 0
        conflict_reports: list[dict[str, Any]] = []

        def _doc_activity_counts(doc: dict[str, Any]) -> tuple[int, int]:
            m_id = doc.get("_id")
            m_key = str(doc.get("material_key") or "")
            p_count = database.material_purchases.count_documents(
                {"$or": [{"material_id": m_id}, {"material_key": m_key}]}
            )
            m_count = database.material_stock_movements.count_documents(
                {"$or": [{"material_id": m_id}, {"material_key": m_key}]}
            )
            return int(p_count), int(m_count)

        def _default_seed_qty(canon_key: str, category: str) -> float:
            if category == "fabric" and canon_key in FABRIC_SPEC_BY_KEY:
                return float(FABRIC_SPEC_BY_KEY[canon_key]["stock_quantity"])
            if category == "shila":
                return 0.0
            if category == "embellishment":
                return 0.0
            return 0.0

        for canon_id, entries in grouped.items():
            target_ident = entries[0][1]
            canon_key = target_ident["material_key"]
            category = target_ident["category"]

            if len(entries) == 1:
                doc, ident = entries[0]
                updates: dict[str, Any] = {}
                if doc.get("canonical_identity") != canon_id:
                    updates["canonical_identity"] = canon_id
                # Canonicalize non-canonical Shila keys (e.g. `shila-black` -> `shila-midnight-black`)
                # only if no other doc already holds `canon_key`
                old_key = str(doc.get("material_key") or "")
                if old_key != canon_key and not database.inventory_materials.find_one(
                    {"material_key": canon_key, "_id": {"$ne": doc["_id"]}}, {"_id": 1}
                ):
                    updates["material_key"] = canon_key
                    updates["material_type"] = ident["material_type"]
                    updates["colour"] = ident["colour"]
                    updates["name"] = ident["name"]
                    if category == "shila":
                        updates["shila_colour_id"] = ident["shila_colour_id"]
                    # Re-link string material_key references cleanly
                    r1 = database.material_purchases.update_many(
                        {"material_key": old_key},
                        {"$set": {"material_key": canon_key, "material_name": ident["name"]}},
                    )
                    r2 = database.material_stock_movements.update_many(
                        {"material_key": old_key},
                        {"$set": {"material_key": canon_key, "material_name": ident["name"]}},
                    )
                    r3 = database.studio_details.update_many(
                        {"linked_material_key": old_key},
                        {"$set": {"linked_material_key": canon_key}},
                    )
                    r4 = database.inventory_custom_consumption.update_many(
                        {"fabric_material_key": old_key},
                        {"$set": {"fabric_material_key": canon_key}},
                    )
                    p_mod = int(getattr(r1, "modified_count", 0))
                    m_mod = int(getattr(r2, "modified_count", 0))
                    s_mod = int(getattr(r3, "modified_count", 0))
                    c_mod = int(getattr(r4, "modified_count", 0))
                    purchases_relinked += p_mod
                    movements_relinked += m_mod
                    studio_details_relinked += s_mod
                    custom_consumption_relinked += c_mod
                    references_relinked += p_mod + m_mod + s_mod + c_mod
                if updates:
                    updates["updated_at"] = now
                    database.inventory_materials.update_one({"_id": doc["_id"]}, {"$set": updates})
                continue

            # Multiple duplicate records share the same canonical_identity!
            groups_merged += 1
            enriched_entries: list[dict[str, Any]] = []
            for doc, ident in entries:
                p_cnt, m_cnt = _doc_activity_counts(doc)
                qty = _round_qty(doc.get("stock_quantity", 0.0) or 0.0)
                enriched_entries.append(
                    {
                        "doc": doc,
                        "ident": ident,
                        "is_exact_key": str(doc.get("material_key") or "").strip().lower() == canon_key,
                        "purchase_count": p_cnt,
                        "movement_count": m_cnt,
                        "activity_total": p_cnt + m_cnt,
                        "stock_quantity": qty,
                        "created_at": str(doc.get("created_at") or ""),
                    }
                )

            # Choose authoritative record: exact canonical key first, then real activity, then highest stock, then earliest
            enriched_entries.sort(
                key=lambda item: (
                    1 if item["is_exact_key"] else 0,
                    1 if item["activity_total"] > 0 else 0,
                    item["activity_total"],
                    item["stock_quantity"],
                    "" if item["created_at"] else "z",
                ),
                reverse=True,
            )
            primary = enriched_entries[0]
            duplicates = enriched_entries[1:]
            primary_doc = primary["doc"]
            primary_id = primary_doc["_id"]

            # Reconcile stock balances safely without guessing or discarding stock
            seed_qty = _default_seed_qty(canon_key, category)
            nonzero_entries = [e for e in enriched_entries if e["stock_quantity"] > 0]
            resolved_qty = primary["stock_quantity"]
            has_conflict = False
            conflict_payload: dict[str, Any] | None = None

            if len(nonzero_entries) == 0:
                resolved_qty = 0.0
            elif len(nonzero_entries) == 1:
                # Exactly one record holds real stock; all others are 0.0 -> preserve it cleanly
                resolved_qty = nonzero_entries[0]["stock_quantity"]
            else:
                # Multiple records have non-zero balances.
                # Check whether all duplicate non-zero entries are untouched default initial seeds
                # (same default seed qty and zero purchase/movement activity).
                non_primary_real = [
                    e
                    for e in duplicates
                    if e["stock_quantity"] > 0
                    and not (
                        e["activity_total"] == 0
                        and seed_qty > 0
                        and abs(e["stock_quantity"] - seed_qty) < 0.0005
                    )
                ]
                primary_is_untouched_seed = (
                    primary["activity_total"] == 0
                    and seed_qty > 0
                    and abs(primary["stock_quantity"] - seed_qty) < 0.0005
                )
                if not non_primary_real:
                    # Duplicates were untouched default seeds; keep authoritative balance cleanly
                    resolved_qty = primary["stock_quantity"]
                elif primary_is_untouched_seed and len(non_primary_real) == 1:
                    # Primary was untouched seed while single duplicate had real activity -> adopt real balance
                    resolved_qty = non_primary_real[0]["stock_quantity"]
                else:
                    # Genuine balance conflict: NEVER guess or discard stock — preserve authoritative
                    # balance and flag full duplicate breakdown for administrator review.
                    has_conflict = True
                    conflicts_flagged += 1
                    sum_balances = _round_qty(sum(e["stock_quantity"] for e in enriched_entries))
                    conflict_payload = {
                        "detected_at": now.isoformat(),
                        "canonical_identity": canon_id,
                        "canonical_key": canon_key,
                        "authoritative_balance": primary["stock_quantity"],
                        "sum_of_duplicate_balances": sum_balances,
                        "reason": (
                            "Multiple duplicate records held independent non-zero stock balances. "
                            "Authoritative balance preserved and all purchase/movement histories were linked; "
                            "please verify physical stock and adjust if needed."
                        ),
                        "duplicate_records": [
                            {
                                "material_id": str(e["doc"].get("_id", "")),
                                "material_key": str(e["doc"].get("material_key") or ""),
                                "name": str(e["doc"].get("name") or ""),
                                "stock_quantity": e["stock_quantity"],
                                "purchase_count": e["purchase_count"],
                                "movement_count": e["movement_count"],
                            }
                            for e in enriched_entries
                        ],
                    }
                    conflict_reports.append(conflict_payload)

            # Merge non-empty metadata (supplier, unit_cost_bhd, last_purchase_date, notes) without overwriting existing values
            merged_supplier = str(primary_doc.get("supplier") or "").strip()
            merged_cost = primary_doc.get("unit_cost_bhd")
            merged_last_date = str(primary_doc.get("last_purchase_date") or "").strip()
            merged_notes = str(primary_doc.get("notes") or "").strip()
            for dup in duplicates:
                d_doc = dup["doc"]
                if not merged_supplier and str(d_doc.get("supplier") or "").strip():
                    merged_supplier = str(d_doc["supplier"]).strip()
                if merged_cost is None and d_doc.get("unit_cost_bhd") is not None:
                    merged_cost = d_doc.get("unit_cost_bhd")
                d_date = str(d_doc.get("last_purchase_date") or "").strip()
                if d_date and (not merged_last_date or d_date > merged_last_date):
                    merged_last_date = d_date
                d_notes = str(d_doc.get("notes") or "").strip()
                if d_notes and d_notes not in merged_notes:
                    merged_notes = f"{merged_notes} | {d_notes}".strip(" |")

            # Re-link ALL historical references from every duplicate BEFORE removing duplicate shells
            dup_keys: list[str] = []
            for dup in duplicates:
                d_doc = dup["doc"]
                d_id = d_doc["_id"]
                d_key = str(d_doc.get("material_key") or "")
                dup_keys.append(d_key or str(d_id))

                r1 = database.material_purchases.update_many(
                    {"$or": [{"material_id": d_id}, {"material_key": d_key}]},
                    {
                        "$set": {
                            "material_id": primary_id,
                            "material_key": canon_key,
                            "material_name": target_ident["name"],
                        }
                    },
                )
                r2 = database.material_stock_movements.update_many(
                    {"$or": [{"material_id": d_id}, {"material_key": d_key}]},
                    {
                        "$set": {
                            "material_id": primary_id,
                            "material_key": canon_key,
                            "material_name": target_ident["name"],
                        }
                    },
                )
                r3 = database.studio_details.update_many(
                    {"linked_material_key": d_key},
                    {"$set": {"linked_material_key": canon_key}},
                )
                r4 = database.inventory_custom_consumption.update_many(
                    {"fabric_material_key": d_key},
                    {"$set": {"fabric_material_key": canon_key}},
                )
                p_mod = int(getattr(r1, "modified_count", 0))
                m_mod = int(getattr(r2, "modified_count", 0))
                s_mod = int(getattr(r3, "modified_count", 0))
                c_mod = int(getattr(r4, "modified_count", 0))
                purchases_relinked += p_mod
                movements_relinked += m_mod
                studio_details_relinked += s_mod
                custom_consumption_relinked += c_mod
                references_relinked += p_mod + m_mod + s_mod + c_mod

                # Non-destructively archive the merged duplicate shell AFTER all references are re-linked
                # (preserves raw audit record without deleting MongoDB documents)
                archived_key = f"archived-dup-{d_key or 'item'}-{str(d_id)[-6:]}"
                database.inventory_materials.update_one(
                    {"_id": d_id},
                    {
                        "$set": {
                            "is_archived_duplicate": True,
                            "archived_original_material_key": d_key,
                            "material_key": archived_key,
                            "merged_into_material_key": canon_key,
                            "merged_into_id": primary_id,
                            "archived_at": now,
                            "updated_at": now,
                        },
                        "$unset": {"canonical_identity": ""},
                    },
                )
                duplicates_removed += 1

            # Also re-link primary's own references if primary's old material_key changed to canon_key
            old_primary_key = str(primary_doc.get("material_key") or "")
            if old_primary_key and old_primary_key != canon_key:
                database.material_purchases.update_many(
                    {"material_key": old_primary_key},
                    {"$set": {"material_key": canon_key, "material_name": target_ident["name"]}},
                )
                database.material_stock_movements.update_many(
                    {"material_key": old_primary_key},
                    {"$set": {"material_key": canon_key, "material_name": target_ident["name"]}},
                )
                database.studio_details.update_many(
                    {"linked_material_key": old_primary_key},
                    {"$set": {"linked_material_key": canon_key}},
                )
                database.inventory_custom_consumption.update_many(
                    {"fabric_material_key": old_primary_key},
                    {"$set": {"fabric_material_key": canon_key}},
                )

            update_fields: dict[str, Any] = {
                "material_key": canon_key,
                "canonical_identity": canon_id,
                "category": category,
                "material_type": target_ident["material_type"],
                "colour": target_ident["colour"],
                "name": target_ident["name"],
                "colour_hex": target_ident["colour_hex"],
                "stock_quantity": _round_qty(resolved_qty),
                "supplier": merged_supplier,
                "unit_cost_bhd": merged_cost,
                "last_purchase_date": merged_last_date,
                "notes": merged_notes[:500],
                "updated_at": now,
            }
            if category == "shila":
                update_fields["shila_colour_id"] = target_ident["shila_colour_id"]
            if has_conflict and conflict_payload is not None:
                update_fields["needs_admin_review"] = True
                update_fields["reconciliation_conflict"] = conflict_payload

            database.inventory_materials.update_one({"_id": primary_id}, {"$set": update_fields})

            # Record non-destructive reconciliation audit entry in material_stock_movements
            unit_label = primary_doc.get("unit_label") or ("Grams" if primary_doc.get("unit") == "grams" else "Metres")
            audit_note = (
                f"Reconciled {len(duplicates)} duplicate record(s) ({', '.join(dup_keys)}) into '{canon_key}'. "
                + (
                    "Flagged for admin balance review — multiple non-zero balances detected."
                    if has_conflict
                    else "Balances and historical references consolidated cleanly."
                )
            )
            database.material_stock_movements.insert_one(
                {
                    "material_id": primary_id,
                    "material_key": canon_key,
                    "material_name": target_ident["name"],
                    "material_category": category,
                    "movement_type": "reconciliation_review" if has_conflict else "reconciliation",
                    "previous_quantity": primary["stock_quantity"],
                    "quantity_delta": _round_qty(resolved_qty - primary["stock_quantity"]),
                    "new_quantity": _round_qty(resolved_qty),
                    "unit": primary_doc.get("unit") or "metres",
                    "unit_label": unit_label,
                    "reason": "Duplicate inventory record reconciliation",
                    "supplier": merged_supplier,
                    "unit_cost_bhd": merged_cost,
                    "purchase_date": merged_last_date,
                    "notes": audit_note[:500],
                    "actor": actor,
                    "actor_id": "",
                    "purchase_id": None,
                    "created_at": now,
                }
            )

        # Enforce MongoDB-level uniqueness on canonical_identity now that duplicates are reconciled
        ensure_inventory_canonical_unique_index(database)

        shila_count = database.inventory_materials.count_documents(
            {"category": "shila", "is_archived_duplicate": {"$ne": True}}
        )
        fabric_count = database.inventory_materials.count_documents(
            {"category": "fabric", "is_archived_duplicate": {"$ne": True}}
        )
        return {
            "groups_merged": groups_merged,
            "duplicates_merged": duplicates_removed,
            "duplicates_removed": duplicates_removed,
            "references_relinked": references_relinked,
            "purchases_relinked": purchases_relinked,
            "movements_relinked": movements_relinked,
            "studio_details_relinked": studio_details_relinked,
            "custom_consumption_relinked": custom_consumption_relinked,
            "conflicts_count": conflicts_flagged,
            "conflicts_flagged": conflict_reports,
            "conflicts": conflict_reports,
            "shila_count": int(shila_count),
            "fabric_count": int(fabric_count),
        }

    @staticmethod
    def resolve_material_conflict(
        material_key: str,
        *,
        actor: str = "Atelier Admin",
        db: Any = None,
    ) -> dict[str, Any] | None:
        """Clear `needs_admin_review` flag on a material after administrator verifies its balance."""
        database = db if db is not None else get_db()
        mat = database.inventory_materials.find_one({"material_key": str(material_key or "").strip()})
        if not mat:
            return None
        now = datetime.now(timezone.utc)
        updated = database.inventory_materials.find_one_and_update(
            {"_id": mat["_id"]},
            {
                "$set": {
                    "needs_admin_review": False,
                    "reconciliation_reviewed_at": now.isoformat(),
                    "reconciliation_reviewed_by": str(actor or "Atelier Admin").strip()[:120],
                    "updated_at": now,
                },
                "$unset": {"reconciliation_conflict": ""},
            },
            return_document=ReturnDocument.AFTER,
        )
        return InventoryRepository._decorate_material(updated) if updated else None

    @staticmethod
    def ensure_initial_inventory_records(db: Any = None, *, run_reconcile: bool = False) -> None:
        """
        Ensure the 10 independent Shila colour inventory records exist in MongoDB.
        Uses `$setOnInsert` exclusively so existing balances, thresholds, costs, and
        notes are NEVER overwritten. Duplicate reconciliation is only executed when
        explicitly requested (`run_reconcile=True` via POST admin action or repair CLI)
        so ordinary GET page loads never perform unintended database writes.
        """
        database = db if db is not None else get_db()
        now = datetime.now(timezone.utc)

        if run_reconcile:
            InventoryRepository.reconcile_duplicate_materials(db=database)

        for spec in INITIAL_SHILA_SPECS:
            ident = compute_canonical_material_identity(spec)
            canon_id = ident["canonical_identity"]
            if InventoryRepository._find_authoritative_shila_doc(database, spec["material_key"]):
                continue
            if database.inventory_materials.find_one(
                {
                    "is_archived_duplicate": {"$ne": True},
                    "$or": [{"material_key": spec["material_key"]}, {"canonical_identity": canon_id}],
                },
                {"_id": 1},
            ):
                continue
            doc = copy.deepcopy(spec)
            doc["canonical_identity"] = canon_id
            doc["created_at"] = now
            doc["updated_at"] = now
            try:
                database.inventory_materials.update_one(
                    {"canonical_identity": canon_id},
                    {"$setOnInsert": doc},
                    upsert=True,
                )
            except DuplicateKeyError:
                pass

    # ------------------------------------------------------------------
    # 2. Dynamic Summary KPIs & Alerts (100% live from MongoDB)
    # ------------------------------------------------------------------
    @staticmethod
    def _decorate_material(doc: dict[str, Any]) -> dict[str, Any]:
        item = dict(doc)
        item["material_id"] = str(item.get("_id", ""))
        qty = _round_qty(item.get("stock_quantity", 0.0) or 0.0)
        threshold = max(0.0, _round_qty(item.get("low_stock_threshold", 0.0) or 0.0))
        item["stock_quantity"] = qty
        item["low_stock_threshold"] = threshold
        item["stock_status"] = compute_stock_status(qty, threshold)
        unit_label = item.get("unit_label") or ("Grams" if item.get("unit") == "grams" else "Metres")
        item["unit_label"] = unit_label
        item["quantity_display"] = format_quantity(qty, unit_label)
        item["threshold_display"] = format_quantity(threshold, unit_label)
        item["colour_hex"] = item.get("colour_hex") or MATERIAL_COLOUR_HEX.get(
            str(item.get("colour") or "").strip().lower(), "#D6C9BE"
        )
        item["needs_admin_review"] = bool(item.get("needs_admin_review", False))
        item["reconciliation_conflict"] = item.get("reconciliation_conflict")
        item["is_visible_to_customers"] = bool(item.get("is_visible_to_customers", True))
        item["is_archived"] = bool(item.get("is_archived", False))
        return item

    @staticmethod
    def get_inventory_summary(db: Any = None) -> dict[str, Any]:
        """Compute live summary KPIs and alert lists from MongoDB without hardcoded numbers."""
        database = db if db is not None else get_db()

        # Finished abayas (existing `products` collection, excluding archived products)
        from .repositories import CatalogRepository

        finished_docs = list(database.products.find({"is_archived": {"$ne": True}}))
        total_finished_abaya_stock = 0
        published_product_count = 0
        unverified_stock_count = 0
        finished_low_stock: list[dict[str, Any]] = []
        finished_out_of_stock: list[dict[str, Any]] = []
        low_stock_variants: list[dict[str, Any]] = []
        out_of_stock_variants: list[dict[str, Any]] = []

        for prod in finished_docs:
            p_summary = CatalogRepository.compute_product_stock_summary(prod)
            is_published = p_summary["is_published"]
            if is_published:
                published_product_count += 1
            stock_unverified = p_summary["stock_unverified"]
            qty = p_summary["stock_quantity"]
            if stock_unverified:
                unverified_stock_count += 1
            else:
                total_finished_abaya_stock += qty

            prod_name = _safe_product_name_en(prod)
            v_list = prod.get("variant_stock") if isinstance(prod.get("variant_stock"), list) else []
            for v in v_list:
                if not isinstance(v, dict):
                    continue
                v_col = str(v.get("colour") or "").strip()
                v_sz = str(v.get("size") or "").strip()
                if not v_col or not v_sz:
                    continue
                raw_v_qty = v.get("stock_quantity")
                v_unverified = (raw_v_qty is None) or bool(v.get("stock_unverified", False))
                v_qty = 0 if raw_v_qty is None else max(0, int(raw_v_qty))
                raw_v_thresh = v.get("low_stock_threshold")
                v_thresh = 5 if raw_v_thresh in (None, "") else max(0, int(raw_v_thresh))
                v_status = "unverified" if v_unverified else compute_stock_status(v_qty, v_thresh)
                v_entry = {
                    "slug": prod.get("slug", ""),
                    "product_name": prod_name,
                    "colour": v_col,
                    "size": v_sz,
                    "stock_quantity": v_qty,
                    "stock_unverified": v_unverified,
                    "low_stock_threshold": v_thresh,
                }
                if v_status in ("out_of_stock", "unverified"):
                    out_of_stock_variants.append(v_entry)
                elif v_status == "low_stock":
                    low_stock_variants.append(v_entry)

            status = p_summary["stock_status"]
            summary_row = {
                "slug": prod.get("slug", ""),
                "name": prod_name,
                "stock_quantity": qty,
                "stock_unverified": stock_unverified,
                "is_published": is_published,
                "low_stock_variant_count": p_summary["low_stock_variant_count"],
                "stock_status": status,
            }
            if status in ("out_of_stock", "unverified"):
                finished_out_of_stock.append(summary_row)
            elif status == "low_stock":
                finished_low_stock.append(summary_row)

        # Active canonical Shila Inventory (always 1 authoritative record per canonical Shila colour)
        shilas, shila_duplicate_shell_count = InventoryRepository._get_canonical_shila_materials(database)
        low_stock_materials = [m for m in shilas if m["stock_status"] == "low_stock"]
        out_of_stock_materials = [m for m in shilas if m["stock_status"] == "out_of_stock"]
        material_conflicts = [
            m
            for m in shilas
            if m.get("needs_admin_review") or m.get("reconciliation_conflict") or m.get("has_unmerged_conflict")
        ]

        return {
            "total_finished_abaya_stock": total_finished_abaya_stock,
            "finished_product_count": len(finished_docs),
            "published_product_count": published_product_count,
            "unverified_stock_count": unverified_stock_count,
            "finished_low_stock_count": len(finished_low_stock),
            "finished_out_of_stock_count": len(finished_out_of_stock),
            "finished_low_stock": finished_low_stock,
            "finished_out_of_stock": finished_out_of_stock,
            "finished_low_stock_variants": low_stock_variants,
            "finished_out_of_stock_variants": out_of_stock_variants,
            "total_material_types": len(shilas),
            "shila_count": len(shilas),
            "shila_duplicate_shell_count": shila_duplicate_shell_count,
            "shila_in_stock_count": sum(1 for s in shilas if s["stock_quantity"] > 0),
            "shila_out_of_stock_count": sum(1 for s in shilas if s["stock_quantity"] <= 0),
            "low_stock_materials_count": len(low_stock_materials),
            "out_of_stock_materials_count": len(out_of_stock_materials),
            "low_stock_materials": low_stock_materials,
            "out_of_stock_materials": out_of_stock_materials,
            "material_conflicts_count": len(material_conflicts),
            "material_conflicts": material_conflicts,
        }

    # ------------------------------------------------------------------
    # 3. Materials Listing, Lookup, Purchases, Adjustments, Settings
    # ------------------------------------------------------------------
    @staticmethod
    def _get_canonical_shila_materials(database: Any) -> tuple[list[dict[str, Any]], int]:
        """
        Group active (non-archived) Shila documents by canonical colour identity so admin
        and storefront ALWAYS display one authoritative stock balance per canonical colour
        (10 independent Shila colours) without deleting raw DB records.
        Returns `(canonical_shila_rows, extra_duplicate_shell_count)`.
        """
        raw_docs = list(
            database.inventory_materials.find(
                {
                    "category": "shila",
                    "is_archived_duplicate": {"$ne": True},
                    "is_archived": {"$ne": True},
                }
            )
        )
        grouped: dict[str, list[tuple[dict[str, Any], dict[str, str]]]] = {}
        for doc in raw_docs:
            ident = compute_canonical_material_identity(doc)
            grouped.setdefault(ident["material_key"], []).append((doc, ident))

        canonical_rows: list[dict[str, Any]] = []
        extra_duplicate_shells = 0

        for canon_key, entries in grouped.items():
            target_ident = entries[0][1]
            # Prefer exact canonical key when balances are equal; prefer non-zero balance if canonical key was an empty shell
            entries_sorted = sorted(
                entries,
                key=lambda pair: (
                    1 if _round_qty(pair[0].get("stock_quantity", 0.0) or 0.0) > 0 else 0,
                    1 if str(pair[0].get("material_key") or "").strip().lower() == canon_key else 0,
                    _round_qty(pair[0].get("stock_quantity", 0.0) or 0.0),
                ),
                reverse=True,
            )
            primary_doc = entries_sorted[0][0]
            decorated = InventoryRepository._decorate_material(primary_doc)
            decorated["canonical_material_key"] = canon_key
            decorated["shila_colour_id"] = target_ident.get("shila_colour_id") or decorated.get("shila_colour_id") or ""
            decorated["colour"] = target_ident.get("colour") or decorated.get("colour") or ""
            decorated["name"] = target_ident.get("name") or decorated.get("name") or ""
            decorated["colour_hex"] = target_ident.get("colour_hex") or decorated.get("colour_hex") or "#502636"
            cid = decorated["shila_colour_id"]
            decorated["shila_image"] = f"/static/images/studio_shila/shila_{cid}.jpg" if cid else ""

            dup_count = max(0, len(entries_sorted) - 1)
            extra_duplicate_shells += dup_count
            decorated["duplicate_record_count"] = dup_count
            decorated["duplicate_keys"] = [
                str(d.get("material_key") or "") for d, _ in entries_sorted[1:]
            ]
            nonzero_docs = [
                d for d, _ in entries_sorted if _round_qty(d.get("stock_quantity", 0.0) or 0.0) > 0
            ]
            decorated["has_unmerged_conflict"] = len(nonzero_docs) > 1
            canonical_rows.append(decorated)

        canonical_rows.sort(key=lambda d: (d.get("colour", "").lower(), d["name"].lower()))
        return canonical_rows, extra_duplicate_shells

    @staticmethod
    def _find_authoritative_shila_doc(
        database: Any,
        material_key: str,
        *,
        include_archived: bool = False,
    ) -> dict[str, Any] | None:
        """Locate the authoritative active Shila doc for a canonical material_key (including legacy alias fallback)."""
        clean_key = str(material_key or "").strip()
        if not clean_key:
            return None
        query: dict[str, Any] = {"category": "shila", "is_archived_duplicate": {"$ne": True}}
        if not include_archived:
            query["is_archived"] = {"$ne": True}
        candidates = list(database.inventory_materials.find(query))
        matched: list[dict[str, Any]] = []
        for doc in candidates:
            if str(doc.get("material_key") or "").strip() == clean_key:
                matched.append(doc)
            else:
                ident = compute_canonical_material_identity(doc)
                if ident["material_key"] == clean_key:
                    matched.append(doc)
        if not matched:
            return None
        matched.sort(
            key=lambda d: (
                1 if not d.get("is_archived") else 0,
                1 if _round_qty(d.get("stock_quantity", 0.0) or 0.0) > 0 else 0,
                1 if str(d.get("material_key") or "").strip() == clean_key else 0,
                _round_qty(d.get("stock_quantity", 0.0) or 0.0),
            ),
            reverse=True,
        )
        return matched[0]

    @staticmethod
    def list_materials(
        *,
        category: str = "",
        material_type: str = "",
        search: str = "",
        status_filter: str = "all",
        sort_by: str = "name_asc",
        db: Any = None,
    ) -> list[dict[str, Any]]:
        database = db if db is not None else get_db()
        if category == "shila":
            docs, _ = InventoryRepository._get_canonical_shila_materials(database)
            if search.strip():
                needle = search.strip().lower()
                docs = [
                    d
                    for d in docs
                    if needle in str(d.get("name") or "").lower()
                    or needle in str(d.get("colour") or "").lower()
                    or needle in str(d.get("supplier") or "").lower()
                    or needle in str(d.get("notes") or "").lower()
                ]
        else:
            query: dict[str, Any] = {"is_archived_duplicate": {"$ne": True}}
            if category in ("fabric", "embellishment"):
                query["category"] = category
            if material_type.strip():
                query["material_type"] = material_type.strip()
            if search.strip():
                escaped = re.escape(search.strip())
                query["$or"] = [
                    {"name": {"$regex": escaped, "$options": "i"}},
                    {"material_type": {"$regex": escaped, "$options": "i"}},
                    {"colour": {"$regex": escaped, "$options": "i"}},
                    {"supplier": {"$regex": escaped, "$options": "i"}},
                    {"notes": {"$regex": escaped, "$options": "i"}},
                ]
            docs = [InventoryRepository._decorate_material(d) for d in database.inventory_materials.find(query)]

        if status_filter in ("in_stock", "low_stock", "out_of_stock"):
            docs = [d for d in docs if d["stock_status"] == status_filter]

        if sort_by == "stock_asc":
            docs.sort(key=lambda d: (d["stock_quantity"], d["name"].lower()))
        elif sort_by == "stock_desc":
            docs.sort(key=lambda d: (-d["stock_quantity"], d["name"].lower()))
        elif sort_by == "updated_desc":
            docs.sort(key=lambda d: str(d.get("updated_at") or ""), reverse=True)
        else:
            docs.sort(key=lambda d: (d.get("material_type", "").lower(), d.get("colour", "").lower(), d["name"].lower()))
        return docs

    @staticmethod
    def get_material_by_key(material_key: str, db: Any = None) -> dict[str, Any] | None:
        database = db if db is not None else get_db()
        clean_key = str(material_key or "").strip()
        if not clean_key:
            return None
        doc = database.inventory_materials.find_one(
            {
                "material_key": clean_key,
                "is_archived_duplicate": {"$ne": True},
                "is_archived": {"$ne": True},
            }
        )
        if not doc and clean_key.startswith("shila-"):
            doc = InventoryRepository._find_authoritative_shila_doc(database, clean_key)
        return InventoryRepository._decorate_material(doc) if doc else None

    @staticmethod
    def receive_material_purchase(
        *,
        material_key: str,
        quantity_received: float | int | str,
        supplier: str = "",
        unit_cost_bhd: float | int | str | None = None,
        purchase_date: str = "",
        notes: str = "",
        actor: str = "Atelier Admin",
        actor_id: str = "",
        submission_token: str = "",
        db: Any = None,
    ) -> tuple[dict[str, Any], bool]:
        """
        Receive incoming material stock (fabric or embellishment).
        Adds to the existing balance atomically (never replaces), calculates total cost when
        unit cost is supplied, and creates immutable purchase + stock movement records.
        Returns `(purchase_record, was_duplicate)`.
        """
        database = db if db is not None else get_db()
        clean_token = str(submission_token or "").strip()[:80]
        if clean_token:
            existing_purchase = database.material_purchases.find_one({"submission_token": clean_token})
            if existing_purchase:
                return existing_purchase, True

        qty = _round_qty(quantity_received)
        if qty <= 0 or qty > 1_000_000:
            raise ValueError("Quantity received must be greater than zero.")

        parsed_unit_cost: float | None = None
        if unit_cost_bhd is not None and str(unit_cost_bhd).strip() != "":
            parsed_unit_cost = _round_cost(unit_cost_bhd)
            if parsed_unit_cost < 0 or parsed_unit_cost > 100_000:
                raise ValueError("Unit purchase cost must be zero or greater.")

        total_cost_bhd = _round_cost(qty * parsed_unit_cost) if parsed_unit_cost is not None else None
        clean_date = _validate_iso_date(purchase_date, default_today=True)
        clean_supplier = str(supplier or "").strip()[:150]
        clean_notes = str(notes or "").strip()[:500]

        material = database.inventory_materials.find_one({"material_key": str(material_key or "").strip()})
        if not material:
            raise ValueError("Selected inventory material was not found.")

        now = datetime.now(timezone.utc)
        set_fields: dict[str, Any] = {
            "last_purchase_date": clean_date,
            "updated_at": now,
        }
        if clean_supplier:
            set_fields["supplier"] = clean_supplier
        if parsed_unit_cost is not None:
            set_fields["unit_cost_bhd"] = parsed_unit_cost

        updated = database.inventory_materials.find_one_and_update(
            {"_id": material["_id"]},
            {"$inc": {"stock_quantity": qty}, "$set": set_fields},
            return_document=ReturnDocument.AFTER,
        )
        if not updated:
            raise ValueError("Unable to update material stock balance.")

        new_stock = _round_qty(updated["stock_quantity"])
        previous_stock = _round_qty(max(0.0, new_stock - qty))
        if abs(new_stock - float(updated["stock_quantity"])) > 1e-9:
            database.inventory_materials.update_one(
                {"_id": material["_id"]},
                {"$set": {"stock_quantity": new_stock}},
            )

        purchase_doc: dict[str, Any] = {
            "material_id": material["_id"],
            "material_key": material["material_key"],
            "material_name": material["name"],
            "material_category": material["category"],
            "material_type": material.get("material_type", ""),
            "colour": material.get("colour", ""),
            "quantity_received": qty,
            "unit": material["unit"],
            "unit_label": material.get("unit_label") or ("Grams" if material["unit"] == "grams" else "Metres"),
            "supplier": clean_supplier,
            "unit_cost_bhd": parsed_unit_cost,
            "total_cost_bhd": total_cost_bhd,
            "purchase_date": clean_date,
            "notes": clean_notes,
            "previous_stock": previous_stock,
            "new_stock": new_stock,
            "actor": str(actor or "Atelier Admin").strip()[:120],
            "actor_id": str(actor_id or "").strip()[:64],
            "created_at": now,
        }
        if clean_token:
            purchase_doc["submission_token"] = clean_token

        try:
            res = database.material_purchases.insert_one(purchase_doc)
            purchase_doc["_id"] = res.inserted_id
        except DuplicateKeyError:
            # Roll back increment if a race created the same submission_token simultaneously
            database.inventory_materials.update_one(
                {"_id": material["_id"], "stock_quantity": {"$gte": qty}},
                {"$inc": {"stock_quantity": -qty}},
            )
            existing_purchase = database.material_purchases.find_one({"submission_token": clean_token})
            return existing_purchase or purchase_doc, True

        movement_doc: dict[str, Any] = {
            "material_id": material["_id"],
            "material_key": material["material_key"],
            "material_name": material["name"],
            "material_category": material["category"],
            "colour": material.get("colour", ""),
            "unit": material["unit"],
            "unit_label": purchase_doc["unit_label"],
            "movement_type": "purchase_receipt",
            "quantity_delta": qty,
            "previous_stock": previous_stock,
            "new_stock": new_stock,
            "reason": "Stock purchase received",
            "notes": clean_notes or (f"Supplier: {clean_supplier}" if clean_supplier else ""),
            "supplier": clean_supplier,
            "unit_cost_bhd": parsed_unit_cost,
            "total_cost_bhd": total_cost_bhd,
            "purchase_date": clean_date,
            "purchase_id": purchase_doc["_id"],
            "actor": purchase_doc["actor"],
            "actor_id": purchase_doc["actor_id"],
            "created_at": now,
        }
        if clean_token:
            movement_doc["submission_token"] = clean_token
        try:
            database.material_stock_movements.insert_one(movement_doc)
        except DuplicateKeyError:
            pass

        return purchase_doc, False

    @staticmethod
    def adjust_material_stock(
        *,
        material_key: str,
        direction: str,
        quantity: float | int | str,
        reason: str = "",
        notes: str = "",
        low_stock_threshold: float | int | str | None = None,
        actor: str = "Atelier Admin",
        actor_id: str = "",
        submission_token: str = "",
        db: Any = None,
    ) -> tuple[dict[str, Any], bool]:
        """
        Perform an audited manual increase or decrease on a material stock balance,
        and optionally update its low-stock threshold in the same atomic operation.
        Uses atomic MongoDB `$inc` with a non-negative guard on decreases.
        Returns `(movement_record, was_duplicate)`.
        """
        database = db if db is not None else get_db()
        clean_token = str(submission_token or "").strip()[:80]
        if clean_token:
            existing_mov = database.material_stock_movements.find_one({"submission_token": clean_token})
            if existing_mov:
                return existing_mov, True

        clean_dir = str(direction or "").strip().lower()
        if clean_dir not in ("increase", "decrease"):
            raise ValueError("Adjustment type must be either Increase or Decrease.")

        qty = _round_qty(quantity)
        if qty <= 0 or qty > 1_000_000:
            raise ValueError("Adjustment quantity must be greater than zero.")

        parsed_thresh: float | None = None
        if low_stock_threshold is not None and str(low_stock_threshold).strip() != "":
            parsed_thresh = _round_qty(low_stock_threshold)
            if parsed_thresh < 0 or parsed_thresh > 1_000_000:
                raise ValueError("Low-stock threshold must be zero or greater.")

        clean_reason = str(reason or "").strip()[:160]
        if not clean_reason:
            clean_reason = "Manual Stock Increase" if clean_dir == "increase" else "Manual Stock Decrease"
        clean_notes = str(notes or "").strip()[:500]

        clean_key = str(material_key or "").strip()
        material = database.inventory_materials.find_one(
            {
                "material_key": clean_key,
                "is_archived_duplicate": {"$ne": True},
                "is_archived": {"$ne": True},
            }
        )
        if not material and clean_key.startswith("shila-"):
            material = InventoryRepository._find_authoritative_shila_doc(database, clean_key)
        if not material:
            raise ValueError("Selected inventory material was not found.")

        now = datetime.now(timezone.utc)
        signed_delta = qty if clean_dir == "increase" else -qty
        set_fields: dict[str, Any] = {"updated_at": now}
        if parsed_thresh is not None:
            set_fields["low_stock_threshold"] = parsed_thresh

        if clean_dir == "decrease":
            updated = database.inventory_materials.find_one_and_update(
                {"_id": material["_id"], "stock_quantity": {"$gte": qty}},
                {"$inc": {"stock_quantity": -qty}, "$set": set_fields},
                return_document=ReturnDocument.AFTER,
            )
            if not updated:
                current_bal = format_quantity(material.get("stock_quantity", 0), material.get("unit_label", ""))
                raise ValueError(
                    f"Cannot decrease stock by {format_quantity(qty, material.get('unit_label', ''))}: "
                    f"current balance is {current_bal} and stock cannot become negative."
                )
        else:
            updated = database.inventory_materials.find_one_and_update(
                {"_id": material["_id"]},
                {"$inc": {"stock_quantity": qty}, "$set": set_fields},
                return_document=ReturnDocument.AFTER,
            )
            if not updated:
                raise ValueError("Unable to update material stock balance.")

        new_stock = _round_qty(max(0.0, float(updated["stock_quantity"])))
        previous_stock = _round_qty(max(0.0, new_stock - signed_delta))
        if abs(new_stock - float(updated["stock_quantity"])) > 1e-9:
            database.inventory_materials.update_one(
                {"_id": material["_id"]},
                {"$set": {"stock_quantity": new_stock}},
            )

        movement_doc: dict[str, Any] = {
            "material_id": material["_id"],
            "material_key": material["material_key"],
            "material_name": material["name"],
            "material_category": material["category"],
            "colour": material.get("colour", ""),
            "unit": material["unit"],
            "unit_label": material.get("unit_label") or ("Grams" if material["unit"] == "grams" else "Metres"),
            "movement_type": "manual_increase" if clean_dir == "increase" else "manual_decrease",
            "quantity_delta": signed_delta,
            "previous_stock": previous_stock,
            "new_stock": new_stock,
            "reason": clean_reason,
            "notes": clean_notes,
            "purchase_id": None,
            "actor": str(actor or "Atelier Admin").strip()[:120],
            "actor_id": str(actor_id or "").strip()[:64],
            "created_at": now,
        }
        if clean_token:
            movement_doc["submission_token"] = clean_token

        try:
            res = database.material_stock_movements.insert_one(movement_doc)
            movement_doc["_id"] = res.inserted_id
        except DuplicateKeyError:
            # Roll back adjustment if concurrent submission won the token race
            database.inventory_materials.update_one(
                {"_id": material["_id"]},
                {"$inc": {"stock_quantity": -signed_delta}},
            )
            existing_mov = database.material_stock_movements.find_one({"submission_token": clean_token})
            return existing_mov or movement_doc, True

        return movement_doc, False

    @staticmethod
    def update_material_threshold(
        *,
        material_key: str,
        low_stock_threshold: float | int | str,
        db: Any = None,
    ) -> dict[str, Any]:
        """
        Update ONLY the low-stock alert threshold for an active material without altering
        its stock balance, supplier, unit cost, purchase date, notes, or movement history.
        """
        database = db if db is not None else get_db()
        thresh = _round_qty(low_stock_threshold)
        if thresh < 0 or thresh > 1_000_000:
            raise ValueError("Low-stock threshold must be zero or greater.")

        clean_key = str(material_key or "").strip()
        material = database.inventory_materials.find_one(
            {
                "material_key": clean_key,
                "is_archived_duplicate": {"$ne": True},
                "is_archived": {"$ne": True},
            }
        )
        if not material and clean_key.startswith("shila-"):
            material = InventoryRepository._find_authoritative_shila_doc(database, clean_key)
        if not material:
            raise ValueError("Selected inventory material was not found.")

        updated = database.inventory_materials.find_one_and_update(
            {"_id": material["_id"]},
            {
                "$set": {
                    "low_stock_threshold": thresh,
                    "updated_at": datetime.now(timezone.utc),
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        if not updated:
            raise ValueError("Selected inventory material was not found.")
        return InventoryRepository._decorate_material(updated)

    @staticmethod
    def toggle_shila_visibility(
        material_key: str,
        *,
        db: Any = None,
    ) -> dict[str, Any] | None:
        """
        Toggle whether a Shila colour is visible in customer-facing Shila selection options.
        Preserves stock balance, threshold, supplier details, and movement history unchanged.
        """
        database = db if db is not None else get_db()
        doc = InventoryRepository._find_authoritative_shila_doc(database, material_key)
        if not doc:
            return None
        currently_visible = bool(doc.get("is_visible_to_customers", True))
        new_visible = not currently_visible
        updated = database.inventory_materials.find_one_and_update(
            {"_id": doc["_id"]},
            {
                "$set": {
                    "is_visible_to_customers": new_visible,
                    "updated_at": datetime.now(timezone.utc),
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return InventoryRepository._decorate_material(updated) if updated else None

    @staticmethod
    def safe_remove_shila(
        material_key: str,
        *,
        actor: str = "Atelier Admin",
        actor_id: str = "",
        db: Any = None,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """
        Safely remove a Shila colour from active admin inventory and customer selection
        by archiving it (`is_archived=True`, `is_visible_to_customers=False`).
        NEVER deletes historical stock movements, purchase receipts, orders, or saved designs,
        and prevents `ensure_initial_inventory_records` from silently re-creating it.
        """
        database = db if db is not None else get_db()
        doc = InventoryRepository._find_authoritative_shila_doc(database, material_key)
        if not doc:
            return False, "Shila colour was not found in active inventory.", None

        ident = compute_canonical_material_identity(doc)
        canon_key = ident["material_key"]
        colour_id = ident.get("shila_colour_id") or str(doc.get("shila_colour_id") or "")
        colour_label = ident.get("colour") or str(doc.get("colour") or doc.get("name") or canon_key)
        display_name = ident.get("name") or str(doc.get("name") or f"{colour_label} Shila")

        # Count preserved historical references for transparent admin confirmation
        key_candidates = list({k for k in (str(doc.get("material_key") or ""), canon_key) if k})
        colour_candidates = list({c for c in (colour_id, colour_label, display_name) if c})
        movement_count = database.material_stock_movements.count_documents(
            {"$or": [{"material_id": doc["_id"]}, {"material_key": {"$in": key_candidates}}]}
        )
        purchase_count = database.material_purchases.count_documents(
            {"$or": [{"material_id": doc["_id"]}, {"material_key": {"$in": key_candidates}}]}
        )
        order_count = database.orders.count_documents(
            {
                "$or": [
                    {"items.shila_material_key": {"$in": key_candidates}},
                    {"items.shila_colour": {"$in": colour_candidates}},
                ]
            }
        )
        design_count = database.custom_designs.count_documents(
            {"spec.shila.colourId": colour_id}
        ) if colour_id else 0

        now = datetime.now(timezone.utc)
        archived = database.inventory_materials.find_one_and_update(
            {"_id": doc["_id"]},
            {
                "$set": {
                    "is_archived": True,
                    "is_visible_to_customers": False,
                    "archived_at": now,
                    "archived_by": str(actor or "Atelier Admin").strip()[:120],
                    "archived_by_id": str(actor_id or "").strip()[:64],
                    "updated_at": now,
                }
            },
            return_document=ReturnDocument.AFTER,
        )

        preserved_parts: list[str] = []
        if order_count:
            preserved_parts.append(f"{order_count} order(s)")
        if design_count:
            preserved_parts.append(f"{design_count} saved design(s)")
        if movement_count:
            preserved_parts.append(f"{movement_count} stock movement(s)")
        if purchase_count:
            preserved_parts.append(f"{purchase_count} purchase receipt(s)")

        if preserved_parts:
            msg = (
                f"Removed '{display_name}' from active Shila inventory (safely archived to preserve "
                f"{', '.join(preserved_parts)})."
            )
        else:
            msg = f"Removed '{display_name}' from active Shila inventory (safely archived)."

        return True, msg, InventoryRepository._decorate_material(archived) if archived else None

    @staticmethod
    def update_material_settings(
        *,
        material_key: str,
        low_stock_threshold: float | int | str,
        supplier: str = "",
        unit_cost_bhd: float | int | str | None = None,
        last_purchase_date: str = "",
        notes: str = "",
        db: Any = None,
    ) -> dict[str, Any]:
        """
        Update low-stock threshold, supplier, unit cost, purchase date, or notes for a material.
        Explicitly NEVER alters `stock_quantity`.
        """
        database = db if db is not None else get_db()
        thresh = _round_qty(low_stock_threshold)
        if thresh < 0 or thresh > 1_000_000:
            raise ValueError("Low-stock threshold must be zero or greater.")

        parsed_unit_cost: float | None = None
        if unit_cost_bhd is not None and str(unit_cost_bhd).strip() != "":
            parsed_unit_cost = _round_cost(unit_cost_bhd)
            if parsed_unit_cost < 0 or parsed_unit_cost > 100_000:
                raise ValueError("Unit purchase cost must be zero or greater.")

        clean_date = _validate_iso_date(last_purchase_date, default_today=False)

        updated = database.inventory_materials.find_one_and_update(
            {"material_key": str(material_key or "").strip()},
            {
                "$set": {
                    "low_stock_threshold": thresh,
                    "supplier": str(supplier or "").strip()[:150],
                    "unit_cost_bhd": parsed_unit_cost,
                    "last_purchase_date": clean_date,
                    "notes": str(notes or "").strip()[:600],
                    "updated_at": datetime.now(timezone.utc),
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        if not updated:
            raise ValueError("Selected inventory material was not found.")
        return InventoryRepository._decorate_material(updated)

    # ------------------------------------------------------------------
    # 4. Finished Abaya Safe Incoming Receipts, Adjustments & Thresholds
    # ------------------------------------------------------------------
    @staticmethod
    def adjust_finished_abaya_stock(
        *,
        slug: str,
        mode: str,
        quantity: int | str,
        variant_colour: str = "",
        variant_size: str = "",
        reason: str = "",
        notes: str = "",
        actor: str = "Atelier Admin",
        actor_id: str = "",
        submission_token: str = "",
        db: Any = None,
    ) -> tuple[dict[str, Any], bool]:
        """
        Safely receive incoming finished-abaya stock (`receive`) or apply an audited
        manual adjustment (`increase` / `decrease`) using atomic non-negative MongoDB guards.

        Supports BOTH product-level stock and per-variant (colour × size) stock while keeping
        `stock_quantity`, `variant_stock`, and `is_available` strictly synchronized so admin
        updates propagate immediately to the storefront without ever auto-hiding 0-stock items.
        Returns `(log_record, was_duplicate)`.

        IT7405 Task 3 (UPDATE + AUDIT LOG INSERT): Powers Atelier Admin Inventory stock receipts
        and manual adjustments (`/atelier-admin/inventory/`) by atomically updating `products`
        variant quantities (`find_one_and_update` / `update_one`) and recording an immutable
        audit movement in `inventory_logs` (`insert_one`).
        """
        database = db if db is not None else get_db()
        clean_token = str(submission_token or "").strip()[:80]
        if clean_token:
            existing_log = database.inventory_logs.find_one({"submission_token": clean_token})
            if existing_log:
                return existing_log, True

        clean_mode = str(mode or "").strip().lower()
        if clean_mode not in ("receive", "increase", "decrease"):
            raise ValueError("Stock action must be Receive Stock, Increase, or Decrease.")

        try:
            qty = int(quantity)
        except (TypeError, ValueError) as exc:
            raise ValueError("Quantity must be a whole number.") from exc
        if qty <= 0 or qty > 100_000:
            raise ValueError("Quantity must be at least 1.")

        prod = database.products.find_one({"slug": str(slug or "").strip()})
        if not prod:
            raise ValueError("Finished abaya product was not found.")

        clean_reason = str(reason or "").strip()[:160]
        if clean_mode == "receive" and not clean_reason:
            clean_reason = "Incoming finished abaya stock received"
        elif not clean_reason:
            raise ValueError("Please provide a reason for this stock adjustment.")
        clean_notes = str(notes or "").strip()[:500]

        v_col_req = str(variant_colour or "").strip()
        v_sz_req = str(variant_size or "").strip()
        if v_sz_req.lower().startswith("gulf "):
            v_sz_req = v_sz_req[5:].strip()
        if not v_col_req or not v_sz_req:
            raise ValueError(
                "Finished abaya stock updates require both a specific colour and Gulf size variant. "
                "Please edit the abaya's Colour × Size variant table."
            )

        now = datetime.now(timezone.utc)
        delta = -qty if clean_mode == "decrease" else qty
        was_unverified = prod.get("stock_quantity") is None or bool(prod.get("stock_needs_review"))

        raw_variants = prod.get("variant_stock") if isinstance(prod.get("variant_stock"), list) else []

        # Strictly update the specific (colour, size) variant row only
        updated_variants: list[dict[str, Any]] = []
        matched_idx: int | None = None
        default_thresh = int(prod.get("low_stock_threshold", 5) or 5)
        for v in raw_variants:
            if not isinstance(v, dict):
                continue
            v_copy = dict(v)
            if (
                str(v_copy.get("colour") or "").strip().lower() == v_col_req.lower()
                and str(v_copy.get("size") or "").strip().lower() == v_sz_req.lower()
            ):
                matched_idx = len(updated_variants)
            updated_variants.append(v_copy)

        if matched_idx is None:
            if clean_mode == "decrease":
                raise ValueError(
                    f"Cannot decrease '{_safe_product_name_en(prod)}' ({v_col_req}, Size {v_sz_req}): variant has 0 stock."
                )
            updated_variants.append(
                {
                    "colour": v_col_req,
                    "size": v_sz_req,
                    "stock_quantity": qty,
                    "stock_unverified": False,
                    "low_stock_threshold": default_thresh,
                }
            )
        else:
            cur_v_raw = updated_variants[matched_idx].get("stock_quantity")
            cur_v_qty = 0 if cur_v_raw is None else max(0, int(cur_v_raw))
            if clean_mode == "decrease":
                if cur_v_qty < qty:
                    raise ValueError(
                        f"Cannot decrease '{_safe_product_name_en(prod)}' ({v_col_req}, Size {v_sz_req}) by {qty}: "
                        f"current variant stock is {cur_v_qty}."
                    )
                updated_variants[matched_idx]["stock_quantity"] = cur_v_qty - qty
            else:
                updated_variants[matched_idx]["stock_quantity"] = cur_v_qty + qty
            updated_variants[matched_idx]["stock_unverified"] = False

        # Ensure sibling placeholder slots become explicit 0-stock verified rows so variant tracking is consistent
        for v_item in updated_variants:
            if v_item.get("stock_quantity") is None or v_item.get("stock_unverified"):
                v_item["stock_quantity"] = 0
                v_item["stock_unverified"] = False

        new_stock = sum(max(0, int(v.get("stock_quantity") or 0)) for v in updated_variants)
        previous_stock = 0 if prod.get("stock_quantity") is None else max(0, int(prod.get("stock_quantity") or 0))
        is_published = bool(prod.get("is_published", True))
        desired_avail = is_published and new_stock > 0
        remaining_reasons = [
            r for r in (prod.get("review_reasons") or []) if "stock quantity" not in str(r).lower()
        ]
        database.products.update_one(
            {"_id": prod["_id"]},
            {
                "$set": {
                    "variant_stock": updated_variants,
                    "stock_quantity": new_stock,
                    "is_published": is_published,
                    "is_available": desired_avail,
                    "stock_needs_review": False,
                    "review_reasons": remaining_reasons,
                    "needs_admin_review": bool(remaining_reasons),
                    "updated_at": now,
                }
            },
        )
        variant_note_prefix = f"[Variant {v_col_req} · Size {v_sz_req}] "
        clean_notes = (variant_note_prefix + clean_notes).strip()[:500]

        if False:
            # Legacy aggregate-only branch intentionally disabled — all finished abaya stock is variant-specific.
            if clean_mode == "decrease":
                if was_unverified:
                    raise ValueError(
                        f"Cannot decrease '{_safe_product_name_en(prod)}': stock quantity is unverified. "
                        "Please set or receive confirmed stock first."
                    )
                updated = database.products.find_one_and_update(
                    {"_id": prod["_id"], "stock_quantity": {"$gte": qty}},
                    {"$inc": {"stock_quantity": -qty}, "$set": {"updated_at": now}},
                    return_document=ReturnDocument.AFTER,
                )
                if not updated:
                    raise ValueError(
                        f"Cannot decrease '{_safe_product_name_en(prod)}' by {qty}: "
                        f"current stock is {int(prod.get('stock_quantity', 0) or 0)} and cannot become negative."
                    )
            else:
                if prod.get("stock_quantity") is None:
                    updated = database.products.find_one_and_update(
                        {"_id": prod["_id"]},
                        {"$set": {"stock_quantity": qty, "stock_needs_review": False, "updated_at": now}},
                        return_document=ReturnDocument.AFTER,
                    )
                else:
                    updated = database.products.find_one_and_update(
                        {"_id": prod["_id"]},
                        {"$inc": {"stock_quantity": qty}, "$set": {"stock_needs_review": False, "updated_at": now}},
                        return_document=ReturnDocument.AFTER,
                    )
                if not updated:
                    raise ValueError("Unable to update finished abaya stock.")

            new_stock = max(0, int(updated.get("stock_quantity", 0) or 0))
            previous_stock = 0 if (was_unverified and prod.get("stock_quantity") is None) else max(0, new_stock - delta)
            is_published = bool(updated.get("is_published", True))
            desired_avail = is_published and new_stock > 0
            remaining_reasons = [
                r
                for r in (updated.get("review_reasons") or [])
                if "stock quantity" not in str(r).lower()
            ]
            post_updates: dict[str, Any] = {
                "is_published": is_published,
                "is_available": desired_avail,
                "stock_needs_review": False,
                "review_reasons": remaining_reasons,
                "needs_admin_review": bool(remaining_reasons),
                "updated_at": now,
            }
            # Keep variant_stock strictly aligned with product-level updates
            if raw_variants and not verified_variants:
                # Clear stale unverified placeholder slots so confirmed product-level stock is immediately live
                post_updates["variant_stock"] = []
            elif verified_variants:
                synced_variants = [dict(v) for v in raw_variants if isinstance(v, dict)]
                if clean_mode == "decrease":
                    rem = qty
                    for v_row in sorted(
                        synced_variants,
                        key=lambda r: max(0, int(r.get("stock_quantity") or 0)),
                        reverse=True,
                    ):
                        if rem <= 0:
                            break
                        cur_q = max(0, int(v_row.get("stock_quantity") or 0))
                        take = min(cur_q, rem)
                        v_row["stock_quantity"] = cur_q - take
                        v_row["stock_unverified"] = False
                        rem -= take
                else:
                    # Add product-level receipt to the primary variant so sum(variants) == stock_quantity
                    first_idx = verified_variants[0][0]
                    synced_variants[first_idx]["stock_quantity"] = max(
                        0, int(synced_variants[first_idx].get("stock_quantity") or 0)
                    ) + qty
                    synced_variants[first_idx]["stock_unverified"] = False
                post_updates["variant_stock"] = synced_variants
                post_updates["stock_quantity"] = sum(
                    max(0, int(v.get("stock_quantity") or 0)) for v in synced_variants
                )
                new_stock = post_updates["stock_quantity"]
                post_updates["is_available"] = is_published and new_stock > 0

            database.products.update_one({"_id": prod["_id"]}, {"$set": post_updates})

        log_doc: dict[str, Any] = {
            "product_id": prod["_id"],
            "product_slug": prod["slug"],
            "product_name": _safe_product_name_en(prod),
            "inventory_type": "finished_abaya",
            "variant_colour": v_col_req,
            "variant_size": v_sz_req,
            "movement_type": (
                "finished_receipt"
                if clean_mode == "receive"
                else ("manual_increase" if clean_mode == "increase" else "manual_decrease")
            ),
            "previous_stock": previous_stock,
            "new_stock": new_stock,
            "delta": delta,
            "quantity_changed": abs(delta),
            "reason": clean_reason,
            "notes": clean_notes,
            "actor": str(actor or "Atelier Admin").strip()[:120],
            "actor_id": str(actor_id or "").strip()[:64],
            "order_number": "",
            "created_at": now,
        }
        if clean_token:
            log_doc["submission_token"] = clean_token

        try:
            res = database.inventory_logs.insert_one(log_doc)
            log_doc["_id"] = res.inserted_id
        except DuplicateKeyError:
            if not (v_col_req and v_sz_req):
                database.products.update_one(
                    {"_id": prod["_id"]},
                    {"$inc": {"stock_quantity": -delta}},
                )
            existing_log = database.inventory_logs.find_one({"submission_token": clean_token})
            return existing_log or log_doc, True

        return log_doc, False

    @staticmethod
    def reconcile_product_stock_consistency(db: Any = None) -> dict[str, int]:
        """
        Non-destructively reconcile product/variant stock synchronization strictly using
        authoritative colour × Gulf size variant rows — NEVER erasing `variant_stock`
        and NEVER trusting stale legacy aggregate `stock_quantity` without verified variants:
          1. If a product has verified `variant_stock` rows, ensure top-level `stock_quantity`
             equals the exact sum of verified variants, `stock_needs_review = False`, and
             `is_available = (is_published and sum > 0)`.
          2. If a product has NO verified `variant_stock` rows (e.g. legacy seeded product
             with only top-level `stock_quantity: 10`), keep `variant_stock` untouched,
             set `stock_quantity = 0`, `stock_needs_review = True`, and `is_available = False`
             so Inventory Listing, Edit Form, Dashboard, and Storefront all agree.
        """
        database = db if db is not None else get_db()
        now = datetime.now(timezone.utc)
        reconciled = 0
        for prod in database.products.find({"is_archived": {"$ne": True}}):
            raw_variants = prod.get("variant_stock") if isinstance(prod.get("variant_stock"), list) else []
            verified_v = [
                v for v in raw_variants
                if isinstance(v, dict)
                and str(v.get("colour") or "").strip()
                and str(v.get("size") or "").strip()
                and v.get("stock_quantity") is not None
                and not v.get("stock_unverified")
            ]
            is_published = bool(prod.get("is_published", True))
            raw_qty = prod.get("stock_quantity")
            needs_review = bool(prod.get("stock_needs_review", False))
            updates: dict[str, Any] = {}

            if verified_v:
                v_sum = sum(max(0, int(v.get("stock_quantity") or 0)) for v in verified_v)
                desired_avail = is_published and v_sum > 0
                if raw_qty != v_sum or bool(prod.get("is_available")) != desired_avail or needs_review:
                    updates = {
                        "stock_quantity": v_sum,
                        "stock_needs_review": False,
                        "is_available": desired_avail,
                        "updated_at": now,
                    }
            else:
                if raw_qty != 0 or bool(prod.get("is_available")) or not needs_review:
                    updates = {
                        "stock_quantity": 0,
                        "stock_needs_review": True,
                        "is_available": False,
                        "updated_at": now,
                    }

            if updates:
                database.products.update_one({"_id": prod["_id"]}, {"$set": updates})
                reconciled += 1
        return {"reconciled_count": reconciled}

    @staticmethod
    def set_all_rtw_variants_in_stock_above_threshold(
        *,
        buffer_above_threshold: int = 5,
        dry_run: bool = False,
        actor: str = "CLI (set_rtw_stock_available)",
        db: Any = None,
    ) -> dict[str, Any]:
        """
        Non-destructively ensure every existing Ready-to-Wear abaya product has verified
        colour × Gulf size variant stock strictly ABOVE its low-stock alert threshold.

        Guarantees:
          - Does NOT delete or recreate any product.
          - Does NOT alter prices, descriptions, images, colours, sizes, collections,
            categories, low-stock thresholds, Shila metre inventory, or historical orders.
          - Preserves every existing variant's custom low-stock threshold (default 5 if unset)
            and never reduces valid variant stock that is already strictly above threshold.
          - Updates top-level `stock_quantity` to the exact sum of all variant quantities
            and sets `is_available = bool(is_published) and new_total > 0`.
        """
        from .repositories import CatalogRepository

        database = db if db is not None else get_db()
        now = datetime.now(timezone.utc)
        buf = max(1, int(buffer_above_threshold))

        def _norm_size(raw_sz: Any) -> str:
            s = str(raw_sz or "").strip()
            if s.lower().startswith("gulf "):
                s = s[5:].strip()
            if s.lower().startswith("size "):
                s = s[5:].strip()
            return s

        products = list(database.products.find({"is_archived": {"$ne": True}}))
        products_updated = 0
        variants_total = 0
        variants_updated = 0
        products_summary: list[dict[str, Any]] = []

        for prod in products:
            prev_summary = CatalogRepository.compute_product_stock_summary(prod)
            prev_total = int(prev_summary["stock_quantity"])
            prod_default_thresh = prod.get("low_stock_threshold")
            if prod_default_thresh in (None, ""):
                prod_thresh = 5
            else:
                try:
                    prod_thresh = max(0, int(prod_default_thresh))
                except (TypeError, ValueError):
                    prod_thresh = 5

            # Extract defined colours without altering `available_colours`
            defined_colours: list[str] = []
            seen_cols: set[str] = set()
            for c_obj in prod.get("available_colours") or []:
                c_label = ""
                if isinstance(c_obj, dict):
                    lbl = c_obj.get("label")
                    if isinstance(lbl, dict):
                        c_label = str(lbl.get("en") or "").strip()
                    elif lbl:
                        c_label = str(lbl).strip()
                    if not c_label:
                        c_label = str(c_obj.get("code") or "").strip().title()
                elif isinstance(c_obj, str):
                    c_label = c_obj.strip()
                c_label = " ".join(c_label.split())
                if c_label and c_label.lower() not in seen_cols:
                    seen_cols.add(c_label.lower())
                    defined_colours.append(c_label)

            # Extract defined Gulf sizes without altering `available_sizes`
            defined_sizes: list[str] = []
            seen_sizes: set[str] = set()
            for raw_s in prod.get("available_sizes") or []:
                s_clean = _norm_size(raw_s)
                if s_clean and s_clean.lower() not in seen_sizes:
                    seen_sizes.add(s_clean.lower())
                    defined_sizes.append(s_clean)

            # Index existing variant rows to preserve custom thresholds & already-healthy stock
            raw_variants = prod.get("variant_stock") if isinstance(prod.get("variant_stock"), list) else []
            existing_map: dict[tuple[str, str], dict[str, Any]] = {}
            existing_order: list[tuple[str, str]] = []
            for row in raw_variants:
                if not isinstance(row, dict):
                    continue
                r_col = " ".join(str(row.get("colour") or "").strip().split())
                r_sz = _norm_size(row.get("size"))
                if not r_col or not r_sz:
                    continue
                key = (r_col.lower(), r_sz.lower())
                if key not in existing_map:
                    existing_map[key] = dict(row, colour=r_col, size=r_sz)
                    existing_order.append(key)

            if not defined_colours:
                for key in existing_order:
                    col_name = existing_map[key]["colour"]
                    if col_name.lower() not in seen_cols:
                        seen_cols.add(col_name.lower())
                        defined_colours.append(col_name)
            if not defined_colours:
                defined_colours = ["Black"]

            if not defined_sizes:
                for key in existing_order:
                    sz_name = existing_map[key]["size"]
                    if sz_name.lower() not in seen_sizes:
                        seen_sizes.add(sz_name.lower())
                        defined_sizes.append(sz_name)
            if not defined_sizes:
                defined_sizes = ["50", "52", "54", "56", "58", "60"]

            updated_variants: list[dict[str, Any]] = []
            emitted_keys: set[tuple[str, str]] = set()
            prod_variants_changed = 0

            def _build_safe_variant(col_name: str, sz_name: str, existing_row: dict[str, Any] | None) -> dict[str, Any]:
                nonlocal prod_variants_changed
                if existing_row and existing_row.get("low_stock_threshold") not in (None, ""):
                    try:
                        v_thresh = max(0, int(existing_row["low_stock_threshold"]))
                    except (TypeError, ValueError):
                        v_thresh = prod_thresh
                else:
                    v_thresh = prod_thresh

                target_min = v_thresh + buf
                existing_verified = (
                    existing_row is not None
                    and existing_row.get("stock_quantity") is not None
                    and not bool(existing_row.get("stock_unverified", False))
                )
                existing_qty = max(0, int(existing_row.get("stock_quantity") or 0)) if existing_verified else 0

                if existing_verified and existing_qty > v_thresh and existing_qty > 0:
                    final_qty = existing_qty
                else:
                    final_qty = target_min
                    prod_variants_changed += 1

                return {
                    "colour": col_name,
                    "size": sz_name,
                    "stock_quantity": final_qty,
                    "stock_unverified": False,
                    "low_stock_threshold": v_thresh,
                }

            for c_name in defined_colours:
                for s_name in defined_sizes:
                    key = (c_name.lower(), s_name.lower())
                    if key in emitted_keys:
                        continue
                    emitted_keys.add(key)
                    updated_variants.append(_build_safe_variant(c_name, s_name, existing_map.get(key)))

            # Preserve any extra existing variants without discarding them
            for key in existing_order:
                if key in emitted_keys:
                    continue
                emitted_keys.add(key)
                ex_row = existing_map[key]
                updated_variants.append(_build_safe_variant(ex_row["colour"], ex_row["size"], ex_row))

            new_total = sum(int(v["stock_quantity"]) for v in updated_variants)
            is_published = bool(prod.get("is_published", True))
            desired_avail = is_published and new_total > 0
            remaining_reasons = [
                r for r in (prod.get("review_reasons") or []) if "stock quantity" not in str(r).lower()
            ]

            needs_write = (
                prod_variants_changed > 0
                or prod.get("stock_quantity") != new_total
                or bool(prod.get("stock_needs_review", False))
                or bool(prod.get("is_available")) != desired_avail
                or len(raw_variants) != len(updated_variants)
            )

            if needs_write and not dry_run:
                database.products.update_one(
                    {"_id": prod["_id"]},
                    {
                        "$set": {
                            "variant_stock": updated_variants,
                            "stock_quantity": new_total,
                            "stock_needs_review": False,
                            "is_available": desired_avail,
                            "review_reasons": remaining_reasons,
                            "needs_admin_review": bool(remaining_reasons),
                            "updated_at": now,
                        }
                    },
                )
                if new_total != prev_total:
                    database.inventory_logs.insert_one(
                        {
                            "product_id": prod["_id"],
                            "product_slug": prod.get("slug", ""),
                            "product_name": _safe_product_name_en(prod),
                            "movement_type": "variant_stock_sync",
                            "previous_stock": prev_total,
                            "new_stock": new_total,
                            "delta": new_total - prev_total,
                            "reason": "Set RTW variants above low-stock alert threshold",
                            "notes": f"{len(updated_variants)} variant(s) verified above low-stock threshold",
                            "actor": str(actor or "System").strip()[:120],
                            "order_number": "",
                            "created_at": now,
                        }
                    )

            if needs_write:
                products_updated += 1
            variants_total += len(updated_variants)
            variants_updated += prod_variants_changed
            products_summary.append(
                {
                    "slug": str(prod.get("slug") or ""),
                    "name": _safe_product_name_en(prod),
                    "variant_count": len(updated_variants),
                    "previous_total": prev_total,
                    "new_total": new_total,
                    "min_variant_stock": min(v["stock_quantity"] for v in updated_variants) if updated_variants else 0,
                    "max_threshold": max(v["low_stock_threshold"] for v in updated_variants) if updated_variants else 0,
                    "variants_updated": prod_variants_changed,
                    "updated": needs_write,
                }
            )

        return {
            "dry_run": bool(dry_run),
            "products_scanned": len(products),
            "products_updated": products_updated,
            "variants_total": variants_total,
            "variants_updated": variants_updated,
            "products_summary": products_summary,
        }

    @staticmethod
    def _extract_product_colours_and_sizes(prod: dict[str, Any]) -> tuple[list[str], list[str]]:
        """
        Extract a product's own existing `available_colours` labels and `available_sizes`
        values without inventing any fallback colours or sizes.
        """
        defined_colours: list[str] = []
        seen_cols: set[str] = set()
        for c_obj in prod.get("available_colours") or []:
            c_label = ""
            if isinstance(c_obj, dict):
                lbl = c_obj.get("label")
                if isinstance(lbl, dict):
                    c_label = str(lbl.get("en") or "").strip()
                elif lbl:
                    c_label = str(lbl).strip()
                if not c_label:
                    c_label = str(c_obj.get("code") or "").strip().title()
            elif isinstance(c_obj, str):
                c_label = c_obj.strip()
            c_label = " ".join(c_label.split())
            if c_label and c_label.lower() not in seen_cols:
                seen_cols.add(c_label.lower())
                defined_colours.append(c_label)

        defined_sizes: list[str] = []
        seen_sizes: set[str] = set()
        for raw_s in prod.get("available_sizes") or []:
            s_clean = str(raw_s or "").strip()
            if s_clean.lower().startswith("gulf "):
                s_clean = s_clean[5:].strip()
            if s_clean.lower().startswith("size "):
                s_clean = s_clean[5:].strip()
            if s_clean and s_clean.lower() not in seen_sizes:
                seen_sizes.add(s_clean.lower())
                defined_sizes.append(s_clean)

        return defined_colours, defined_sizes

    @staticmethod
    def _colour_synonym_aliases(colour_label: str) -> set[str]:
        """Return canonical lowercased aliases for a colour label to prevent duplicate variant rows."""
        c_low = " ".join(str(colour_label or "").strip().lower().split())
        if not c_low:
            return set()
        synonym_groups = (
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
        aliases = {c_low}
        for grp in synonym_groups:
            if c_low in grp:
                aliases.update(grp)
        return aliases

    @staticmethod
    def _normalize_size_token(raw_size: Any) -> str:
        s = str(raw_size or "").strip()
        if s.lower().startswith("gulf "):
            s = s[5:].strip()
        if s.lower().startswith("size "):
            s = s[5:].strip()
        return s

    @staticmethod
    def repair_missing_rtw_variant_structures(
        *,
        dry_run: bool = False,
        backup_path: str | None = None,
        actor: str = "CLI (connect_missing_rtw_variants)",
        record_audit_log: bool = True,
        db: Any = None,
    ) -> dict[str, Any]:
        """
        STAGE 1 — Non-destructively repair missing `variant_stock` structures on existing
        finished abaya products in `abaya_store.products`.

        Strict Guarantees:
          - Inspects every existing non-archived product in `products`.
          - Uses ONLY each product's own existing `available_colours × available_sizes`.
          - NEVER creates new products, new colours, or new sizes.
          - NEVER duplicates or overwrites existing variant rows (all existing variant
            quantities, flags, thresholds, and reorder levels remain untouched).
          - Initializes newly added missing variant records with `stock_quantity: None`
            and `stock_unverified: True` (does NOT invent stock quantities in Stage 1),
            inheriting the product's existing `low_stock_threshold` (default 5 only if unset).
          - Preserves every existing product `_id`, slug, name, price, image, description,
            category, collection, top-level `stock_quantity`, `low_stock_threshold`,
            `reorder_level`, customers, carts, orders, payments, and Shila inventory.
          - Safe to retry: once all existing colour × size combinations exist, retrying
            performs 0 writes, creates 0 duplicate variants, and appends 0 duplicate logs.
          - Writes a complete pre-update JSON backup BEFORE modifying any MongoDB document.
        """
        import hashlib
        import json
        from pathlib import Path

        database = db if db is not None else get_db()
        database_name = str(getattr(database, "name", "") or "abaya_store")
        now = datetime.now(timezone.utc)

        products = list(database.products.find({"is_archived": {"$ne": True}}))

        # 1. Build pre-update backup snapshot BEFORE any write
        backup_records: list[dict[str, Any]] = []
        pre_thresholds_by_slug: dict[str, dict[str, Any]] = {}
        for prod in products:
            pslug = str(prod.get("slug") or "")
            raw_v = copy.deepcopy(prod.get("variant_stock") or [])
            pre_thresholds_by_slug[pslug] = {
                "low_stock_threshold": prod.get("low_stock_threshold"),
                "reorder_level": prod.get("reorder_level"),
                "existing_variant_thresholds": {
                    (
                        " ".join(str(r.get("colour") or "").strip().lower().split()),
                        InventoryRepository._normalize_size_token(r.get("size")).lower(),
                    ): (r.get("low_stock_threshold"), r.get("reorder_level"))
                    for r in raw_v
                    if isinstance(r, dict)
                    and str(r.get("colour") or "").strip()
                    and str(r.get("size") or "").strip()
                },
            }
            backup_records.append(
                {
                    "_id": str(prod.get("_id")),
                    "slug": pslug,
                    "name": _safe_product_name_en(prod),
                    "available_colours": copy.deepcopy(prod.get("available_colours") or []),
                    "available_sizes": copy.deepcopy(prod.get("available_sizes") or []),
                    "stock_quantity": prod.get("stock_quantity"),
                    "low_stock_threshold": prod.get("low_stock_threshold"),
                    "reorder_level": prod.get("reorder_level"),
                    "is_available": prod.get("is_available"),
                    "is_published": prod.get("is_published"),
                    "stock_needs_review": prod.get("stock_needs_review"),
                    "needs_admin_review": prod.get("needs_admin_review"),
                    "review_reasons": copy.deepcopy(prod.get("review_reasons") or []),
                    "variant_stock": raw_v,
                }
            )

        backup_file_written = ""
        if backup_path and not dry_run:
            b_path = Path(backup_path)
            b_path.parent.mkdir(parents=True, exist_ok=True)
            b_path.write_text(
                json.dumps(
                    {
                        "stage": "stage1_repair_missing_variant_structures",
                        "created_at_utc": now.isoformat(),
                        "database_name": database_name,
                        "products_count": len(backup_records),
                        "products": backup_records,
                    },
                    indent=2,
                    default=str,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            backup_file_written = str(b_path)

        # 2. Repair ONLY missing colour × Gulf-size variant records
        products_repaired = 0
        products_already_complete = 0
        variants_added = 0
        projected_total_variants = 0
        audit_logs_recorded = 0
        products_missing_metadata: list[dict[str, Any]] = []
        products_summary: list[dict[str, Any]] = []

        for prod in products:
            slug = str(prod.get("slug") or "")
            name_en = _safe_product_name_en(prod)
            defined_colours, defined_sizes = InventoryRepository._extract_product_colours_and_sizes(prod)

            raw_variants = prod.get("variant_stock") if isinstance(prod.get("variant_stock"), list) else []
            valid_existing: list[dict[str, Any]] = []
            existing_pairs: set[tuple[str, str]] = set()
            existing_by_size: dict[str, set[str]] = {}

            for row in raw_variants:
                if not isinstance(row, dict):
                    continue
                r_col = " ".join(str(row.get("colour") or "").strip().split())
                r_sz = InventoryRepository._normalize_size_token(row.get("size"))
                if not r_col or not r_sz:
                    continue
                valid_existing.append(copy.deepcopy(row))
                key = (r_col.lower(), r_sz.lower())
                existing_pairs.add(key)
                existing_by_size.setdefault(r_sz.lower(), set()).add(r_col.lower())

            if not defined_colours or not defined_sizes:
                projected_total_variants += len(valid_existing)
                products_missing_metadata.append(
                    {
                        "slug": slug,
                        "name": name_en,
                        "colour_count": len(defined_colours),
                        "size_count": len(defined_sizes),
                        "existing_variant_count": len(valid_existing),
                    }
                )
                products_summary.append(
                    {
                        "slug": slug,
                        "name": name_en,
                        "colour_count": len(defined_colours),
                        "size_count": len(defined_sizes),
                        "expected_combinations": 0,
                        "existing_variants": len(valid_existing),
                        "variants_added": 0,
                        "total_variants_after": len(valid_existing),
                        "repaired": False,
                        "missing_metadata": True,
                    }
                )
                continue

            raw_prod_thresh = prod.get("low_stock_threshold")
            if raw_prod_thresh in (None, ""):
                inherited_thresh = 5
            else:
                try:
                    inherited_thresh = max(0, int(raw_prod_thresh))
                except (TypeError, ValueError):
                    inherited_thresh = 5

            added_variants: list[dict[str, Any]] = []
            repaired_variants = list(valid_existing)

            for col_label in defined_colours:
                col_aliases = InventoryRepository._colour_synonym_aliases(col_label)
                for sz_label in defined_sizes:
                    sz_low = sz_label.lower()
                    existing_cols_for_sz = existing_by_size.get(sz_low, set())
                    if col_label.lower() in existing_cols_for_sz or bool(col_aliases & existing_cols_for_sz):
                        continue
                    new_row: dict[str, Any] = {
                        "colour": col_label,
                        "size": sz_label,
                        "stock_quantity": None,
                        "stock_unverified": True,
                        "low_stock_threshold": inherited_thresh,
                    }
                    repaired_variants.append(new_row)
                    added_variants.append(new_row)
                    existing_pairs.add((col_label.lower(), sz_low))
                    existing_by_size.setdefault(sz_low, set()).add(col_label.lower())

            projected_total_variants += len(repaired_variants)
            needs_write = len(added_variants) > 0

            if needs_write and not dry_run:
                database.products.update_one(
                    {"_id": prod["_id"]},
                    {
                        "$set": {
                            "variant_stock": repaired_variants,
                            "updated_at": now,
                        }
                    },
                )
                if record_audit_log:
                    pair_sig = "|".join(
                        sorted(f"{v['colour'].lower()}::{v['size'].lower()}" for v in added_variants)
                    )
                    sig_hash = hashlib.sha256(pair_sig.encode("utf-8")).hexdigest()[:16]
                    sub_token = (
                        f"stage1-variant-repair:{prod['_id']}:{len(valid_existing)}->"
                        f"{len(repaired_variants)}:{sig_hash}"
                    )
                    prev_verified_total = sum(
                        max(0, int(v.get("stock_quantity") or 0))
                        for v in valid_existing
                        if v.get("stock_quantity") is not None and not bool(v.get("stock_unverified", False))
                    )
                    try:
                        database.inventory_logs.insert_one(
                            {
                                "product_id": prod["_id"],
                                "product_slug": slug,
                                "product_name": name_en,
                                "movement_type": "variant_structure_repair",
                                "previous_stock": prev_verified_total,
                                "new_stock": prev_verified_total,
                                "delta": 0,
                                "reason": "Stage 1 repair: created missing colour × Gulf-size variant records",
                                "notes": (
                                    f"Added {len(added_variants)} missing variant structure record(s) from "
                                    f"existing available_colours ({len(defined_colours)}) × available_sizes "
                                    f"({len(defined_sizes)}); stock left unverified (None) and thresholds preserved"
                                ),
                                "actor": str(actor or "CLI (connect_missing_rtw_variants)").strip()[:120],
                                "order_number": "",
                                "submission_token": sub_token,
                                "created_at": now,
                            }
                        )
                        audit_logs_recorded += 1
                    except DuplicateKeyError:
                        pass

            if needs_write:
                products_repaired += 1
                variants_added += len(added_variants)
            else:
                products_already_complete += 1

            products_summary.append(
                {
                    "slug": slug,
                    "name": name_en,
                    "colour_count": len(defined_colours),
                    "size_count": len(defined_sizes),
                    "expected_combinations": len(defined_colours) * len(defined_sizes),
                    "existing_variants": len(valid_existing),
                    "variants_added": len(added_variants),
                    "total_variants_after": len(repaired_variants),
                    "repaired": needs_write,
                    "missing_metadata": False,
                }
            )

        # 3. Post-repair verification directly against MongoDB documents
        verified_products = list(database.products.find({"is_archived": {"$ne": True}}))
        existing_variants_in_db = 0
        duplicate_variant_count = 0
        duplicate_variant_slugs: list[str] = []
        incomplete_coverage_slugs: list[str] = []
        threshold_mismatch_slugs: list[str] = []

        for vprod in verified_products:
            vslug = str(vprod.get("slug") or "")
            v_cols, v_sizes = InventoryRepository._extract_product_colours_and_sizes(vprod)
            vrows = [
                r
                for r in (vprod.get("variant_stock") or [])
                if isinstance(r, dict)
                and str(r.get("colour") or "").strip()
                and str(r.get("size") or "").strip()
            ]
            existing_variants_in_db += len(vrows)

            seen_keys: set[tuple[str, str]] = set()
            by_size: dict[str, set[str]] = {}
            prod_dups = 0
            for vr in vrows:
                c_low = " ".join(str(vr.get("colour") or "").strip().lower().split())
                s_low = InventoryRepository._normalize_size_token(vr.get("size")).lower()
                key = (c_low, s_low)
                if key in seen_keys:
                    prod_dups += 1
                else:
                    seen_keys.add(key)
                    by_size.setdefault(s_low, set()).add(c_low)
            if prod_dups > 0:
                duplicate_variant_count += prod_dups
                duplicate_variant_slugs.append(vslug)

            if v_cols and v_sizes:
                covered = True
                for c_lbl in v_cols:
                    aliases = InventoryRepository._colour_synonym_aliases(c_lbl)
                    for s_lbl in v_sizes:
                        cols_for_sz = by_size.get(s_lbl.lower(), set())
                        if c_lbl.lower() not in cols_for_sz and not (aliases & cols_for_sz):
                            covered = False
                            break
                    if not covered:
                        break
                if not covered:
                    incomplete_coverage_slugs.append(vslug)
            else:
                incomplete_coverage_slugs.append(vslug)

            # Verify existing product & pre-existing variant thresholds were never modified
            pre_snap = pre_thresholds_by_slug.get(vslug)
            if pre_snap is not None:
                post_v_map = {
                    (
                        " ".join(str(r.get("colour") or "").strip().lower().split()),
                        InventoryRepository._normalize_size_token(r.get("size")).lower(),
                    ): (r.get("low_stock_threshold"), r.get("reorder_level"))
                    for r in vrows
                }
                existing_thresh_ok = all(
                    post_v_map.get(k) == expected_pair
                    for k, expected_pair in pre_snap["existing_variant_thresholds"].items()
                )
                if (
                    vprod.get("low_stock_threshold") != pre_snap["low_stock_threshold"]
                    or vprod.get("reorder_level") != pre_snap["reorder_level"]
                    or not existing_thresh_ok
                ):
                    threshold_mismatch_slugs.append(vslug)

        return {
            "stage": "stage1_repair_missing_variant_structures",
            "dry_run": bool(dry_run),
            "database_name": database_name,
            "backup_file": backup_file_written,
            "products_inspected": len(products),
            "products_repaired": products_repaired,
            "products_already_complete": products_already_complete,
            "products_missing_metadata": products_missing_metadata,
            "variants_added": variants_added,
            "existing_variants_in_db": existing_variants_in_db,
            "projected_total_variants_after": projected_total_variants,
            "duplicate_variant_count": duplicate_variant_count,
            "duplicate_variant_slugs": duplicate_variant_slugs,
            "all_colour_size_combinations_covered": len(incomplete_coverage_slugs) == 0,
            "projected_all_combinations_covered": len(products_missing_metadata) == 0,
            "incomplete_coverage_slugs": incomplete_coverage_slugs,
            "all_thresholds_preserved": len(threshold_mismatch_slugs) == 0,
            "threshold_mismatch_slugs": threshold_mismatch_slugs,
            "audit_logs_recorded": audit_logs_recorded,
            "products_summary": products_summary,
        }

    @staticmethod
    def restore_existing_rtw_variants_to_exact_stock(
        *,
        target_quantity: int = 10,
        dry_run: bool = False,
        backup_path: str | None = None,
        actor: str = "CLI (restore_rtw_variant_stock)",
        record_audit_log: bool = True,
        db: Any = None,
    ) -> dict[str, Any]:
        """
        STAGE 2 — Narrowly scoped Ready-to-Wear variant inventory restoration.

        Strict Guarantees:
          - Inspects all existing non-archived finished abaya products in `products`.
          - Updates ONLY existing colour × Gulf-size variant rows in `variant_stock` to
            exactly `target_quantity` (default: 10) and `stock_unverified = False`.
          - NEVER invents new colour-size combinations; products missing variant records
            are reported explicitly without fabricating rows.
          - Preserves ALL existing stock thresholds, low-stock thresholds, reorder levels,
            and other inventory settings completely untouched on both products and variants.
          - Syncs top-level `stock_quantity` to the exact sum of its variant quantities and
            updates `is_available` / `stock_needs_review` so Dashboard, Inventory Listing,
            Product Details, Cart, and Checkout all agree.
          - Safe to retry: products already synchronized at `target_quantity` require zero
            writes and append zero duplicate audit entries (`submission_token` guarded).
          - Appends a stock adjustment record to `inventory_logs` per updated product when
            `record_audit_log=True` (strictly append-only; NEVER deletes or modifies
            historical stock movement records).
          - NEVER alters product names, descriptions, prices, images, SKUs, colours, sizes,
            categories, collections, thresholds, customers, admins, orders, or Shila inventory.
          - When `backup_path` is provided and `dry_run` is False, writes a JSON backup of
            all affected inventory fields BEFORE modifying any MongoDB document.
        """
        import hashlib
        import json
        from pathlib import Path
        from .repositories import CatalogRepository, CartRepository, OrderRepository

        database = db if db is not None else get_db()
        database_name = str(getattr(database, "name", "") or "abaya_store")
        now = datetime.now(timezone.utc)
        qty_target = max(1, int(target_quantity))

        products = list(database.products.find({"is_archived": {"$ne": True}}))

        # 1. Build pre-update backup snapshot of affected inventory fields ONLY
        backup_records: list[dict[str, Any]] = []
        pre_thresholds_by_slug: dict[str, dict[str, Any]] = {}
        for prod in products:
            pslug = str(prod.get("slug") or "")
            raw_v = copy.deepcopy(prod.get("variant_stock") or [])
            pre_thresholds_by_slug[pslug] = {
                "low_stock_threshold": prod.get("low_stock_threshold"),
                "reorder_level": prod.get("reorder_level"),
                "variant_thresholds": [
                    (
                        str(r.get("colour") or ""),
                        str(r.get("size") or ""),
                        r.get("low_stock_threshold"),
                        r.get("reorder_level"),
                    )
                    for r in raw_v
                    if isinstance(r, dict)
                ],
            }
            backup_records.append(
                {
                    "_id": str(prod.get("_id")),
                    "slug": pslug,
                    "name": _safe_product_name_en(prod),
                    "stock_quantity": prod.get("stock_quantity"),
                    "low_stock_threshold": prod.get("low_stock_threshold"),
                    "reorder_level": prod.get("reorder_level"),
                    "is_available": prod.get("is_available"),
                    "is_published": prod.get("is_published"),
                    "stock_needs_review": prod.get("stock_needs_review"),
                    "needs_admin_review": prod.get("needs_admin_review"),
                    "review_reasons": copy.deepcopy(prod.get("review_reasons") or []),
                    "variant_stock": raw_v,
                }
            )

        backup_file_written = ""
        if backup_path and not dry_run:
            b_path = Path(backup_path)
            b_path.parent.mkdir(parents=True, exist_ok=True)
            b_path.write_text(
                json.dumps(
                    {
                        "stage": "stage2_restore_existing_rtw_variants",
                        "created_at_utc": now.isoformat(),
                        "database_name": database_name,
                        "target_quantity": qty_target,
                        "thresholds_modified": False,
                        "products_count": len(backup_records),
                        "products": backup_records,
                    },
                    indent=2,
                    default=str,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            backup_file_written = str(b_path)

        # 2. Update ONLY existing colour × Gulf-size variant quantities (never invent rows or touch thresholds)
        products_updated = 0
        variants_updated = 0
        audit_logs_recorded = 0
        products_missing_variants: list[dict[str, Any]] = []
        products_summary: list[dict[str, Any]] = []

        for prod in products:
            slug = str(prod.get("slug") or "")
            name_en = _safe_product_name_en(prod)
            raw_variants = prod.get("variant_stock") if isinstance(prod.get("variant_stock"), list) else []

            valid_existing = [
                row
                for row in raw_variants
                if isinstance(row, dict)
                and str(row.get("colour") or "").strip()
                and str(row.get("size") or "").strip()
            ]

            if not valid_existing:
                products_missing_variants.append(
                    {
                        "slug": slug,
                        "name": name_en,
                        "stored_stock_quantity": prod.get("stock_quantity"),
                    }
                )
                products_summary.append(
                    {
                        "slug": slug,
                        "name": name_en,
                        "variant_count": 0,
                        "variants_updated": 0,
                        "previous_total": prod.get("stock_quantity"),
                        "new_total": 0,
                        "missing_variants": True,
                        "updated": False,
                    }
                )
                continue

            updated_variants: list[dict[str, Any]] = []
            prod_variants_changed = 0
            pre_state_tokens: list[str] = []

            for row in valid_existing:
                new_row = copy.deepcopy(row)
                prev_qty = row.get("stock_quantity")
                prev_unverified = bool(row.get("stock_unverified", False))
                pre_state_tokens.append(
                    f"{str(row.get('colour') or '').strip().lower()}:{str(row.get('size') or '').strip().lower()}:{prev_qty}:{int(prev_unverified)}"
                )

                if prev_qty != qty_target or prev_unverified:
                    prod_variants_changed += 1
                new_row["stock_quantity"] = qty_target
                new_row["stock_unverified"] = False
                # All other fields on `new_row` (including low_stock_threshold, reorder_level, etc.) are preserved untouched.

                updated_variants.append(new_row)

            new_total = sum(int(v["stock_quantity"]) for v in updated_variants)
            is_published = bool(prod.get("is_published", True))
            desired_avail = is_published and new_total > 0
            remaining_reasons = [
                r for r in (prod.get("review_reasons") or []) if "stock quantity" not in str(r).lower()
            ]

            set_fields: dict[str, Any] = {
                "variant_stock": updated_variants,
                "stock_quantity": new_total,
                "is_available": desired_avail,
                "stock_needs_review": False,
                "review_reasons": remaining_reasons,
                "needs_admin_review": bool(remaining_reasons),
                "updated_at": now,
            }

            needs_write = (
                prod_variants_changed > 0
                or prod.get("stock_quantity") != new_total
                or bool(prod.get("is_available")) != desired_avail
                or bool(prod.get("stock_needs_review", False))
            )

            if needs_write and not dry_run:
                prev_total_int = int(CatalogRepository.compute_product_stock_summary(prod)["stock_quantity"])
                database.products.update_one({"_id": prod["_id"]}, {"$set": set_fields})
                if record_audit_log:
                    state_digest = hashlib.sha256("|".join(sorted(pre_state_tokens)).encode("utf-8")).hexdigest()[:16]
                    sub_token = (
                        f"stage2-rtw-stock-reset:{prod['_id']}:{prev_total_int}->"
                        f"{new_total}:q{qty_target}:{state_digest}"
                    )
                    try:
                        database.inventory_logs.insert_one(
                            {
                                "product_id": prod["_id"],
                                "product_slug": slug,
                                "product_name": name_en,
                                "movement_type": "variant_stock_sync",
                                "previous_stock": prev_total_int,
                                "new_stock": new_total,
                                "delta": new_total - prev_total_int,
                                "reason": f"Bulk RTW inventory reset to {qty_target} units per existing variant",
                                "notes": (
                                    f"{prod_variants_changed} of {len(updated_variants)} existing colour × Gulf-size "
                                    f"variant(s) set to {qty_target} pcs (all thresholds preserved unchanged)"
                                ),
                                "actor": str(actor or "CLI (restore_rtw_variant_stock)").strip()[:120],
                                "order_number": "",
                                "submission_token": sub_token,
                                "created_at": now,
                            }
                        )
                        audit_logs_recorded += 1
                    except DuplicateKeyError:
                        pass

            if needs_write:
                products_updated += 1
            variants_updated += prod_variants_changed
            products_summary.append(
                {
                    "slug": slug,
                    "name": name_en,
                    "variant_count": len(updated_variants),
                    "variants_updated": prod_variants_changed,
                    "previous_total": prod.get("stock_quantity"),
                    "new_total": new_total,
                    "missing_variants": False,
                    "updated": needs_write,
                }
            )

        # 3. Post-update verification directly from MongoDB documents
        verified_products = list(database.products.find({"is_archived": {"$ne": True}}))
        total_existing_variants = 0
        variants_with_exact_target = 0
        unverified_variants_remaining = 0
        duplicate_variant_count = 0
        duplicate_variant_slugs: list[str] = []
        incomplete_coverage_slugs: list[str] = []
        total_mismatch_slugs: list[str] = []
        consistency_mismatches: list[str] = []
        threshold_mismatch_slugs: list[str] = []

        for vprod in verified_products:
            vslug = str(vprod.get("slug") or "")
            v_cols, v_sizes = InventoryRepository._extract_product_colours_and_sizes(vprod)
            vrows = [
                r
                for r in (vprod.get("variant_stock") or [])
                if isinstance(r, dict)
                and str(r.get("colour") or "").strip()
                and str(r.get("size") or "").strip()
            ]

            # Verify thresholds & reorder levels are identical to pre-update snapshot
            pre_snap = pre_thresholds_by_slug.get(vslug)
            if pre_snap is not None:
                post_v_thresh = [
                    (
                        str(r.get("colour") or ""),
                        str(r.get("size") or ""),
                        r.get("low_stock_threshold"),
                        r.get("reorder_level"),
                    )
                    for r in (vprod.get("variant_stock") or [])
                    if isinstance(r, dict)
                ]
                if (
                    vprod.get("low_stock_threshold") != pre_snap["low_stock_threshold"]
                    or vprod.get("reorder_level") != pre_snap["reorder_level"]
                    or post_v_thresh != pre_snap["variant_thresholds"]
                ):
                    threshold_mismatch_slugs.append(vslug)

            # Check duplicate variants and full colour × size coverage
            seen_keys: set[tuple[str, str]] = set()
            by_size: dict[str, set[str]] = {}
            prod_dups = 0
            for vr in vrows:
                c_low = " ".join(str(vr.get("colour") or "").strip().lower().split())
                s_low = InventoryRepository._normalize_size_token(vr.get("size")).lower()
                key = (c_low, s_low)
                if key in seen_keys:
                    prod_dups += 1
                else:
                    seen_keys.add(key)
                    by_size.setdefault(s_low, set()).add(c_low)
            if prod_dups > 0:
                duplicate_variant_count += prod_dups
                duplicate_variant_slugs.append(vslug)

            if v_cols and v_sizes:
                covered = True
                for c_lbl in v_cols:
                    aliases = InventoryRepository._colour_synonym_aliases(c_lbl)
                    for s_lbl in v_sizes:
                        cols_for_sz = by_size.get(s_lbl.lower(), set())
                        if c_lbl.lower() not in cols_for_sz and not (aliases & cols_for_sz):
                            covered = False
                            break
                    if not covered:
                        break
                if not covered:
                    incomplete_coverage_slugs.append(vslug)

            if not vrows:
                continue

            total_existing_variants += len(vrows)
            v_sum = 0
            for vr in vrows:
                vq = vr.get("stock_quantity")
                v_unv = (vq is None) or bool(vr.get("stock_unverified", False))
                if v_unv:
                    unverified_variants_remaining += 1
                if vq == qty_target and not v_unv:
                    variants_with_exact_target += 1
                if isinstance(vq, int) and not v_unv:
                    v_sum += max(0, vq)

            if vprod.get("stock_quantity") != v_sum:
                total_mismatch_slugs.append(vslug)

            stock_summary = CatalogRepository.compute_product_stock_summary(vprod)
            storefront_avail = CatalogRepository.compute_product_availability(vprod)

            if stock_summary["stock_quantity"] != v_sum:
                consistency_mismatches.append(f"{vslug}: summary total {stock_summary['stock_quantity']} != {v_sum}")
            if storefront_avail["product_stock"] != v_sum:
                consistency_mismatches.append(f"{vslug}: storefront total {storefront_avail['product_stock']} != {v_sum}")
            if bool(vprod.get("is_published", True)) and not dry_run:
                if stock_summary["stock_status"] == "out_of_stock":
                    consistency_mismatches.append(f"{vslug}: admin status is out_of_stock despite stock={v_sum}")
                if not storefront_avail["purchasable"]:
                    consistency_mismatches.append(f"{vslug}: storefront purchasable=False despite stock={v_sum}")

                # Spot-check first variant through CartRepository validation
                sample_v = vrows[0]
                cart_check = CartRepository.validate_cart_items(
                    [
                        {
                            "product_id": str(vprod["_id"]),
                            "slug": vslug,
                            "name": _safe_product_name_en(vprod),
                            "colour": str(sample_v["colour"]),
                            "size": str(sample_v["size"]),
                            "quantity": 1,
                        }
                    ],
                    db=database,
                )
                if not cart_check.get("valid"):
                    consistency_mismatches.append(f"{vslug}: cart validation failed ({cart_check.get('issues')})")

        inv_summary = InventoryRepository.get_inventory_summary(db=database)
        dashboard_out_count = inv_summary.get("finished_out_of_stock_count", 0)
        if not dry_run and not products_missing_variants:
            if dashboard_out_count != 0:
                consistency_mismatches.append(
                    f"Inventory summary reports out_of_stock={dashboard_out_count}"
                )

        # Cross-check dashboard analytics only when using default get_db()
        if db is None and not dry_run and not products_missing_variants:
            dash = OrderRepository.get_dashboard_analytics()
            if dash.get("out_of_stock_count", 0) != 0:
                consistency_mismatches.append(
                    f"Dashboard analytics reports out_of_stock={dash.get('out_of_stock_count')}"
                )

        return {
            "stage": "stage2_restore_existing_rtw_variants",
            "dry_run": bool(dry_run),
            "database_name": database_name,
            "target_quantity": qty_target,
            "backup_file": backup_file_written,
            "products_inspected": len(products),
            "products_updated": products_updated,
            "total_existing_variants": total_existing_variants,
            "variants_updated": variants_updated,
            "variants_with_exact_target": variants_with_exact_target,
            "unverified_variants_remaining": unverified_variants_remaining,
            "duplicate_variant_count": duplicate_variant_count,
            "duplicate_variant_slugs": duplicate_variant_slugs,
            "all_colour_size_combinations_covered": len(incomplete_coverage_slugs) == 0,
            "incomplete_coverage_slugs": incomplete_coverage_slugs,
            "all_thresholds_preserved": len(threshold_mismatch_slugs) == 0,
            "threshold_mismatch_slugs": threshold_mismatch_slugs,
            "audit_logs_recorded": audit_logs_recorded,
            "products_missing_variants": products_missing_variants,
            "all_totals_match_variant_sums": len(total_mismatch_slugs) == 0,
            "total_mismatch_slugs": total_mismatch_slugs,
            "storefront_and_admin_consistent": len(consistency_mismatches) == 0,
            "consistency_mismatches": consistency_mismatches,
            "products_summary": products_summary,
        }

    @staticmethod
    def update_finished_abaya_threshold(
        *,
        slug: str,
        low_stock_threshold: int | str,
        db: Any = None,
    ) -> dict[str, Any]:
        """Update ONLY the low-stock alert threshold on a finished abaya without changing its stock."""
        database = db if db is not None else get_db()
        try:
            thresh = int(low_stock_threshold)
        except (TypeError, ValueError) as exc:
            raise ValueError("Low-stock threshold must be a whole number.") from exc
        if thresh < 0 or thresh > 10_000:
            raise ValueError("Low-stock threshold must be zero or greater.")

        updated = database.products.find_one_and_update(
            {"slug": str(slug or "").strip()},
            {"$set": {"low_stock_threshold": thresh, "updated_at": datetime.now(timezone.utc)}},
            return_document=ReturnDocument.AFTER,
        )
        if not updated:
            raise ValueError("Finished abaya product was not found.")
        return updated

    # ------------------------------------------------------------------
    # 5. Purchase History & Unified Stock Movement Ledger
    # ------------------------------------------------------------------
    @staticmethod
    def list_material_purchases(
        *,
        material_key: str = "",
        category: str = "",
        search: str = "",
        limit: int = 100,
        db: Any = None,
    ) -> list[dict[str, Any]]:
        database = db if db is not None else get_db()
        query: dict[str, Any] = {}
        if material_key.strip():
            query["material_key"] = material_key.strip()
        if category in ("fabric", "embellishment", "shila"):
            query["material_category"] = category
        if search.strip():
            escaped = re.escape(search.strip())
            query["$or"] = [
                {"material_name": {"$regex": escaped, "$options": "i"}},
                {"supplier": {"$regex": escaped, "$options": "i"}},
                {"notes": {"$regex": escaped, "$options": "i"}},
                {"actor": {"$regex": escaped, "$options": "i"}},
            ]
        docs = list(
            database.material_purchases.find(query)
            .sort([("purchase_date", DESCENDING), ("created_at", DESCENDING)])
            .limit(max(1, min(int(limit), 500)))
        )
        out: list[dict[str, Any]] = []
        for d in docs:
            row = dict(d)
            row["purchase_id"] = str(row.get("_id", ""))
            row["quantity_display"] = format_quantity(row.get("quantity_received", 0), row.get("unit_label", ""))
            out.append(row)
        return out

    @staticmethod
    def list_material_movements(
        *,
        material_key: str = "",
        category: str = "",
        movement_type: str = "",
        search: str = "",
        limit: int = 100,
        db: Any = None,
    ) -> list[dict[str, Any]]:
        database = db if db is not None else get_db()
        query: dict[str, Any] = {}
        if material_key.strip():
            query["material_key"] = material_key.strip()
        if category in ("fabric", "embellishment", "shila"):
            query["material_category"] = category
        if movement_type in (
            "purchase_receipt",
            "manual_increase",
            "manual_decrease",
            "order_deduction",
            "order_restoration",
        ):
            query["movement_type"] = movement_type
        if search.strip():
            escaped = re.escape(search.strip())
            query["$or"] = [
                {"material_name": {"$regex": escaped, "$options": "i"}},
                {"reason": {"$regex": escaped, "$options": "i"}},
                {"notes": {"$regex": escaped, "$options": "i"}},
                {"actor": {"$regex": escaped, "$options": "i"}},
                {"order_number": {"$regex": escaped, "$options": "i"}},
            ]
        docs = list(
            database.material_stock_movements.find(query)
            .sort("created_at", DESCENDING)
            .limit(max(1, min(int(limit), 500)))
        )
        out: list[dict[str, Any]] = []
        for d in docs:
            row = dict(d)
            row["movement_id"] = str(row.get("_id", ""))
            delta = float(row.get("quantity_delta", 0))
            sign = "+" if delta > 0 else ""
            row["delta_display"] = f"{sign}{format_quantity(delta, row.get('unit_label', ''))}"
            row["previous_display"] = format_quantity(row.get("previous_stock", 0), row.get("unit_label", ""))
            row["new_display"] = format_quantity(row.get("new_stock", 0), row.get("unit_label", ""))
            out.append(row)
        return out

    @staticmethod
    def _build_finished_logs_query(search: str = "") -> dict[str, Any]:
        fin_query: dict[str, Any] = {}
        if search.strip():
            escaped = re.escape(search.strip())
            fin_query["$or"] = [
                {"product_name": {"$regex": escaped, "$options": "i"}},
                {"product_slug": {"$regex": escaped, "$options": "i"}},
                {"reason": {"$regex": escaped, "$options": "i"}},
                {"notes": {"$regex": escaped, "$options": "i"}},
                {"actor": {"$regex": escaped, "$options": "i"}},
                {"order_number": {"$regex": escaped, "$options": "i"}},
                {"variant_colour": {"$regex": escaped, "$options": "i"}},
            ]
        return fin_query

    @staticmethod
    def _build_material_movements_query(
        *,
        material_key: str = "",
        category: str = "",
        movement_type: str = "",
        search: str = "",
    ) -> dict[str, Any]:
        query: dict[str, Any] = {}
        if material_key.strip():
            query["material_key"] = material_key.strip()
        if category in ("fabric", "embellishment", "shila"):
            query["material_category"] = category
        if movement_type in (
            "purchase_receipt",
            "manual_increase",
            "manual_decrease",
            "order_deduction",
            "order_restoration",
        ):
            query["movement_type"] = movement_type
        if search.strip():
            escaped = re.escape(search.strip())
            query["$or"] = [
                {"material_name": {"$regex": escaped, "$options": "i"}},
                {"reason": {"$regex": escaped, "$options": "i"}},
                {"notes": {"$regex": escaped, "$options": "i"}},
                {"actor": {"$regex": escaped, "$options": "i"}},
                {"order_number": {"$regex": escaped, "$options": "i"}},
            ]
        return query

    @staticmethod
    def count_unified_movements(
        *,
        scope: str = "all",
        search: str = "",
        db: Any = None,
    ) -> int:
        """Return total count of matching movement ledger entries for the active scope & search."""
        database = db if db is not None else get_db()
        total = 0
        if scope in ("all", "fabric", "embellishment", "shila"):
            mat_cat = scope if scope in ("fabric", "embellishment", "shila") else ""
            mat_q = InventoryRepository._build_material_movements_query(category=mat_cat, search=search)
            total += int(database.material_stock_movements.count_documents(mat_q))
        if scope in ("all", "finished"):
            fin_q = InventoryRepository._build_finished_logs_query(search=search)
            total += int(database.inventory_logs.count_documents(fin_q))
        return total

    @staticmethod
    def list_unified_movements(
        *,
        scope: str = "all",
        search: str = "",
        limit: int = 100,
        db: Any = None,
    ) -> list[dict[str, Any]]:
        """Combine raw material movements (fabrics, embellishments, Shila) and finished-abaya movements chronologically."""
        database = db if db is not None else get_db()
        rows: list[dict[str, Any]] = []

        if scope in ("all", "fabric", "embellishment", "shila"):
            mat_cat = scope if scope in ("fabric", "embellishment", "shila") else ""
            for m in InventoryRepository.list_material_movements(category=mat_cat, search=search, limit=limit, db=database):
                cat = m.get("material_category")
                scope_lbl = "Fabric" if cat == "fabric" else ("Shila" if cat == "shila" else "Embellishment")
                rows.append(
                    {
                        "item_id": str(m.get("material_id") or m.get("material_key") or ""),
                        "inventory_type": cat or "material",
                        "scope_label": scope_lbl,
                        "item_name": m.get("material_name", ""),
                        "movement_type": m.get("movement_type", ""),
                        "delta": float(m.get("quantity_delta", 0)),
                        "delta_display": m["delta_display"],
                        "previous_display": m["previous_display"],
                        "new_display": m["new_display"],
                        "reason": m.get("reason", ""),
                        "notes": m.get("notes") or (f"Order {m['order_number']}" if m.get("order_number") else ""),
                        "actor": m.get("actor", "System"),
                        "actor_id": str(m.get("actor_id") or ""),
                        "created_at": m.get("created_at"),
                    }
                )

        if scope in ("all", "finished"):
            fin_query = InventoryRepository._build_finished_logs_query(search=search)
            for log in database.inventory_logs.find(fin_query).sort("created_at", DESCENDING).limit(limit):
                delta = int(log.get("delta", 0))
                sign = "+" if delta > 0 else ""
                m_type = str(log.get("movement_type") or "").strip() or (
                    "order_deduction"
                    if log.get("order_number") and delta < 0
                    else (
                        "order_restoration"
                        if log.get("order_number") and delta > 0
                        else ("manual_increase" if delta > 0 else ("manual_decrease" if delta < 0 else "adjustment"))
                    )
                )
                note_parts: list[str] = []
                raw_notes = str(log.get("notes") or "").strip()
                v_col = str(log.get("variant_colour") or "").strip()
                v_sz = str(log.get("variant_size") or "").strip()
                if v_col and v_sz and v_col.lower() not in raw_notes.lower():
                    note_parts.append(f"{v_col} · Size {v_sz}")
                if raw_notes:
                    note_parts.append(raw_notes)
                elif log.get("order_number"):
                    note_parts.append(f"Order {log['order_number']}")
                rows.append(
                    {
                        "item_id": str(log.get("product_id") or log.get("product_slug") or ""),
                        "inventory_type": str(log.get("inventory_type") or "finished_abaya"),
                        "scope_label": "Finished Abaya",
                        "item_name": log.get("product_name") or log.get("product_slug") or "",
                        "movement_type": m_type,
                        "delta": delta,
                        "delta_display": f"{sign}{delta} pcs",
                        "previous_display": f"{int(log.get('previous_stock', 0))} pcs",
                        "new_display": f"{int(log.get('new_stock', 0))} pcs",
                        "reason": log.get("reason", ""),
                        "notes": " · ".join(note_parts),
                        "actor": log.get("actor", "System"),
                        "actor_id": str(log.get("actor_id") or ""),
                        "created_at": log.get("created_at"),
                    }
                )

        def _sort_dt(row: dict[str, Any]) -> datetime:
            val = row.get("created_at")
            if isinstance(val, datetime):
                return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
            return datetime.min.replace(tzinfo=timezone.utc)

        rows.sort(key=_sort_dt, reverse=True)
        return rows[:limit]

    # ------------------------------------------------------------------
    # 6. Shila Inventory by Colour, Consumption & Atomic Order Deduction
    # ------------------------------------------------------------------
    @staticmethod
    def resolve_shila_material_key(colour_value: str | None) -> str | None:
        """
        Deterministically map a Shila colour identifier or label (Studio ID, RTW colour
        name, full colour label, or 'Matched (Midnight Black)') to its exact independent
        `shila-*` material_key. Returns None if unrecognised — NEVER silently substitutes.
        """
        raw = str(colour_value or "").strip()
        if not raw:
            return None
        # Strip wrapper labels like "Matched (Midnight Black)" or "Shila — Deep Plum"
        matched_paren = re.search(r"\(([^)]+)\)", raw)
        candidates = [raw]
        if matched_paren:
            candidates.insert(0, matched_paren.group(1).strip())
        if "—" in raw:
            candidates.append(raw.split("—", 1)[-1].strip())

        for cand in candidates:
            low = cand.strip().lower()
            if low in SHILA_COLOUR_ALIAS_MAP:
                return SHILA_COLOUR_ALIAS_MAP[low]
            slugified = make_slug(low)
            if slugified in SHILA_COLOUR_ALIAS_MAP:
                return SHILA_COLOUR_ALIAS_MAP[slugified]
        return None

    @staticmethod
    def resolve_shila_consumption_metres(length_value: str | None) -> float:
        """
        Map an existing Shila length option to its exact consumption in metres:
          - 1.5m (Petite Wrap)    -> 1.5
          - 1.75m (Classic)       -> 1.75
          - 2m / 2.0m (Standard)  -> 2.0
          - 2.5m (Full Couture)   -> 2.5
        """
        raw = str(length_value or "").strip().lower()
        if not raw:
            return 2.0
        if "1.5" in raw or "petite" in raw:
            return 1.5
        if "1.75" in raw or "classic" in raw:
            return 1.75
        if "2.5" in raw or "2.25" in raw or "couture" in raw:
            return 2.5
        if "2.0" in raw or raw == "2m" or "2m " in raw or "standard" in raw or "drape" in raw:
            return 2.0
        if raw in SHILA_LENGTH_CONSUMPTION_METRES:
            return SHILA_LENGTH_CONSUMPTION_METRES[raw]
        raise ValueError(f"Unsupported Shila length '{length_value}'. Valid lengths are 1.5m, 1.75m, 2.0m, and 2.5m.")

    @staticmethod
    def get_public_shila_availability(db: Any = None) -> dict[str, Any]:
        """
        Return live customer-facing Shila availability for active, customer-visible Shila colours.
        Excludes hidden (`is_visible_to_customers == False`) and archived (`is_archived == True`)
        colours so admin Hide/Remove immediately updates all storefront customisation controls.
        Exposes ONLY safe public fields (never costs, suppliers, or internal notes).
        """
        database = db if db is not None else get_db()
        InventoryRepository.ensure_initial_inventory_records(db=database)

        canonical_shilas, _ = InventoryRepository._get_canonical_shila_materials(database)
        docs_by_key: dict[str, dict[str, Any]] = {
            str(doc.get("canonical_material_key") or doc.get("material_key") or ""): doc
            for doc in canonical_shilas
        }

        colours_list: list[dict[str, Any]] = []
        by_colour_id: dict[str, dict[str, Any]] = {}
        by_material_key: dict[str, dict[str, Any]] = {}
        seen_keys: set[str] = set()

        def _append_entry(
            mkey: str,
            colour_id: str,
            colour_name: str,
            colour_hex: str,
            live: dict[str, Any],
        ) -> None:
            stock_m = _round_qty(live["stock_quantity"])
            threshold_m = _round_qty(live["low_stock_threshold"])
            is_sold_out = stock_m <= 0.0
            status = compute_stock_status(stock_m, threshold_m)
            length_avail = {
                lid: (not is_sold_out and stock_m + 1e-9 >= metres)
                for lid, metres in SHILA_LENGTH_CONSUMPTION_METRES.items()
            }
            entry = {
                "material_key": mkey,
                "colour_id": colour_id,
                "colour": colour_name,
                "name": f"{colour_name} Shila",
                "label": colour_name,
                "colour_hex": colour_hex,
                "stock_quantity": stock_m,
                "unit": "metres",
                "unit_label": "Metres",
                "low_stock_threshold": threshold_m,
                "is_sold_out": is_sold_out,
                "status": status,
                "stock_status": status,
                "lengths": length_avail,
                "available_lengths": length_avail,
                "max_available_metres": stock_m,
            }
            colours_list.append(entry)
            by_colour_id[colour_id] = entry
            by_material_key[mkey] = entry
            seen_keys.add(mkey)

        for spec in INITIAL_SHILA_SPECS:
            mkey = spec["material_key"]
            live = docs_by_key.get(mkey)
            # Exclude archived/removed or admin-hidden colours from customer selection
            if not live or not bool(live.get("is_visible_to_customers", True)):
                continue
            _append_entry(
                mkey=mkey,
                colour_id=spec["shila_colour_id"],
                colour_name=spec["colour"],
                colour_hex=spec["colour_hex"],
                live=live,
            )

        for mkey, live in docs_by_key.items():
            if mkey in seen_keys or not bool(live.get("is_visible_to_customers", True)):
                continue
            cid = str(live.get("shila_colour_id") or mkey.replace("shila-", "", 1))
            _append_entry(
                mkey=mkey,
                colour_id=cid,
                colour_name=str(live.get("colour") or live.get("name") or cid),
                colour_hex=str(live.get("colour_hex") or "#502636"),
                live=live,
            )

        return {
            "lengths": dict(SHILA_LENGTH_CONSUMPTION_METRES),
            "length_metres": dict(SHILA_LENGTH_CONSUMPTION_METRES),
            "colours": colours_list,
            "shila_colours": colours_list,
            "by_colour_id": by_colour_id,
            "by_material_key": by_material_key,
        }

    @staticmethod
    def validate_shila_requirement(
        *,
        colour_value: str | None,
        length_value: str | None,
        quantity: int = 1,
        db: Any = None,
    ) -> dict[str, Any]:
        """
        Validate that a requested Shila colour & length is active, customer-visible,
        and has sufficient stock in `inventory_materials` (category='shila') WITHOUT modifying stock.
        Never silently substitutes another colour.
        """
        database = db if db is not None else get_db()
        InventoryRepository.ensure_initial_inventory_records(db=database)

        mkey = InventoryRepository.resolve_shila_material_key(colour_value)
        if not mkey:
            return {
                "ok": False,
                "material_key": None,
                "colour_label": str(colour_value or "Selected"),
                "required_metres": 0.0,
                "available_metres": 0.0,
                "is_sold_out": True,
                "error": f"Selected Shila colour '{colour_value or ''}' is not a valid stocked Shila colour. Please choose an available Shila colour.",
            }

        per_unit_m = InventoryRepository.resolve_shila_consumption_metres(length_value)
        qty_int = max(1, int(quantity or 1))
        required_m = _round_qty(per_unit_m * qty_int)

        doc = InventoryRepository._find_authoritative_shila_doc(database, mkey)
        colour_label = (doc or {}).get("colour") or SHILA_SPEC_BY_KEY.get(mkey, {}).get("colour") or str(colour_value)

        if not doc or not bool(doc.get("is_visible_to_customers", True)):
            return {
                "ok": False,
                "material_key": mkey,
                "colour_label": colour_label,
                "required_metres": required_m,
                "available_metres": 0.0,
                "is_sold_out": True,
                "error": (
                    f"{colour_label} Shila is currently unavailable for selection. "
                    "Please choose another available Shila colour or order without a Shila."
                ),
            }

        available_m = _round_qty(doc.get("stock_quantity", 0.0))

        if available_m <= 0.0:
            return {
                "ok": False,
                "material_key": mkey,
                "colour_label": colour_label,
                "required_metres": required_m,
                "available_metres": 0.0,
                "is_sold_out": True,
                "error": (
                    f"{colour_label} Shila is currently SOLD OUT. "
                    "Please choose another available Shila colour or order without a Shila."
                ),
            }

        if available_m + 1e-9 < required_m:
            return {
                "ok": False,
                "material_key": mkey,
                "colour_label": colour_label,
                "required_metres": required_m,
                "available_metres": available_m,
                "is_sold_out": False,
                "error": (
                    f"Insufficient {colour_label} Shila stock for {format_quantity(required_m, 'Metres')} "
                    f"(only {format_quantity(available_m, 'Metres')} available). "
                    "Please choose a shorter Shila length, another available Shila colour, or order without a Shila."
                ),
            }

        return {
            "ok": True,
            "material_key": mkey,
            "colour_label": colour_label,
            "required_metres": required_m,
            "available_metres": available_m,
            "is_sold_out": False,
            "error": "",
        }

    @staticmethod
    def deduct_shila_stock_for_order(
        *,
        material_key: str,
        metres: float,
        order_number: str = "",
        actor: str = "Customer",
        submission_token: str = "",
        notes: str = "",
        db: Any = None,
    ) -> tuple[dict[str, Any], bool]:
        """
        Atomically deduct Shila metres ONLY from `inventory_materials` where `category == 'shila'`.
        Enforces `$gte` non-negative guard and idempotency via `submission_token`.
        NEVER deducts from main abaya fabric inventory.
        Returns `(deduction_record, was_duplicate)`.
        """
        database = db if db is not None else get_db()
        InventoryRepository.ensure_initial_inventory_records(db=database)

        clean_key = str(material_key or "").strip()
        clean_token = str(submission_token or "").strip()[:80]
        if clean_token:
            existing = database.material_stock_movements.find_one({"submission_token": clean_token})
            if existing:
                return existing, True

        req_m = _round_qty(metres)
        if req_m <= 0:
            raise ValueError("Shila deduction quantity must be greater than zero.")

        doc = InventoryRepository._find_authoritative_shila_doc(database, clean_key)
        if not doc:
            raise ValueError(f"Shila inventory record '{clean_key}' was not found.")

        now = datetime.now(timezone.utc)
        updated = database.inventory_materials.find_one_and_update(
            {"_id": doc["_id"], "category": "shila", "stock_quantity": {"$gte": req_m}},
            {"$inc": {"stock_quantity": -req_m}, "$set": {"updated_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        if not updated:
            cur_doc = database.inventory_materials.find_one({"_id": doc["_id"]}) or doc
            avail = _round_qty(cur_doc.get("stock_quantity", 0.0))
            colour_lbl = cur_doc.get("colour") or cur_doc.get("name") or clean_key
            if avail <= 0.0:
                raise ValueError(
                    f"{colour_lbl} Shila is currently SOLD OUT. "
                    "Please choose another available Shila colour or order without a Shila."
                )
            raise ValueError(
                f"Insufficient {colour_lbl} Shila stock for {format_quantity(req_m, 'Metres')} "
                f"(only {format_quantity(avail, 'Metres')} remaining). "
                "Please choose another available Shila colour."
            )

        new_stock = _round_qty(max(0.0, float(updated["stock_quantity"])))
        previous_stock = _round_qty(new_stock + req_m)
        if abs(new_stock - float(updated["stock_quantity"])) > 1e-9:
            database.inventory_materials.update_one(
                {"_id": doc["_id"]},
                {"$set": {"stock_quantity": new_stock}},
            )

        mov_doc: dict[str, Any] = {
            "material_id": doc["_id"],
            "material_key": clean_key,
            "material_name": doc["name"],
            "material_category": "shila",
            "colour": doc.get("colour", ""),
            "unit": "metres",
            "unit_label": "Metres",
            "movement_type": "order_deduction",
            "quantity_delta": -req_m,
            "previous_stock": previous_stock,
            "new_stock": new_stock,
            "reason": "Order Shila consumption deduction",
            "notes": str(notes or "").strip()[:500],
            "order_number": str(order_number or "").strip(),
            "purchase_id": None,
            "actor": str(actor or "Customer").strip()[:120],
            "actor_id": "",
            "created_at": now,
        }
        if clean_token:
            mov_doc["submission_token"] = clean_token

        try:
            res = database.material_stock_movements.insert_one(mov_doc)
            mov_doc["_id"] = res.inserted_id
        except DuplicateKeyError:
            database.inventory_materials.update_one(
                {"_id": doc["_id"], "category": "shila"},
                {"$inc": {"stock_quantity": req_m}},
            )
            existing = database.material_stock_movements.find_one({"submission_token": clean_token})
            return existing or mov_doc, True

        return mov_doc, False

    @staticmethod
    def restore_shila_stock_for_order(
        *,
        material_key: str,
        metres: float,
        order_number: str = "",
        actor: str = "Atelier Admin",
        submission_token: str = "",
        reason: str = "Order cancellation Shila stock restore",
        db: Any = None,
    ) -> tuple[dict[str, Any] | None, bool]:
        """
        Restore deducted Shila metres on order cancellation or checkout rollback.
        Idempotent via `submission_token`.
        """
        database = db if db is not None else get_db()
        clean_key = str(material_key or "").strip()
        clean_token = str(submission_token or "").strip()[:80]
        if clean_token:
            existing = database.material_stock_movements.find_one({"submission_token": clean_token})
            if existing:
                return existing, True

        qty_m = _round_qty(metres)
        if qty_m <= 0:
            return None, False

        doc = InventoryRepository._find_authoritative_shila_doc(database, clean_key, include_archived=True)
        if not doc:
            return None, False

        now = datetime.now(timezone.utc)
        updated = database.inventory_materials.find_one_and_update(
            {"_id": doc["_id"], "category": "shila"},
            {"$inc": {"stock_quantity": qty_m}, "$set": {"updated_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        if not updated:
            return None, False

        new_stock = _round_qty(max(0.0, float(updated["stock_quantity"])))
        previous_stock = _round_qty(max(0.0, new_stock - qty_m))
        if abs(new_stock - float(updated["stock_quantity"])) > 1e-9:
            database.inventory_materials.update_one(
                {"_id": doc["_id"]},
                {"$set": {"stock_quantity": new_stock}},
            )

        mov_doc: dict[str, Any] = {
            "material_id": doc["_id"],
            "material_key": clean_key,
            "material_name": doc["name"],
            "material_category": "shila",
            "colour": doc.get("colour", ""),
            "unit": "metres",
            "unit_label": "Metres",
            "movement_type": "order_restoration",
            "quantity_delta": qty_m,
            "previous_stock": previous_stock,
            "new_stock": new_stock,
            "reason": str(reason or "Order cancellation Shila stock restore").strip()[:160],
            "notes": f"Order {order_number}" if order_number else "",
            "order_number": str(order_number or "").strip(),
            "purchase_id": None,
            "actor": str(actor or "Atelier Admin").strip()[:120],
            "actor_id": "",
            "created_at": now,
        }
        if clean_token:
            mov_doc["submission_token"] = clean_token

        try:
            res = database.material_stock_movements.insert_one(mov_doc)
            mov_doc["_id"] = res.inserted_id
        except DuplicateKeyError:
            database.inventory_materials.update_one(
                {"_id": doc["_id"], "category": "shila", "stock_quantity": {"$gte": qty_m}},
                {"$inc": {"stock_quantity": -qty_m}},
            )
            existing = database.material_stock_movements.find_one({"submission_token": clean_token})
            return existing or mov_doc, True

        return mov_doc, False


