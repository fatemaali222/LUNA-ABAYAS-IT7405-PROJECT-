"""
Catalog Views for Homepage, Abaya Categories Browsing, Product Detail,
Custom Tailoring Studio, and Storefront JSON APIs backed by MongoDB (`abaya_store`).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.core.inventory_repository import InventoryRepository
from apps.core.mongo import parse_object_id, ping_mongodb, serialize_doc
from apps.core.repositories import CatalogRepository, CustomDesignRepository
from apps.core.shop_filters_repository import ShopFiltersRepository
from apps.orders.context_processors import GCC_DELIVERY_COUNTRIES, GCC_DELIVERY_BY_NAME

from .forms import AddToCartForm, CatalogueFilterForm


_COLLECTION_BANNER_FALLBACKS: dict[str, str] = {
    "summer": "/static/images/col_summer.jpg",
    "summer-collection": "/static/images/col_summer.jpg",
    "winter": "/static/images/col_winter.jpg",
    "winter-collection": "/static/images/col_winter.jpg",
    "university": "/static/images/col_university.jpg",
    "university-collection": "/static/images/col_university.jpg",
    "wedding": "/static/images/col_wedding.jpg",
    "wedding-collection": "/static/images/col_wedding.jpg",
    "eid": "/static/images/col_eid.jpg",
    "eid-collection": "/static/images/col_eid.jpg",
    "ramadan": "/static/images/col_ramadan.jpg",
    "ramadan-collection": "/static/images/col_ramadan.jpg",
    "ready-to-wear": "/static/images/hero_new_collection.jpg",
    "new-arrivals": "/static/images/hero_new_collection.jpg",
}

_PRODUCT_IMG_RE = re.compile(
    r"^(.*?/products/)([^/]+?)_([a-z0-9-]+)_(front|side|back)\.(jpg|jpeg|png|webp)$",
    re.IGNORECASE,
)

_COLOUR_TOKEN_ALIASES: dict[str, tuple[str, ...]] = {
    "black": ("black",),
    "midnight-black": ("black",),
    "jet-black": ("black",),
    "charcoal": ("black", "grey"),
    "grey": ("grey",),
    "gray": ("grey",),
    "stone-grey": ("grey",),
    "dove-grey": ("grey",),
    "silver": ("grey",),
    "white": ("white",),
    "ivory": ("white", "beige"),
    "ivory-cream": ("white", "beige"),
    "cream": ("white", "beige"),
    "off-white": ("white", "beige"),
    "beige": ("beige",),
    "sand": ("beige",),
    "sand-beige": ("beige",),
    "taupe": ("beige", "brown"),
    "warm-taupe": ("beige", "brown"),
    "brown": ("brown",),
    "espresso": ("brown",),
    "espresso-brown": ("brown",),
    "chocolate": ("brown",),
    "blue": ("blue",),
    "navy": ("blue",),
    "slate-navy": ("blue",),
    "navy-blue": ("blue",),
    "green": ("green",),
    "olive": ("green",),
    "olive-sage": ("green",),
    "sage": ("green",),
    "emerald": ("green",),
    "forest": ("green",),
    "pink": ("pink",),
    "rose": ("pink",),
    "dusty-rose": ("pink",),
    "blush": ("pink",),
    "purple": ("purple",),
    "plum": ("purple", "burgundy"),
    "deep-plum": ("purple", "burgundy"),
    "lavender": ("purple",),
    "burgundy": ("burgundy", "purple"),
    "burgundy-wine": ("burgundy", "purple"),
    "wine": ("burgundy",),
    "maroon": ("burgundy",),
}

_FABRIC_SWATCH_MAP: dict[str, str] = {
    "black": "midnight-black",
    "midnight-black": "midnight-black",
    "jet-black": "midnight-black",
    "charcoal": "midnight-black",
    "grey": "warm-taupe",
    "gray": "warm-taupe",
    "stone-grey": "warm-taupe",
    "dove-grey": "warm-taupe",
    "silver": "warm-taupe",
    "taupe": "warm-taupe",
    "warm-taupe": "warm-taupe",
    "beige": "sand-beige",
    "sand": "sand-beige",
    "sand-beige": "sand-beige",
    "camel": "sand-beige",
    "white": "ivory-cream",
    "ivory": "ivory-cream",
    "cream": "ivory-cream",
    "ivory-cream": "ivory-cream",
    "off-white": "ivory-cream",
    "brown": "espresso-brown",
    "espresso": "espresso-brown",
    "espresso-brown": "espresso-brown",
    "chocolate": "espresso-brown",
    "mocha": "espresso-brown",
    "blue": "slate-navy",
    "navy": "slate-navy",
    "navy-blue": "slate-navy",
    "slate-navy": "slate-navy",
    "midnight-navy": "slate-navy",
    "green": "olive-sage",
    "olive": "olive-sage",
    "olive-sage": "olive-sage",
    "sage": "olive-sage",
    "emerald": "olive-sage",
    "pink": "dusty-rose",
    "rose": "dusty-rose",
    "dusty-rose": "dusty-rose",
    "blush": "dusty-rose",
    "mauve": "dusty-rose",
    "purple": "deep-plum",
    "plum": "deep-plum",
    "deep-plum": "deep-plum",
    "burgundy": "burgundy-wine",
    "burgundy-wine": "burgundy-wine",
    "wine": "burgundy-wine",
    "maroon": "burgundy-wine",
}

DEFAULT_GULF_SIZES = ["50", "52", "54", "56", "58", "60", "62"]


def _rtw_products_dir() -> Path:
    return Path(getattr(settings, "RTW_ASSETS_DIR", Path(settings.BASE_DIR) / "static" / "images" / "rtw")) / "products"


def _studio_shila_dir() -> Path:
    return Path(settings.BASE_DIR) / "static" / "images" / "studio_shila"


def _candidate_colour_tokens(code: str, label: str) -> list[str]:
    """Return ordered filename colour tokens to probe on disk for a given colour entry."""
    tokens: list[str] = []
    for raw in (code, label):
        norm = re.sub(r"[^a-z0-9]+", "-", str(raw or "").strip().lower()).strip("-")
        if not norm:
            continue
        if norm not in tokens:
            tokens.append(norm)
        for alias in _COLOUR_TOKEN_ALIASES.get(norm, ()):
            if alias not in tokens:
                tokens.append(alias)
        for part in norm.split("-"):
            if part and part not in tokens:
                tokens.append(part)
            for alias in _COLOUR_TOKEN_ALIASES.get(part, ()):
                if alias not in tokens:
                    tokens.append(alias)
    return tokens


def _resolve_fabric_swatch_image(code: str, label: str) -> str:
    """Resolve a real fabric-texture swatch thumbnail from /static/images/studio_shila/ if present."""
    shila_dir = _studio_shila_dir()
    if not shila_dir.exists():
        return ""
    for raw in (code, label):
        norm = re.sub(r"[^a-z0-9]+", "-", str(raw or "").strip().lower()).strip("-")
        if not norm:
            continue
        candidates = [norm]
        if norm in _FABRIC_SWATCH_MAP:
            candidates.append(_FABRIC_SWATCH_MAP[norm])
        for part in norm.split("-"):
            if part in _FABRIC_SWATCH_MAP:
                candidates.append(_FABRIC_SWATCH_MAP[part])
        for cid in candidates:
            fname = f"shila_{cid}.jpg"
            if (shila_dir / fname).is_file():
                return f"/static/images/studio_shila/{fname}"
    return ""


def _extract_asset_prefix_and_key(prod_doc: dict[str, Any]) -> tuple[str, str, str]:
    """Extract (url_prefix, asset_key, ext) from product images or views if using standard RTW naming."""
    candidates: list[str] = []
    views_map = prod_doc.get("views") or {}
    if isinstance(views_map, dict):
        for k in ("front", "side", "back"):
            if views_map.get(k):
                candidates.append(str(views_map[k]))
    for img in prod_doc.get("images") or []:
        if img:
            candidates.append(str(img))
    for url in candidates:
        m = _PRODUCT_IMG_RE.match(url.strip())
        if m:
            return m.group(1), m.group(2), m.group(5)
    return "/assets/rtw/products/", "", "jpg"


def _resolve_disk_colour_views(prod_doc: dict[str, Any], code: str, label: str) -> dict[str, str]:
    """Return any existing disk-mapped front/side/back asset URLs for a product colour (without mutating files)."""
    url_prefix, asset_key, ext = _extract_asset_prefix_and_key(prod_doc)
    products_dir = _rtw_products_dir()
    if not asset_key or not products_dir.exists():
        return {"front": "", "side": "", "back": ""}
    for token in _candidate_colour_tokens(code, label):
        f_name = f"{asset_key}_{token}_front.{ext}"
        s_name = f"{asset_key}_{token}_side.{ext}"
        b_name = f"{asset_key}_{token}_back.{ext}"
        has_front = (products_dir / f_name).is_file()
        has_side = (products_dir / s_name).is_file()
        has_back = (products_dir / b_name).is_file()
        if has_front or has_side or has_back:
            disk_front = f"{url_prefix}{f_name}" if has_front else ""
            disk_side = f"{url_prefix}{s_name}" if has_side else disk_front
            disk_back = f"{url_prefix}{b_name}" if has_back else disk_front
            return {"front": disk_front, "side": disk_side, "back": disk_back}
    return {"front": "", "side": "", "back": ""}


def _find_explicit_colour_views(explicit_colour_views: dict[str, Any], code: str, label: str) -> dict[str, Any] | None:
    """Look up a colour's saved `colour_views` dict by code, label, lowercase, or normalized slug."""
    if not isinstance(explicit_colour_views, dict) or not explicit_colour_views:
        return None
    norm_code = re.sub(r"[^a-z0-9]+", "-", str(code or "").strip().lower()).strip("-")
    norm_label = re.sub(r"[^a-z0-9]+", "-", str(label or "").strip().lower()).strip("-")
    for lookup_key in (code, label, code.lower(), label.lower(), norm_code, norm_label):
        if lookup_key and isinstance(explicit_colour_views.get(lookup_key), dict):
            return explicit_colour_views[lookup_key]
    return None


def _build_product_colour_gallery(prod_doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Build verified front/side/back image sets + fabric texture swatches for every colour on a product."""
    views_map = prod_doc.get("views") if isinstance(prod_doc.get("views"), dict) else {}
    images = list(prod_doc.get("images") or [])
    default_front = str(views_map.get("front") or (images[0] if images else ""))
    default_side = str(views_map.get("side") or (images[1] if len(images) > 1 else default_front))
    default_back = str(views_map.get("back") or (images[2] if len(images) > 2 else default_front))

    explicit_colour_views = prod_doc.get("colour_views") if isinstance(prod_doc.get("colour_views"), dict) else {}

    colours = prod_doc.get("available_colours") or []
    gallery: list[dict[str, Any]] = []
    for idx, col in enumerate(colours):
        if not isinstance(col, dict):
            continue
        code = str(col.get("code") or "").strip()
        label_raw = col.get("label")
        label = str(label_raw.get("en") if isinstance(label_raw, dict) else (label_raw or code or f"Colour {idx + 1}")).strip()
        hex_val = str(col.get("hex") or "#1E1C1E").strip()

        matched_views = _find_explicit_colour_views(explicit_colour_views, code, label)
        disk_views = _resolve_disk_colour_views(prod_doc, code, label)

        def _resolve_angle(angle_key: str, disk_url: str, fallback_url: str) -> str:
            if matched_views is not None and angle_key in matched_views:
                explicit_val = str(matched_views.get(angle_key) or "").strip()
                if explicit_val:
                    return explicit_val
                # Explicitly cleared/removed by admin -> bypass disk auto-match and use product fallback
                return fallback_url
            return disk_url or fallback_url

        front_url = _resolve_angle("front", disk_views["front"], default_front)
        side_url = _resolve_angle("side", disk_views["side"], default_side or front_url)
        back_url = _resolve_angle("back", disk_views["back"], default_back or front_url)

        swatch_img = str(col.get("swatch_image") or "").strip() or _resolve_fabric_swatch_image(code, label)
        gallery.append(
            {
                "code": code or re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-"),
                "label": label,
                "hex": hex_val,
                "swatch_image": swatch_img,
                "front": front_url or default_front,
                "side": side_url or default_side or front_url or default_front,
                "back": back_url or default_back or front_url or default_front,
            }
        )

    if not gallery and default_front:
        gallery.append(
            {
                "code": "midnight-black",
                "label": "Midnight Black",
                "hex": "#1B191B",
                "swatch_image": _resolve_fabric_swatch_image("midnight-black", "Midnight Black"),
                "front": default_front,
                "side": default_side or default_front,
                "back": default_back or default_front,
            }
        )

    return gallery


def resolve_product_colour_front_image(prod_doc: dict[str, Any], colour_value: str) -> str:
    """Resolve the verified front image URL for a given product and selected colour label/code."""
    gallery = _build_product_colour_gallery(prod_doc)
    target = str(colour_value or "").strip().lower()
    if target:
        for entry in gallery:
            if entry["label"].lower() == target or entry["code"].lower() == target:
                return str(entry["front"])
    if gallery:
        return str(gallery[0]["front"])
    images = prod_doc.get("images") or []
    return str(images[0]) if images else ""


def _sanitize_shila_for_customer(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Build customer-safe Shila availability list with real texture thumbnails and
    boolean availability ONLY — NEVER exposing warehouse metre balances or thresholds.
    """
    shila_dir = _studio_shila_dir()
    sanitized: list[dict[str, Any]] = []
    for raw in items or []:
        cid = str(raw.get("colour_id") or "").strip().lower()
        img_file = f"shila_{cid}.jpg"
        image_url = f"/static/images/studio_shila/{img_file}" if (cid and (shila_dir / img_file).is_file()) else ""
        avail_lengths = dict(raw.get("available_lengths") or {})
        if "2m" in avail_lengths and "2.0m" not in avail_lengths:
            avail_lengths["2.0m"] = bool(avail_lengths["2m"])
        elif "2.0m" in avail_lengths and "2m" not in avail_lengths:
            avail_lengths["2m"] = bool(avail_lengths["2.0m"])
        is_sold_out = bool(raw.get("is_sold_out", False)) or not bool(raw.get("in_stock", True))
        sanitized.append(
            {
                "colour_id": cid,
                "colour": str(raw.get("colour") or cid.replace("-", " ").title()),
                "hex": str(raw.get("hex") or raw.get("colour_hex") or "#1B191B"),
                "image": image_url,
                "in_stock": not is_sold_out,
                "is_sold_out": is_sold_out,
                "available_lengths": {
                    "1.5m": bool(avail_lengths.get("1.5m", not is_sold_out)),
                    "1.75m": bool(avail_lengths.get("1.75m", not is_sold_out)),
                    "2.0m": bool(avail_lengths.get("2.0m", not is_sold_out)),
                    "2m": bool(avail_lengths.get("2m", avail_lengths.get("2.0m", not is_sold_out))),
                    "2.5m": bool(avail_lengths.get("2.5m", not is_sold_out)),
                },
            }
        )
    return sanitized


def _build_customer_variant_availability(prod_doc: dict[str, Any], avail: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Return customer-safe boolean availability per verified variant row.
    NEVER exposes raw warehouse stock quantities to customers.
    """
    if not avail.get("tracks_variants"):
        return []
    raw_variants = prod_doc.get("variant_stock") if isinstance(prod_doc.get("variant_stock"), list) else []
    result: list[dict[str, Any]] = []
    for row in raw_variants:
        if not isinstance(row, dict):
            continue
        if row.get("stock_quantity") is None or bool(row.get("stock_unverified", False)):
            continue
        try:
            qty = max(0, int(row.get("stock_quantity", 0)))
        except (TypeError, ValueError):
            qty = 0
        result.append(
            {
                "colour": str(row.get("colour") or ""),
                "size": str(row.get("size") or ""),
                "in_stock": bool(avail.get("purchasable")) and qty > 0,
            }
        )
    return result


def _enrich_storefront_product(prod_doc: dict, *, strip_warehouse_counts: bool = True) -> dict:
    """Serialize a product with live visibility, customer-safe stock booleans, discount %, and colour gallery."""
    avail = CatalogRepository.compute_product_availability(prod_doc)
    item = serialize_doc(prod_doc)
    item["is_published"] = avail["is_published"]
    item["is_best_seller"] = bool(prod_doc.get("is_best_seller", False))
    item["is_new_arrival"] = bool(prod_doc.get("is_new_arrival", False))
    item["in_stock"] = avail["purchasable"]
    item["stock_unverified"] = avail["stock_unverified"]
    item["purchasable"] = avail["purchasable"]
    item["is_available"] = avail["purchasable"]
    item["tracks_variants"] = bool(avail.get("tracks_variants", False))
    item["colour_gallery"] = _build_product_colour_gallery(prod_doc)
    item["variant_availability"] = _build_customer_variant_availability(prod_doc, avail)

    raw_sizes = [str(s).strip() for s in (item.get("available_sizes") or []) if str(s).strip()]
    item["available_sizes"] = raw_sizes or list(DEFAULT_GULF_SIZES)

    # Discount percentage from compare-at original_price_bhd
    price = float(item.get("price_bhd") or 0)
    orig = item.get("original_price_bhd")
    try:
        orig_f = float(orig) if orig is not None and str(orig).strip() != "" else 0.0
    except (TypeError, ValueError):
        orig_f = 0.0
    if orig_f > price > 0:
        item["original_price_bhd"] = round(orig_f, 3)
        item["discount_percent"] = max(1, int(round((1.0 - (price / orig_f)) * 100)))
    else:
        item["original_price_bhd"] = None
        item["discount_percent"] = 0

    if strip_warehouse_counts:
        item.pop("stock_quantity", None)
        item.pop("low_stock_threshold", None)
        item.pop("variant_stock", None)
    else:
        item["stock_quantity"] = avail["product_stock"]

    return item


def _get_request_delivery_meta(request: HttpRequest) -> dict[str, Any]:
    from apps.core.currency import format_price_from_bhd, resolve_currency_meta

    raw = str(request.session.get("luna_delivery_country") or "Bahrain").strip()
    meta = dict(GCC_DELIVERY_BY_NAME.get(raw.lower(), GCC_DELIVERY_COUNTRIES[0]))
    profile = request.session.get("luna_profile") or {}
    curr_code = str(resolve_currency_meta(request.session.get("luna_currency") or profile.get("currency"))["code"])
    fee_txt = format_price_from_bhd(meta["fee_bhd"], curr_code, compact=True)
    free_txt = format_price_from_bhd(meta["free_over_bhd"], curr_code, compact=True)
    meta["fee_label"] = fee_txt
    meta["shipping_note"] = f"{meta['estimate']} · {fee_txt}"
    meta["detail_note"] = f"{meta['estimate']} · {fee_txt} (Free over {free_txt})"
    return meta


def home_view(request: HttpRequest) -> HttpResponse:
    """Render homepage dynamically from active MongoDB collections, elevating Featured collections without duplication."""
    active_collections = CatalogRepository.list_active_collections()
    featured_sections = []
    standard_sections = []
    for col in active_collections:
        docs = CatalogRepository.query_products(collection_slug=col["slug"], only_available=False)
        slug_key = str(col.get("slug") or "").strip().lower()
        fallback_banner = _COLLECTION_BANNER_FALLBACKS.get(slug_key, "")
        cover_image = str(col.get("cover_image") or "").strip() or fallback_banner
        banner_image = str(col.get("banner_image") or "").strip() or cover_image
        enriched_products = [_enrich_storefront_product(d) for d in docs[:5]]
        section_payload = {
            "slug": col["slug"],
            "title": col["name"]["en"],
            "subtitle": col.get("description", {}).get("en", ""),
            "cover_image": cover_image,
            "banner_image": banner_image,
            "is_featured": bool(col.get("is_featured", False)),
            "product_count": len(docs),
            "products": enriched_products,
        }
        if section_payload["is_featured"]:
            featured_sections.append(section_payload)
        else:
            standard_sections.append(section_payload)
    best_sellers_products = [_enrich_storefront_product(d) for d in CatalogRepository.list_best_sellers(limit=5)]
    new_arrivals_products = [_enrich_storefront_product(d) for d in CatalogRepository.list_new_arrivals(limit=5)]
    return render(
        request,
        "store/home.html",
        {
            "featured_collections": featured_sections,
            "collection_sections": standard_sections,
            "best_sellers_products": best_sellers_products,
            "new_arrivals_products": new_arrivals_products,
        },
    )


def categories_view(request: HttpRequest) -> HttpResponse:
    """Searchable, sortable, multi-filterable Abaya Categories page backed by MongoDB & Shop Filters."""
    filter_form = CatalogueFilterForm(request.GET or None)
    search_query = ""
    sort_by = "recommended"
    min_price = None
    max_price = None
    page = 1

    if filter_form.is_valid():
        search_query = (filter_form.cleaned_data.get("q") or "").strip()
        sort_by = filter_form.cleaned_data.get("sort") or "recommended"
        min_p = filter_form.cleaned_data.get("min_price")
        max_p = filter_form.cleaned_data.get("max_price")
        min_price = float(min_p) if min_p is not None else None
        max_price = float(max_p) if max_p is not None else None
        page = filter_form.cleaned_data.get("page") or 1

    validated = ShopFiltersRepository.validate_filter_params(
        categories=request.GET.getlist("category"),
        collections=request.GET.getlist("collection"),
        styles=request.GET.getlist("style"),
        sleeves=request.GET.getlist("sleeve"),
        colours=request.GET.getlist("colour"),
        materials=request.GET.getlist("material"),
        min_price=min_price,
        max_price=max_price,
        availability=request.GET.getlist("availability"),
        query_params=request.GET,
    )

    selected_categories = validated["categories"]
    selected_collections = validated["collections"]
    selected_styles = validated["styles"]
    selected_sleeves = validated["sleeves"]
    selected_colours = validated["colours"]
    selected_materials = validated["materials"]
    selected_custom_filters: dict[str, list[str]] = validated.get("custom_filters") or {}
    availability = validated["availability"]
    clean_min_price = validated["min_price"]
    clean_max_price = validated["max_price"]

    section_param = str(request.GET.get("section") or "").strip().lower()
    best_sellers_only = (
        str(request.GET.get("best_seller") or "").strip().lower() in ("1", "true", "yes", "on")
        or section_param == "best_sellers"
    )
    new_arrivals_only = (
        str(request.GET.get("new_arrival") or "").strip().lower() in ("1", "true", "yes", "on")
        or section_param == "new_arrivals"
    )

    page_size = 15
    all_matches = CatalogRepository.filter_catalogue(
        categories=selected_categories,
        collections=selected_collections,
        styles=selected_styles,
        sleeves=selected_sleeves,
        colours=selected_colours,
        materials=selected_materials,
        custom_filters=selected_custom_filters,
        min_price=clean_min_price,
        max_price=clean_max_price,
        availability=availability,
        search_query=search_query,
        sort_by=sort_by,
        best_sellers_only=best_sellers_only,
        new_arrivals_only=new_arrivals_only,
    )

    total_count = len(all_matches)
    visible_items = [_enrich_storefront_product(p) for p in all_matches[: page * page_size]]

    selected_by_param: dict[str, set[str]] = {
        "category": {v.lower() for v in selected_categories},
        "collection": {v.lower() for v in selected_collections},
        "style": {v.lower() for v in selected_styles},
        "sleeve": {v.lower() for v in selected_sleeves},
        "colour": {v.lower() for v in selected_colours},
        "material": {v.lower() for v in selected_materials},
        "availability": {v.lower() for v in availability},
    }
    for custom_param, custom_vals in selected_custom_filters.items():
        selected_by_param[custom_param] = {v.lower() for v in custom_vals}

    from urllib.parse import urlencode

    storefront_payload = ShopFiltersRepository.get_storefront_payload()
    filter_groups = []
    label_lookup: dict[tuple[str, str], str] = {}
    for grp in storefront_payload["groups"]:
        g_copy = dict(grp)
        param_name = g_copy["param_name"]
        sel_set = selected_by_param.get(param_name, set())
        opts_with_state = []
        has_selected = False
        for opt in g_copy.get("options", []):
            o_copy = dict(opt)
            opt_val_low = str(o_copy.get("value", "")).lower()
            label_lookup[(param_name, opt_val_low)] = str(o_copy.get("label") or o_copy.get("value") or "")
            is_sel = opt_val_low in sel_set
            o_copy["is_selected"] = is_sel
            if is_sel:
                has_selected = True
            opts_with_state.append(o_copy)
        g_copy["options"] = opts_with_state
        if g_copy["source_type"] == "price_range":
            has_selected = clean_min_price is not None or clean_max_price is not None
        g_copy["is_open"] = bool(g_copy.get("is_expanded_default", True)) or has_selected
        filter_groups.append(g_copy)

    base_categories_url = reverse("catalog:categories")

    def _build_filter_url(*, drop_param: str = "", drop_value: str = "") -> str:
        params: list[tuple[str, str]] = []
        if search_query and drop_param != "q":
            params.append(("q", search_query))
        if best_sellers_only and drop_param != "best_seller":
            params.append(("best_seller", "1"))
        if new_arrivals_only and drop_param != "new_arrival":
            params.append(("new_arrival", "1"))
        if sort_by and sort_by != "recommended":
            params.append(("sort", sort_by))
        multi_map: list[tuple[str, list[str]]] = [
            ("category", selected_categories),
            ("collection", selected_collections),
            ("style", selected_styles),
            ("sleeve", selected_sleeves),
            ("colour", selected_colours),
            ("material", selected_materials),
            ("availability", availability),
        ]
        for custom_param, custom_vals in selected_custom_filters.items():
            multi_map.append((custom_param, custom_vals))
        for p_key, p_vals in multi_map:
            for v in p_vals:
                if drop_param == p_key and str(v).lower() == str(drop_value).lower():
                    continue
                params.append((p_key, v))
        if drop_param != "price":
            if clean_min_price is not None:
                params.append(("min_price", f"{clean_min_price:g}"))
            if clean_max_price is not None:
                params.append(("max_price", f"{clean_max_price:g}"))
        return f"{base_categories_url}?{urlencode(params)}" if params else base_categories_url

    active_filters: list[dict[str, str]] = []
    if new_arrivals_only:
        active_filters.append(
            {
                "param": "new_arrival",
                "value": "1",
                "label": "New Arrivals",
                "remove_url": _build_filter_url(drop_param="new_arrival"),
            }
        )
    if best_sellers_only:
        active_filters.append(
            {
                "param": "best_seller",
                "value": "1",
                "label": "Best Sellers",
                "remove_url": _build_filter_url(drop_param="best_seller"),
            }
        )
    if search_query:
        active_filters.append(
            {
                "param": "q",
                "value": search_query,
                "label": f'Search: "{search_query}"',
                "remove_url": _build_filter_url(drop_param="q"),
            }
        )
    chip_sources: list[tuple[str, list[str]]] = [
        ("collection", selected_collections),
        ("category", selected_categories),
        ("style", selected_styles),
        ("sleeve", selected_sleeves),
        ("colour", selected_colours),
        ("material", selected_materials),
        ("availability", availability),
    ]
    for custom_param, custom_vals in selected_custom_filters.items():
        chip_sources.append((custom_param, custom_vals))
    for p_key, vals in chip_sources:
        for v in vals:
            nice_label = label_lookup.get((p_key, str(v).lower()))
            if not nice_label:
                if p_key == "availability":
                    nice_label = "In Stock" if str(v).lower() == "in_stock" else "Out of Stock"
                else:
                    nice_label = str(v).replace("-", " ").title()
            active_filters.append(
                {
                    "param": p_key,
                    "value": v,
                    "label": nice_label,
                    "remove_url": _build_filter_url(drop_param=p_key, drop_value=v),
                }
            )
    if clean_min_price is not None or clean_max_price is not None:
        lo_txt = f"{clean_min_price:g}" if clean_min_price is not None else "0"
        hi_txt = f"{clean_max_price:g}" if clean_max_price is not None else "Any"
        active_filters.append(
            {
                "param": "price",
                "value": "price",
                "label": f"Price: {lo_txt} – {hi_txt} BHD",
                "remove_url": _build_filter_url(drop_param="price"),
            }
        )

    active_filter_count = len(active_filters)

    if best_sellers_only and not new_arrivals_only:
        catalog_heading = "Best Sellers"
    elif new_arrivals_only and not best_sellers_only:
        catalog_heading = "New Arrivals"
    else:
        catalog_heading = "Abaya Category"

    context = {
        "filter_form": filter_form,
        "products": visible_items,
        "total_count": total_count,
        "has_more": len(visible_items) < total_count,
        "next_page": page + 1,
        "search_query": search_query,
        "sort_by": sort_by,
        "best_sellers_only": best_sellers_only,
        "new_arrivals_only": new_arrivals_only,
        "catalog_heading": catalog_heading,
        "selected_categories": selected_categories,
        "selected_collections": selected_collections,
        "selected_styles": selected_styles,
        "selected_sleeves": selected_sleeves,
        "selected_colours": selected_colours,
        "selected_materials": selected_materials,
        "selected_availability": availability,
        "min_price": "" if clean_min_price is None else f"{clean_min_price:g}",
        "max_price": "" if clean_max_price is None else f"{clean_max_price:g}",
        "filter_groups": filter_groups,
        "price_bounds": storefront_payload["price_bounds"],
        "active_filter_count": active_filter_count,
        "active_filters": active_filters,
    }
    return render(request, "store/categories.html", context)


def product_detail_view(request: HttpRequest, slug: str) -> HttpResponse:
    """Dedicated Ready-to-Wear Abaya Product Details page (customer-safe boolean stock, custom measurements, Shila)."""
    product_doc = CatalogRepository.get_product_by_slug(slug)
    if not product_doc or product_doc.get("is_archived") or product_doc.get("is_published") is False:
        raise Http404("Abaya not found.")

    avail = CatalogRepository.compute_product_availability(product_doc)
    product = _enrich_storefront_product(product_doc, strip_warehouse_counts=True)
    collection = None
    if product_doc.get("collection_id"):
        col_doc = CatalogRepository.get_collection_by_id(product_doc["collection_id"])
        collection = serialize_doc(col_doc) if col_doc else None

    colour_gallery = product.get("colour_gallery") or []
    views_map = product.get("views") or {}
    images = product.get("images") or []
    front_img = (colour_gallery[0]["front"] if colour_gallery else "") or views_map.get("front") or (images[0] if images else "")
    side_img = (colour_gallery[0]["side"] if colour_gallery else "") or views_map.get("side") or (images[1] if len(images) > 1 else front_img)
    back_img = (colour_gallery[0]["back"] if colour_gallery else "") or views_map.get("back") or (images[2] if len(images) > 2 else front_img)

    in_stock = bool(avail["purchasable"])
    variant_availability = product.get("variant_availability") or []

    related = []
    if collection:
        related_docs = CatalogRepository.query_products(collection_slug=collection["slug"], only_available=False)
        related = [_enrich_storefront_product(p) for p in related_docs if p["slug"] != slug][:5]

    try:
        shila_data = InventoryRepository.get_public_shila_availability()
        raw_shila = (
            (shila_data.get("shila_colours") or shila_data.get("colours") or [])
            if isinstance(shila_data, dict)
            else []
        )
        shila_availability = _sanitize_shila_for_customer(raw_shila)
    except Exception:
        shila_availability = []

    return render(
        request,
        "store/product_detail.html",
        {
            "product": product,
            "collection": collection,
            "front_img": front_img,
            "side_img": side_img,
            "back_img": back_img,
            "colour_gallery": colour_gallery,
            "colour_gallery_json": json.dumps(colour_gallery),
            "in_stock": in_stock,
            "tracks_variants": bool(avail.get("tracks_variants", False)),
            "variant_availability_json": json.dumps(variant_availability),
            "add_to_cart_form": AddToCartForm(),
            "related_products": related,
            "shila_availability": shila_availability,
            "shila_availability_json": json.dumps(shila_availability),
        },
    )


def studio_view(request: HttpRequest) -> HttpResponse:
    """Customer-facing Bespoke Studio is intentionally removed; redirect cleanly to the storefront homepage."""
    return redirect("catalog:home")


@require_http_methods(["GET", "POST"])
def api_studio_designs_view(request: HttpRequest) -> JsonResponse:
    """List or save Custom Tailoring Studio designs for the current customer or guest session."""
    if not request.session.session_key:
        request.session.save()
    session_key = request.session.session_key or ""
    customer_oid = parse_object_id(request.session.get("luna_customer_id")) if request.session.get("luna_is_authenticated") else None

    if request.method == "GET":
        docs = CustomDesignRepository.list_designs(customer_oid, session_key)
        return JsonResponse({"ok": True, "designs": [serialize_doc(d) for d in docs]})

    try:
        payload = json.loads(request.body.decode("utf-8")) if request.body else {}
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"ok": False, "error": "Invalid JSON payload."}, status=400)

    raw_spec = payload.get("spec") if isinstance(payload.get("spec"), dict) else payload
    design_name = str(payload.get("name") or raw_spec.get("designName") or "").strip()
    saved = CustomDesignRepository.save_design(
        customer_id=customer_oid,
        session_key=session_key,
        raw_spec=raw_spec,
        design_name=design_name,
    )
    return JsonResponse({"ok": True, "design": serialize_doc(saved)}, status=201)


@require_http_methods(["DELETE", "POST"])
def api_studio_design_delete_view(request: HttpRequest, design_id: str) -> JsonResponse:
    """Delete an ownership-verified saved Custom Tailoring design."""
    session_key = request.session.session_key or ""
    customer_oid = parse_object_id(request.session.get("luna_customer_id")) if request.session.get("luna_is_authenticated") else None
    deleted = CustomDesignRepository.delete_design_for_owner(design_id, customer_oid, session_key)
    if not deleted:
        return JsonResponse({"ok": False, "error": "Saved design not found."}, status=404)
    return JsonResponse({"ok": True})


# ==============================================================================
# JSON API Endpoints (MongoDB-backed Storefront Integration)
# ==============================================================================
def api_health_view(request: HttpRequest) -> JsonResponse:
    """Verify MongoDB connectivity without exposing secrets."""
    try:
        health = ping_mongodb()
        return JsonResponse(health)
    except Exception as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=503)


def api_catalogue_view(request: HttpRequest) -> JsonResponse:
    """Return active collections, categories, and filtered products from MongoDB (customer-safe booleans only)."""
    raw_cols = CatalogRepository.list_active_collections()
    raw_cats = CatalogRepository.list_categories()
    cols_by_id = {c["_id"]: c for c in raw_cols}
    cats_by_id = {c["_id"]: c for c in raw_cats}

    def _safe_float(raw_val: str | None) -> float | None:
        if raw_val is None or not str(raw_val).strip():
            return None
        try:
            return float(str(raw_val).strip())
        except ValueError:
            return None

    validated = ShopFiltersRepository.validate_filter_params(
        categories=request.GET.getlist("category") or None,
        collections=request.GET.getlist("collection") or None,
        styles=request.GET.getlist("style") or None,
        sleeves=request.GET.getlist("sleeve") or None,
        colours=request.GET.getlist("colour") or None,
        materials=request.GET.getlist("material") or None,
        min_price=_safe_float(request.GET.get("min_price")),
        max_price=_safe_float(request.GET.get("max_price")),
        availability=request.GET.getlist("availability") or None,
        query_params=request.GET,
    )

    api_section = str(request.GET.get("section") or "").strip().lower()
    api_best_sellers_only = (
        str(request.GET.get("best_seller") or "").strip().lower() in ("1", "true", "yes", "on")
        or api_section == "best_sellers"
    )
    api_new_arrivals_only = (
        str(request.GET.get("new_arrival") or "").strip().lower() in ("1", "true", "yes", "on")
        or api_section == "new_arrivals"
    )

    filtered_docs = CatalogRepository.filter_catalogue(
        categories=validated["categories"] or None,
        collections=validated["collections"] or None,
        styles=validated["styles"] or None,
        sleeves=validated["sleeves"] or None,
        colours=validated["colours"] or None,
        materials=validated["materials"] or None,
        custom_filters=validated.get("custom_filters") or None,
        min_price=validated["min_price"],
        max_price=validated["max_price"],
        availability=validated["availability"] or None,
        search_query=request.GET.get("q", "").strip() or None,
        sort_by=request.GET.get("sort", "recommended"),
        best_sellers_only=api_best_sellers_only,
        new_arrivals_only=api_new_arrivals_only,
    )

    products = []
    for prod in filtered_docs:
        enriched = _enrich_storefront_product(prod, strip_warehouse_counts=True)
        col = cols_by_id.get(prod.get("collection_id"))
        cat = cats_by_id.get(prod.get("category_id"))
        if col:
            enriched["collection_slug"] = col.get("slug", "")
            enriched["collection_name"] = col.get("name", {}).get("en", "")
        if cat:
            enriched["category_slug"] = cat.get("slug", "")
            enriched["category_name"] = cat.get("name", {}).get("en", "")
        products.append(enriched)

    from apps.core.mongo import get_db

    unpublished_slugs = [
        str(d.get("slug") or "")
        for d in get_db().products.find(
            {"$or": [{"is_archived": True}, {"is_published": False}]},
            {"slug": 1},
        )
        if d.get("slug")
    ]

    cols = [serialize_doc(c) for c in raw_cols]
    cats = [serialize_doc(c) for c in raw_cats]
    response = JsonResponse(
        {
            "collections": cols,
            "categories": cats,
            "products": products,
            "unpublished_slugs": unpublished_slugs,
            "count": len(products),
        }
    )
    response["Cache-Control"] = "no-store"
    return response


def api_product_detail_view(request: HttpRequest, slug: str) -> JsonResponse:
    """
    Return a single published product + sanitized Shila availability + GCC delivery metadata
    for the compact Product Detail Overlay Modal (never cached, zero warehouse counts).
    """
    product_doc = CatalogRepository.get_product_by_slug(slug)
    if not product_doc or product_doc.get("is_archived") or product_doc.get("is_published") is False:
        return JsonResponse({"error": "Product not found."}, status=404)

    enriched = _enrich_storefront_product(product_doc, strip_warehouse_counts=True)
    try:
        shila_data = InventoryRepository.get_public_shila_availability()
        raw_shila = (
            (shila_data.get("shila_colours") or shila_data.get("colours") or [])
            if isinstance(shila_data, dict)
            else []
        )
        shila_colours = _sanitize_shila_for_customer(raw_shila)
    except Exception:
        shila_colours = []

    wishlist_slugs = request.session.get("luna_wishlist", [])
    delivery = _get_request_delivery_meta(request)

    response = JsonResponse(
        {
            "ok": True,
            "product": enriched,
            "shila_colours": shila_colours,
            "delivery": delivery,
            "is_wishlisted": slug in wishlist_slugs,
            "add_to_cart_url": reverse("orders:add_to_cart", kwargs={"slug": slug}),
            "wishlist_url": reverse("orders:toggle_wishlist", kwargs={"slug": slug}),
            "detail_page_url": reverse("catalog:product_detail", kwargs={"slug": slug}),
        }
    )
    response["Cache-Control"] = "no-store"
    return response


def api_shila_availability_view(request: HttpRequest) -> JsonResponse:
    """Return customer-safe live per-colour Shila availability booleans from MongoDB (never exposes metre counts)."""
    try:
        data = InventoryRepository.get_public_shila_availability()
        raw_colours = (
            (data.get("shila_colours") or data.get("colours") or [])
            if isinstance(data, dict)
            else []
        )
        colours_list = _sanitize_shila_for_customer(raw_colours)
        response = JsonResponse(
            {
                "ok": True,
                "live": True,
                "shila_colours": colours_list,
                "colours": colours_list,
            }
        )
    except Exception as exc:
        response = JsonResponse(
            {"ok": False, "live": False, "shila_colours": [], "colours": [], "error": str(exc)},
            status=503,
        )
    response["Cache-Control"] = "no-store"
    return response


def api_shop_filters_view(request: HttpRequest) -> JsonResponse:
    """Return live storefront Shop Filter groups, options, ordering, and price bounds from MongoDB."""
    try:
        payload = ShopFiltersRepository.get_storefront_payload()
        response = JsonResponse(payload)
    except Exception as exc:
        response = JsonResponse(
            {"ok": False, "live": False, "groups": [], "price_bounds": {"min_bhd": 0, "max_bhd": 0}, "error": str(exc)},
            status=503,
        )
    response["Cache-Control"] = "no-store"
    return response
