"""
Centralized Currency Configuration & BHD Exchange Conversion for LUNA ABAYAS.

Authoritative product prices and MongoDB order totals are ALWAYS stored in BHD.
This module provides consistent display conversion, currency-appropriate decimal
formatting, and safe fallback to BHD across Django templates and storefront JS.
"""

from __future__ import annotations

from typing import Any

BASE_CURRENCY = "BHD"

# Centrally maintained BHD -> GCC currency display rates
CURRENCY_CONFIG: dict[str, dict[str, Any]] = {
    "BHD": {
        "code": "BHD",
        "name": "Bahraini Dinar",
        "symbol": "BD",
        "rate": 1.0,
        "decimals": 3,
        "flag": "🇧🇭",
    },
    "SAR": {
        "code": "SAR",
        "name": "Saudi Riyal",
        "symbol": "SR",
        "rate": 9.95,
        "decimals": 2,
        "flag": "🇸🇦",
    },
    "AED": {
        "code": "AED",
        "name": "UAE Dirham",
        "symbol": "DH",
        "rate": 9.74,
        "decimals": 2,
        "flag": "🇦🇪",
    },
    "KWD": {
        "code": "KWD",
        "name": "Kuwaiti Dinar",
        "symbol": "KD",
        "rate": 0.815,
        "decimals": 3,
        "flag": "🇰🇼",
    },
    "QAR": {
        "code": "QAR",
        "name": "Qatari Riyal",
        "symbol": "QR",
        "rate": 9.66,
        "decimals": 2,
        "flag": "🇶🇦",
    },
    "OMR": {
        "code": "OMR",
        "name": "Omani Rial",
        "symbol": "RO",
        "rate": 1.021,
        "decimals": 3,
        "flag": "🇴🇲",
    },
}

SUPPORTED_CURRENCIES: tuple[str, ...] = tuple(CURRENCY_CONFIG.keys())


def resolve_currency_meta(currency_code: str | None) -> dict[str, Any]:
    """Return validated currency metadata, falling back safely to BHD if unavailable."""
    raw = str(currency_code or "").strip().upper()
    cfg = CURRENCY_CONFIG.get(raw)
    if cfg and float(cfg.get("rate", 0)) > 0:
        return {**cfg, "fallback_to_bhd": False}
    return {
        **CURRENCY_CONFIG[BASE_CURRENCY],
        "fallback_to_bhd": bool(raw and raw != BASE_CURRENCY),
    }


def convert_from_bhd(amount_bhd: Any, currency_code: str | None = BASE_CURRENCY) -> tuple[float, dict[str, Any]]:
    """Convert an authoritative BHD amount to the requested display currency."""
    try:
        numeric_bhd = float(amount_bhd or 0.0)
    except (TypeError, ValueError):
        numeric_bhd = 0.0
    meta = resolve_currency_meta(currency_code)
    decimals = int(meta["decimals"])
    converted = round(numeric_bhd * float(meta["rate"]), decimals)
    return converted, meta


def format_price_from_bhd(
    amount_bhd: Any,
    currency_code: str | None = BASE_CURRENCY,
    *,
    compact: bool = False,
) -> str:
    """Format a BHD amount into the target display currency with consistent decimals."""
    converted, meta = convert_from_bhd(amount_bhd, currency_code)
    decimals = int(meta["decimals"])
    code = str(meta["code"])
    formatted = f"{converted:.{decimals}f}"
    if compact and code == BASE_CURRENCY:
        # Clean BHD card formatting: "34 BHD" for whole numbers, "34.500 BHD" otherwise
        if abs(converted - round(converted)) < 1e-6:
            formatted = str(int(round(converted)))
    elif compact and decimals == 2:
        if abs(converted - round(converted)) < 1e-6:
            formatted = f"{converted:.2f}"
    return f"{formatted} {code}"
