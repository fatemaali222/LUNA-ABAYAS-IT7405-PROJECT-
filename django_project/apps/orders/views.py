"""
Full-Page Shopping Cart, Checkout, Wishlist, and Personal Center Account Views.

Backed exclusively by MongoDB (`abaya_store`):
  - `carts`     : Persistent shopping cart & wishlist items per customer/session
  - `customers` : Customer profile, delivery addresses, saved cards (masked), & preferences
  - `orders`    : Atomic stock-validated orders with immutable snapshots & status history
  - `products`  : Live stock checks during cart add & checkout
"""

from __future__ import annotations

import hmac
import json
import time
import uuid
from datetime import datetime
from urllib.parse import quote

from bson import ObjectId
from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.catalog.forms import AddToCartForm
from apps.core.addresses import (
    enrich_address_for_display,
    format_structured_address,
    is_structured_address_complete,
    validate_structured_address,
)
from apps.core.currency import SUPPORTED_CURRENCIES, resolve_currency_meta
from apps.core.mongo import get_db, parse_object_id, serialize_doc, to_bahrain_datetime
from apps.core.phone_validation import (
    GCC_COUNTRIES,
    PhoneValidationError,
    format_gcc_phone_display,
    split_stored_phone,
    validate_gcc_mobile_number,
)
from apps.core.repositories import (
    AdminUserRepository,
    CartRepository,
    CatalogRepository,
    CustomDesignRepository,
    CustomerRepository,
    OrderRepository,
    round_bhd,
)

from .context_processors import GCC_DELIVERY_COUNTRIES, resolve_delivery_country
from .forms import (
    CheckoutForm,
    CustomerAddressForm,
    CustomerLoginForm,
    CustomerProfileForm,
    CustomerSignupForm,
    OtpVerificationForm,
)

# ==============================================================================
# TEMPORARY DEVELOPMENT OTP CONFIGURATION
# Replace `_deliver_otp_code()` and `_expected_otp_code()` with a real SMS /
# verification provider (e.g., Twilio Verify, Unifonic, AWS SNS) before production.
# ==============================================================================
DEV_OTP_CODE = "12345"
DEMO_OTP_CODE = DEV_OTP_CODE
OTP_TTL_SECONDS = 600
MAX_OTP_ATTEMPTS = 5
PENDING_OTP_SESSION_KEY = "luna_pending_otp"
POST_AUTH_NEXT_SESSION_KEY = "luna_post_auth_next"
ALLOWED_POST_AUTH_PREFIXES = ("/checkout/", "/cart/", "/account/")

from apps.atelier_admin.auth import (
    ADMIN_AUTH_SCOPE,
    AUTH_SCOPE_SESSION_KEY,
    CUSTOMER_AUTH_SCOPE,
    clear_admin_session_state,
    clear_customer_session_state,
    drain_messages,
)


def _clear_customer_session_state(request: HttpRequest) -> None:
    """Clear all customer-scoped session keys so no private data leaks across account transitions."""
    clear_customer_session_state(request)


def _ensure_session_key(request: HttpRequest) -> str:
    if not request.session.session_key:
        request.session.save()
    return request.session.session_key or ""


def _current_customer_oid(request: HttpRequest) -> ObjectId | None:
    if request.session.get(AUTH_SCOPE_SESSION_KEY) == ADMIN_AUTH_SCOPE or request.session.get("luna_admin_id"):
        return None
    if not request.session.get("luna_is_authenticated"):
        return None
    return parse_object_id(request.session.get("luna_customer_id"))


def _get_authenticated_customer_doc(request: HttpRequest) -> dict | None:
    """Return active MongoDB customer document only when fully authenticated (post-OTP)."""
    customer_oid = _current_customer_oid(request)
    if not customer_oid:
        return None
    cust_doc = CustomerRepository.get_by_id(customer_oid)
    if not cust_doc or not cust_doc.get("is_active", True):
        return None
    return cust_doc


def _sanitize_post_auth_next(request: HttpRequest, raw_next: str | None) -> str:
    """Allowlist strictly safe internal customer paths for post-OTP redirection (prevents open redirects)."""
    candidate = str(raw_next or "").strip()
    if (
        not candidate
        or not candidate.startswith("/")
        or candidate.startswith("//")
        or "\\" in candidate
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in candidate)
    ):
        return ""
    if not url_has_allowed_host_and_scheme(candidate, allowed_hosts={request.get_host()}):
        return ""
    if any(candidate.startswith(prefix) for prefix in ALLOWED_POST_AUTH_PREFIXES):
        return candidate
    return ""


def _safe_referer_redirect(request: HttpRequest, fallback: str, **fallback_kwargs) -> HttpResponse:
    referer = request.META.get("HTTP_REFERER") or ""
    if referer and url_has_allowed_host_and_scheme(referer, allowed_hosts={request.get_host()}):
        return redirect(referer)
    return redirect(fallback, **fallback_kwargs)


def _serialize_customer_order(order_doc: dict | None) -> dict | None:
    """Serialize an order for customer consumption, stripping staff-only internal_notes."""
    if not order_doc:
        return None
    serialized = serialize_doc(order_doc)
    if isinstance(serialized, dict):
        serialized.pop("internal_notes", None)
    return serialized


def _get_cart(request: HttpRequest) -> list[dict]:
    session_key = _ensure_session_key(request)
    return CartRepository.get_cart_items(_current_customer_oid(request), session_key)


def _save_cart(request: HttpRequest, cart: list[dict]) -> None:
    session_key = _ensure_session_key(request)
    CartRepository.save_cart_items(_current_customer_oid(request), session_key, cart)


def _get_wishlist(request: HttpRequest) -> list[str]:
    session_key = _ensure_session_key(request)
    return CartRepository.get_wishlist_slugs(_current_customer_oid(request), session_key)


def _save_wishlist(request: HttpRequest, slugs: list[str]) -> None:
    session_key = _ensure_session_key(request)
    CartRepository.save_wishlist_slugs(_current_customer_oid(request), session_key, slugs)


def _build_cart_viewer_json(entry: dict) -> str:
    specs = [
        {"label": "Colour", "value": entry.get("colour") or "Original"},
        {"label": "Fabric", "value": entry.get("fabric") or "Crepe"},
        {"label": "Cut / Silhouette", "value": entry.get("cut") or "A-line"},
        {"label": "Size", "value": OrderRepository.resolve_order_item_size(entry) or "54"},
    ]
    if entry.get("sleeves"):
        specs.append({"label": "Sleeves & Cuff", "value": entry["sleeves"]})
    if entry.get("include_shila"):
        specs.append({"label": "Shila", "value": f"Included ({entry.get('shila_size') or '2.0m'})"})
    if entry.get("buttons"):
        specs.append({"label": "Buttons", "value": entry["buttons"]})

    notes = entry.get("notes") or ""
    studio = entry.get("studio_spec")
    if isinstance(studio, dict):
        sizing = studio.get("sizing") or {}
        if sizing.get("mode") == "custom" and sizing.get("measurements"):
            meas_parts = [f"{k.title()}: {v} {sizing.get('unit', 'cm')}" for k, v in sizing["measurements"].items() if v]
            if meas_parts:
                specs.append({"label": "Custom Measurements", "value": " · ".join(meas_parts), "fullWidth": True})
        shila = studio.get("shila") or {}
        if shila.get("included") is False:
            specs.append({"label": "Shila", "value": "Without Shila"})
        elif shila.get("label"):
            specs.append({"label": "Shila", "value": shila["label"]})
        decorations = studio.get("decorations") or []
        deco_text = ", ".join(f"{d.get('label', '')} ({d.get('zone', '')})" for d in decorations) if decorations else "Minimalist clean finish"
        specs.append({"label": "Decorative Details", "value": deco_text, "fullWidth": True})
        notes = studio.get("atelierNotes") or notes

    payload = {
        "source": "cart",
        "name": entry.get("name") or "LUNA Abaya",
        "routeBadge": "Bespoke Design Studio" if entry.get("studio_spec") else "Ready-to-Wear",
        "image": entry.get("image") or "",
        "quantity": int(entry.get("quantity") or 1),
        "unitPriceBhd": float(entry.get("unit_price_bhd") or 0),
        "lineTotalBhd": float(entry.get("line_total_bhd") or entry.get("unit_price_bhd") or 0),
        "specs": specs,
        "notes": notes,
    }
    return json.dumps(payload, ensure_ascii=False)


def _build_order_item_viewer_json(order_doc: dict, item: dict) -> str:
    norm_item = OrderRepository.normalize_order_item(item)
    name = norm_item["display_name"]
    specs_obj = norm_item.get("customisation_specs") or {}
    if not isinstance(specs_obj, dict):
        specs_obj = {}
    is_studio = bool(norm_item.get("is_bespoke") or specs_obj.get("studioVersion"))
    specs: list[dict] = []
    notes = ""

    if is_studio:
        specs.append({"label": "Colour", "value": norm_item["display_colour"]})
        specs.append({"label": "Fabric", "value": norm_item["display_fabric"]})
        specs.append({"label": "Cut / Silhouette", "value": norm_item["display_cut"] or "A-line"})
        sleeve_lbl = OrderRepository._extract_spec_label(specs_obj.get("sleeve") or norm_item.get("sleeves"))
        cuff_lbl = OrderRepository._extract_spec_label(specs_obj.get("cuff"))
        if sleeve_lbl or cuff_lbl:
            specs.append({"label": "Sleeves & Cuff", "value": " · ".join(p for p in [sleeve_lbl, cuff_lbl] if p)})
        sizing = specs_obj.get("sizing") if isinstance(specs_obj.get("sizing"), dict) else (
            norm_item.get("sizing") if isinstance(norm_item.get("sizing"), dict) else {}
        )
        measurements = sizing.get("measurements") if isinstance(sizing.get("measurements"), dict) else {}
        if str(sizing.get("mode") or "").strip().lower() == "custom" and measurements:
            meas_parts = [f"{k.title()}: {v} {sizing.get('unit', 'cm')}" for k, v in measurements.items() if v]
            specs.append({"label": "Custom Measurements", "value": " · ".join(meas_parts) or "Custom Tailored", "fullWidth": True})
        else:
            specs.append({"label": "Size", "value": norm_item["display_size"]})
        shila = specs_obj.get("shila") if isinstance(specs_obj.get("shila"), dict) else (
            norm_item.get("shila") if isinstance(norm_item.get("shila"), dict) else {}
        )
        if shila.get("included") is False:
            specs.append({"label": "Shila", "value": "Without Shila"})
        elif norm_item.get("shila_summary"):
            specs.append({"label": "Shila", "value": norm_item["shila_summary"]})
        decorations = specs_obj.get("decorations") if isinstance(specs_obj.get("decorations"), list) else []
        deco_parts = []
        for d in decorations:
            if isinstance(d, dict):
                lbl = str(d.get("label") or "").strip()
                zone = str(d.get("zone") or "").strip()
                if lbl:
                    deco_parts.append(f"{lbl} ({zone})" if zone else lbl)
            elif d:
                deco_parts.append(str(d).strip())
        deco_text = ", ".join(deco_parts) if deco_parts else "Minimalist clean finish"
        specs.append({"label": "Decorative Details", "value": deco_text, "fullWidth": True})
        notes = str(specs_obj.get("atelierNotes") or specs_obj.get("notes") or norm_item.get("notes") or "")
    else:
        specs.append({"label": "Colour", "value": norm_item["display_colour"]})
        specs.append({"label": "Fabric", "value": norm_item["display_fabric"]})
        specs.append({"label": "Cut / Silhouette", "value": norm_item["display_cut"] or "Signature Cut"})
        specs.append({"label": "Size", "value": norm_item["display_size"]})
        sleeves_val = OrderRepository._extract_spec_label(norm_item.get("sleeves") or specs_obj.get("sleeves"))
        if sleeves_val:
            specs.append({"label": "Sleeves", "value": sleeves_val})
        if norm_item.get("shila_summary"):
            specs.append({"label": "Shila", "value": f"Included — {norm_item['shila_summary']}"})
        if specs_obj.get("buttons"):
            buttons_val = OrderRepository._extract_spec_label(specs_obj.get("buttons"))
            if buttons_val:
                specs.append({"label": "Buttons", "value": buttons_val})
        notes = str(specs_obj.get("notes") or norm_item.get("notes") or "")

    created_val = order_doc.get("created_at")
    if isinstance(created_val, datetime):
        order_date_str = to_bahrain_datetime(created_val).strftime("%d %b %Y, %I:%M %p")
    else:
        order_date_str = str(created_val or "")[:10]
    qty = int(norm_item["quantity"])
    unit_price = float(norm_item["unit_price_bhd"])
    line_total = float(norm_item["line_total_bhd"])

    payload = {
        "source": "order",
        "name": name,
        "routeBadge": "Bespoke Design Studio" if is_studio else "Ready-to-Wear",
        "orderNumber": order_doc.get("order_number", ""),
        "orderDate": order_date_str,
        "orderStatus": OrderRepository.get_canonical_status_label(order_doc.get("status")),
        "image": norm_item["image"],
        "quantity": qty,
        "unitPriceBhd": unit_price,
        "lineTotalBhd": line_total,
        "specs": specs,
        "notes": notes,
    }
    return json.dumps(payload, ensure_ascii=False)


def _get_profile(request: HttpRequest) -> dict:
    session_currency = request.session.get("luna_currency")
    default = {
        "name": "",
        "email": "",
        "phone": "",
        "referral_code": "",
        "country": "Bahrain",
        "delivery_location": "",
        "currency": resolve_currency_meta(session_currency)["code"] if session_currency else "BHD",
        "language": "en",
    }
    cust_oid = _current_customer_oid(request)
    if cust_oid:
        cust_doc = CustomerRepository.get_by_id(cust_oid)
        if cust_doc:
            resolved_curr = resolve_currency_meta(
                session_currency or cust_doc.get("currency") or "BHD"
            )["code"]
            default.update(
                {
                    "name": cust_doc.get("full_name", default["name"]),
                    "email": cust_doc.get("email", default["email"]),
                    "phone": cust_doc.get("phone", default["phone"]),
                    "referral_code": cust_doc.get("referral_code", ""),
                    "country": cust_doc.get("country", "Bahrain"),
                    "delivery_location": str(cust_doc.get("delivery_location") or "").strip(),
                    "currency": resolved_curr,
                    "language": "en",
                }
            )
            return default
    saved = dict(request.session.get("luna_profile", {}))
    default.update(saved)
    if session_currency:
        default["currency"] = resolve_currency_meta(session_currency)["code"]
    return default


def _get_selected_delivery_meta(request: HttpRequest) -> dict[str, Any]:
    from .context_processors import resolve_delivery_country

    raw_country = request.session.get("luna_delivery_country") or (request.session.get("luna_profile") or {}).get("country")
    return resolve_delivery_country(raw_country)


def _compute_cart_totals(cart: list[dict], *, fee_bhd: float | None = None, free_threshold_bhd: float | None = None) -> dict[str, float]:
    subtotal = round_bhd(sum(float(entry["unit_price_bhd"]) * int(entry["quantity"]) for entry in cart))
    base_fee = float(settings.DELIVERY_FEE_BHD) if fee_bhd is None else float(fee_bhd)
    threshold = float(settings.FREE_DELIVERY_THRESHOLD_BHD) if free_threshold_bhd is None else float(free_threshold_bhd)
    delivery_fee = 0.0 if (not cart or subtotal >= threshold) else round_bhd(base_fee)
    total = round_bhd(subtotal + delivery_fee)
    return {
        "subtotal_bhd": subtotal,
        "delivery_fee_bhd": delivery_fee,
        "total_bhd": total,
        "free_threshold_bhd": round_bhd(threshold),
    }


def cart_view(request: HttpRequest) -> HttpResponse:
    """Dedicated full-page Shopping Cart view backed by MongoDB `carts`."""
    cart = _get_cart(request)
    cart_validation = CartRepository.validate_cart_items(cart)
    issues_by_idx = {int(iss["index"]): iss for iss in cart_validation.get("issues", [])}
    cart_display = [
        {
            **entry,
            "viewer_json": _build_cart_viewer_json(entry),
            "validation_issue": issues_by_idx.get(idx),
        }
        for idx, entry in enumerate(cart)
    ]
    delivery_meta = _get_selected_delivery_meta(request)
    totals = _compute_cart_totals(
        cart,
        fee_bhd=delivery_meta["fee_bhd"],
        free_threshold_bhd=delivery_meta["free_over_bhd"],
    )
    is_auth = bool(_get_authenticated_customer_doc(request))
    return render(
        request,
        "store/cart.html",
        {
            "cart_items": cart_display,
            "cart_validation": cart_validation,
            "subtotal_bhd": totals["subtotal_bhd"],
            "delivery_fee_bhd": totals["delivery_fee_bhd"],
            "total_bhd": totals["total_bhd"],
            "free_threshold_bhd": totals["free_threshold_bhd"],
            "is_customer_authenticated": is_auth,
        },
    )


@require_POST
def add_to_cart_view(request: HttpRequest, slug: str) -> HttpResponse:
    """Validate RTW selections (including Standard/Custom Measurements, Shila, Buttons), check live MongoDB stock, and persist to `carts`."""
    wants_json = (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in (request.headers.get("Accept") or "")
    )

    def _err(msg: str, status: int = 400) -> HttpResponse:
        if wants_json:
            return JsonResponse({"ok": False, "error": msg}, status=status)
        messages.error(request, msg)
        return _safe_referer_redirect(request, "catalog:product_detail", slug=slug)

    product = CatalogRepository.get_product_by_slug(slug)
    if not product or product.get("is_archived") or product.get("is_published") is False:
        if wants_json:
            return JsonResponse({"ok": False, "error": "This abaya is no longer available."}, status=404)
        messages.error(request, "This abaya is no longer available.")
        return _safe_referer_redirect(request, "catalog:categories")

    form = AddToCartForm(request.POST)
    if form.is_valid():
        qty = form.cleaned_data["quantity"]
        size = form.cleaned_data["size"]
        colour = form.cleaned_data.get("colour") or ""
        fabric = form.cleaned_data.get("fabric") or ""
        cut = form.cleaned_data.get("cut") or ""
        sleeves = form.cleaned_data.get("sleeves") or ""
        include_shila = bool(form.cleaned_data.get("include_shila"))
        shila_size = form.cleaned_data.get("shila_size") or "2.0m"
        buttons = form.cleaned_data.get("buttons") or "Full Buttons"
        notes = form.cleaned_data.get("notes") or ""
    else:
        try:
            qty = max(1, min(20, int(request.POST.get("quantity", "1") or 1)))
        except (TypeError, ValueError):
            qty = 1
        size = request.POST.get("size", "54").strip() or "54"
        colour = request.POST.get("colour", "").strip()
        fabric = request.POST.get("fabric", "").strip()
        cut = request.POST.get("cut", "").strip()
        sleeves = request.POST.get("sleeves", "").strip()
        include_shila = request.POST.get("include_shila") in ("on", "1", "true", "True")
        shila_size = request.POST.get("shila_size", "2.0m").strip() or "2.0m"
        buttons = request.POST.get("buttons", "Full Buttons").strip() or "Full Buttons"
        notes = request.POST.get("notes", "").strip()[:300]

    # Ready-to-wear abayas use standard Gulf sizes only (custom measurements & tailoring notes removed)
    size_mode = request.POST.get("size_mode", "standard").strip().lower()
    if size_mode == "custom" or size.strip().lower().startswith("custom"):
        return _err("Please select a standard Gulf size (50–62).")
    size_mode = "standard"
    measurement_unit = "cm"
    custom_measurements: dict[str, float] = {}
    notes = ""

    default_colour = (
        product["available_colours"][0]["label"]["en"]
        if product.get("available_colours")
        else "Original"
    )
    resolved_colour = colour or default_colour
    resolved_fabric = fabric or product.get("material", "Crepe")
    resolved_cut = cut or product.get("style", "Open Abaya")
    resolved_sleeves = sleeves or product.get("sleeve_type", "Regular Sleeves")

    avail = CatalogRepository.compute_product_availability(product, colour=resolved_colour, size=size)
    prod_name = CatalogRepository._product_name_en(product)
    if not avail["in_stock"] or avail["product_stock"] <= 0:
        return _err(f"{prod_name} is currently SOLD OUT.")
    if not avail.get("has_verified_variants") or avail.get("variant_missing_record") or not avail["purchasable"]:
        return _err(f"{prod_name} ({resolved_colour}, Size {size}) is currently SOLD OUT.")
    if avail["variant_matched"] and (not avail["variant_in_stock"] or avail["variant_stock_qty"] <= 0):
        return _err(f"{prod_name} ({resolved_colour}, Size {size}) is currently SOLD OUT.")
    stock_qty = int(avail["product_stock"])
    effective_limit = int(avail["variant_stock_qty"])
    if qty > effective_limit:
        return _err(f"Only {effective_limit} unit(s) of {prod_name} ({resolved_colour}, Size {size}) remain available.")

    raw_shila_mode = request.POST.get("shila_colour_mode", "match").strip().lower()
    if raw_shila_mode in ("choose-own-colour", "custom", "choose", "choose_own"):
        shila_colour_mode = "choose-own-colour"
    else:
        shila_colour_mode = "match"
    raw_shila_colour = request.POST.get("shila_colour", "").strip()

    resolved_shila_colour = ""
    if include_shila:
        if shila_colour_mode == "choose-own-colour":
            # Strictly validate ONLY the customer's chosen Shila colour — NEVER fall back to abaya colour!
            if not raw_shila_colour or raw_shila_colour == "__match__":
                return _err("Please select an available Shila colour or choose Without Shila.")
            resolved_shila_colour = raw_shila_colour
        else:
            resolved_shila_colour = resolved_colour

        from apps.core.inventory_repository import InventoryRepository

        shila_check = InventoryRepository.validate_shila_requirement(
            colour_value=resolved_shila_colour,
            length_value=shila_size,
            quantity=qty,
        )
        if not shila_check.get("ok"):
            return _err(shila_check.get("error") or "Selected Shila colour is currently SOLD OUT.")
        resolved_shila_colour = str(shila_check.get("colour_label") or resolved_shila_colour)

    shila_extra = 3.0 if include_shila else 0.0
    unit_price = round_bhd(float(product["price_bhd"]) + shila_extra)

    cart = _get_cart(request)
    existing_product_qty = sum(
        int(entry.get("quantity") or 0)
        for entry in cart
        if entry.get("product_id") == str(product["_id"]) and not entry.get("studio_spec")
    )
    if avail["variant_matched"]:
        existing_variant_qty = sum(
            int(entry.get("quantity") or 0)
            for entry in cart
            if entry.get("product_id") == str(product["_id"])
            and not entry.get("studio_spec")
            and str(entry.get("colour") or "").strip().lower() == resolved_colour.strip().lower()
            and str(entry.get("size") or "").strip().lower() == size.strip().lower()
        )
        if existing_variant_qty + qty > int(avail["variant_stock_qty"]):
            return _err(f"Maximum available quantity for {prod_name} ({resolved_colour}, Size {size}) is already in your cart.")
    if existing_product_qty + qty > stock_qty:
        return _err(f"Cannot exceed available stock for {product['name']['en']}.")

    matched = None
    for entry in cart:
        if (
            entry.get("product_id") == str(product["_id"])
            and entry.get("size") == size
            and entry.get("colour") == resolved_colour
            and bool(entry.get("include_shila")) == include_shila
            and (entry.get("shila_colour") or "") == (resolved_shila_colour if include_shila else "")
            and (entry.get("shila_colour_mode") or "") == (shila_colour_mode if include_shila else "")
            and (entry.get("shila_size") or "") == (shila_size if include_shila else "")
            and (entry.get("buttons") or "") == buttons
            and not entry.get("studio_spec")
            and entry.get("size_mode", "standard") == "standard"
        ):
            matched = entry
            break

    selected_image = product["images"][0] if product.get("images") else ""
    try:
        from apps.catalog.views import resolve_product_colour_front_image

        selected_image = resolve_product_colour_front_image(product, resolved_colour) or selected_image
    except Exception:
        pass

    if matched:
        new_qty = int(matched["quantity"]) + qty
        matched["quantity"] = min(20, new_qty)
        if selected_image:
            matched["image"] = selected_image
        matched["line_total_bhd"] = round_bhd(float(matched["unit_price_bhd"]) * int(matched["quantity"]))
    else:
        cart.append(
            {
                "product_id": str(product["_id"]),
                "slug": product["slug"],
                "name": product["name"]["en"],
                "image": selected_image,
                "size": size,
                "size_mode": "standard",
                "measurement_unit": measurement_unit,
                "custom_measurements": custom_measurements,
                "colour": resolved_colour,
                "fabric": resolved_fabric,
                "cut": resolved_cut,
                "sleeves": resolved_sleeves,
                "include_shila": include_shila,
                "shila_size": shila_size if include_shila else "",
                "shila_colour": resolved_shila_colour if include_shila else "",
                "shila_colour_mode": shila_colour_mode if include_shila else "",
                "buttons": buttons,
                "notes": "",
                "is_customised": False,
                "quantity": qty,
                "unit_price_bhd": unit_price,
                "line_total_bhd": round_bhd(unit_price * qty),
            }
        )

    _save_cart(request, cart)
    cart_count = sum(int(item.get("quantity", 1)) for item in cart)
    success_msg = f"Added {product['name']['en']} ({resolved_colour}, Size {size}) to your shopping cart."
    if wants_json:
        return JsonResponse(
            {
                "ok": True,
                "message": success_msg,
                "cart_count": cart_count,
                "cart_item_count": cart_count,
                "cart_url": "/cart/",
            }
        )
    messages.success(request, success_msg)
    return redirect("orders:cart")


@require_POST
def add_custom_to_cart_view(request: HttpRequest) -> HttpResponse:
    """Add a Custom Tailoring Studio abaya to the MongoDB cart with authoritative server pricing & Shila stock validation."""
    from apps.catalog.studio_catalog import compute_authoritative_studio_spec
    from apps.core.inventory_repository import InventoryRepository

    raw_json = request.POST.get("studio_spec_json", "").strip()
    if raw_json:
        try:
            raw_payload = json.loads(raw_json)
        except json.JSONDecodeError:
            raw_payload = {}
    else:
        raw_payload = {
            "designName": request.POST.get("design_name", ""),
            "cut": request.POST.get("cut", "a-line"),
            "fabric": request.POST.get("fabric", "crepe"),
            "colour": request.POST.get("colour", "burgundy"),
            "sleeve": request.POST.get("sleeve", "regular"),
            "cuff": request.POST.get("cuff", "plain"),
            "buttons": request.POST.get("buttons", "none"),
            "shila_size": request.POST.get("shila_size", "none"),
            "shila_colour": request.POST.get("shila_colour", "match"),
            "detail_id": request.POST.get("detail_id", ""),
            "detail_zone": request.POST.get("detail_zone", "Cuffs Only"),
            "sizing_mode": request.POST.get("sizing_mode", "standard"),
            "gulf_size": request.POST.get("gulf_size", "54"),
            "measurement_unit": request.POST.get("measurement_unit", "cm"),
            "m_length": request.POST.get("m_length", ""),
            "m_bust": request.POST.get("m_bust", ""),
            "m_hips": request.POST.get("m_hips", ""),
            "m_shoulder": request.POST.get("m_shoulder", ""),
            "m_sleeve": request.POST.get("m_sleeve", ""),
            "notes": request.POST.get("notes", ""),
        }

    try:
        qty = max(1, min(10, int(request.POST.get("quantity", "1") or 1)))
    except (TypeError, ValueError):
        qty = 1

    auth_spec = compute_authoritative_studio_spec(raw_payload)
    shila_spec = auth_spec.get("shila") or {}
    if shila_spec.get("included"):
        shila_check = InventoryRepository.validate_shila_requirement(
            colour_value=str(shila_spec.get("colourId") or auth_spec["colour"]["label"]),
            length_value=str(shila_spec.get("id") or "2.0m"),
            quantity=qty,
        )
        if not shila_check.get("ok"):
            messages.error(request, shila_check.get("error") or "Selected Shila colour is currently SOLD OUT.")
            return redirect("catalog:studio")

    unit_price = round_bhd(float(auth_spec["pricing"]["totalBhd"]))
    sizing = auth_spec["sizing"]
    size_label = (
        f"Custom ({sizing['unit']})"
        if sizing["mode"] == "custom"
        else f"Gulf {sizing['gulfSize']}"
    )

    cart = _get_cart(request)
    cart.append(
        {
            "product_id": "",
            "slug": "bespoke-atelier",
            "name": auth_spec["designName"],
            "image": auth_spec["previewImage"],
            "size": size_label,
            "colour": auth_spec["colour"]["label"],
            "fabric": auth_spec["fabric"]["label"],
            "cut": auth_spec["cut"]["label"],
            "sleeves": auth_spec["sleeve"]["label"],
            "include_shila": bool(shila_spec.get("included")),
            "shila_size": shila_spec.get("id", "") if shila_spec.get("included") else "",
            "shila_colour": shila_spec.get("colourId", "") if shila_spec.get("included") else "",
            "buttons": auth_spec["buttons"]["label"],
            "notes": auth_spec["atelierNotes"],
            "is_customised": True,
            "studio_spec": auth_spec,
            "quantity": qty,
            "unit_price_bhd": unit_price,
            "line_total_bhd": round_bhd(unit_price * qty),
        }
    )
    _save_cart(request, cart)
    messages.success(request, f"Added {auth_spec['designName']} to your shopping cart.")
    return redirect("orders:cart")


def _safe_storefront_redirect_target(request: HttpRequest, raw_next: str | None) -> str:
    """Validate redirect target to keep delivery-country changes strictly on storefront pages (never admin)."""
    candidate = str(raw_next or "").strip()
    if candidate and url_has_allowed_host_and_scheme(
        url=candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        lower = candidate.lower()
        if not (
            lower.startswith("/atelier-admin")
            or lower.startswith("/django-admin")
            or lower.startswith("/admin")
        ):
            return candidate
    return "/"


def _persist_delivery_country(request: HttpRequest, raw_country: str) -> dict[str, Any]:
    """Update delivery country in storefront session (and customer doc if customer is signed in; never touches admin)."""
    meta = resolve_delivery_country(raw_country)
    request.session["luna_delivery_country"] = meta["name"]
    profile = dict(request.session.get("luna_profile", {}))
    profile["country"] = meta["name"]
    request.session["luna_profile"] = profile
    request.session.modified = True

    if request.session.get("luna_is_authenticated"):
        customer_oid = _current_customer_oid(request)
        if customer_oid:
            try:
                CustomerRepository.update_customer(customer_oid, {"country": meta["name"]})
            except Exception:
                pass
    return meta


@require_POST
def set_delivery_country_view(request: HttpRequest) -> HttpResponse:
    """Storefront GCC delivery-country selector handler — stays on storefront and never redirects to admin or login."""
    _persist_delivery_country(request, request.POST.get("country", "Bahrain"))
    target = _safe_storefront_redirect_target(request, request.POST.get("next"))
    return redirect(target)


@require_POST
def api_set_delivery_country_view(request: HttpRequest) -> JsonResponse:
    """JSON endpoint to update GCC delivery destination from storefront without leaving the page."""
    payload = _parse_json_body(request)
    raw_country = payload.get("country") or request.POST.get("country") or "Bahrain"
    meta = _persist_delivery_country(request, str(raw_country))
    return JsonResponse({"ok": True, "country": meta})


def _persist_currency(request: HttpRequest, raw_currency: str) -> dict[str, Any]:
    """Persist selected display currency in session (and signed-in customer profile) independently of delivery country."""
    meta = resolve_currency_meta(raw_currency)
    code = str(meta["code"])
    request.session["luna_currency"] = code
    profile = dict(request.session.get("luna_profile", {}))
    profile["currency"] = code
    request.session["luna_profile"] = profile
    request.session.modified = True

    if request.session.get("luna_is_authenticated"):
        customer_oid = _current_customer_oid(request)
        if customer_oid:
            try:
                CustomerRepository.update_customer(customer_oid, {"currency": code})
            except Exception:
                pass
    return meta


@require_POST
def set_currency_view(request: HttpRequest) -> HttpResponse:
    """Storefront display-currency selector fallback POST handler — stays on storefront."""
    _persist_currency(request, str(request.POST.get("currency") or "BHD"))
    target = _safe_storefront_redirect_target(request, request.POST.get("next"))
    return redirect(target)


@require_POST
def api_set_currency_view(request: HttpRequest) -> JsonResponse:
    """Persist selected display currency in session and customer MongoDB profile."""
    payload = _parse_json_body(request)
    raw_currency = str(payload.get("currency") or request.POST.get("currency") or "BHD").strip().upper()
    meta = _persist_currency(request, raw_currency)
    return JsonResponse({"ok": True, "currency": meta})


@require_POST
def update_cart_view(request: HttpRequest, index: int) -> HttpResponse:
    cart = _get_cart(request)
    if 0 <= index < len(cart):
        action = request.POST.get("action", "")
        current_qty = int(cart[index].get("quantity", 1))
        if action == "inc":
            new_qty = min(20, current_qty + 1)
        elif action == "dec":
            new_qty = current_qty - 1
        else:
            try:
                new_qty = int(request.POST.get("quantity", current_qty) or current_qty)
            except (TypeError, ValueError):
                new_qty = current_qty

        if new_qty <= 0:
            cart.pop(index)
        else:
            # Verify product, variant, and Shila stock ceilings for Ready-to-Wear items
            if not cart[index].get("studio_spec"):
                prod = CatalogRepository.resolve_product(
                    product_id=cart[index].get("product_id"),
                    slug=cart[index].get("slug", ""),
                    name=cart[index].get("name", ""),
                )
                if not prod or prod.get("is_archived") or prod.get("is_published") is False:
                    messages.error(
                        request,
                        f"{cart[index].get('name', 'This abaya')} is currently unavailable and cannot be increased.",
                    )
                    return redirect("orders:cart")
                avail = CatalogRepository.compute_product_availability(
                    prod,
                    colour=str(cart[index].get("colour") or ""),
                    size=str(cart[index].get("size") or ""),
                )
                prod_name = CatalogRepository._product_name_en(prod)
                if not avail["purchasable"]:
                    messages.error(request, f"{prod_name} is currently SOLD OUT.")
                    return redirect("orders:cart")
                other_product_qty = sum(
                    int(entry.get("quantity") or 0)
                    for i, entry in enumerate(cart)
                    if i != index
                    and not entry.get("studio_spec")
                    and entry.get("product_id") == str(prod["_id"])
                )
                if avail["variant_matched"]:
                    other_variant_qty = sum(
                        int(entry.get("quantity") or 0)
                        for i, entry in enumerate(cart)
                        if i != index
                        and not entry.get("studio_spec")
                        and entry.get("product_id") == str(prod["_id"])
                        and str(entry.get("colour") or "").strip().lower() == str(cart[index].get("colour") or "").strip().lower()
                        and str(entry.get("size") or "").strip().lower() == str(cart[index].get("size") or "").strip().lower()
                    )
                    if other_variant_qty + new_qty > int(avail["variant_stock_qty"]):
                        messages.error(
                            request,
                            f"Only {avail['variant_stock_qty']} unit(s) of {prod_name} ({cart[index].get('colour')}, Size {cart[index].get('size')}) remain in stock.",
                        )
                        return redirect("orders:cart")
                if other_product_qty + new_qty > int(avail["product_stock"]):
                    messages.error(
                        request,
                        f"Only {avail['product_stock']} unit(s) of {prod_name} available in stock.",
                    )
                    return redirect("orders:cart")
                if cart[index].get("include_shila"):
                    from apps.core.inventory_repository import InventoryRepository

                    _entry_mode, shila_colour = CartRepository.resolve_rtw_shila_colour(cart[index])
                    if not shila_colour:
                        messages.error(request, "Please select an available Shila colour or choose Without Shila.")
                        return redirect("orders:cart")
                    shila_size = str(cart[index].get("shila_size") or "2.0m")
                    shila_check = InventoryRepository.validate_shila_requirement(
                        colour_value=shila_colour,
                        length_value=shila_size,
                        quantity=new_qty,
                    )
                    if not shila_check.get("ok"):
                        messages.error(
                            request,
                            shila_check.get("error") or "Selected Shila colour has insufficient stock.",
                        )
                        return redirect("orders:cart")
            cart[index]["quantity"] = min(20, new_qty)
            cart[index]["line_total_bhd"] = round_bhd(
                float(cart[index]["unit_price_bhd"]) * int(cart[index]["quantity"])
            )
        _save_cart(request, cart)
    return redirect("orders:cart")


@require_POST
def remove_from_cart_view(request: HttpRequest, index: int) -> HttpResponse:
    cart = _get_cart(request)
    if 0 <= index < len(cart):
        cart.pop(index)
        _save_cart(request, cart)
    return redirect("orders:cart")


def _build_checkout_context(
    request: HttpRequest,
    *,
    customer_doc: dict,
    cart: list[dict],
    cart_validation: dict,
    form: CheckoutForm | None = None,
    checkout_errors: list[str] | None = None,
    delivery_country_override: str | None = None,
) -> dict[str, Any]:
    issues_by_idx = {int(iss["index"]): iss for iss in cart_validation.get("issues", [])}
    cart_display = [
        {
            **entry,
            "viewer_json": _build_cart_viewer_json(entry),
            "validation_issue": issues_by_idx.get(idx),
        }
        for idx, entry in enumerate(cart)
    ]
    delivery_meta = (
        resolve_delivery_country(delivery_country_override)
        if delivery_country_override
        else _get_selected_delivery_meta(request)
    )
    totals = _compute_cart_totals(
        cart,
        fee_bhd=delivery_meta["fee_bhd"],
        free_threshold_bhd=delivery_meta["free_over_bhd"],
    )
    profile = _get_profile(request)
    prefill_name = str(customer_doc.get("full_name") or profile.get("name") or "").strip()
    prefill_phone_country, prefill_phone_national = split_stored_phone(
        customer_doc.get("phone") or profile.get("phone", ""),
        delivery_meta["name"],
    )

    raw_addresses = CustomerRepository.get_saved_addresses(customer_doc["_id"])
    saved_addresses = []
    default_address_choice = "new"
    for idx, addr in enumerate(raw_addresses):
        enriched = enrich_address_for_display(addr)
        enriched["index"] = idx
        enriched["phone_display"] = format_gcc_phone_display(enriched.get("phone"))
        saved_addresses.append(enriched)
        if default_address_choice == "new" and enriched.get("is_structured"):
            default_address_choice = str(idx)

    checkout_token = str(uuid.uuid4())
    active_choice = default_address_choice
    if form is not None:
        active_choice = str(form.data.get("address_choice") or default_address_choice)

    form_values = {
        "full_name": form.data.get("full_name", prefill_name) if form is not None else prefill_name,
        "phone_country": form.data.get("phone_country", prefill_phone_country) if form is not None else prefill_phone_country,
        "phone": form.data.get("phone", prefill_phone_national) if form is not None else prefill_phone_national,
        "delivery_country": form.data.get("delivery_country", delivery_meta["name"]) if form is not None else delivery_meta["name"],
        "address_choice": active_choice,
        "address_label": form.data.get("address_label", "Home") if form is not None else "Home",
        "house_number": form.data.get("house_number", "") if form is not None else "",
        "road_number": form.data.get("road_number", "") if form is not None else "",
        "block_number": form.data.get("block_number", "") if form is not None else "",
        "area": form.data.get("area", "") if form is not None else "",
        "city": form.data.get("city", "") if form is not None else "",
        "country": form.data.get("country", delivery_meta["name"]) if form is not None else delivery_meta["name"],
        "payment_method": form.data.get("payment_method", "benefitpay") if form is not None else "benefitpay",
        "checkout_token": form.data.get("checkout_token", checkout_token) if form is not None else checkout_token,
    }

    return {
        "cart_items": cart_display,
        "cart_validation": cart_validation,
        "subtotal_bhd": totals["subtotal_bhd"],
        "delivery_fee_bhd": totals["delivery_fee_bhd"],
        "total_bhd": totals["total_bhd"],
        "free_threshold_bhd": totals["free_threshold_bhd"],
        "checkout_delivery_meta": delivery_meta,
        "delivery_countries_json": json.dumps(list(GCC_DELIVERY_COUNTRIES)),
        "saved_addresses": saved_addresses,
        "has_structured_saved_addresses": any(a.get("is_structured") for a in saved_addresses),
        "form_values": form_values,
        "form_errors": form.errors if form is not None else {},
        "checkout_errors": list(checkout_errors or []),
    }


def checkout_page_view(request: HttpRequest) -> HttpResponse:
    """
    Dedicated Customer Checkout Page (`GET /checkout/` & `POST /checkout/`).
    - NEVER redirects customers to Atelier Admin.
    - Unauthenticated visitors are redirected to `/account/login/?next=/checkout/` with cart preserved.
    - Validates mandatory structured delivery address, creates MongoDB order, deducts stock,
      saves structured address cleanly without duplicates, and redirects directly to `/account/?section=orders`.
    """
    customer_doc = _get_authenticated_customer_doc(request)
    if not customer_doc:
        request.session[POST_AUTH_NEXT_SESSION_KEY] = "/checkout/"
        request.session.modified = True
        messages.info(
            request,
            "Please sign in or create an account to complete your order. Your shopping cart is saved.",
        )
        return redirect("/account/login/?next=/checkout/")

    cart = _get_cart(request)
    if not cart:
        return redirect("orders:cart")

    cart_validation = CartRepository.validate_cart_items(cart)
    customer_oid = customer_doc["_id"]
    saved_addresses = CustomerRepository.get_saved_addresses(customer_oid)

    if request.method == "POST":
        if not cart_validation["valid"]:
            return render(
                request,
                "store/checkout.html",
                _build_checkout_context(
                    request,
                    customer_doc=customer_doc,
                    cart=cart,
                    cart_validation=cart_validation,
                    checkout_errors=[iss["message"] for iss in cart_validation.get("issues", [])],
                ),
                status=400,
            )

        selected_country_raw = (
            request.POST.get("delivery_country")
            or request.POST.get("country")
            or _get_selected_delivery_meta(request)["name"]
        )
        form = CheckoutForm(request.POST, saved_addresses=saved_addresses)
        if not form.is_valid():
            flat_errors: list[str] = []
            for field_errors in form.errors.values():
                for err in field_errors:
                    flat_errors.append(str(err))
            return render(
                request,
                "store/checkout.html",
                _build_checkout_context(
                    request,
                    customer_doc=customer_doc,
                    cart=cart,
                    cart_validation=cart_validation,
                    form=form,
                    checkout_errors=flat_errors,
                    delivery_country_override=selected_country_raw,
                ),
                status=400,
            )

        full_name = form.cleaned_data["full_name"]
        phone = form.cleaned_data["phone"]
        phone_country = form.cleaned_data.get("phone_country") or "BH"
        structured_address = dict(form.cleaned_data["structured_address"])
        formatted_address = form.cleaned_data["address"]
        delivery_country_name = form.cleaned_data.get("delivery_country") or structured_address.get("country") or "Bahrain"
        delivery_method = form.cleaned_data.get("delivery_method") or "delivery"
        payment_method = form.cleaned_data.get("payment_method") or "benefitpay"
        checkout_token = form.cleaned_data.get("checkout_token") or None

        delivery_meta = _persist_delivery_country(request, delivery_country_name)
        order_items = [
            {
                "product_id": entry["product_id"],
                "slug": entry.get("slug", ""),
                "name": entry.get("name", ""),
                "image": entry.get("image", ""),
                "colour": entry.get("colour", ""),
                "fabric": entry.get("fabric", ""),
                "cut": entry.get("cut", ""),
                "sleeves": entry.get("sleeves", ""),
                "include_shila": bool(entry.get("include_shila", False)),
                "shila_size": entry.get("shila_size", ""),
                "shila_colour": entry.get("shila_colour", ""),
                "buttons": entry.get("buttons", ""),
                "notes": entry.get("notes", ""),
                "quantity": entry.get("quantity", 1),
                "size": OrderRepository.resolve_order_item_size(entry) or "54",
                "size_mode": entry.get("size_mode", "standard"),
                "measurement_unit": entry.get("measurement_unit", "cm"),
                "custom_measurements": entry.get("custom_measurements") or {},
                "shila_colour_mode": entry.get("shila_colour_mode", "match"),
                "is_customised": bool(entry.get("is_customised")),
                "studio_spec": entry.get("studio_spec"),
                "rtw_details": entry.get("rtw_details"),
                "raw_selections": {
                    "colour": entry.get("colour", ""),
                    "fabric": entry.get("fabric", ""),
                    "size": OrderRepository.resolve_order_item_size(entry) or "54",
                    "sleeve_style": entry.get("sleeves", ""),
                },
            }
            for entry in cart
        ]

        try:
            order_doc = OrderRepository.create_order(
                customer_id=customer_oid,
                customer_snapshot={
                    "full_name": full_name,
                    "email": customer_doc.get("email", ""),
                    "phone": phone,
                    "phone_country": phone_country,
                    "country": delivery_meta["name"],
                    "address": formatted_address,
                    "address_details": structured_address,
                },
                cart_items=order_items,
                delivery_method=delivery_method,
                payment_method=payment_method,
                delivery_fee_bhd=delivery_meta["fee_bhd"],
                free_threshold_bhd=delivery_meta["free_over_bhd"],
                checkout_token=checkout_token,
            )
        except ValueError as exc:
            return render(
                request,
                "store/checkout.html",
                _build_checkout_context(
                    request,
                    customer_doc=customer_doc,
                    cart=cart,
                    cart_validation=cart_validation,
                    form=form,
                    checkout_errors=[str(exc)],
                    delivery_country_override=delivery_meta["name"],
                ),
                status=400,
            )

        # Auto-save used structured address to customer's MongoDB addresses without creating duplicates
        try:
            saved_entry = {
                "label": structured_address.get("label") or "Home",
                "recipient": full_name,
                "phone": phone,
                "phone_country": phone_country,
                "house_number": structured_address["house_number"],
                "road_number": structured_address["road_number"],
                "block_number": structured_address["block_number"],
                "area": structured_address["area"],
                "city": structured_address["city"],
                "country": structured_address["country"],
                "formatted_address": formatted_address,
            }
            CustomerRepository.upsert_saved_address(customer_oid, saved_entry)
        except Exception:
            pass

        _save_cart(request, [])
        request.session["luna_recent_order_number"] = order_doc["order_number"]
        request.session.modified = True
        return redirect(f"/account/?section=orders&placed={quote(order_doc['order_number'])}")

    return render(
        request,
        "store/checkout.html",
        _build_checkout_context(
            request,
            customer_doc=customer_doc,
            cart=cart,
            cart_validation=cart_validation,
        ),
    )


def checkout_view(request: HttpRequest) -> HttpResponse:
    """Legacy `/cart/checkout/` route — delegates directly to dedicated customer checkout."""
    return checkout_page_view(request)


def _active_wishlist_products_and_slugs(request: HttpRequest) -> tuple[list[dict], list[str]]:
    """Fetch deduplicated wishlist products from MongoDB, synchronizing slugs with active storefront catalog."""
    from apps.catalog.views import _enrich_storefront_product

    slugs = _get_wishlist(request)
    if not slugs:
        return [], []
    db = get_db()
    docs = list(
        db.products.find(
            {
                "slug": {"$in": slugs},
                "is_archived": {"$ne": True},
                "is_published": {"$ne": False},
            }
        )
    )
    by_slug = {str(d.get("slug") or ""): d for d in docs}
    ordered_active_slugs: list[str] = []
    products: list[dict] = []
    for s in slugs:
        if s in by_slug and s not in ordered_active_slugs:
            ordered_active_slugs.append(s)
            products.append(_enrich_storefront_product(by_slug[s]))
    if len(ordered_active_slugs) != len(slugs):
        _save_wishlist(request, ordered_active_slugs)
    return products, ordered_active_slugs


def wishlist_view(request: HttpRequest) -> HttpResponse:
    """Dedicated Wishlist page listing saved abayas persisted in MongoDB `carts`."""
    products, _ = _active_wishlist_products_and_slugs(request)
    return render(request, "store/wishlist.html", {"products": products})


@require_POST
def toggle_wishlist_view(request: HttpRequest, slug: str) -> HttpResponse:
    """Save or remove an abaya slug in MongoDB `carts.wishlist_slugs` (supports AJAX without page reload)."""
    clean_slug = str(slug or "").strip()[:80]
    wishlist = list(dict.fromkeys(_get_wishlist(request)))
    saved = False
    if clean_slug in wishlist:
        wishlist = [s for s in wishlist if s != clean_slug]
        saved = False
    elif clean_slug:
        wishlist.append(clean_slug)
        saved = True
    _save_wishlist(request, wishlist)

    _, active_slugs = _active_wishlist_products_and_slugs(request)
    wants_json = (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in (request.headers.get("Accept") or "")
    )
    if wants_json:
        return JsonResponse(
            {
                "ok": True,
                "saved": saved,
                "added": saved,
                "slug": clean_slug,
                "wishlist": active_slugs,
                "wishlist_slugs": active_slugs,
                "wishlist_count": len(active_slugs),
                "count": len(active_slugs),
            }
        )
    return _safe_referer_redirect(request, "orders:wishlist")


def _mask_contact_display(phone: str = "", email: str = "") -> tuple[str, str]:
    """Return `(display_contact, masked_contact)` for the OTP verification screen."""
    clean_phone = (phone or "").strip()
    if clean_phone:
        try:
            display = format_gcc_phone_display(clean_phone)
        except Exception:
            display = clean_phone
        digits = "".join(ch for ch in clean_phone if ch.isdigit())
        masked = f"+{digits[:3]} **** {digits[-4:]}" if len(digits) >= 7 else display
        return display, masked
    clean_email = (email or "").strip()
    if "@" in clean_email:
        local, domain = clean_email.split("@", 1)
        prefix = local[:2] if len(local) >= 2 else local[:1]
        masked = f"{prefix}***@{domain}"
        return clean_email, masked
    return "your registered contact", "your registered contact"


def _issue_pending_otp(
    request: HttpRequest,
    *,
    auth_result: dict,
    mode: str,
    next_url: str | None = None,
) -> dict:
    """
    Create a server-side pending OTP challenge in Django's MongoDB session.
    CRITICAL SECURITY INVARIANT:
      - Does NOT mark the user authenticated (`luna_is_authenticated = False`).
      - Clears any prior customer/admin session identifiers so protected routes stay blocked.
      - Keeps the guest session_key alive until OTP succeeds so guest cart & studio designs merge cleanly.
    """
    guest_session_key = _ensure_session_key(request)
    user_doc = auth_result["user"]
    display_contact, masked_contact = _mask_contact_display(
        phone=str(user_doc.get("phone") or ""),
        email=str(user_doc.get("email") or ""),
    )
    resolved_next = _sanitize_post_auth_next(
        request, next_url or request.session.get(POST_AUTH_NEXT_SESSION_KEY, "")
    )
    now_ts = int(time.time())
    pending_payload = {
        "mode": mode if mode in ("login", "signup") else "login",
        "account_type": auth_result["account_type"],
        "role": auth_result.get("role", "customer"),
        "user_id": str(user_doc["_id"]),
        "is_django_auth": bool(auth_result.get("is_django_auth", False)),
        "dj_backend": str(auth_result.get("dj_backend") or ""),
        "phone_display": display_contact,
        "masked_contact": masked_contact,
        "guest_session_key": guest_session_key,
        "next_url": resolved_next,
        "issued_at": now_ts,
        "expires_at": now_ts + OTP_TTL_SECONDS,
        "attempts": 0,
    }
    drain_messages(request)
    _clear_customer_session_state(request)
    clear_admin_session_state(request, clear_django_user=True)
    if resolved_next:
        request.session[POST_AUTH_NEXT_SESSION_KEY] = resolved_next
    request.session[PENDING_OTP_SESSION_KEY] = pending_payload
    request.session.modified = True
    return pending_payload


def _verify_pending_otp_code(request: HttpRequest, raw_code: str) -> tuple[bool, str, dict | None]:
    """
    Validate a submitted 5-digit OTP against the server-side pending OTP session.
    Never auto-verifies or accepts blank/wrong codes.
    """
    pending = request.session.get(PENDING_OTP_SESSION_KEY)
    if not isinstance(pending, dict) or not pending.get("user_id"):
        return False, "Your verification session has expired. Please sign in again.", None

    now_ts = int(time.time())
    if now_ts > int(pending.get("expires_at") or 0):
        request.session.pop(PENDING_OTP_SESSION_KEY, None)
        request.session.modified = True
        return False, "Verification code has expired. Please sign in again.", None

    attempts = int(pending.get("attempts") or 0)
    if attempts >= MAX_OTP_ATTEMPTS:
        request.session.pop(PENDING_OTP_SESSION_KEY, None)
        request.session.modified = True
        return False, "Too many invalid verification attempts. Please sign in again.", None

    code = "".join(ch for ch in str(raw_code or "") if ch.isdigit())
    # Constant-time comparison against temporary development OTP (replace with provider check in production)
    if len(code) != 5 or not hmac.compare_digest(code, DEV_OTP_CODE):
        pending["attempts"] = attempts + 1
        request.session[PENDING_OTP_SESSION_KEY] = pending
        request.session.modified = True
        remaining = max(0, MAX_OTP_ATTEMPTS - pending["attempts"])
        if remaining == 0:
            request.session.pop(PENDING_OTP_SESSION_KEY, None)
            request.session.modified = True
            return False, "Too many invalid verification attempts. Please sign in again.", None
        return False, "Invalid verification code. Please enter the 5-digit code (12345).", None

    request.session.pop(PENDING_OTP_SESSION_KEY, None)
    request.session.modified = True
    return True, "", pending


def _establish_admin_session(request: HttpRequest, admin_doc: dict) -> None:
    """Create an isolated administrator session (clearing any customer or Django-user session state)."""
    drain_messages(request)
    _clear_customer_session_state(request)
    clear_admin_session_state(request, clear_django_user=True)
    request.session.cycle_key()
    request.session[AUTH_SCOPE_SESSION_KEY] = ADMIN_AUTH_SCOPE
    request.session["luna_admin_id"] = str(admin_doc["_id"])
    request.session["luna_admin_role"] = admin_doc.get("role", "atelier_admin")
    request.session.modified = True


def _establish_customer_session(
    request: HttpRequest,
    customer_doc: dict,
    *,
    prior_guest_session_key: str = "",
    extra_guest_items: list[dict] | None = None,
    extra_guest_wishlist: list[str] | None = None,
) -> dict:
    """Create an isolated customer session, merging guest cart and studio designs into MongoDB without data loss."""
    current_session_key = _ensure_session_key(request)
    session_keys_to_merge: list[str] = []
    for sk in (prior_guest_session_key, current_session_key):
        clean_sk = str(sk or "").strip()
        if clean_sk and clean_sk not in session_keys_to_merge:
            session_keys_to_merge.append(clean_sk)

    for idx_sk, sk in enumerate(session_keys_to_merge):
        CartRepository.merge_guest_cart_into_customer(
            sk,
            customer_doc["_id"],
            extra_guest_items=extra_guest_items if idx_sk == len(session_keys_to_merge) - 1 else None,
            extra_guest_wishlist=extra_guest_wishlist if idx_sk == len(session_keys_to_merge) - 1 else None,
        )
        CustomDesignRepository.claim_guest_designs_for_customer(sk, customer_doc["_id"])

    if not session_keys_to_merge and (extra_guest_items or extra_guest_wishlist):
        CartRepository.merge_items_into_customer_cart(
            customer_doc["_id"],
            extra_guest_items or [],
            extra_guest_wishlist or [],
        )

    drain_messages(request)
    request.session.cycle_key()
    _clear_customer_session_state(request)
    clear_admin_session_state(request, clear_django_user=True)

    resolved_curr = resolve_currency_meta(
        customer_doc.get("currency") or request.session.get("luna_currency") or "BHD"
    )["code"]
    profile = {
        "name": customer_doc.get("full_name", "LUNA Member"),
        "email": customer_doc.get("email", ""),
        "phone": customer_doc.get("phone", ""),
        "referral_code": customer_doc.get("referral_code", ""),
        "country": customer_doc.get("country", "Bahrain"),
        "delivery_location": str(customer_doc.get("delivery_location") or "").strip(),
        "currency": resolved_curr,
        "language": "en",
    }
    request.session[AUTH_SCOPE_SESSION_KEY] = CUSTOMER_AUTH_SCOPE
    request.session["luna_customer_id"] = str(customer_doc["_id"])
    request.session["luna_profile"] = profile
    request.session["luna_currency"] = resolved_curr
    request.session["luna_is_authenticated"] = True
    request.session.modified = True
    return profile


def _finalize_pending_otp_session(
    request: HttpRequest,
    pending: dict,
    *,
    extra_guest_items: list[dict] | None = None,
    extra_guest_wishlist: list[str] | None = None,
) -> tuple[bool, str, dict | None]:
    """Establish the authenticated customer or admin session ONLY after OTP verification succeeds."""
    account_type = pending.get("account_type")
    user_id = str(pending.get("user_id") or "")

    if account_type == "admin":
        if pending.get("is_django_auth"):
            from django.contrib.auth import get_user_model, login as dj_login

            user_model = get_user_model()
            dj_user = user_model.objects.filter(pk=user_id).first()
            if not dj_user or not dj_user.is_active or not (dj_user.is_staff or dj_user.is_superuser):
                return False, "Administrator account is no longer active.", None
            backend = pending.get("dj_backend") or settings.AUTHENTICATION_BACKENDS[0]
            drain_messages(request)
            _clear_customer_session_state(request)
            clear_admin_session_state(request, clear_django_user=False)
            dj_login(request, dj_user, backend=backend)
            request.session[AUTH_SCOPE_SESSION_KEY] = ADMIN_AUTH_SCOPE
            request.session.modified = True
            return (
                True,
                "",
                {
                    "role": "admin",
                    "admin_role": "super_admin" if dj_user.is_superuser else "atelier_admin",
                    "redirect_url": "/atelier-admin/dashboard/",
                    "user": {
                        "full_name": str(dj_user.get_full_name() or dj_user.username).strip(),
                        "username": dj_user.username,
                    },
                },
            )

        admin_doc = AdminUserRepository.get_admin_by_id(user_id)
        if not admin_doc:
            return False, "Administrator account is no longer active.", None
        request.session.pop(POST_AUTH_NEXT_SESSION_KEY, None)
        _establish_admin_session(request, admin_doc)
        return (
            True,
            "",
            {
                "role": "admin",
                "admin_role": admin_doc.get("role", "atelier_admin"),
                "redirect_url": "/atelier-admin/dashboard/",
                "user": {
                    "full_name": admin_doc.get("full_name", "LUNA Admin"),
                    "username": admin_doc.get("username", ""),
                },
            },
        )

    customer_oid = parse_object_id(user_id)
    customer_doc = CustomerRepository.get_by_id(customer_oid) if customer_oid else None
    if not customer_doc or not customer_doc.get("is_active", True):
        return False, "Customer account could not be verified.", None
    safe_next = _sanitize_post_auth_next(
        request, pending.get("next_url") or request.session.pop(POST_AUTH_NEXT_SESSION_KEY, "")
    )
    request.session.pop(POST_AUTH_NEXT_SESSION_KEY, None)
    profile = _establish_customer_session(
        request,
        customer_doc,
        prior_guest_session_key=str(pending.get("guest_session_key") or ""),
        extra_guest_items=extra_guest_items,
        extra_guest_wishlist=extra_guest_wishlist,
    )
    return (
        True,
        "",
        {
            "role": "customer",
            "redirect_url": safe_next or "/account/",
            "customer_doc": customer_doc,
            "profile": profile,
        },
    )


def _authenticate_unified_request(request: HttpRequest, identifier: str, password: str) -> dict | None:
    """
    Unified server-side credential check (Step 1 of 2 — does NOT grant session before OTP):
      1. MongoDB `admin_users` (active + authorised role, PBKDF2) -> admin
      2. Django MongoDB staff/superuser (`auth_user`, username or email) -> admin
      3. MongoDB `customers` (active + PBKDF2 password hash) -> customer
    If an identifier belongs to `admin_users`, it is NEVER authenticated as a customer.
    """
    from django.contrib.auth import authenticate as dj_authenticate, get_user_model

    from apps.core.repositories import UnifiedAuthRepository

    result = UnifiedAuthRepository.authenticate(identifier, password)
    if result:
        return result

    # If the email/username exists in `admin_users` (wrong password or inactive), stop immediately
    if AdminUserRepository.find_by_identifier(identifier):
        return None

    clean_ident = identifier.strip()
    dj_user = dj_authenticate(request, username=clean_ident, password=password)
    if dj_user is None and "@" in clean_ident:
        user_model = get_user_model()
        matched = user_model.objects.filter(email__iexact=clean_ident).first()
        if matched is not None:
            dj_user = dj_authenticate(request, username=matched.get_username(), password=password)

    if dj_user is not None and dj_user.is_active and (dj_user.is_staff or dj_user.is_superuser):
        # NOTE: Do NOT call dj_login() yet — wait until mandatory OTP verification passes!
        return {
            "account_type": "admin",
            "role": "super_admin" if dj_user.is_superuser else "atelier_admin",
            "user": {
                "_id": str(dj_user.pk),
                "username": dj_user.username,
                "email": dj_user.email,
                "full_name": dj_user.get_full_name() or dj_user.username,
                "role": "super_admin" if dj_user.is_superuser else "atelier_admin",
                "is_active": True,
            },
            "is_django_auth": True,
            "dj_backend": getattr(dj_user, "backend", settings.AUTHENTICATION_BACKENDS[0]),
        }
    return None


def login_view(request: HttpRequest) -> HttpResponse:
    """
    Sign-In view with strict separation between customer checkout flow and Atelier Admin:
    - Proceeding to checkout NEVER redirects to `/atelier-admin/`.
    - Step 1 validates PBKDF2 credentials server-side -> Step 2 mandatory 5-digit OTP (`12345`).
    """
    from apps.atelier_admin.auth import get_authenticated_admin

    raw_next = request.POST.get("next") if request.method == "POST" else request.GET.get("next")
    safe_next = _sanitize_post_auth_next(request, raw_next)
    if safe_next:
        request.session[POST_AUTH_NEXT_SESSION_KEY] = safe_next
        request.session.modified = True
    else:
        safe_next = _sanitize_post_auth_next(request, request.session.get(POST_AUTH_NEXT_SESSION_KEY, ""))
    checkout_auth_required = safe_next.startswith("/checkout/") or safe_next.startswith("/cart/")

    if request.session.get("luna_is_authenticated") and _get_authenticated_customer_doc(request):
        request.session.pop(POST_AUTH_NEXT_SESSION_KEY, None)
        return redirect(safe_next or "orders:account")

    # Only redirect an already-logged-in admin when NOT in a customer checkout/account flow
    if not safe_next and get_authenticated_admin(request):
        return redirect("/atelier-admin/dashboard/")

    if request.method == "POST":
        from .forms import UnifiedLoginForm

        form = UnifiedLoginForm(request.POST)
        if not form.is_valid():
            messages.error(request, "Invalid email or password.")
            return render(
                request,
                "store/login.html",
                {
                    "form": form,
                    "identifier": request.POST.get("identifier", ""),
                    "next_url": safe_next,
                    "checkout_auth_required": checkout_auth_required,
                },
            )

        identifier = form.cleaned_data["identifier"]
        password = form.cleaned_data["password"]
        auth_result = _authenticate_unified_request(request, identifier, password)

        if not auth_result:
            # Generic message — never reveal whether identifier belongs to admin or customer
            messages.error(request, "Invalid email or password.")
            return render(
                request,
                "store/login.html",
                {
                    "form": form,
                    "identifier": request.POST.get("identifier", ""),
                    "next_url": safe_next,
                    "checkout_auth_required": checkout_auth_required,
                },
            )

        # Prevent customer checkout sign-in from bouncing into Atelier Admin
        if checkout_auth_required and auth_result.get("account_type") == "admin":
            messages.error(
                request,
                "Please sign in with a customer account to complete checkout. Atelier Admin accounts are restricted to /atelier-admin/login/.",
            )
            return render(
                request,
                "store/login.html",
                {
                    "form": form,
                    "identifier": request.POST.get("identifier", ""),
                    "next_url": safe_next,
                    "checkout_auth_required": checkout_auth_required,
                },
            )

        _issue_pending_otp(request, auth_result=auth_result, mode="login", next_url=safe_next)
        return redirect("orders:otp_verify")

    from .forms import UnifiedLoginForm

    return render(
        request,
        "store/login.html",
        {
            "form": UnifiedLoginForm(),
            "next_url": safe_next,
            "checkout_auth_required": checkout_auth_required,
        },
    )


def signup_view(request: HttpRequest) -> HttpResponse:
    """Customer registration with PBKDF2 password hashing + mandatory OTP verification."""
    raw_next = request.POST.get("next") if request.method == "POST" else request.GET.get("next")
    safe_next = _sanitize_post_auth_next(request, raw_next)
    if safe_next:
        request.session[POST_AUTH_NEXT_SESSION_KEY] = safe_next
        request.session.modified = True
    else:
        safe_next = _sanitize_post_auth_next(request, request.session.get(POST_AUTH_NEXT_SESSION_KEY, ""))
    checkout_auth_required = safe_next.startswith("/checkout/") or safe_next.startswith("/cart/")

    if request.session.get("luna_is_authenticated") and _get_authenticated_customer_doc(request):
        request.session.pop(POST_AUTH_NEXT_SESSION_KEY, None)
        return redirect(safe_next or "orders:account")

    if request.method == "POST":
        form = CustomerSignupForm(request.POST)
        if not form.is_valid():
            for field_errors in form.errors.values():
                for err in field_errors:
                    messages.error(request, err)
            return render(
                request,
                "store/signup.html",
                {
                    "form": form,
                    "gcc_countries": GCC_COUNTRIES,
                    "full_name": request.POST.get("full_name", ""),
                    "email": request.POST.get("email", ""),
                    "country_code": request.POST.get("country_code", "BH"),
                    "mobile": request.POST.get("mobile", ""),
                    "referral_code": request.POST.get("referral_code", ""),
                    "next_url": safe_next,
                    "checkout_auth_required": checkout_auth_required,
                },
            )

        phone_e164 = form.cleaned_data["phone_e164"]
        phone_country = form.cleaned_data["phone_country"]
        try:
            customer_doc = CustomerRepository.register_customer(
                full_name=form.cleaned_data["full_name"],
                email=form.cleaned_data["email"],
                phone_display=phone_e164,
                phone_country=phone_country,
                password=form.cleaned_data["password"],
                referral_code=form.cleaned_data.get("referral_code", ""),
            )
        except ValueError as exc:
            messages.error(request, str(exc))
            return render(
                request,
                "store/signup.html",
                {
                    "form": form,
                    "gcc_countries": GCC_COUNTRIES,
                    "full_name": request.POST.get("full_name", ""),
                    "email": request.POST.get("email", ""),
                    "country_code": phone_country,
                    "mobile": request.POST.get("mobile", ""),
                    "referral_code": request.POST.get("referral_code", ""),
                    "next_url": safe_next,
                    "checkout_auth_required": checkout_auth_required,
                },
            )

        _issue_pending_otp(
            request,
            auth_result={"account_type": "customer", "role": "customer", "user": customer_doc},
            mode="signup",
            next_url=safe_next,
        )
        return redirect("orders:otp_verify")

    return render(
        request,
        "store/signup.html",
        {
            "form": CustomerSignupForm(),
            "gcc_countries": GCC_COUNTRIES,
            "country_code": "BH",
            "next_url": safe_next,
            "checkout_auth_required": checkout_auth_required,
        },
    )


def otp_verify_view(request: HttpRequest) -> HttpResponse:
    """Step 2 of 2: Mandatory 5-digit OTP verification before establishing customer/admin session."""
    pending = request.session.get(PENDING_OTP_SESSION_KEY)
    if not isinstance(pending, dict) or not pending.get("user_id"):
        return redirect("orders:login")

    if request.method == "POST":
        raw_code = request.POST.get("otp_code") or "".join(
            str(request.POST.get(f"d{i}", "")).strip() for i in range(5)
        )
        ok, err_msg, verified_pending = _verify_pending_otp_code(request, raw_code)
        if not ok or not verified_pending:
            messages.error(request, err_msg)
            if not request.session.get(PENDING_OTP_SESSION_KEY):
                return redirect("orders:login")
            return render(
                request,
                "store/otp.html",
                {
                    "pending": request.session.get(PENDING_OTP_SESSION_KEY),
                    "phone_display": pending.get("masked_contact") or pending.get("phone_display", ""),
                    "demo_otp": DEV_OTP_CODE,
                },
            )

        fin_ok, fin_err, fin_data = _finalize_pending_otp_session(request, verified_pending)
        if not fin_ok or not fin_data:
            messages.error(request, fin_err or "Authentication could not be completed.")
            return redirect("orders:login")

        if fin_data["role"] == "admin":
            drain_messages(request)
            admin_info = fin_data.get("user") or {}
            admin_display_name = str(
                admin_info.get("full_name") or admin_info.get("username") or "Administrator"
            ).strip()
            messages.success(
                request,
                f"Welcome back, {admin_display_name}.",
                extra_tags="admin_portal",
            )
            return redirect(fin_data["redirect_url"])

        profile = fin_data["profile"]
        if verified_pending.get("mode") == "signup":
            greeting_text = f"Welcome to LUNA ABAYAS, {profile['name']}."
        else:
            greeting_text = f"Welcome back, {profile['name']}."
        redirect_target = fin_data.get("redirect_url") or "orders:account"
        if redirect_target == "orders:account" or str(redirect_target).startswith("/account"):
            request.session["luna_account_inline_notice"] = {
                "section": "profile",
                "text": greeting_text,
                "kind": "success",
            }
            request.session.modified = True
        else:
            messages.success(request, greeting_text, extra_tags="storefront")
        return redirect(redirect_target)

    return render(
        request,
        "store/otp.html",
        {
            "pending": pending,
            "phone_display": pending.get("masked_contact") or pending.get("phone_display", ""),
            "demo_otp": DEV_OTP_CODE,
        },
    )


@require_POST
def otp_resend_view(request: HttpRequest) -> HttpResponse:
    """Refresh server-side pending OTP timestamp & attempt counter."""
    pending = request.session.get(PENDING_OTP_SESSION_KEY)
    if not isinstance(pending, dict) or not pending.get("user_id"):
        messages.error(request, "Your verification session expired. Please sign in again.")
        return redirect("orders:login")

    now_ts = int(time.time())
    pending["issued_at"] = now_ts
    pending["expires_at"] = now_ts + OTP_TTL_SECONDS
    pending["attempts"] = 0
    request.session[PENDING_OTP_SESSION_KEY] = pending
    request.session.modified = True
    messages.info(request, f"Verification code resent (Temporary Dev OTP: {DEV_OTP_CODE}).")
    return redirect("orders:otp_verify")


@require_POST
def logout_view(request: HttpRequest) -> HttpResponse:
    """Log out customer account and invalidate all customer/admin session markers cleanly."""
    drain_messages(request)
    _clear_customer_session_state(request)
    clear_admin_session_state(request, clear_django_user=True)
    request.session.cycle_key()
    request.session.modified = True
    messages.info(request, "You have been logged out.", extra_tags="storefront")
    return redirect("orders:login")


def account_view(request: HttpRequest) -> HttpResponse:
    """Customer Account Hub backed by MongoDB `customers`, `orders`, and `carts`."""
    cust_doc = _get_authenticated_customer_doc(request)
    if not cust_doc:
        # Clear any stale or incomplete session flags and always require real customer authentication
        _clear_customer_session_state(request)
        request.session[POST_AUTH_NEXT_SESSION_KEY] = "/account/"
        request.session.modified = True
        return redirect("/account/login/?next=/account/")

    customer_oid = cust_doc["_id"]
    profile = _get_profile(request)
    # Never cache or read saved addresses from session storage; always fetch strictly for `customer_oid`.
    if "luna_addresses" in request.session:
        request.session.pop("luna_addresses", None)
        request.session.modified = True
    addresses = CustomerRepository.get_saved_addresses(customer_oid)

    allowed_sections = {
        "profile",
        "orders",
        "tracking",
        "addresses",
        "wishlist",
        "support",
        "location",
        "currency",
        "about",
    }
    raw_section = str(request.GET.get("section", "profile") or "profile").strip().lower()
    active_section = raw_section if raw_section in allowed_sections else "profile"

    def _set_inline_notice(section_key: str, text: str, kind: str = "success") -> None:
        request.session["luna_account_inline_notice"] = {
            "section": section_key,
            "text": text,
            "kind": kind,
        }

    if request.method == "POST":
        action = request.POST.get("action", "")
        if action in ("save_profile", "save_personal_info"):
            form = CustomerProfileForm(request.POST)
            if form.is_valid():
                next_name = form.cleaned_data["name"]
                next_email = form.cleaned_data["email"]
                next_phone = form.cleaned_data["phone"]
                next_phone_country = form.cleaned_data.get("phone_country", "BH")
                try:
                    CustomerRepository.update_customer(
                        customer_oid,
                        {
                            "full_name": next_name,
                            "email": next_email,
                            "phone": next_phone,
                            "phone_country": next_phone_country,
                        },
                    )
                    profile["name"] = next_name
                    profile["email"] = next_email
                    profile["phone"] = next_phone
                    profile["phone_country"] = next_phone_country
                    request.session["luna_profile"] = profile
                    _set_inline_notice("profile", "Profile details saved.")
                except ValueError as exc:
                    _set_inline_notice("profile", str(exc), kind="error")
            else:
                first_err = next(iter(next(iter(form.errors.values()))), "Please check your profile details.")
                _set_inline_notice("profile", str(first_err), kind="error")
            active_section = "profile"

        elif action == "save_address":
            form = CustomerAddressForm(request.POST)
            if form.is_valid():
                target_address_id = str(
                    form.cleaned_data.get("address_id") or request.POST.get("address_id") or ""
                ).strip()
                edit_idx = form.cleaned_data.get("edit_index")
                if edit_idx is None:
                    edit_idx = -1
                structured = form.cleaned_data["structured_address"]
                addr = {
                    "label": form.cleaned_data["label"],
                    "recipient": form.cleaned_data["recipient"],
                    "phone": form.cleaned_data["phone"],
                    "phone_country": form.cleaned_data.get("phone_country", "BH"),
                    "house_number": structured["house_number"],
                    "road_number": structured["road_number"],
                    "block_number": structured["block_number"],
                    "area": structured["area"],
                    "city": structured["city"],
                    "country": structured["country"],
                    "formatted_address": structured["formatted_address"],
                }
                try:
                    if target_address_id:
                        updated, addresses = CustomerRepository.update_saved_address(
                            customer_oid, addr, address_id=target_address_id
                        )
                        if updated:
                            _set_inline_notice("addresses", "Delivery address updated.")
                        else:
                            _set_inline_notice("addresses", "Address not found for your account.", kind="error")
                    elif edit_idx >= 0:
                        updated, addresses = CustomerRepository.update_saved_address(
                            customer_oid, addr, index=edit_idx
                        )
                        if updated:
                            _set_inline_notice("addresses", "Delivery address updated.")
                        else:
                            _set_inline_notice("addresses", "Address not found for your account.", kind="error")
                    else:
                        addresses = CustomerRepository.upsert_saved_address(customer_oid, addr)
                        _set_inline_notice("addresses", "Delivery address saved.")
                except ValueError as exc:
                    _set_inline_notice("addresses", str(exc), kind="error")
            else:
                first_err = next(iter(next(iter(form.errors.values()))), "Please fill in all required address fields.")
                _set_inline_notice("addresses", str(first_err), kind="error")
            active_section = "addresses"

        elif action == "delete_address":
            target_address_id = str(request.POST.get("address_id") or "").strip()
            try:
                del_idx = int(request.POST.get("delete_index", "-1"))
            except (TypeError, ValueError):
                del_idx = -1
            if target_address_id:
                deleted, addresses = CustomerRepository.delete_saved_address(
                    customer_oid, address_id=target_address_id
                )
            elif del_idx >= 0:
                deleted, addresses = CustomerRepository.delete_saved_address(
                    customer_oid, index=del_idx
                )
            else:
                deleted = False
            if deleted:
                _set_inline_notice("addresses", "Delivery address removed.", kind="info")
            else:
                _set_inline_notice("addresses", "Address not found for your account.", kind="error")
            active_section = "addresses"

        elif action == "save_location":
            selected_country = resolve_delivery_country(request.POST.get("country", "Bahrain"))["name"]
            delivery_loc = request.POST.get("delivery_location", "").strip()[:160]
            profile["country"] = selected_country
            profile["delivery_location"] = delivery_loc
            request.session["luna_profile"] = profile
            request.session["luna_delivery_country"] = selected_country
            CustomerRepository.update_customer(
                customer_oid,
                {"country": selected_country, "delivery_location": delivery_loc},
            )
            _set_inline_notice("location", f"Delivery country updated to {selected_country}.")
            active_section = "location"

        elif action == "save_currency":
            raw_curr = request.POST.get("currency", "BHD").strip().upper()
            meta = resolve_currency_meta(raw_curr)
            code = str(meta["code"])
            profile["currency"] = code
            request.session["luna_profile"] = profile
            request.session["luna_currency"] = code
            CustomerRepository.update_customer(customer_oid, {"currency": code})
            _set_inline_notice("currency", f"Display currency updated to {code}.")
            active_section = "currency"

        request.session.modified = True
        return redirect(f"{request.path}?section={active_section}")

    orders = []
    raw_orders = [
        _serialize_customer_order(o)
        for o in OrderRepository.get_customer_orders(customer_oid)
    ]
    for ord_doc in raw_orders:
        if not ord_doc:
            continue
        enriched_items = []
        for raw_it in ord_doc.get("items") or []:
            norm_it = OrderRepository.normalize_order_item(raw_it)
            norm_it["viewer_json"] = _build_order_item_viewer_json(ord_doc, norm_it)
            enriched_items.append(norm_it)
        ord_doc["items"] = enriched_items
        ord_doc["canonical_status"] = OrderRepository.get_canonical_status_label(ord_doc.get("status"))
        ord_doc["tracking_stage_index"] = OrderRepository.get_tracking_stage_index(ord_doc.get("status"))
        ord_doc["is_cancelled"] = OrderRepository.is_cancelled_status(ord_doc.get("status"))
        ord_doc["cancelled_at"] = None
        if ord_doc["is_cancelled"]:
            for hist in reversed(ord_doc.get("status_history") or []):
                if OrderRepository.is_cancelled_status(hist.get("status")):
                    ord_doc["cancelled_at"] = hist.get("updated_at")
                    break
            if not ord_doc["cancelled_at"]:
                ord_doc["cancelled_at"] = ord_doc.get("updated_at") or ord_doc.get("created_at")
        orders.append(ord_doc)

    tracked_order_no = request.GET.get("track_order", "").strip()
    tracked_order = None
    if tracked_order_no and orders:
        tracked_order = next((o for o in orders if o["order_number"] == tracked_order_no), None)
    elif orders:
        tracked_order = next((o for o in orders if not o.get("is_cancelled")), None)

    tracked_stage_index = (
        OrderRepository.get_tracking_stage_index(tracked_order.get("status"))
        if tracked_order
        else -1
    )
    tracked_canonical_status = (
        OrderRepository.get_canonical_status_label(tracked_order.get("status"))
        if tracked_order
        else ""
    )

    wishlist_products, active_wishlist_slugs = _active_wishlist_products_and_slugs(request)

    whatsapp_digits = getattr(settings, "WHATSAPP_BUSINESS_NUMBER", "97337755046")
    whatsapp_display = (
        f"+{whatsapp_digits[:3]} {whatsapp_digits[3:]}"
        if whatsapp_digits.startswith("973") and len(whatsapp_digits) == 11
        else f"+{whatsapp_digits}"
    )
    support_order_no = request.GET.get("order", "").strip()
    whatsapp_message = (
        f"Hello LUNA, I need assistance with my order {support_order_no}."
        if support_order_no
        else "Hello LUNA, I need assistance with my order."
    )
    whatsapp_url = f"https://wa.me/{whatsapp_digits}?text={quote(whatsapp_message)}"

    profile_phone_country, profile_phone_national = split_stored_phone(
        profile.get("phone"), profile.get("country", "BH")
    )
    profile_display = dict(profile)
    profile_display["phone_display"] = format_gcc_phone_display(profile.get("phone"))

    enriched_addresses = []
    for addr in addresses:
        enriched = enrich_address_for_display(addr)
        addr_country, addr_national = split_stored_phone(enriched.get("phone"), profile_phone_country)
        enriched["phone_display"] = format_gcc_phone_display(enriched.get("phone"))
        enriched["phone_country_iso"] = addr_country
        enriched["phone_national"] = addr_national
        enriched_addresses.append(enriched)

    inline_notice = request.session.pop("luna_account_inline_notice", None)
    recent_order_number = request.session.pop("luna_recent_order_number", "")
    placed_order_number = str(request.GET.get("placed") or recent_order_number or "").strip()
    if inline_notice is not None or recent_order_number:
        request.session.modified = True

    return render(
        request,
        "store/account.html",
        {
            "active_section": active_section,
            "profile": profile_display,
            "profile_phone_country": profile_phone_country,
            "profile_phone_national": profile_phone_national,
            "gcc_countries": GCC_COUNTRIES,
            "addresses": enriched_addresses,
            "orders": orders,
            "orders_count": len(orders),
            "tracked_order": tracked_order,
            "tracking_stages": OrderRepository.TRACKING_STAGES,
            "tracked_stage_index": tracked_stage_index,
            "tracked_canonical_status": tracked_canonical_status,
            "wishlist_products": wishlist_products,
            "wishlist_count": len(active_wishlist_slugs),
            "inline_notice": inline_notice,
            "placed_order_number": placed_order_number,
            "whatsapp_display": whatsapp_display,
            "whatsapp_message": whatsapp_message,
            "whatsapp_url": whatsapp_url,
            "support_order_no": support_order_no,
        },
    )


def customer_order_detail_view(request: HttpRequest, order_number: str) -> HttpResponse:
    """Ownership-checked customer order detail redirect."""
    customer_oid = _current_customer_oid(request)
    if not customer_oid:
        return redirect("orders:login")
    order = OrderRepository.get_customer_order_by_number(order_number, customer_oid)
    if not order:
        raise Http404("Order not found.")
    if OrderRepository.is_cancelled_status(order.get("status")):
        return redirect("/account/?section=orders")
    return redirect(f"/account/?section=tracking&track_order={quote(order_number)}")


@require_POST
def cancel_order_view(request: HttpRequest, order_number: str) -> HttpResponse:
    """Allow an authenticated customer to cancel their own cancellable order."""
    customer_oid = _current_customer_oid(request)
    if not customer_oid:
        return redirect("orders:login")
    ok, msg = OrderRepository.cancel_customer_order(order_number, customer_oid)
    if ok:
        messages.success(request, msg)
    else:
        messages.error(request, msg)
    return redirect("/account/?section=orders")


# ==============================================================================
# JSON APIs for Unified Auth, Storefront Cart, Design Studio, Checkout & Orders
# ==============================================================================
def _parse_json_body(request: HttpRequest) -> dict:
    try:
        raw = request.body.decode("utf-8") if request.body else "{}"
        parsed = json.loads(raw or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, UnicodeDecodeError):
        return {}


def _serialize_customer_payload(customer_doc: dict | None) -> dict:
    if not customer_doc:
        return {}
    safe = serialize_doc(dict(customer_doc)) or {}
    safe.pop("password_hash", None)
    return {
        "id": safe.get("_id", ""),
        "name": safe.get("full_name", "LUNA Member"),
        "email": safe.get("email", ""),
        "phone": safe.get("phone", ""),
        "role": "customer",
        "referralCode": safe.get("referral_code", ""),
        "country": safe.get("country", "Bahrain"),
        "deliveryLocation": str(safe.get("delivery_location") or "").strip(),
        "currency": resolve_currency_meta(safe.get("currency", "BHD"))["code"],
        "addresses": safe.get("addresses") or [],
    }


def api_csrf_view(request: HttpRequest) -> JsonResponse:
    """Issue a CSRF token cookie for storefront JavaScript requests."""
    from django.middleware.csrf import get_token

    token = get_token(request)
    return JsonResponse({"csrfToken": token})


@require_POST
def api_auth_login_view(request: HttpRequest) -> JsonResponse:
    """
    Unified JSON Sign-In API (Step 1 of 2):
      - Validates email/username + PBKDF2 password against MongoDB (`admin_users` vs `customers`).
      - Does NOT establish an authenticated session until mandatory 5-digit OTP (`12345`) is verified.
      - Never exposes admin hashes or leaks whether an account exists.
    """
    payload = _parse_json_body(request)
    identifier = str(payload.get("identifier") or payload.get("email") or "").strip()
    password = str(payload.get("password") or "")

    if not identifier or not password:
        return JsonResponse({"authenticated": False, "error": "Invalid email or password."}, status=401)

    auth_result = _authenticate_unified_request(request, identifier, password)
    if not auth_result:
        return JsonResponse({"authenticated": False, "error": "Invalid email or password."}, status=401)

    safe_next = _sanitize_post_auth_next(request, payload.get("next"))
    pending = _issue_pending_otp(request, auth_result=auth_result, mode="login", next_url=safe_next)
    return JsonResponse(
        {
            "authenticated": False,
            "requires_otp": True,
            "mode": "login",
            "phone_display": pending["masked_contact"],
            "masked_phone": pending["masked_contact"],
            "dev_otp": DEV_OTP_CODE,
            "next": pending.get("next_url", ""),
            "message": "Please enter the 5-digit verification code to complete sign in.",
        },
        status=200,
    )


@require_POST
def api_auth_signup_view(request: HttpRequest) -> JsonResponse:
    """
    Customer registration JSON API (Step 1 of 2):
      - Registers customer with PBKDF2 password hashing (strictly role='customer').
      - Issues mandatory 5-digit OTP verification challenge before establishing the session
        and merging any guest cart or saved bespoke designs.
    """
    payload = _parse_json_body(request)
    full_name = str(payload.get("full_name") or payload.get("name") or "").strip()
    email = str(payload.get("email") or "").strip().lower()
    country_code = str(payload.get("country_code") or "+973").strip()
    mobile = str(payload.get("mobile") or payload.get("phone") or "").strip()
    password = str(payload.get("password") or "")
    referral_code = str(payload.get("referral_code") or "").strip()
    safe_next = _sanitize_post_auth_next(request, payload.get("next"))

    if len(full_name) < 2:
        return JsonResponse({"authenticated": False, "error": "Please enter your full name."}, status=400)

    try:
        validated_phone = validate_gcc_mobile_number(mobile, country_code or None)
    except PhoneValidationError as exc:
        return JsonResponse({"authenticated": False, "error": str(exc)}, status=400)

    try:
        customer_doc = CustomerRepository.register_customer(
            full_name=full_name,
            email=email,
            phone_display=validated_phone["e164"],
            phone_country=validated_phone["country_iso"],
            password=password,
            referral_code=referral_code,
        )
    except ValueError as exc:
        return JsonResponse({"authenticated": False, "error": str(exc)}, status=400)

    pending = _issue_pending_otp(
        request,
        auth_result={"account_type": "customer", "role": "customer", "user": customer_doc},
        mode="signup",
        next_url=safe_next,
    )
    return JsonResponse(
        {
            "authenticated": False,
            "requires_otp": True,
            "mode": "signup",
            "phone_display": pending["masked_contact"],
            "masked_phone": pending["masked_contact"],
            "dev_otp": DEV_OTP_CODE,
            "next": pending.get("next_url", ""),
            "message": "Account created. Enter the 5-digit verification code to activate your session.",
        },
        status=201,
    )


@require_POST
def api_auth_otp_verify_view(request: HttpRequest) -> JsonResponse:
    """
    Mandatory OTP Verification JSON API (Step 2 of 2):
      - Validates the 5-digit code (`12345` in development) against the server-side pending OTP session.
      - Only upon success establishes the authenticated customer/admin session, merges legitimate
        guest cart items & claims guest bespoke designs, and rotates the session ID.
    """
    payload = _parse_json_body(request)
    otp_code = str(payload.get("otp_code") or payload.get("code") or "").strip()
    raw_guest_items = payload.get("guest_cart_items")
    extra_guest_items = raw_guest_items if isinstance(raw_guest_items, list) else None
    raw_guest_wishlist = payload.get("guest_wishlist")
    extra_guest_wishlist = (
        [str(s).strip() for s in raw_guest_wishlist if str(s).strip()]
        if isinstance(raw_guest_wishlist, list)
        else None
    )

    ok, err_msg, verified_pending = _verify_pending_otp_code(request, otp_code)
    if not ok or not verified_pending:
        status_code = 401 if "expired" in err_msg.lower() or "too many" in err_msg.lower() else 400
        return JsonResponse({"ok": False, "authenticated": False, "error": err_msg}, status=status_code)

    fin_ok, fin_err, fin_data = _finalize_pending_otp_session(
        request,
        verified_pending,
        extra_guest_items=extra_guest_items,
        extra_guest_wishlist=extra_guest_wishlist,
    )
    if not fin_ok or not fin_data:
        return JsonResponse(
            {"ok": False, "authenticated": False, "error": fin_err or "Verification failed."},
            status=401,
        )

    if fin_data["role"] == "admin":
        return JsonResponse(
            {
                "ok": True,
                "authenticated": True,
                "role": "admin",
                "admin_role": fin_data["admin_role"],
                "redirect_url": fin_data["redirect_url"],
                "user": fin_data["user"],
            },
            status=200,
        )

    customer_doc = fin_data["customer_doc"]
    orders = [_serialize_customer_order(o) for o in OrderRepository.get_customer_orders(customer_doc["_id"])]
    cart = _get_cart(request)
    totals = _compute_cart_totals(cart)
    validation = CartRepository.validate_cart_items(cart)
    return JsonResponse(
        {
            "ok": True,
            "authenticated": True,
            "role": "customer",
            "redirect_url": fin_data.get("redirect_url") or "/account/",
            "user": _serialize_customer_payload(customer_doc),
            "orders": orders,
            "cart": {"items": cart, **totals, "validation": validation},
            "wishlist": _get_wishlist(request),
        },
        status=200,
    )


@require_POST
def api_auth_otp_resend_view(request: HttpRequest) -> JsonResponse:
    """Refresh server-side pending OTP window & attempts (temporary development code 12345)."""
    pending = request.session.get(PENDING_OTP_SESSION_KEY)
    if not isinstance(pending, dict) or not pending.get("user_id"):
        return JsonResponse(
            {"ok": False, "error": "Your verification session has expired. Please sign in again."},
            status=400,
        )
    now_ts = int(time.time())
    pending["issued_at"] = now_ts
    pending["expires_at"] = now_ts + OTP_TTL_SECONDS
    pending["attempts"] = 0
    request.session[PENDING_OTP_SESSION_KEY] = pending
    request.session.modified = True
    return JsonResponse(
        {
            "ok": True,
            "dev_otp": DEV_OTP_CODE,
            "phone_display": pending.get("masked_contact", ""),
            "message": f"Verification code refreshed (Temporary Dev OTP: {DEV_OTP_CODE}).",
        },
        status=200,
    )


@require_POST
def api_auth_logout_view(request: HttpRequest) -> JsonResponse:
    """Invalidate current authenticated session cleanly."""
    from django.contrib.auth import logout as dj_logout

    drain_messages(request)
    _clear_customer_session_state(request)
    clear_admin_session_state(request, clear_django_user=False)
    if getattr(request, "user", None) and request.user.is_authenticated:
        dj_logout(request)
    else:
        request.session.flush()
    return JsonResponse({"authenticated": False, "ok": True})


def api_auth_me_view(request: HttpRequest) -> JsonResponse:
    """Return authenticated customer profile/orders/cart (or safe admin redirect notice)."""
    from apps.atelier_admin.auth import get_authenticated_admin

    admin_user = get_authenticated_admin(request)
    if admin_user and not request.session.get("luna_is_authenticated"):
        return JsonResponse(
            {
                "authenticated": True,
                "role": "admin",
                "redirect_url": "/atelier-admin/dashboard/",
                "user": {"full_name": admin_user.get("full_name", "LUNA Admin")},
            }
        )

    customer_oid = _current_customer_oid(request)
    if not customer_oid:
        pending = request.session.get(PENDING_OTP_SESSION_KEY)
        has_pending = isinstance(pending, dict) and bool(pending.get("user_id"))
        cart = _get_cart(request)
        return JsonResponse(
            {
                "authenticated": False,
                "requires_otp": has_pending,
                "role": None,
                "cart": {"items": cart, **_compute_cart_totals(cart)},
                "wishlist": _get_wishlist(request),
            }
        )

    cust_doc = CustomerRepository.get_by_id(customer_oid)
    if not cust_doc:
        return JsonResponse({"authenticated": False, "role": None})

    orders = [_serialize_customer_order(o) for o in OrderRepository.get_customer_orders(customer_oid)]
    cart = _get_cart(request)
    return JsonResponse(
        {
            "authenticated": True,
            "role": "customer",
            "user": _serialize_customer_payload(cust_doc),
            "orders": orders,
            "cart": {"items": cart, **_compute_cart_totals(cart)},
            "wishlist": _get_wishlist(request),
        }
    )


@require_POST
def api_account_profile_view(request: HttpRequest) -> JsonResponse:
    """Update authenticated customer profile & preferences in MongoDB `customers`."""
    customer_oid = _current_customer_oid(request)
    if not customer_oid:
        return JsonResponse({"error": "Authentication required."}, status=401)
    payload = _parse_json_body(request)
    updates: dict = {}

    if isinstance(payload.get("name"), str) and payload["name"].strip():
        updates["full_name"] = payload["name"].strip()[:120]
    if isinstance(payload.get("email"), str) and payload["email"].strip():
        norm_email = payload["email"].strip().lower()
        if "@" not in norm_email or "." not in norm_email.split("@")[-1]:
            return JsonResponse({"error": "Please enter a valid email address."}, status=400)
        updates["email"] = norm_email[:160]
    if payload.get("phone") is not None and str(payload.get("phone")).strip():
        try:
            validated_phone = validate_gcc_mobile_number(
                str(payload["phone"]),
                str(payload.get("phone_country") or payload.get("country_code") or "").strip() or None,
            )
            updates["phone"] = validated_phone["e164"]
            updates["phone_country"] = validated_phone["country_iso"]
        except PhoneValidationError as exc:
            return JsonResponse({"error": str(exc)}, status=400)

    if isinstance(payload.get("country"), str) and payload["country"].strip():
        updates["country"] = payload["country"].strip()[:80]
    if isinstance(payload.get("deliveryLocation"), str):
        updates["delivery_location"] = payload["deliveryLocation"].strip()[:160]
    if isinstance(payload.get("currency"), str):
        curr = payload["currency"].strip().upper()
        if curr in SUPPORTED_CURRENCIES:
            updates["currency"] = curr

    try:
        if updates:
            CustomerRepository.update_customer(customer_oid, updates)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    updated = CustomerRepository.get_by_id(customer_oid)
    if updated:
        resolved_curr = resolve_currency_meta(updated.get("currency", "BHD"))["code"]
        request.session["luna_currency"] = resolved_curr
        request.session["luna_profile"] = {
            **request.session.get("luna_profile", {}),
            "name": updated.get("full_name", "LUNA Member"),
            "email": updated.get("email", ""),
            "phone": updated.get("phone", ""),
            "country": updated.get("country", "Bahrain"),
            "delivery_location": str(updated.get("delivery_location") or "").strip(),
            "currency": resolved_curr,
        }
        request.session.modified = True
    return JsonResponse({"ok": True, "user": _serialize_customer_payload(updated)})


def _validate_api_address_dict(raw_addr: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Validate and normalize a single JSON delivery address payload."""
    if not isinstance(raw_addr, dict):
        return None, "Invalid address object."
    raw_addr_phone = str(raw_addr.get("phone", "")).strip()
    try:
        v_phone = validate_gcc_mobile_number(
            raw_addr_phone,
            str(raw_addr.get("phone_country") or raw_addr.get("country_code") or "").strip() or None,
        )
    except PhoneValidationError as exc:
        return None, str(exc)
    ok, structured, errors = validate_structured_address(raw_addr)
    if not ok:
        first_msg = next(iter(errors.values()), "Please provide all required delivery address fields.")
        return None, first_msg
    return (
        {
            "label": str(raw_addr.get("label", "Home"))[:40],
            "recipient": str(raw_addr.get("recipient", ""))[:120],
            "phone": v_phone["e164"],
            "phone_country": v_phone["country_iso"],
            "house_number": structured["house_number"],
            "road_number": structured["road_number"],
            "block_number": structured["block_number"],
            "area": structured["area"],
            "city": structured["city"],
            "country": structured["country"],
            "formatted_address": structured["formatted_address"],
        },
        None,
    )


def api_account_addresses_view(request: HttpRequest) -> JsonResponse:
    """
    Strictly customer-scoped JSON endpoint for managing saved addresses in MongoDB `customers`.
    Customer identity is ALWAYS derived exclusively from the authenticated session (`customer_oid`);
    any client-supplied `customer_id` parameter is ignored, and addresses are NEVER cached in session.
    """
    cust_doc = _get_authenticated_customer_doc(request)
    if not cust_doc:
        return JsonResponse({"error": "Authentication required."}, status=401)
    customer_oid = cust_doc["_id"]

    if request.method == "GET":
        return JsonResponse({"ok": True, "addresses": CustomerRepository.get_saved_addresses(customer_oid)})

    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return JsonResponse({"error": "Method not allowed."}, status=405)

    payload = _parse_json_body(request)

    if request.method == "DELETE" or (request.method == "POST" and str(payload.get("action") or "").lower() == "delete"):
        target_address_id = str(payload.get("address_id") or request.GET.get("address_id") or "").strip()
        raw_index = payload.get("index") if "index" in payload else payload.get("delete_index")
        target_index: int | None = None
        if raw_index is not None and str(raw_index).strip() != "":
            try:
                target_index = int(raw_index)
            except (TypeError, ValueError):
                return JsonResponse({"error": "Invalid address index."}, status=400)
        if not target_address_id and (target_index is None or target_index < 0):
            return JsonResponse({"error": "An address_id or valid index is required."}, status=400)
        deleted, remaining = CustomerRepository.delete_saved_address(
            customer_oid,
            address_id=target_address_id or None,
            index=target_index if not target_address_id else None,
        )
        if not deleted:
            return JsonResponse({"ok": False, "error": "Address not found for your account."}, status=404)
        return JsonResponse({"ok": True, "addresses": remaining})

    if request.method in ("PUT", "PATCH"):
        target_address_id = str(payload.get("address_id") or request.GET.get("address_id") or "").strip()
        raw_index = payload.get("index") if "index" in payload else payload.get("edit_index")
        target_index = None
        if raw_index is not None and str(raw_index).strip() != "":
            try:
                target_index = int(raw_index)
            except (TypeError, ValueError):
                return JsonResponse({"error": "Invalid address index."}, status=400)
        if not target_address_id and (target_index is None or target_index < 0):
            return JsonResponse({"error": "An address_id or valid index is required."}, status=400)
        candidate = payload.get("address") if isinstance(payload.get("address"), dict) else payload
        cleaned_addr, err = _validate_api_address_dict(candidate)
        if err or not cleaned_addr:
            return JsonResponse({"error": err or "Invalid address payload."}, status=400)
        try:
            updated, saved = CustomerRepository.update_saved_address(
                customer_oid,
                cleaned_addr,
                address_id=target_address_id or None,
                index=target_index if not target_address_id else None,
            )
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        if not updated:
            return JsonResponse({"ok": False, "error": "Address not found for your account."}, status=404)
        return JsonResponse({"ok": True, "addresses": saved})

    # POST: support existing bulk `addresses` list contract as well as single `address` upsert/update
    if "addresses" in payload:
        addresses = payload.get("addresses")
        if not isinstance(addresses, list):
            return JsonResponse({"error": "Invalid addresses payload."}, status=400)
        existing_owned_ids = {
            str(a.get("address_id") or "").strip()
            for a in CustomerRepository.get_saved_addresses(customer_oid)
            if str(a.get("address_id") or "").strip()
        }
        sanitized = []
        for a in addresses[:12]:
            cleaned_addr, err = _validate_api_address_dict(a)
            if err or not cleaned_addr:
                return JsonResponse({"error": err or "Invalid address entry."}, status=400)
            req_id = str(a.get("address_id") or "").strip()
            cleaned_addr["address_id"] = req_id if req_id in existing_owned_ids else uuid.uuid4().hex
            sanitized.append(cleaned_addr)
        try:
            CustomerRepository.update_customer(customer_oid, {"addresses": sanitized})
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        return JsonResponse({"ok": True, "addresses": CustomerRepository.get_saved_addresses(customer_oid)})

    candidate = payload.get("address") if isinstance(payload.get("address"), dict) else payload
    cleaned_addr, err = _validate_api_address_dict(candidate)
    if err or not cleaned_addr:
        return JsonResponse({"error": err or "Invalid addresses payload."}, status=400)
    target_address_id = str(payload.get("address_id") or "").strip()
    try:
        if target_address_id:
            updated, saved = CustomerRepository.update_saved_address(
                customer_oid, cleaned_addr, address_id=target_address_id
            )
            if not updated:
                return JsonResponse({"ok": False, "error": "Address not found for your account."}, status=404)
            return JsonResponse({"ok": True, "addresses": saved})
        saved = CustomerRepository.upsert_saved_address(customer_oid, cleaned_addr)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"ok": True, "addresses": saved}, status=201)


def api_cart_view(request: HttpRequest) -> JsonResponse:
    """GET or mutate the MongoDB-backed shopping cart with server-authoritative pricing, variant & stock checks."""
    if request.method == "GET":
        cart = _get_cart(request)
        return JsonResponse(
            {"items": cart, **_compute_cart_totals(cart), "validation": CartRepository.validate_cart_items(cart)}
        )

    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)

    payload = _parse_json_body(request)
    action = str(payload.get("action") or "add").lower()
    cart = _get_cart(request)

    if action == "validate":
        return JsonResponse(
            {"items": cart, **_compute_cart_totals(cart), "validation": CartRepository.validate_cart_items(cart)}
        )

    if action == "merge":
        incoming = payload.get("items") if isinstance(payload.get("items"), list) else []
        merged = CartRepository.merge_cart_item_lists(cart, incoming, replace_matching=True)
        _save_cart(request, merged)
        return JsonResponse(
            {"items": merged, **_compute_cart_totals(merged), "validation": CartRepository.validate_cart_items(merged)}
        )

    if action == "clear":
        _save_cart(request, [])
        return JsonResponse({"items": [], **_compute_cart_totals([]), "validation": {"valid": True, "issues": []}})

    if action == "remove":
        try:
            idx = int(payload.get("index", -1))
        except (TypeError, ValueError):
            return JsonResponse({"error": "Invalid cart item index."}, status=400)
        if 0 <= idx < len(cart):
            cart.pop(idx)
            _save_cart(request, cart)
        return JsonResponse(
            {"items": cart, **_compute_cart_totals(cart), "validation": CartRepository.validate_cart_items(cart)}
        )

    if action == "update":
        try:
            idx = int(payload.get("index", -1))
            qty = int(payload.get("quantity", 1))
        except (TypeError, ValueError):
            return JsonResponse({"error": "Invalid cart quantity update."}, status=400)
        if 0 <= idx < len(cart):
            if qty <= 0:
                cart.pop(idx)
            else:
                if not cart[idx].get("studio_spec"):
                    prod = CatalogRepository.resolve_product(
                        product_id=cart[idx].get("product_id"),
                        slug=cart[idx].get("slug", ""),
                        name=cart[idx].get("name", ""),
                    )
                    if not prod or prod.get("is_archived") or prod.get("is_published") is False:
                        return JsonResponse(
                            {"error": f"{cart[idx].get('name', 'This abaya')} is currently unavailable."},
                            status=400,
                        )
                    avail = CatalogRepository.compute_product_availability(
                        prod,
                        colour=str(cart[idx].get("colour") or ""),
                        size=str(cart[idx].get("size") or ""),
                    )
                    prod_name = CatalogRepository._product_name_en(prod)
                    if not avail["purchasable"]:
                        return JsonResponse({"error": f"{prod_name} is currently SOLD OUT."}, status=400)
                    other_qty = sum(
                        int(entry.get("quantity") or 0)
                        for i, entry in enumerate(cart)
                        if i != idx
                        and not entry.get("studio_spec")
                        and entry.get("product_id") == str(prod["_id"])
                    )
                    if avail["variant_matched"]:
                        other_variant_qty = sum(
                            int(entry.get("quantity") or 0)
                            for i, entry in enumerate(cart)
                            if i != idx
                            and not entry.get("studio_spec")
                            and entry.get("product_id") == str(prod["_id"])
                            and str(entry.get("colour") or "").strip().lower() == str(cart[idx].get("colour") or "").strip().lower()
                            and str(entry.get("size") or "").strip().lower() == str(cart[idx].get("size") or "").strip().lower()
                        )
                        if other_variant_qty + qty > int(avail["variant_stock_qty"]):
                            return JsonResponse(
                                {
                                    "error": (
                                        f"Only {avail['variant_stock_qty']} unit(s) of {prod_name} "
                                        f"({cart[idx].get('colour')}, Size {cart[idx].get('size')}) remain in stock."
                                    )
                                },
                                status=400,
                            )
                    if other_qty + qty > int(avail["product_stock"]):
                        return JsonResponse(
                            {"error": f"Only {avail['product_stock']} unit(s) of {prod_name} remain in stock."},
                            status=400,
                        )
                    if cart[idx].get("include_shila"):
                        _patch_mode, shila_colour_ref = CartRepository.resolve_rtw_shila_colour(cart[idx])
                        if not shila_colour_ref:
                            return JsonResponse(
                                {"error": "Please select an available Shila colour or choose Without Shila."},
                                status=400,
                            )
                        shila_len_ref = str(cart[idx].get("shila_size") or "2.0m")
                        shila_check = InventoryRepository.validate_shila_requirement(
                            colour_value=shila_colour_ref,
                            length_value=shila_len_ref,
                            quantity=qty,
                        )
                        if not shila_check.get("ok"):
                            return JsonResponse(
                                {"error": shila_check.get("error") or "Selected Shila colour has insufficient stock."},
                                status=400,
                            )
                cart[idx]["quantity"] = min(20, qty)
                cart[idx]["line_total_bhd"] = round_bhd(float(cart[idx]["unit_price_bhd"]) * cart[idx]["quantity"])
            _save_cart(request, cart)
        return JsonResponse(
            {"items": cart, **_compute_cart_totals(cart), "validation": CartRepository.validate_cart_items(cart)}
        )

    slug = str(payload.get("slug") or payload.get("product_slug") or "").strip()
    name_hint = str(payload.get("name") or payload.get("product_name") or "").strip()
    prod = CatalogRepository.resolve_product(slug=slug, name=name_hint)
    if not prod or prod.get("is_archived") or prod.get("is_published") is False:
        return JsonResponse({"error": "This abaya is no longer available."}, status=404)

    size = str(payload.get("size") or "54")
    colour = str(payload.get("colour") or (prod["available_colours"][0]["label"]["en"] if prod.get("available_colours") else "Original"))
    avail = CatalogRepository.compute_product_availability(prod, colour=colour, size=size)
    prod_name = CatalogRepository._product_name_en(prod)
    if not avail["in_stock"] or avail["product_stock"] <= 0:
        return JsonResponse({"error": f"{prod_name} is currently SOLD OUT."}, status=400)
    if avail.get("variant_missing_record") or not avail["purchasable"]:
        return JsonResponse(
            {"error": f"{prod_name} ({colour}, Size {size}) is currently SOLD OUT."},
            status=400,
        )
    if avail["variant_matched"] and (not avail["variant_in_stock"] or avail["variant_stock_qty"] <= 0):
        return JsonResponse(
            {"error": f"{prod_name} ({colour}, Size {size}) is currently SOLD OUT."},
            status=400,
        )

    stock_qty = int(avail["product_stock"])
    try:
        qty = max(1, min(20, int(payload.get("quantity", 1))))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid quantity."}, status=400)
    existing_product_qty = sum(
        int(entry.get("quantity") or 0)
        for entry in cart
        if not entry.get("studio_spec") and entry.get("product_id") == str(prod["_id"])
    )
    if avail["variant_matched"]:
        existing_variant_qty = sum(
            int(entry.get("quantity") or 0)
            for entry in cart
            if not entry.get("studio_spec")
            and entry.get("product_id") == str(prod["_id"])
            and str(entry.get("colour") or "").strip().lower() == colour.strip().lower()
            and str(entry.get("size") or "").strip().lower() == size.strip().lower()
        )
        if existing_variant_qty + qty > int(avail["variant_stock_qty"]):
            return JsonResponse(
                {
                    "error": (
                        f"Only {avail['variant_stock_qty']} unit(s) of {prod_name} ({colour}, Size {size}) remain in stock."
                    )
                },
                status=400,
            )
    if existing_product_qty + qty > stock_qty:
        return JsonResponse(
            {"error": f"Only {stock_qty} unit(s) of {prod_name} remain in stock."},
            status=400,
        )

    include_shila = bool(payload.get("include_shila", False))
    shila_extra = 3.0 if include_shila else 0.0
    unit_price = round_bhd(float(prod["price_bhd"]) + shila_extra)
    buttons_val = str(payload.get("buttons") or "Full Buttons")
    notes_val = ""
    rtw_details = payload.get("rtw_details") if isinstance(payload.get("rtw_details"), dict) else None
    rtw_shila = (rtw_details.get("shila") if isinstance(rtw_details, dict) else None) or {}
    shila_size_val = str(
        payload.get("shila_size")
        or rtw_shila.get("sizeId")
        or rtw_shila.get("sizeLabel")
        or ("2.0m" if include_shila else "")
    )
    raw_api_shila_mode = str(
        payload.get("shila_colour_mode") or rtw_shila.get("colourMode") or "match"
    ).strip().lower()
    shila_mode_val = (
        "choose-own-colour"
        if raw_api_shila_mode in ("choose-own-colour", "custom", "choose", "choose_own")
        else "match"
    )
    raw_api_shila_colour = str(
        payload.get("shila_colour")
        or rtw_shila.get("colourId")
        or rtw_shila.get("colourLabel")
        or ""
    ).strip()
    if include_shila:
        if shila_mode_val == "choose-own-colour":
            if not raw_api_shila_colour or raw_api_shila_colour == "__match__":
                return JsonResponse({"error": "Please select an available Shila colour or choose Without Shila."}, status=400)
            shila_colour_val = raw_api_shila_colour
        else:
            shila_colour_val = colour
        shila_check = InventoryRepository.validate_shila_requirement(
            colour_value=shila_colour_val,
            length_value=shila_size_val or "2.0m",
            quantity=qty,
        )
        if not shila_check.get("ok"):
            return JsonResponse({"error": shila_check.get("error") or "Selected Shila colour is unavailable."}, status=400)
        shila_colour_val = str(shila_check.get("colour_label") or shila_colour_val)
    else:
        shila_colour_val = ""
        shila_mode_val = ""

    matched_entry = None
    for entry in cart:
        if (
            not entry.get("studio_spec")
            and entry.get("product_id") == str(prod["_id"])
            and entry.get("size") == size
            and entry.get("colour") == colour
            and bool(entry.get("include_shila")) == include_shila
            and str(entry.get("shila_size") or "") == (shila_size_val if include_shila else "")
            and str(entry.get("shila_colour") or "") == (shila_colour_val if include_shila else "")
            and str(entry.get("shila_colour_mode") or "") == (shila_mode_val if include_shila else "")
            and str(entry.get("buttons") or "Full Buttons") == buttons_val
        ):
            matched_entry = entry
            break

    if matched_entry:
        matched_entry["quantity"] = min(20, int(matched_entry.get("quantity") or 1) + qty)
        matched_entry["line_total_bhd"] = round_bhd(
            float(matched_entry["unit_price_bhd"]) * int(matched_entry["quantity"])
        )
    else:
        entry_doc: dict = {
            "product_id": str(prod["_id"]),
            "slug": prod["slug"],
            "name": prod["name"]["en"],
            "image": str(payload.get("image") or (prod["images"][0] if prod.get("images") else "")),
            "size": size,
            "colour": colour,
            "fabric": str(payload.get("fabric") or prod.get("material", "Crepe")),
            "cut": str(payload.get("cut") or prod.get("style", "Open Abaya")),
            "sleeves": str(payload.get("sleeves") or prod.get("sleeve_type", "Regular Sleeves")),
            "include_shila": include_shila,
            "shila_size": shila_size_val if include_shila else "",
            "shila_colour": shila_colour_val if include_shila else "",
            "shila_colour_mode": shila_mode_val if include_shila else "",
            "buttons": buttons_val,
            "notes": "",
            "is_customised": False,
            "quantity": qty,
            "unit_price_bhd": unit_price,
            "line_total_bhd": round_bhd(unit_price * qty),
        }
        if rtw_details:
            entry_doc["rtw_details"] = rtw_details
        cart.append(entry_doc)
    _save_cart(request, cart)
    return JsonResponse(
        {"items": cart, **_compute_cart_totals(cart), "validation": CartRepository.validate_cart_items(cart)},
        status=201,
    )


def api_wishlist_view(request: HttpRequest) -> JsonResponse:
    """GET or mutate the MongoDB-backed wishlist (`abaya_store.carts.wishlist_slugs`)."""
    if request.method == "GET":
        products, slugs = _active_wishlist_products_and_slugs(request)
        return JsonResponse(
            {
                "wishlist": slugs,
                "wishlist_slugs": slugs,
                "products": [serialize_doc(p) for p in products],
                "count": len(slugs),
                "wishlist_count": len(slugs),
            }
        )

    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)

    payload = _parse_json_body(request)
    action = str(payload.get("action") or "toggle").lower()
    wishlist = list(dict.fromkeys(_get_wishlist(request)))

    if action == "clear":
        _save_wishlist(request, [])
        return JsonResponse({"ok": True, "wishlist": [], "wishlist_slugs": [], "count": 0, "wishlist_count": 0})

    if action == "set":
        raw_slugs = payload.get("slugs")
        if not isinstance(raw_slugs, list):
            return JsonResponse({"error": "Invalid wishlist slugs payload."}, status=400)
        cleaned = list(dict.fromkeys(str(s).strip()[:80] for s in raw_slugs[:100] if str(s).strip()))
        _save_wishlist(request, cleaned)
        _, active_slugs = _active_wishlist_products_and_slugs(request)
        return JsonResponse(
            {
                "ok": True,
                "wishlist": active_slugs,
                "wishlist_slugs": active_slugs,
                "count": len(active_slugs),
                "wishlist_count": len(active_slugs),
            }
        )

    slug = str(payload.get("slug") or "").strip()[:80]
    if not slug:
        return JsonResponse({"error": "Product identifier is required."}, status=400)

    added = False
    if slug in wishlist:
        wishlist = [s for s in wishlist if s != slug]
    else:
        wishlist.append(slug)
        added = True
    _save_wishlist(request, wishlist)
    _, active_slugs = _active_wishlist_products_and_slugs(request)
    return JsonResponse(
        {
            "ok": True,
            "saved": added,
            "added": added,
            "slug": slug,
            "wishlist": active_slugs,
            "wishlist_slugs": active_slugs,
            "count": len(active_slugs),
            "wishlist_count": len(active_slugs),
        }
    )


GCC_DELIVERY_RATES_BHD: dict[str, tuple[float, float]] = {
    "bahrain": (2.5, 50.0),
    "saudi arabia": (6.0, 100.0),
    "united arab emirates": (6.0, 100.0),
    "uae": (6.0, 100.0),
    "kuwait": (6.0, 100.0),
    "oman": (7.0, 110.0),
    "qatar": (6.0, 100.0),
}


def _resolve_gcc_delivery_rates(country: str) -> tuple[float, float]:
    key = (country or "").strip().lower()
    if key in GCC_DELIVERY_RATES_BHD:
        return GCC_DELIVERY_RATES_BHD[key]
    return float(settings.DELIVERY_FEE_BHD), float(settings.FREE_DELIVERY_THRESHOLD_BHD)


ALLOWED_DELIVERY_METHODS = {
    "delivery": "delivery",
    "standard": "delivery",
    "express": "delivery",
    "pickup": "pickup",
    "atelier_pickup": "pickup",
}

ALLOWED_PAYMENT_METHODS = {
    "benefitpay": "BenefitPay / Bank Transfer",
    "benefitpay / bank transfer": "BenefitPay / Bank Transfer",
    "bank transfer": "BenefitPay / Bank Transfer",
    "cod": "Cash on Delivery",
    "cash on delivery": "Cash on Delivery",
    "cash_on_delivery": "Cash on Delivery",
    "card": "Debit / Credit Card",
    "debit / credit card": "Debit / Credit Card",
    "applepay": "Apple Pay",
    "apple pay": "Apple Pay",
    "apple_pay": "Apple Pay",
    "wallet": "LUNA Wallet",
}


@require_POST
def api_checkout_view(request: HttpRequest) -> JsonResponse:
    """
    Server-authoritative authenticated JSON checkout with atomic stock deduction,
    ownership checks, rollback, and checkout_token idempotency.
    Guest checkout is strictly disabled — unauthenticated requests receive HTTP 401.
    """
    customer_doc = _get_authenticated_customer_doc(request)
    if not customer_doc:
        return JsonResponse(
            {
                "ok": False,
                "authenticated": False,
                "requires_auth": True,
                "redirect_url": "/account/login/?next=/checkout/",
                "error": "Please sign in or create an account to complete checkout.",
            },
            status=401,
        )

    customer_oid = customer_doc["_id"]
    payload = _parse_json_body(request)
    full_name = str(
        payload.get("full_name") or payload.get("customer_name") or payload.get("customerName") or ""
    ).strip()
    customer_email = str(
        payload.get("email") or payload.get("customer_email") or customer_doc.get("email") or ""
    ).strip().lower()
    raw_phone = str(payload.get("phone") or payload.get("customerPhone") or "").strip()
    phone_country = str(payload.get("phone_country") or payload.get("country_code") or "").strip() or None
    delivery_country = str(payload.get("country") or payload.get("delivery_country") or "").strip()
    raw_delivery = str(payload.get("delivery_method") or payload.get("deliveryMethod") or "delivery").strip().lower()
    raw_payment = str(payload.get("payment_method") or payload.get("paymentMethod") or "benefitpay").strip().lower()
    checkout_token = str(payload.get("checkout_token") or "").strip() or None

    delivery_method = ALLOWED_DELIVERY_METHODS.get(raw_delivery)
    if not delivery_method:
        return JsonResponse({"error": "Invalid delivery method selected."}, status=400)
    payment_method = ALLOWED_PAYMENT_METHODS.get(raw_payment)
    if not payment_method:
        return JsonResponse({"error": "Invalid payment method selected."}, status=400)

    if len(full_name) < 2:
        return JsonResponse({"error": "Please provide a valid recipient full name."}, status=400)

    addr_payload = payload.get("address_details") if isinstance(payload.get("address_details"), dict) else payload
    ok_addr, structured_address, addr_errors = validate_structured_address(
        {
            "house_number": addr_payload.get("house_number", ""),
            "road_number": addr_payload.get("road_number", ""),
            "block_number": addr_payload.get("block_number", ""),
            "area": addr_payload.get("area", ""),
            "city": addr_payload.get("city", ""),
            "country": addr_payload.get("country") or delivery_country,
        }
    )
    if not ok_addr:
        first_addr_err = next(iter(addr_errors.values()), "Please provide all required delivery address fields.")
        return JsonResponse({"error": first_addr_err, "field_errors": addr_errors}, status=400)

    address = structured_address["formatted_address"]
    delivery_country = structured_address["country"]

    try:
        validated_phone = validate_gcc_mobile_number(raw_phone, phone_country)
    except PhoneValidationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    phone = validated_phone["e164"]

    server_cart = _get_cart(request)
    payload_items = payload.get("items") if isinstance(payload.get("items"), list) and payload.get("items") else []
    cart_items = payload_items or server_cart
    if not cart_items:
        return JsonResponse({"error": "Your shopping cart is empty."}, status=400)

    cart_validation = CartRepository.validate_cart_items(cart_items)
    if not cart_validation["valid"]:
        first_msg = cart_validation["issues"][0]["message"] if cart_validation["issues"] else "Some items in your cart are currently unavailable."
        return JsonResponse(
            {
                "ok": False,
                "error": first_msg,
                "validation": cart_validation,
            },
            status=400,
        )

    fee_bhd, free_threshold_bhd = _resolve_gcc_delivery_rates(delivery_country)

    try:
        order_doc = OrderRepository.create_order(
            customer_id=customer_oid,
            customer_snapshot={
                "full_name": full_name,
                "email": customer_email,
                "phone": phone,
                "phone_country": validated_phone["country_iso"],
                "country": delivery_country,
                "address": address,
                "address_details": structured_address,
            },
            cart_items=cart_items,
            delivery_method=delivery_method,
            payment_method=payment_method,
            delivery_fee_bhd=fee_bhd,
            free_threshold_bhd=free_threshold_bhd,
            checkout_token=checkout_token,
        )
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    try:
        CustomerRepository.upsert_saved_address(
            customer_oid,
            {
                "label": str(addr_payload.get("label") or "Home")[:40],
                "recipient": full_name,
                "phone": phone,
                "phone_country": validated_phone["country_iso"],
                **structured_address,
            },
        )
    except Exception:
        pass

    _save_cart(request, [])
    return JsonResponse(
        {
            "ok": True,
            "redirect_url": f"/account/?section=orders&placed={quote(order_doc['order_number'])}",
            "order": _serialize_customer_order(order_doc),
        },
        status=201,
    )


def api_my_orders_view(request: HttpRequest) -> JsonResponse:
    """Return authenticated customer's MongoDB order history."""
    customer_oid = _current_customer_oid(request)
    if not customer_oid:
        return JsonResponse({"authenticated": False, "orders": []}, status=401)
    orders = [_serialize_customer_order(o) for o in OrderRepository.get_customer_orders(customer_oid)]
    return JsonResponse({"authenticated": True, "orders": orders, "orders_count": len(orders)})


def api_order_detail_view(request: HttpRequest, order_number: str) -> JsonResponse:
    """Return a single ownership-checked order for the authenticated customer."""
    customer_oid = _current_customer_oid(request)
    if not customer_oid:
        return JsonResponse({"error": "Authentication required."}, status=401)
    order = OrderRepository.get_customer_order_by_number(order_number, customer_oid)
    if not order:
        return JsonResponse({"error": "Order not found."}, status=404)
    return JsonResponse({"order": _serialize_customer_order(order)})


@require_POST
def api_order_cancel_view(request: HttpRequest, order_number: str) -> JsonResponse:
    """Ownership-checked customer order cancellation with single-use stock restoration."""
    customer_oid = _current_customer_oid(request)
    if not customer_oid:
        return JsonResponse({"error": "Authentication required."}, status=401)
    payload = _parse_json_body(request)
    reason = str(payload.get("reason") or "Cancelled by customer").strip()[:250]
    ok, msg = OrderRepository.cancel_customer_order(order_number, customer_oid, reason=reason)
    if not ok:
        return JsonResponse({"ok": False, "error": msg}, status=400)
    updated = OrderRepository.get_customer_order_by_number(order_number, customer_oid)
    return JsonResponse({"ok": True, "message": msg, "order": _serialize_customer_order(updated)})
