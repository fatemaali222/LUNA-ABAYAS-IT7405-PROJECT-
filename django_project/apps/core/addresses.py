"""
Structured GCC Delivery Address Validation, Formatting, and Deduplication.

Enforces mandatory structured fields:
  - house_number (House / Building Number)
  - road_number  (Road Number)
  - block_number (Block Number)
  - area         (Area)
  - city         (City)
  - country      (Country)

Never injects fabricated defaults such as "Riffa, Bahrain".
"""

from __future__ import annotations

from typing import Any

REQUIRED_ADDRESS_FIELDS: tuple[tuple[str, str], ...] = (
    ("house_number", "House / Building Number"),
    ("road_number", "Road Number"),
    ("block_number", "Block Number"),
    ("area", "Area"),
    ("city", "City"),
    ("country", "Country"),
)

VALID_GCC_COUNTRY_NAMES: dict[str, str] = {
    "bh": "Bahrain",
    "bahrain": "Bahrain",
    "sa": "Saudi Arabia",
    "ksa": "Saudi Arabia",
    "saudi arabia": "Saudi Arabia",
    "ae": "United Arab Emirates",
    "uae": "United Arab Emirates",
    "united arab emirates": "United Arab Emirates",
    "kw": "Kuwait",
    "kuwait": "Kuwait",
    "qa": "Qatar",
    "qatar": "Qatar",
    "om": "Oman",
    "oman": "Oman",
}


def canonicalize_country_name(raw_country: Any) -> str:
    token = " ".join(str(raw_country or "").strip().lower().split())
    if not token:
        return ""
    return VALID_GCC_COUNTRY_NAMES.get(token, str(raw_country).strip()[:80])


def format_structured_address(addr: dict[str, Any]) -> str:
    """Format a structured address dict into a clean single-line delivery string."""
    house = str(addr.get("house_number") or "").strip()
    road = str(addr.get("road_number") or "").strip()
    block = str(addr.get("block_number") or "").strip()
    area = str(addr.get("area") or "").strip()
    city = str(addr.get("city") or "").strip()
    country = canonicalize_country_name(addr.get("country") or "")

    parts: list[str] = []
    if house:
        parts.append(f"House/Bldg {house}")
    if road:
        parts.append(f"Road {road}")
    if block:
        parts.append(f"Block {block}")
    if area:
        parts.append(area)
    if city and city.lower() != area.lower():
        parts.append(city)
    if country:
        parts.append(country)

    if parts:
        return ", ".join(parts)

    # Fallback ONLY for historical legacy saved addresses already stored in MongoDB
    legacy_parts = [
        str(addr.get("street") or "").strip(),
        str(addr.get("area") or "").strip(),
        country,
    ]
    return ", ".join(p for p in legacy_parts if p)


def is_structured_address_complete(addr: dict[str, Any] | None) -> bool:
    """Return True only when all 6 mandatory structured delivery fields are non-empty."""
    if not isinstance(addr, dict):
        return False
    return all(bool(str(addr.get(field) or "").strip()) for field, _ in REQUIRED_ADDRESS_FIELDS)


def validate_structured_address(raw: dict[str, Any]) -> tuple[bool, dict[str, str], dict[str, str]]:
    """
    Validate and normalize structured delivery address fields.
    Returns `(ok, cleaned_dict, errors_by_field)`.
    """
    cleaned: dict[str, str] = {}
    errors: dict[str, str] = {}

    for field, label in REQUIRED_ADDRESS_FIELDS:
        val = " ".join(str(raw.get(field) or "").strip().split())
        if field == "country":
            val = canonicalize_country_name(val)
        if not val:
            errors[field] = f"{label} is required."
        elif len(val) > 120:
            errors[field] = f"{label} is too long."
        else:
            cleaned[field] = val

    if not errors:
        cleaned["formatted_address"] = format_structured_address(cleaned)
    return (len(errors) == 0), cleaned, errors


def address_dedup_key(addr: dict[str, Any]) -> tuple[str, ...]:
    """Build a normalized deduplication signature so checkout never saves duplicate addresses."""
    def _norm(val: Any) -> str:
        return " ".join(str(val or "").strip().lower().split())

    if is_structured_address_complete(addr):
        return (
            "structured",
            _norm(addr.get("house_number")),
            _norm(addr.get("road_number")),
            _norm(addr.get("block_number")),
            _norm(addr.get("area")),
            _norm(addr.get("city")),
            _norm(canonicalize_country_name(addr.get("country"))),
        )
    return (
        "legacy",
        _norm(addr.get("formatted_address") or format_structured_address(addr)),
    )


def enrich_address_for_display(addr: dict[str, Any]) -> dict[str, Any]:
    """Attach `formatted_address` and `is_structured` flags without mutating stored DB records."""
    copy = dict(addr or {})
    copy.setdefault("phone", "")
    copy.setdefault("recipient", "")
    copy["formatted_address"] = str(copy.get("formatted_address") or "").strip() or format_structured_address(copy)
    copy["is_structured"] = is_structured_address_complete(copy)
    return copy
