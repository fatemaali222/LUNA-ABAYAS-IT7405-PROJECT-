"""Template context processor exposing live MongoDB cart, wishlist, currency, customer session, and GCC delivery info."""

from __future__ import annotations

import json
from typing import Any

from django.conf import settings
from django.http import HttpRequest

from apps.core.currency import CURRENCY_CONFIG, format_price_from_bhd, resolve_currency_meta
from apps.core.mongo import get_db, parse_object_id
from apps.core.repositories import CartRepository, CustomerRepository

GCC_DELIVERY_COUNTRIES: tuple[dict[str, Any], ...] = (
    {
        "code": "BH",
        "name": "Bahrain",
        "flag": "🇧🇭",
        "currency": "BHD",
        "estimate": "1–2 business days",
        "eta": "1–2 business days",
        "fee_bhd": 2.5,
        "fee_label": "2.500 BHD",
        "free_over_bhd": 50.0,
        "shipping_note": "1–2 business days · 2.500 BHD",
        "detail_note": "1–2 business days · 2.500 BHD (Free over 50 BHD)",
        "default_area": "Manama, Bahrain",
    },
    {
        "code": "SA",
        "name": "Saudi Arabia",
        "flag": "🇸🇦",
        "currency": "SAR",
        "estimate": "2–4 business days",
        "eta": "2–4 business days",
        "fee_bhd": 6.0,
        "fee_label": "6 BHD",
        "free_over_bhd": 100.0,
        "shipping_note": "2–4 business days · 6 BHD",
        "detail_note": "2–4 business days · 6 BHD",
        "default_area": "Riyadh, Saudi Arabia",
    },
    {
        "code": "AE",
        "name": "United Arab Emirates",
        "flag": "🇦🇪",
        "currency": "AED",
        "estimate": "2–4 business days",
        "eta": "2–4 business days",
        "fee_bhd": 6.0,
        "fee_label": "6 BHD",
        "free_over_bhd": 100.0,
        "shipping_note": "2–4 business days · 6 BHD",
        "detail_note": "2–4 business days · 6 BHD",
        "default_area": "Dubai, UAE",
    },
    {
        "code": "KW",
        "name": "Kuwait",
        "flag": "🇰🇼",
        "currency": "KWD",
        "estimate": "2–4 business days",
        "eta": "2–4 business days",
        "fee_bhd": 6.0,
        "fee_label": "6 BHD",
        "free_over_bhd": 100.0,
        "shipping_note": "2–4 business days · 6 BHD",
        "detail_note": "2–4 business days · 6 BHD",
        "default_area": "Kuwait City, Kuwait",
    },
    {
        "code": "OM",
        "name": "Oman",
        "flag": "🇴🇲",
        "currency": "OMR",
        "estimate": "3–5 business days",
        "eta": "3–5 business days",
        "fee_bhd": 7.0,
        "fee_label": "7 BHD",
        "free_over_bhd": 110.0,
        "shipping_note": "3–5 business days · 7 BHD",
        "detail_note": "3–5 business days · 7 BHD",
        "default_area": "Muscat, Oman",
    },
    {
        "code": "QA",
        "name": "Qatar",
        "flag": "🇶🇦",
        "currency": "QAR",
        "estimate": "2–4 business days",
        "eta": "2–4 business days",
        "fee_bhd": 6.0,
        "fee_label": "6 BHD",
        "free_over_bhd": 100.0,
        "shipping_note": "2–4 business days · 6 BHD",
        "detail_note": "2–4 business days · 6 BHD",
        "default_area": "Doha, Qatar",
    },
)

_COUNTRY_ALIASES: dict[str, str] = {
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

_COUNTRY_BY_NAME: dict[str, dict[str, Any]] = {c["name"]: c for c in GCC_DELIVERY_COUNTRIES}

GCC_DELIVERY_BY_NAME: dict[str, dict[str, Any]] = {
    alias: _COUNTRY_BY_NAME[canonical] for alias, canonical in _COUNTRY_ALIASES.items()
}


def resolve_delivery_country(raw_value: str | None) -> dict[str, Any]:
    """Return canonical GCC delivery country metadata; defaults cleanly to Bahrain."""
    token = str(raw_value or "").strip().lower()
    canonical = _COUNTRY_ALIASES.get(token, "Bahrain")
    return dict(_COUNTRY_BY_NAME[canonical])


def storefront_context(request: HttpRequest) -> dict[str, Any]:
    is_admin_context = (
        request.path.startswith("/atelier-admin/")
        or request.session.get("luna_auth_scope") == "admin"
        or bool(request.session.get("luna_admin_id"))
    )
    is_authenticated = (not is_admin_context) and bool(request.session.get("luna_is_authenticated"))
    customer_oid = parse_object_id(request.session.get("luna_customer_id")) if is_authenticated else None
    session_key = request.session.session_key or ""

    cart_items: list[dict] = []
    wishlist_slugs: list[str] = []
    if customer_oid or session_key:
        try:
            cart_items = CartRepository.get_cart_items(customer_oid, session_key)
            raw_wishlist_slugs = CartRepository.get_wishlist_slugs(customer_oid, session_key)
            if raw_wishlist_slugs:
                # Synchronize count strictly with live active storefront products
                db = get_db()
                active_slugs = {
                    str(doc.get("slug") or "")
                    for doc in db.products.find(
                        {
                            "slug": {"$in": raw_wishlist_slugs},
                            "is_archived": {"$ne": True},
                            "is_published": {"$ne": False},
                        },
                        {"slug": 1},
                    )
                }
                wishlist_slugs = [s for s in raw_wishlist_slugs if s in active_slugs]
            else:
                wishlist_slugs = []
        except Exception:
            cart_items = []
            wishlist_slugs = []

    profile = request.session.get("luna_profile") or {}
    session_country = request.session.get("luna_delivery_country") or profile.get("country")
    raw_currency = request.session.get("luna_currency") or profile.get("currency")

    if customer_oid and (not session_country or not raw_currency):
        try:
            cust_doc = CustomerRepository.get_by_id(customer_oid)
            if cust_doc:
                if not session_country and cust_doc.get("country"):
                    session_country = cust_doc.get("country")
                if not raw_currency and cust_doc.get("currency"):
                    raw_currency = cust_doc.get("currency")
        except Exception:
            pass

    selected_country_meta = resolve_delivery_country(session_country)
    delivery_country = selected_country_meta["name"]
    currency_meta = resolve_currency_meta(raw_currency)
    selected_currency = str(currency_meta["code"])

    def _localize_country_notes(country_meta: dict[str, Any]) -> dict[str, Any]:
        c = dict(country_meta)
        fee_txt = format_price_from_bhd(c["fee_bhd"], selected_currency, compact=True)
        free_txt = format_price_from_bhd(c["free_over_bhd"], selected_currency, compact=True)
        c["fee_label"] = fee_txt
        c["shipping_note"] = f"{c['estimate']} · {fee_txt}"
        c["detail_note"] = f"{c['estimate']} · {fee_txt} (Free over {free_txt})"
        return c

    localized_countries = tuple(_localize_country_notes(c) for c in GCC_DELIVERY_COUNTRIES)
    selected_country_meta = _localize_country_notes(selected_country_meta)

    cart_item_count = sum(max(1, int(item.get("quantity", 1) or 1)) for item in cart_items)

    return {
        "cart_count": cart_item_count,
        "cart_item_count": cart_item_count,
        "wishlist_count": len(wishlist_slugs),
        "wishlist_slugs": wishlist_slugs,
        "delivery_country": delivery_country,
        "selected_country_meta": selected_country_meta,
        "delivery_countries": localized_countries,
        "selected_currency": selected_currency,
        "currency_meta": currency_meta,
        "currency_options": list(CURRENCY_CONFIG.values()),
        "currency_json": json.dumps(currency_meta),
        "selected_language": "en",
        "is_customer_authenticated": bool(customer_oid),
        "customer_name": "" if (is_admin_context or not customer_oid) else profile.get("name", ""),
        "free_delivery_threshold": selected_country_meta["free_over_bhd"],
        "delivery_fee_bhd": selected_country_meta["fee_bhd"],
        "whatsapp_business_number": getattr(settings, "WHATSAPP_BUSINESS_NUMBER", "97337755046"),
    }


# Canonical alias referenced by `config/settings.py` TEMPLATES context_processors
cart_summary = storefront_context
