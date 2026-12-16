"""Authoritative Django-native Custom Tailoring catalog & server-side pricing engine.

Uses the verified real cut photography in `/static/images/rtw/cuts/` and the 10
canonical Shila images in `/static/images/studio_shila/`. All prices are computed
exclusively on the server so client-submitted totals are never trusted.
"""

from __future__ import annotations

from typing import Any

from apps.core.inventory_repository import (
    SHILA_SPEC_BY_KEY,
    InventoryRepository,
)


def _resolve_shila_colour_id(raw: str | None) -> str:
    mat_key = InventoryRepository.resolve_shila_material_key(raw)
    if mat_key and mat_key in SHILA_SPEC_BY_KEY:
        return str(SHILA_SPEC_BY_KEY[mat_key]["shila_colour_id"])
    return "midnight-black"

BASE_BESPOKE_PRICE_BHD = 36.0

STUDIO_CUTS: tuple[dict[str, Any], ...] = (
    {
        "id": "a-line",
        "label": "A-Line Silhouette",
        "subtitle": "Graceful flared drape tailored for effortless movement",
        "price_bhd": 0.0,
        "preview_colour": "burgundy",
    },
    {
        "id": "bisht",
        "label": "Royal Bisht Cut",
        "subtitle": "Regal flowing silhouette with generous drape and presence",
        "price_bhd": 6.0,
        "preview_colour": "grey",
    },
    {
        "id": "blazer",
        "label": "Structured Blazer Cut",
        "subtitle": "Tailored lapel silhouette blending modern poise with modesty",
        "price_bhd": 8.0,
        "preview_colour": "pink",
    },
)

STUDIO_FABRICS: tuple[dict[str, Any], ...] = (
    {
        "id": "crepe",
        "label": "Japanese Crepe",
        "subtitle": "Matte, breathable, wrinkle-resistant everyday drape",
        "price_bhd": 0.0,
        "swatch_gradient": "linear-gradient(135deg, #4b3940 0%, #2e2227 100%)",
    },
    {
        "id": "nida",
        "label": "Korean Nida",
        "subtitle": "Silky-smooth fluid fall with subtle luxury sheen",
        "price_bhd": 4.0,
        "swatch_gradient": "linear-gradient(135deg, #3c2630 0%, #1f1419 100%)",
    },
    {
        "id": "linen",
        "label": "Breezy Linen",
        "subtitle": "Airy natural weave ideal for Gulf warm seasons",
        "price_bhd": 5.0,
        "swatch_gradient": "linear-gradient(135deg, #d7c7b5 0%, #b7a38e 100%)",
    },
    {
        "id": "chiffon",
        "label": "Silk Chiffon",
        "subtitle": "Featherlight layered elegance for occasions",
        "price_bhd": 6.0,
        "swatch_gradient": "linear-gradient(135deg, #e7d7dc 0%, #cbb4bc 100%)",
    },
    {
        "id": "jacquard",
        "label": "Atelier Jacquard",
        "subtitle": "Woven tonal texture crafted for formal gatherings",
        "price_bhd": 10.0,
        "swatch_gradient": "linear-gradient(135deg, #684251 0%, #3d212d 100%)",
    },
    {
        "id": "velvet",
        "label": "Winter Velvet",
        "subtitle": "Plush luminous pile for cool evenings and celebrations",
        "price_bhd": 12.0,
        "swatch_gradient": "linear-gradient(135deg, #5e2436 0%, #2c0f18 100%)",
    },
)

STUDIO_COLOURS: tuple[dict[str, Any], ...] = (
    {"id": "burgundy", "label": "Burgundy Wine", "hex": "#6B2235", "photo_colour": "burgundy"},
    {"id": "grey", "label": "Dove Grey", "hex": "#8C898A", "photo_colour": "grey"},
    {"id": "pink", "label": "Dusty Rose", "hex": "#D9B2BE", "photo_colour": "pink"},
    {"id": "white", "label": "Ivory Cream", "hex": "#F5F1EA", "photo_colour": "white"},
    {"id": "black", "label": "Midnight Black", "hex": "#1E1C1E", "photo_colour": "grey"},
    {"id": "plum", "label": "Deep Plum", "hex": "#502636", "photo_colour": "burgundy"},
    {"id": "beige", "label": "Sand Beige", "hex": "#D6C5B0", "photo_colour": "white"},
    {"id": "brown", "label": "Espresso Brown", "hex": "#5B4236", "photo_colour": "burgundy"},
    {"id": "navy", "label": "Slate Navy", "hex": "#283650", "photo_colour": "grey"},
    {"id": "olive", "label": "Olive Sage", "hex": "#687058", "photo_colour": "grey"},
)

STUDIO_SLEEVES: tuple[dict[str, Any], ...] = (
    {"id": "regular", "label": "Classic Tailored Sleeve", "price_bhd": 0.0},
    {"id": "wide", "label": "Flowing Wide Sleeve", "price_bhd": 2.0},
    {"id": "cuffed", "label": "Structured Cuffed Sleeve", "price_bhd": 3.0},
    {"id": "bell", "label": "Graceful Bell Sleeve", "price_bhd": 3.0},
)

STUDIO_CUFFS: tuple[dict[str, Any], ...] = (
    {"id": "plain", "label": "Clean Hemmed Cuff", "price_bhd": 0.0},
    {"id": "piped", "label": "Tonal Satin Piping", "price_bhd": 2.0},
    {"id": "buttoned", "label": "Covered Atelier Buttons", "price_bhd": 3.0},
    {"id": "pearl-trimmed", "label": "Hand-Sewn Pearl Trim", "price_bhd": 5.0},
)

STUDIO_BUTTONS: tuple[dict[str, Any], ...] = (
    {"id": "none", "label": "No Buttons (Open Front)", "price_bhd": 0.0},
    {"id": "one", "label": "One Hidden Clasp", "price_bhd": 0.0},
    {"id": "full", "label": "Full Snap Buttons", "price_bhd": 2.0},
)

STUDIO_PLACEMENT_ZONES: tuple[str, ...] = (
    "Cuffs Only",
    "Hemline",
    "Front Opening",
)

STUDIO_DETAILS: tuple[dict[str, Any], ...] = (
    {
        "id": "delicate-lace",
        "label": "French Chantilly Lace",
        "description": "Fine tonal lace edging applied by hand.",
        "price_bhd": 6.0,
        "placements": ["Cuffs Only", "Hemline", "Front Opening"],
    },
    {
        "id": "pearl-beading",
        "label": "Hand-Sewn Pearl Trim",
        "description": "Lustrous freshwater-style pearls stitched delicately.",
        "price_bhd": 8.0,
        "placements": ["Cuffs Only", "Front Opening"],
    },
    {
        "id": "tonal-embroidery",
        "label": "Tonal Botanical Embroidery",
        "description": "Thread-matched motif inspired by Bahraini flora.",
        "price_bhd": 9.0,
        "placements": ["Cuffs Only", "Hemline", "Front Opening"],
    },
    {
        "id": "crystal-trim",
        "label": "Subtle Crystal Edging",
        "description": "Refined shimmer suited for wedding and Eid occasions.",
        "price_bhd": 10.0,
        "placements": ["Cuffs Only", "Front Opening"],
    },
    {
        "id": "satin-piping",
        "label": "Signature Satin Piping",
        "description": "Crisp tailored piping along the edges for structure.",
        "price_bhd": 4.0,
        "placements": ["Cuffs Only", "Hemline", "Front Opening"],
    },
)

STUDIO_SHILA_OPTIONS: tuple[dict[str, Any], ...] = (
    {"id": "none", "label": "No Shila", "metres": 0.0, "price_bhd": 0.0},
    {"id": "1.5m", "label": "Standard Shila (1.5m)", "metres": 1.5, "price_bhd": 2.0},
    {"id": "1.75m", "label": "Medium Shila (1.75m)", "metres": 1.75, "price_bhd": 2.0},
    {"id": "2.0m", "label": "Full Drape Shila (2.0m)", "metres": 2.0, "price_bhd": 3.0},
    {"id": "2.5m", "label": "Extra-Long Shila (2.5m)", "metres": 2.5, "price_bhd": 4.0},
)

GULF_SIZE_MEASUREMENTS_CM: dict[str, dict[str, float]] = {
    "50": {"length": 127.0, "bust": 96.0, "hips": 104.0, "shoulder": 38.0, "sleeve": 58.0},
    "52": {"length": 132.0, "bust": 102.0, "hips": 110.0, "shoulder": 39.5, "sleeve": 59.5},
    "54": {"length": 137.0, "bust": 108.0, "hips": 116.0, "shoulder": 41.0, "sleeve": 61.0},
    "56": {"length": 142.0, "bust": 114.0, "hips": 122.0, "shoulder": 42.5, "sleeve": 62.5},
    "58": {"length": 147.0, "bust": 120.0, "hips": 128.0, "shoulder": 44.0, "sleeve": 64.0},
    "60": {"length": 152.0, "bust": 126.0, "hips": 134.0, "shoulder": 45.5, "sleeve": 65.5},
}

_CUT_MAP = {c["id"]: c for c in STUDIO_CUTS}
_FABRIC_MAP = {f["id"]: f for f in STUDIO_FABRICS}
_COLOUR_MAP = {c["id"]: c for c in STUDIO_COLOURS}
_SLEEVE_MAP = {s["id"]: s for s in STUDIO_SLEEVES}
_CUFF_MAP = {c["id"]: c for c in STUDIO_CUFFS}
_BUTTON_MAP = {b["id"]: b for b in STUDIO_BUTTONS}
_DETAIL_MAP = {d["id"]: d for d in STUDIO_DETAILS}
_SHILA_MAP = {s["id"]: s for s in STUDIO_SHILA_OPTIONS}


def cut_angle_images(cut_id: str, colour_id: str) -> dict[str, str]:
    """Return verified static paths for front/side/back cut preview images."""
    cut = _CUT_MAP.get(cut_id, STUDIO_CUTS[0])
    colour = _COLOUR_MAP.get(colour_id, STUDIO_COLOURS[0])
    photo_colour = colour.get("photo_colour") or cut.get("preview_colour") or "burgundy"
    cid = cut["id"]
    return {
        "front": f"/static/images/rtw/cuts/{cid}_{photo_colour}_front.jpg",
        "side": f"/static/images/rtw/cuts/{cid}_{photo_colour}_side.jpg",
        "back": f"/static/images/rtw/cuts/{cid}_{photo_colour}_back.jpg",
    }


def _round_bhd(value: float) -> float:
    return round(float(value), 3)


def _clamp_measurement(raw: Any, default_val: float, min_val: float, max_val: float) -> float:
    try:
        parsed = float(raw)
    except (TypeError, ValueError):
        return default_val
    if parsed < min_val or parsed > max_val:
        return default_val
    return round(parsed, 1)


def get_studio_catalog_context() -> dict[str, Any]:
    """Return full serializable catalog metadata for the Custom Tailoring Studio."""
    cuts_enriched = []
    for c in STUDIO_CUTS:
        imgs = cut_angle_images(c["id"], c["preview_colour"])
        cuts_enriched.append({**c, "previewImage": imgs["front"], "angleImages": imgs})

    colours_enriched = []
    for col in STUDIO_COLOURS:
        per_cut = {cut["id"]: cut_angle_images(cut["id"], col["id"]) for cut in STUDIO_CUTS}
        colours_enriched.append({**col, "cutImages": per_cut})

    return {
        "basePriceBhd": BASE_BESPOKE_PRICE_BHD,
        "cuts": cuts_enriched,
        "fabrics": list(STUDIO_FABRICS),
        "colours": colours_enriched,
        "sleeves": list(STUDIO_SLEEVES),
        "cuffs": list(STUDIO_CUFFS),
        "buttons": list(STUDIO_BUTTONS),
        "details": list(STUDIO_DETAILS),
        "placementZones": list(STUDIO_PLACEMENT_ZONES),
        "shilaOptions": list(STUDIO_SHILA_OPTIONS),
        "gulfSizes": list(GULF_SIZE_MEASUREMENTS_CM.keys()),
        "gulfMeasurementsCm": GULF_SIZE_MEASUREMENTS_CM,
    }


def compute_authoritative_studio_spec(raw_payload: dict[str, Any]) -> dict[str, Any]:
    """Validate customer custom-tailoring selections and compute authoritative BHD totals."""
    payload = raw_payload if isinstance(raw_payload, dict) else {}

    def _pick_id(key: str, default: str) -> str:
        val = payload.get(key)
        if isinstance(val, dict):
            val = val.get("id")
        token = str(val or default).strip().lower()
        return token or default

    cut = _CUT_MAP.get(_pick_id("cut", "a-line"), STUDIO_CUTS[0])
    fabric = _FABRIC_MAP.get(_pick_id("fabric", "crepe"), STUDIO_FABRICS[0])
    colour = _COLOUR_MAP.get(_pick_id("colour", "burgundy"), STUDIO_COLOURS[0])
    sleeve = _SLEEVE_MAP.get(_pick_id("sleeve", "regular"), STUDIO_SLEEVES[0])
    cuff = _CUFF_MAP.get(_pick_id("cuff", "plain"), STUDIO_CUFFS[0])
    button = _BUTTON_MAP.get(_pick_id("buttons", "none"), STUDIO_BUTTONS[0])

    # Shila selection
    shila_raw = payload.get("shila") if isinstance(payload.get("shila"), dict) else {}
    shila_id = str(shila_raw.get("id") or payload.get("shila_size") or "none").strip().lower()
    if shila_id not in _SHILA_MAP:
        shila_id = "none"
    shila_opt = _SHILA_MAP[shila_id]
    shila_included = shila_opt["id"] != "none"
    shila_colour_raw = str(
        shila_raw.get("colourId")
        or shila_raw.get("colour_id")
        or payload.get("shila_colour")
        or "match"
    ).strip().lower()
    if shila_included:
        resolved_shila_colour_id = (
            _resolve_shila_colour_id(colour["label"])
            if shila_colour_raw in ("", "match", "matching")
            else _resolve_shila_colour_id(shila_colour_raw)
        )
    else:
        resolved_shila_colour_id = ""

    # Decorations / finishing details (allow up to 3 distinct details)
    raw_decorations = payload.get("decorations")
    if not isinstance(raw_decorations, list):
        # Support form-encoded single detail_id + detail_zone as well
        detail_id = str(payload.get("detail_id") or "").strip().lower()
        detail_zone = str(payload.get("detail_zone") or "Cuffs Only").strip()
        raw_decorations = [{"id": detail_id, "zone": detail_zone}] if detail_id else []

    decorations: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for entry in raw_decorations[:3]:
        if not isinstance(entry, dict):
            continue
        did = str(entry.get("id") or "").strip().lower()
        detail_def = _DETAIL_MAP.get(did)
        if not detail_def:
            continue
        zone = str(entry.get("zone") or detail_def["placements"][0]).strip()
        if zone not in STUDIO_PLACEMENT_ZONES:
            zone = detail_def["placements"][0]
        if (did, zone) in seen_pairs:
            continue
        seen_pairs.add((did, zone))
        decorations.append(
            {
                "id": detail_def["id"],
                "label": detail_def["label"],
                "zone": zone,
                "priceBhd": _round_bhd(detail_def["price_bhd"]),
            }
        )

    # Sizing & measurements
    sizing_raw = payload.get("sizing") if isinstance(payload.get("sizing"), dict) else {}
    mode = str(sizing_raw.get("mode") or payload.get("sizing_mode") or "standard").strip().lower()
    if mode not in ("standard", "custom"):
        mode = "standard"
    gulf_size = str(sizing_raw.get("gulfSize") or payload.get("gulf_size") or "54").strip()
    if gulf_size not in GULF_SIZE_MEASUREMENTS_CM:
        gulf_size = "54"
    unit = str(sizing_raw.get("unit") or payload.get("measurement_unit") or "cm").strip().lower()
    if unit not in ("cm", "in"):
        unit = "cm"

    base_cm = GULF_SIZE_MEASUREMENTS_CM[gulf_size]
    scale = 1.0 if unit == "cm" else (1.0 / 2.54)
    default_meas = {k: round(v * scale, 1) for k, v in base_cm.items()}
    meas_raw = sizing_raw.get("measurements") if isinstance(sizing_raw.get("measurements"), dict) else {}

    if mode == "custom":
        lo_len, hi_len = (100.0, 180.0) if unit == "cm" else (39.0, 72.0)
        lo_body, hi_body = (65.0, 175.0) if unit == "cm" else (25.0, 70.0)
        lo_sh, hi_sh = (30.0, 62.0) if unit == "cm" else (12.0, 25.0)
        lo_sl, hi_sl = (45.0, 82.0) if unit == "cm" else (18.0, 33.0)
        measurements = {
            "length": _clamp_measurement(meas_raw.get("length") or payload.get("m_length"), default_meas["length"], lo_len, hi_len),
            "bust": _clamp_measurement(meas_raw.get("bust") or payload.get("m_bust"), default_meas["bust"], lo_body, hi_body),
            "hips": _clamp_measurement(meas_raw.get("hips") or payload.get("m_hips"), default_meas["hips"], lo_body, hi_body),
            "shoulder": _clamp_measurement(meas_raw.get("shoulder") or payload.get("m_shoulder"), default_meas["shoulder"], lo_sh, hi_sh),
            "sleeve": _clamp_measurement(meas_raw.get("sleeve") or payload.get("m_sleeve"), default_meas["sleeve"], lo_sl, hi_sl),
        }
    else:
        measurements = default_meas

    notes = str(payload.get("atelierNotes") or payload.get("notes") or "").strip()[:300]
    design_name = str(payload.get("designName") or payload.get("design_name") or "").strip()[:80]
    if not design_name:
        design_name = f"Custom {cut['label'].replace(' Silhouette', '').replace(' Cut', '')} Abaya"

    # Authoritative server-side BHD pricing
    decorations_bhd = sum(d["priceBhd"] for d in decorations)
    total_bhd = _round_bhd(
        BASE_BESPOKE_PRICE_BHD
        + cut["price_bhd"]
        + fabric["price_bhd"]
        + sleeve["price_bhd"]
        + cuff["price_bhd"]
        + button["price_bhd"]
        + decorations_bhd
        + shila_opt["price_bhd"]
    )

    angles = cut_angle_images(cut["id"], colour["id"])
    shila_label = shila_opt["label"]
    if shila_included and resolved_shila_colour_id:
        pretty_shila_colour = resolved_shila_colour_id.replace("-", " ").title()
        shila_label = f"{shila_opt['label']} — {pretty_shila_colour}"

    return {
        "studioVersion": 2,
        "designName": design_name,
        "cut": {"id": cut["id"], "label": cut["label"], "priceBhd": _round_bhd(cut["price_bhd"])},
        "fabric": {"id": fabric["id"], "label": fabric["label"], "priceBhd": _round_bhd(fabric["price_bhd"])},
        "colour": {
            "id": colour["id"],
            "label": colour["label"],
            "hex": colour["hex"],
            "photoColour": colour["photo_colour"],
        },
        "sleeve": {"id": sleeve["id"], "label": sleeve["label"], "priceBhd": _round_bhd(sleeve["price_bhd"])},
        "cuff": {"id": cuff["id"], "label": cuff["label"], "priceBhd": _round_bhd(cuff["price_bhd"])},
        "buttons": {"id": button["id"], "label": button["label"], "priceBhd": _round_bhd(button["price_bhd"])},
        "shila": {
            "id": shila_opt["id"],
            "label": shila_label,
            "included": shila_included,
            "metres": (
                float(InventoryRepository.resolve_shila_consumption_metres(shila_opt["id"]))
                if shila_included
                else 0.0
            ),
            "colourId": resolved_shila_colour_id,
            "colourChoice": shila_colour_raw if shila_included else "none",
            "priceBhd": _round_bhd(shila_opt["price_bhd"]),
        },
        "decorations": decorations,
        "sizing": {
            "mode": mode,
            "gulfSize": gulf_size,
            "unit": unit,
            "measurements": measurements,
        },
        "atelierNotes": notes,
        "previewImage": angles["front"],
        "angleImages": angles,
        "pricing": {
            "baseBhd": _round_bhd(BASE_BESPOKE_PRICE_BHD),
            "cutBhd": _round_bhd(cut["price_bhd"]),
            "fabricBhd": _round_bhd(fabric["price_bhd"]),
            "sleeveBhd": _round_bhd(sleeve["price_bhd"]),
            "cuffBhd": _round_bhd(cuff["price_bhd"]),
            "buttonsBhd": _round_bhd(button["price_bhd"]),
            "decorationsBhd": _round_bhd(decorations_bhd),
            "shilaBhd": _round_bhd(shila_opt["price_bhd"]),
            "totalBhd": total_bhd,
        },
    }
