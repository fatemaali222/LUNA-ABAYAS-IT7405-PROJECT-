"""
Views for the RBAC-Protected LUNA Atelier Administrator Dashboard.

Every management view is protected by `@admin_required` and backed 100% by MongoDB
(`abaya_store`):
  - Admin Login / Logout (PBKDF2-verified against MongoDB `admin_users` or Django MongoDB staff)
  - Dashboard Overview (live MongoDB aggregation KPIs, order status breakdown, low stock alerts)
  - Inventory CRUD (search, collection/stock filters, inline stock update, image uploads, safe archive/delete)
  - Collections CRUD (live product counts, create/edit, activate/deactivate, safe delete)
  - Order Management (search, status/type filters, immutable snapshot inspection, status timeline,
    safe cancellation stock restoration, internal atelier notes)
  - Customer Directory & Customer Detail (live aggregated order count & spend, zero password exposure)
"""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

from datetime import date

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login as django_login, logout as django_logout
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.core.inventory_repository import (
    FINISHED_ADJUSTMENT_REASONS,
    MATERIAL_ADJUSTMENT_REASONS,
    InventoryRepository,
    format_quantity,
)
from apps.core.mongo import make_slug, ping_mongodb, serialize_doc
from apps.core.repositories import (
    AdminUserRepository,
    CatalogRepository,
    CustomerRepository,
    OrderRepository,
)
from apps.core.shop_filters_repository import ShopFiltersRepository

from .auth import (
    ADMIN_AUTH_SCOPE,
    AUTH_SCOPE_SESSION_KEY,
    admin_required,
    clear_admin_session_state,
    clear_customer_session_state,
    drain_messages,
    get_authenticated_admin,
)
from .forms import (
    AdminLoginForm,
    CategoryForm,
    CollectionForm,
    FinishedAbayaMovementForm,
    FinishedAbayaThresholdForm,
    MaterialAdjustmentForm,
    MaterialPurchaseForm,
    MaterialSettingsForm,
    OrderInternalNoteForm,
    OrderStatusForm,
    ProductForm,
    ShopFilterGroupCreateForm,
    ShopFilterGroupSettingsForm,
    ShopFilterOptionAddForm,
    ShopFilterOptionEditForm,
    StockUpdateForm,
)


ALLOWED_UPLOAD_SUBDIRS = {"products", "collections", "categories"}
MAX_IMAGE_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB


def _is_valid_image_header(header: bytes) -> bool:
    """Verify magic bytes for JPEG, PNG, or WebP images."""
    if header.startswith(b"\xff\xd8\xff"):
        return True  # JPEG
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return True  # PNG
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return True  # WebP
    return False


def _save_uploaded_image(uploaded_file, subdir: str, slug_hint: str) -> str:
    """Save a verified uploaded image safely inside MEDIA_ROOT/<subdir>/ and return its MEDIA_URL path."""
    if subdir not in ALLOWED_UPLOAD_SUBDIRS:
        raise ValueError("Unsupported upload directory.")
    if getattr(uploaded_file, "size", 0) > MAX_IMAGE_UPLOAD_BYTES:
        raise ValueError("Uploaded image exceeds the 5 MB limit.")

    ext = Path(uploaded_file.name).suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        raise ValueError("Only JPG, PNG, and WebP images are supported.")

    head = uploaded_file.read(16)
    uploaded_file.seek(0)
    if not _is_valid_image_header(head):
        raise ValueError("Uploaded file is not a valid JPG, PNG, or WebP image.")

    safe_name = f"{make_slug(slug_hint)}-{uuid.uuid4().hex[:8]}{ext}"
    media_root = Path(settings.MEDIA_ROOT).resolve()
    target_dir = (media_root / subdir).resolve()
    target_dir.relative_to(media_root)  # Guarantees path stays inside MEDIA_ROOT
    os.makedirs(target_dir, exist_ok=True)
    target_path = (target_dir / safe_name).resolve()
    target_path.relative_to(target_dir)

    with open(target_path, "wb+") as destination:
        for chunk in uploaded_file.chunks():
            destination.write(chunk)
    return f"{settings.MEDIA_URL.rstrip('/')}/{subdir}/{safe_name}"


def _canonical_colour_key(raw_value: str) -> str:
    """Return deterministic lowercase slug key for a colour name/code (matches frontend JS)."""
    return re.sub(r"[^a-z0-9]+", "-", str(raw_value or "").strip().lower()).strip("-")


def _extract_product_fallback_views(product_doc: dict[str, Any] | None) -> dict[str, str]:
    views_map = (product_doc.get("views") if isinstance(product_doc, dict) else None) or {}
    images = list((product_doc.get("images") if isinstance(product_doc, dict) else None) or [])
    front = str(views_map.get("front") or (images[0] if images else "")).strip()
    side = str(views_map.get("side") or (images[1] if len(images) > 1 else front)).strip()
    back = str(views_map.get("back") or (images[2] if len(images) > 2 else front)).strip()
    return {"front": front, "side": side, "back": back}


def _build_colour_image_sections(
    product_doc: dict[str, Any] | None,
    available_colours: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build per-colour Front/Side/Back image management sections for Edit/Create Abaya."""
    from apps.catalog.views import _find_explicit_colour_views, _resolve_disk_colour_views

    fallback_views = _extract_product_fallback_views(product_doc)
    explicit_colour_views = (
        product_doc.get("colour_views")
        if isinstance(product_doc, dict) and isinstance(product_doc.get("colour_views"), dict)
        else {}
    )
    angle_meta = (("front", "Front Image"), ("side", "Side Image"), ("back", "Back Image"))
    sections: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for idx, col in enumerate(available_colours or []):
        if not isinstance(col, dict):
            continue
        code = str(col.get("code") or "").strip()
        label_raw = col.get("label")
        label = str(
            label_raw.get("en") if isinstance(label_raw, dict) else (label_raw or code or f"Colour {idx + 1}")
        ).strip()
        c_key = _canonical_colour_key(label or code)
        if not c_key or c_key in seen_keys:
            continue
        seen_keys.add(c_key)

        hex_val = str(col.get("hex") or "#502636").strip()
        matched_explicit = _find_explicit_colour_views(explicit_colour_views, code, label)
        disk_views = (
            _resolve_disk_colour_views(product_doc, code, label)
            if isinstance(product_doc, dict)
            else {"front": "", "side": "", "back": ""}
        )

        slots: list[dict[str, str]] = []
        for angle, title in angle_meta:
            saved_url = ""
            source = "fallback"
            if matched_explicit is not None and angle in matched_explicit:
                explicit_val = str(matched_explicit.get(angle) or "").strip()
                if explicit_val:
                    saved_url = explicit_val
                    source = "custom"
                else:
                    saved_url = ""
                    source = "fallback"
            elif disk_views.get(angle):
                saved_url = str(disk_views[angle])
                source = "disk"
            slots.append(
                {
                    "angle": angle,
                    "title": title,
                    "saved_url": saved_url,
                    "source": source,
                    "fallback_url": fallback_views.get(angle, ""),
                    "file_input_name": f"colour_img_file__{c_key}__{angle}",
                    "remove_input_name": f"colour_img_remove__{c_key}__{angle}",
                }
            )
        sections.append(
            {
                "key": c_key,
                "code": code or c_key,
                "label": label,
                "hex": hex_val,
                "slots": slots,
            }
        )
    return sections


def _process_colour_image_uploads(
    request: HttpRequest,
    *,
    slug_hint: str,
    available_colours: list[dict[str, Any]],
    existing_product: dict[str, Any] | None = None,
) -> dict[str, dict[str, str]]:
    """
    Process independent per-colour Front/Side/Back uploads and removals without touching
    any other colour's saved images or unrelated product fields.
    """
    from apps.catalog.views import _resolve_disk_colour_views

    existing_raw = (
        existing_product.get("colour_views")
        if isinstance(existing_product, dict) and isinstance(existing_product.get("colour_views"), dict)
        else {}
    )
    # Start from normalized existing entries so untouched colours are preserved intact
    result: dict[str, dict[str, str]] = {}
    for raw_k, raw_v in existing_raw.items():
        if not isinstance(raw_v, dict):
            continue
        nk = _canonical_colour_key(str(raw_k or ""))
        if not nk:
            continue
        cleaned_angles: dict[str, str] = {}
        for angle in ("front", "side", "back"):
            if angle in raw_v and raw_v[angle] is not None:
                cleaned_angles[angle] = str(raw_v[angle]).strip()
        if cleaned_angles:
            result[nk] = cleaned_angles

    seen_keys: set[str] = set()
    for col in available_colours or []:
        if not isinstance(col, dict):
            continue
        code = str(col.get("code") or "").strip()
        label_raw = col.get("label")
        label = str(label_raw.get("en") if isinstance(label_raw, dict) else (label_raw or code)).strip()
        c_key = _canonical_colour_key(label or code)
        if not c_key or c_key in seen_keys:
            continue
        seen_keys.add(c_key)

        entry = dict(result.get(c_key) or {})
        # Also pull from code key if historically stored under a different alias
        code_key = _canonical_colour_key(code)
        if code_key and code_key != c_key and code_key in result:
            for ang, val in result[code_key].items():
                entry.setdefault(ang, val)
            result.pop(code_key, None)

        disk_views = (
            _resolve_disk_colour_views(existing_product, code, label)
            if isinstance(existing_product, dict)
            else {"front": "", "side": "", "back": ""}
        )

        for angle in ("front", "side", "back"):
            file_field = f"colour_img_file__{c_key}__{angle}"
            remove_field = f"colour_img_remove__{c_key}__{angle}"
            uploaded = request.FILES.get(file_field)
            remove_requested = str(request.POST.get(remove_field) or "").strip() == "1"

            if uploaded:
                entry[angle] = _save_uploaded_image(uploaded, "products", f"{slug_hint}-{c_key}-{angle}")
            elif remove_requested:
                if disk_views.get(angle):
                    # Explicitly bypass auto-matched disk colour image -> storefront uses product fallback
                    entry[angle] = ""
                else:
                    entry.pop(angle, None)

        if entry:
            result[c_key] = entry
        else:
            result.pop(c_key, None)

    return result


# ==============================================================================
# 1. Administrator Authentication (Isolated from Customer OTP Login)
# ==============================================================================
def admin_login_view(request: HttpRequest) -> HttpResponse:
    if get_authenticated_admin(request):
        return redirect("atelier_admin:dashboard")

    next_url = request.GET.get("next") or request.POST.get("next") or ""
    form = AdminLoginForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        identifier = form.cleaned_data["identifier"]
        password = form.cleaned_data["password"]

        # 1. Verify against MongoDB `admin_users` collection
        admin_doc = AdminUserRepository.authenticate_admin(identifier, password)
        if admin_doc:
            drain_messages(request)
            clear_customer_session_state(request)
            clear_admin_session_state(request, clear_django_user=True)
            request.session.cycle_key()
            request.session[AUTH_SCOPE_SESSION_KEY] = ADMIN_AUTH_SCOPE
            request.session["luna_admin_id"] = str(admin_doc["_id"])
            request.session["luna_admin_role"] = admin_doc["role"]
            request.session.modified = True
            admin_display_name = str(admin_doc.get("full_name") or admin_doc.get("username") or "").strip()
            messages.success(
                request,
                f"Welcome back, {admin_display_name}.",
                extra_tags="admin_portal",
            )
            if (
                next_url
                and next_url.startswith("/atelier-admin/")
                and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()})
            ):
                return redirect(next_url)
            return redirect("atelier_admin:dashboard")

        # 2. Fallback: verify against Django's MongoDB-backed staff/superuser account (username or email)
        if not AdminUserRepository.find_by_identifier(identifier):
            dj_user = authenticate(request, username=identifier, password=password)
            if dj_user is None and "@" in identifier:
                from django.contrib.auth import get_user_model

                matched = get_user_model().objects.filter(email__iexact=identifier.strip()).first()
                if matched is not None:
                    dj_user = authenticate(request, username=matched.get_username(), password=password)
            if dj_user is not None and dj_user.is_active and (dj_user.is_staff or dj_user.is_superuser):
                drain_messages(request)
                clear_customer_session_state(request)
                clear_admin_session_state(request, clear_django_user=False)
                django_login(request, dj_user)
                request.session[AUTH_SCOPE_SESSION_KEY] = ADMIN_AUTH_SCOPE
                request.session.modified = True
                admin_display_name = str(dj_user.get_full_name() or dj_user.username).strip()
                messages.success(
                    request,
                    f"Welcome back, {admin_display_name}.",
                    extra_tags="admin_portal",
                )
                if (
                    next_url
                    and next_url.startswith("/atelier-admin/")
                    and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()})
                ):
                    return redirect(next_url)
                return redirect("atelier_admin:dashboard")

        messages.error(request, "Invalid administrator credentials or inactive account.", extra_tags="admin_portal")

    return render(
        request,
        "atelier_admin/login.html",
        {"form": form, "next_url": next_url},
    )


@require_POST
def admin_logout_view(request: HttpRequest) -> HttpResponse:
    drain_messages(request)
    clear_admin_session_state(request, clear_django_user=False)
    clear_customer_session_state(request)
    if getattr(request, "user", None) and request.user.is_authenticated:
        django_logout(request)
    else:
        request.session.flush()
    messages.info(request, "You have signed out of the LUNA Atelier Admin Dashboard.", extra_tags="admin_portal")
    return redirect("atelier_admin:login")


# ==============================================================================
# 2. Dashboard Overview (Live MongoDB Aggregations)
# ==============================================================================
@admin_required
def admin_root_redirect_view(request: HttpRequest) -> HttpResponse:
    """Redirect verified admins from /atelier-admin/ to /atelier-admin/dashboard/."""
    return redirect("atelier_admin:dashboard")


@admin_required
def admin_api_overview_view(request: HttpRequest) -> JsonResponse:
    """Protected JSON overview endpoint verifying server-side admin RBAC."""
    analytics = OrderRepository.get_dashboard_analytics()
    return JsonResponse(
        {
            "ok": True,
            "admin": request.atelier_admin.get("username", ""),  # type: ignore[attr-defined]
            "role": request.atelier_admin.get("role", ""),  # type: ignore[attr-defined]
            "kpis": {
                "total_orders": analytics["total_orders"],
                "active_revenue_bhd": analytics["active_revenue_bhd"],
                "pending_orders_count": analytics["pending_orders_count"],
                "active_products_count": analytics["active_products_count"],
                "low_stock_count": analytics["low_stock_count"],
                "out_of_stock_count": analytics["out_of_stock_count"],
                "total_customers": analytics["total_customers"],
            },
        }
    )


@admin_required
def dashboard_view(request: HttpRequest) -> HttpResponse:
    analytics = OrderRepository.get_dashboard_analytics()
    analytics["recent_orders"] = [serialize_doc(o) for o in analytics["recent_orders"]]
    analytics["low_stock_products"] = [serialize_doc(p) for p in analytics["low_stock_products"]]
    analytics["out_of_stock_products"] = [serialize_doc(p) for p in analytics["out_of_stock_products"]]
    recent_logs = [serialize_doc(log) for log in CatalogRepository.list_inventory_logs(limit=10)]

    try:
        mongo_status = ping_mongodb()
    except Exception:
        mongo_status = {"ok": False, "database": settings.MONGODB_DB_NAME, "server_version": "unreachable"}

    return render(
        request,
        "atelier_admin/dashboard.html",
        {
            "active_nav": "dashboard",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "analytics": analytics,
            "recent_inventory_logs": recent_logs,
            "mongo_status": mongo_status,
        },
    )


# ==============================================================================
# 3. Inventory / Product CRUD & Stock Management
# ==============================================================================
VALID_INVENTORY_TABS = ("finished", "shila", "movements")


def _inventory_tab_redirect(tab: str) -> HttpResponse:
    safe_tab = tab if tab in VALID_INVENTORY_TABS else "finished"
    return redirect(f"{reverse('atelier_admin:inventory')}?tab={safe_tab}")


def _admin_actor(request: HttpRequest) -> tuple[str, str]:
    admin_user = request.atelier_admin  # type: ignore[attr-defined]
    name = admin_user.get("full_name") or admin_user.get("username") or "Atelier Admin"
    actor_id = str(admin_user.get("_id") or "")
    return name, actor_id


@admin_required
def inventory_list_view(request: HttpRequest) -> HttpResponse:
    # Ensure initial Shila records exist without running write reconciliation on GET page loads
    InventoryRepository.ensure_initial_inventory_records(run_reconcile=False)
    # Non-destructive bridge: if MongoDB products collection is empty, connect existing storefront abayas
    # with unverified stock (None — never inventing stock counts) so Finished Abayas & Catalogue Audit reflect real products.
    CatalogRepository.connect_existing_storefront_catalogue(only_if_empty=True)

    active_tab = request.GET.get("tab", "finished").strip().lower()
    if active_tab not in VALID_INVENTORY_TABS:
        active_tab = "finished"

    # Finished Abaya filters & sorting
    search = request.GET.get("q", "").strip()
    collection_slug = request.GET.get("collection", "").strip()
    category_slug = request.GET.get("category", "").strip()
    stock_filter = request.GET.get("stock", "all").strip()
    review_only = request.GET.get("review", "").strip().lower() in ("1", "true", "yes")
    finished_sort = request.GET.get("sort", "stock_asc").strip()

    products = [
        serialize_doc(p)
        for p in CatalogRepository.list_admin_inventory(
            search=search,
            collection_slug=collection_slug,
            category_slug=category_slug,
            stock_filter=stock_filter,
            review_only=review_only,
        )
    ]
    if finished_sort == "stock_desc":
        products.sort(
            key=lambda p: (
                1 if p.get("stock_unverified") else 0,
                -(int(p.get("stock_quantity") or 0)),
                str((p.get("name") or {}).get("en", "") if isinstance(p.get("name"), dict) else p.get("name", "")).lower(),
            )
        )
    elif finished_sort == "name_asc":
        products.sort(
            key=lambda p: str((p.get("name") or {}).get("en", "") if isinstance(p.get("name"), dict) else p.get("name", "")).lower()
        )
    elif finished_sort == "price_desc":
        products.sort(key=lambda p: -float(p.get("price_bhd", 0)))

    collections = [serialize_doc(c) for c in CatalogRepository.list_all_collections_with_counts()]
    categories = [serialize_doc(c) for c in CatalogRepository.list_all_categories_with_counts()]
    catalogue_audit = CatalogRepository.get_catalogue_audit_report()
    finished_logs = [serialize_doc(log) for log in CatalogRepository.list_inventory_logs(limit=40)]

    # Shila Inventory filters (10 independent Shila colours tracked in metres)
    mat_search = request.GET.get("mq", "").strip()
    mat_status = request.GET.get("mstatus", "all").strip()
    mat_sort = request.GET.get("msort", "name_asc").strip()

    shilas = InventoryRepository.list_materials(
        category="shila",
        search=mat_search if active_tab == "shila" else "",
        status_filter=mat_status if active_tab == "shila" else "all",
        sort_by=mat_sort if active_tab == "shila" else "name_asc",
    )

    # Central Purchase History & Movements filters
    mov_scope = request.GET.get("scope", "all").strip().lower()
    if mov_scope not in ("all", "shila", "finished"):
        mov_scope = "all"
    mov_search = request.GET.get("hq", "").strip()

    material_purchases = InventoryRepository.list_material_purchases(
        category="shila" if mov_scope in ("all", "shila") else "",
        search=mov_search,
        limit=100,
    )
    unified_movements = InventoryRepository.list_unified_movements(
        scope=mov_scope,
        search=mov_search,
        limit=120,
    )
    unified_movements_total = InventoryRepository.count_unified_movements(
        scope=mov_scope,
        search=mov_search,
    )

    # Dynamic Summary KPIs & Alerts (100% live from MongoDB)
    summary = InventoryRepository.get_inventory_summary()

    return render(
        request,
        "atelier_admin/inventory_list.html",
        {
            "active_nav": "inventory",
            "active_tab": active_tab,
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "summary": summary,
            "today_iso": date.today().isoformat(),
            "submission_token": uuid.uuid4().hex,
            # Finished abayas
            "products": products,
            "collections": collections,
            "categories": categories,
            "catalogue_audit": catalogue_audit,
            "finished_logs": finished_logs,
            "search": search,
            "selected_collection": collection_slug,
            "selected_category": category_slug,
            "selected_stock": stock_filter,
            "review_only": review_only,
            "selected_sort": finished_sort,
            "finished_adjustment_reasons": FINISHED_ADJUSTMENT_REASONS,
            # Shila Inventory
            "shilas": shilas,
            "material_conflicts": summary.get("material_conflicts", []),
            "shila_conflicts": [c for c in summary.get("material_conflicts", []) if c.get("category") == "shila"],
            "mat_search": mat_search,
            "mat_status": mat_status,
            "mat_sort": mat_sort,
            "material_adjustment_reasons": MATERIAL_ADJUSTMENT_REASONS,
            # Purchases & movements
            "material_purchases": material_purchases,
            "unified_movements": unified_movements,
            "unified_movements_total": unified_movements_total,
            "mov_scope": mov_scope,
            "mov_search": mov_search,
        },
    )


@admin_required
@require_POST
def catalogue_audit_run_view(request: HttpRequest) -> HttpResponse:
    sync_res = InventoryRepository.reconcile_product_stock_consistency()
    reconciled = int(sync_res.get("reconciled_count", 0))
    report = CatalogRepository.audit_and_flag_catalogue()
    flagged = int(report.get("flagged_count", 0))
    total = int(report.get("total_products", 0))
    unverified = int(report.get("unverified_stock_count", 0))
    sync_note = f"{reconciled} stock record(s) synchronized; " if reconciled > 0 else ""
    if flagged > 0 or unverified > 0:
        parts = []
        if flagged > 0:
            parts.append(f"{flagged} abaya(s) flagged for review")
        if unverified > 0:
            parts.append(f"{unverified} with unverified stock quantities")
        messages.warning(
            request,
            f"Catalogue audit completed across {total} abayas: {sync_note}{', '.join(parts)} (no assignments or stock counts were guessed or deleted).",
        )
    else:
        messages.success(
            request,
            f"Catalogue audit completed across {total} abayas: {sync_note}all products have valid collection, category, and confirmed stock records.",
        )
    return _inventory_tab_redirect("finished")


@admin_required
@require_POST
def connect_catalogue_view(request: HttpRequest) -> HttpResponse:
    result = CatalogRepository.connect_existing_storefront_catalogue(only_if_empty=False)
    connected = int(result.get("connected_count", 0))
    existing = int(result.get("already_existing_count", 0))
    if connected > 0:
        messages.success(
            request,
            f"Connected {connected} existing storefront abaya(s) into Finished Abaya Inventory (stock marked Unverified for admin confirmation; {existing} already tracked).",
        )
    else:
        messages.info(
            request,
            f"All {existing} existing storefront abaya(s) are already connected in MongoDB Finished Abaya Inventory.",
        )
    return _inventory_tab_redirect("finished")


@admin_required
@require_POST
def reconcile_materials_view(request: HttpRequest) -> HttpResponse:
    actor_name, _ = _admin_actor(request)
    next_tab = request.POST.get("next_tab", "shila").strip()
    report = InventoryRepository.reconcile_duplicate_materials(actor=actor_name)
    merged = int(report.get("duplicates_merged", 0))
    conflicts = report.get("conflicts_flagged") or []
    if conflicts:
        messages.warning(
            request,
            f"Reconciled {merged} duplicate material record(s). {len(conflicts)} balance conflict(s) were flagged for manual admin review rather than guessing.",
        )
    elif merged > 0:
        messages.success(
            request,
            f"Successfully reconciled {merged} duplicate material record(s) and enforced canonical uniqueness.",
        )
    else:
        messages.info(
            request,
            "Inventory materials checked: no duplicate fabric or Shila records were found.",
        )
    return _inventory_tab_redirect(next_tab)


@admin_required
@require_POST
def resolve_material_conflict_view(request: HttpRequest, material_key: str) -> HttpResponse:
    actor_name, _ = _admin_actor(request)
    next_tab = request.POST.get("next_tab", "shila").strip()
    updated = InventoryRepository.resolve_material_conflict(material_key, actor=actor_name)
    if updated:
        messages.success(
            request,
            f"Marked reconciliation conflict on '{updated.get('name', material_key)}' as reviewed.",
        )
    else:
        messages.error(request, "Material record not found.")
    return _inventory_tab_redirect(next_tab)


@admin_required
@require_POST
def product_toggle_published_view(request: HttpRequest, slug: str) -> HttpResponse:
    updated = CatalogRepository.toggle_product_published(slug)
    if not updated:
        messages.error(request, "Product not found.")
    else:
        prod_name = CatalogRepository._product_name_en(updated)
        if updated.get("is_published", True):
            messages.success(request, f"'{prod_name}' is now published and visible on the storefront.")
        else:
            messages.info(request, f"'{prod_name}' has been hidden from the storefront (admin unpublished).")
    return _inventory_tab_redirect("finished")


@admin_required
def product_create_view(request: HttpRequest) -> HttpResponse:
    collections = CatalogRepository.list_all_collections_with_counts()
    categories = CatalogRepository.list_all_categories_with_counts()
    if not categories and request.method == "GET":
        messages.warning(request, "Please create at least one category before publishing a new abaya.")

    form = ProductForm(request.POST or None, request.FILES or None, collections=collections, categories=categories)
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        slug_hint = cd.get("slug") or cd["name_en"]
        try:
            front_url = (
                _save_uploaded_image(cd["front_image_upload"], "products", f"{slug_hint}-front")
                if cd.get("front_image_upload")
                else (cd.get("front_image_url") or "").strip()
            )
            side_url = (
                _save_uploaded_image(cd["side_image_upload"], "products", f"{slug_hint}-side")
                if cd.get("side_image_upload")
                else (cd.get("side_image_url") or front_url).strip()
            )
            back_url = (
                _save_uploaded_image(cd["back_image_upload"], "products", f"{slug_hint}-back")
                if cd.get("back_image_upload")
                else (cd.get("back_image_url") or front_url).strip()
            )
            images = [u for u in [front_url, side_url, back_url] if u]
            variant_stock = form.parse_variant_stock()
            parsed_colours = form.parse_colours()
            colour_views = _process_colour_image_uploads(
                request,
                slug_hint=slug_hint,
                available_colours=parsed_colours,
                existing_product=None,
            )

            created = CatalogRepository.create_product(
                {
                    "name_en": cd["name_en"],
                    "slug": cd.get("slug", ""),
                    "collection_id": cd.get("collection_id") or None,
                    "category_id": cd.get("category_id") or None,
                    "price_bhd": cd["price_bhd"],
                    "original_price_bhd": cd.get("original_price_bhd"),
                    "stock_quantity": sum(int(v.get("stock_quantity", 0)) for v in variant_stock),
                    "style": cd["style"],
                    "sleeve_type": cd["sleeve_type"],
                    "material": cd["material"],
                    "badge": cd.get("badge", ""),
                    "description_en": cd.get("description_en", ""),
                    "available_colours": parsed_colours,
                    "available_sizes": form.parse_sizes(),
                    "variant_stock": variant_stock,
                    "customisation_config": {
                        "allow_standard_sizes": bool(cd.get("allow_standard_sizes", True)),
                        "allow_custom_measurements": False,
                        "allow_shila": bool(cd.get("allow_shila", True)),
                        "allow_buttons": bool(cd.get("allow_buttons", True)),
                        "allow_notes": False,
                    },
                    "images": images,
                    "views": {"front": front_url, "side": side_url, "back": back_url},
                    "colour_views": colour_views,
                    "is_published": bool(cd.get("is_published", True)),
                    "is_available": bool(cd.get("is_published", True)),
                    "is_best_seller": bool(cd.get("is_best_seller", False)),
                    "is_new_arrival": bool(cd.get("is_new_arrival", False)),
                }
            )
            messages.success(request, f"Created abaya '{created['name']['en']}' in MongoDB inventory.")
            return redirect("atelier_admin:inventory")
        except ValueError as exc:
            messages.error(request, str(exc))

    default_colours = [
        {"code": c.strip().lower(), "label": {"en": c.strip(), "ar": c.strip()}, "hex": "#502636"}
        for c in str(form.data.get("colours_csv") if request.method == "POST" else form.fields["colours_csv"].initial or "").split(",")
        if c.strip()
    ]
    return render(
        request,
        "atelier_admin/product_form.html",
        {
            "active_nav": "inventory",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "form": form,
            "mode": "create",
            "colour_image_sections": _build_colour_image_sections(None, default_colours),
            "product_fallback_views": {"front": "", "side": "", "back": ""},
            "initial_variants_json": form.data.get("variant_stock_json", "[]") if request.method == "POST" else "[]",
        },
    )


@admin_required
def product_edit_view(request: HttpRequest, slug: str) -> HttpResponse:
    product = CatalogRepository.get_product_by_slug(slug)
    if not product:
        raise Http404("Product not found.")

    collections = CatalogRepository.list_all_collections_with_counts()
    categories = CatalogRepository.list_all_categories_with_counts()
    views_map = product.get("views") or {}
    images = product.get("images") or []
    cust_cfg = product.get("customisation_config") or {}
    stock_summary = CatalogRepository.compute_product_stock_summary(product)
    raw_variants = product.get("variant_stock") if isinstance(product.get("variant_stock"), list) else []
    existing_variants = []
    for row in raw_variants:
        if not isinstance(row, dict):
            continue
        r_col = " ".join(str(row.get("colour") or "").strip().split())
        r_sz = str(row.get("size") or "").strip()
        if r_sz.lower().startswith("gulf "):
            r_sz = r_sz[5:].strip()
        if r_sz.lower().startswith("size "):
            r_sz = r_sz[5:].strip()
        if not r_col or not r_sz:
            continue
        raw_q = row.get("stock_quantity")
        is_unverified_row = (raw_q is None) or bool(row.get("stock_unverified", False))
        raw_t = row.get("low_stock_threshold")
        thresh = 5 if raw_t in (None, "") else max(0, int(raw_t))
        existing_variants.append(
            {
                "colour": r_col,
                "size": r_sz,
                "stock_quantity": 0 if is_unverified_row else max(0, int(raw_q or 0)),
                "low_stock_threshold": thresh,
            }
        )

    initial = {
        "name_en": product.get("name", {}).get("en", ""),
        "slug": product.get("slug", ""),
        "collection_id": str(product["collection_id"]) if product.get("collection_id") else "",
        "category_id": str(product["category_id"]) if product.get("category_id") else "",
        "price_bhd": product.get("price_bhd", 0),
        "original_price_bhd": product.get("original_price_bhd") or "",
        "stock_quantity": stock_summary["stock_quantity"],
        "style": product.get("style", "Open Abaya"),
        "sleeve_type": product.get("sleeve_type", "Regular Sleeves"),
        "material": product.get("material", "Crepe"),
        "badge": product.get("badge", ""),
        "colours_csv": ", ".join(c.get("label", {}).get("en", "") for c in (product.get("available_colours") or [])),
        "sizes_csv": ", ".join(product.get("available_sizes") or ["52", "54", "56", "58"]),
        "description_en": product.get("description", {}).get("en", ""),
        "front_image_url": views_map.get("front") or (images[0] if images else ""),
        "side_image_url": views_map.get("side") or (images[1] if len(images) > 1 else ""),
        "back_image_url": views_map.get("back") or (images[2] if len(images) > 2 else ""),
        "is_published": bool(product.get("is_published", True)),
        "is_available": bool(product.get("is_published", True)),
        "is_best_seller": bool(product.get("is_best_seller", False)),
        "is_new_arrival": bool(product.get("is_new_arrival", False)),
        "allow_standard_sizes": cust_cfg.get("allow_standard_sizes", True),
        "allow_shila": cust_cfg.get("allow_shila", True),
        "allow_buttons": cust_cfg.get("allow_buttons", True),
        "variant_stock_json": json.dumps(existing_variants),
    }

    form = ProductForm(
        request.POST or None,
        request.FILES or None,
        initial=initial,
        collections=collections,
        categories=categories,
    )
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        slug_hint = cd.get("slug") or slug
        try:
            front_url = (
                _save_uploaded_image(cd["front_image_upload"], "products", f"{slug_hint}-front")
                if cd.get("front_image_upload")
                else (cd.get("front_image_url") or initial["front_image_url"]).strip()
            )
            side_url = (
                _save_uploaded_image(cd["side_image_upload"], "products", f"{slug_hint}-side")
                if cd.get("side_image_upload")
                else (cd.get("side_image_url") or initial["side_image_url"] or front_url).strip()
            )
            back_url = (
                _save_uploaded_image(cd["back_image_upload"], "products", f"{slug_hint}-back")
                if cd.get("back_image_upload")
                else (cd.get("back_image_url") or initial["back_image_url"] or front_url).strip()
            )
            updated_images = [u for u in [front_url, side_url, back_url] if u]
            variant_stock = form.parse_variant_stock()
            parsed_colours = form.parse_colours()
            colour_views = _process_colour_image_uploads(
                request,
                slug_hint=slug_hint,
                available_colours=parsed_colours,
                existing_product=product,
            )

            actor_name, actor_id = _admin_actor(request)
            edit_submission_token = str(request.POST.get("submission_token") or "").strip()[:80]
            updated = CatalogRepository.update_product(
                slug,
                {
                    "name_en": cd["name_en"],
                    "slug": cd.get("slug", slug),
                    "collection_id": cd.get("collection_id") or None,
                    "category_id": cd.get("category_id") or None,
                    "price_bhd": cd["price_bhd"],
                    "original_price_bhd": cd.get("original_price_bhd"),
                    "stock_quantity": sum(int(v.get("stock_quantity", 0)) for v in variant_stock),
                    "style": cd["style"],
                    "sleeve_type": cd["sleeve_type"],
                    "material": cd["material"],
                    "badge": cd.get("badge", ""),
                    "description_en": cd.get("description_en", ""),
                    "available_colours": parsed_colours,
                    "available_sizes": form.parse_sizes(),
                    "variant_stock": variant_stock,
                    "customisation_config": {
                        "allow_standard_sizes": bool(cd.get("allow_standard_sizes", True)),
                        "allow_custom_measurements": False,
                        "allow_shila": bool(cd.get("allow_shila", True)),
                        "allow_buttons": bool(cd.get("allow_buttons", True)),
                        "allow_notes": False,
                    },
                    "images": updated_images,
                    "views": {"front": front_url, "side": side_url, "back": back_url},
                    "colour_views": colour_views,
                    "is_published": bool(cd.get("is_published", True)),
                    "is_available": bool(cd.get("is_published", True)),
                    "is_best_seller": bool(cd.get("is_best_seller", False)),
                    "is_new_arrival": bool(cd.get("is_new_arrival", False)),
                },
                actor=actor_name,
                actor_id=actor_id,
                submission_token=edit_submission_token,
            )
            messages.success(request, f"Updated '{updated['name']['en']}' successfully.")
            return redirect("atelier_admin:inventory")
        except ValueError as exc:
            messages.error(request, str(exc))

    product_ctx = serialize_doc(product)
    product_ctx["stock_quantity"] = stock_summary["stock_quantity"]
    colour_image_sections = _build_colour_image_sections(product, product.get("available_colours") or [])
    return render(
        request,
        "atelier_admin/product_form.html",
        {
            "active_nav": "inventory",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "form": form,
            "mode": "edit",
            "product": product_ctx,
            "submission_token": uuid.uuid4().hex,
            "colour_image_sections": colour_image_sections,
            "product_fallback_views": _extract_product_fallback_views(product),
            "initial_variants_json": form.data.get("variant_stock_json", initial["variant_stock_json"])
            if request.method == "POST"
            else initial["variant_stock_json"],
        },
    )


@admin_required
@require_POST
def product_stock_update_view(request: HttpRequest, slug: str) -> HttpResponse:
    form = StockUpdateForm(request.POST)
    if form.is_valid():
        actor_name, actor_id = _admin_actor(request)
        stock_token = str(request.POST.get("submission_token") or "").strip()[:80]
        try:
            updated = CatalogRepository.update_product_stock(
                slug,
                form.cleaned_data["stock_quantity"],
                variant_colour=form.cleaned_data["variant_colour"],
                variant_size=form.cleaned_data["variant_size"],
                actor=actor_name,
                actor_id=actor_id,
                reason="Admin variant stock update",
                submission_token=stock_token,
            )
            if updated:
                messages.success(
                    request,
                    f"Variant stock for '{updated['name']['en']}' ({form.cleaned_data['variant_colour']}, Size {form.cleaned_data['variant_size']}) updated. Total stock: {updated['stock_quantity']} pcs.",
                )
            else:
                messages.error(request, "Product not found.")
        except ValueError as exc:
            messages.error(request, str(exc))
    else:
        messages.error(
            request,
            "Finished abaya stock can only be updated for a specific Colour × Gulf Size variant. Use Edit to manage variant stock.",
        )
    referer = request.META.get("HTTP_REFERER") or ""
    if referer and url_has_allowed_host_and_scheme(referer, allowed_hosts={request.get_host()}):
        return redirect(referer)
    return redirect("atelier_admin:inventory")


@admin_required
@require_POST
def finished_abaya_movement_view(request: HttpRequest, slug: str) -> HttpResponse:
    form = FinishedAbayaMovementForm(request.POST)
    if not form.is_valid():
        first_err = next(iter(form.errors.values()))[0] if form.errors else "Invalid finished-abaya stock movement."
        messages.error(request, str(first_err))
        return _inventory_tab_redirect("finished")

    actor_name, actor_id = _admin_actor(request)
    cd = form.cleaned_data
    try:
        log_doc, was_duplicate = InventoryRepository.adjust_finished_abaya_stock(
            slug=slug,
            mode=cd["mode"],
            quantity=cd["quantity"],
            variant_colour=cd.get("variant_colour", ""),
            variant_size=cd.get("variant_size", ""),
            reason=cd.get("reason", ""),
            notes=cd.get("notes", ""),
            actor=actor_name,
            actor_id=actor_id,
            submission_token=cd.get("submission_token", ""),
        )
        if was_duplicate:
            messages.info(request, "This stock movement was already recorded (duplicate submission prevented).")
        else:
            delta = int(log_doc["delta"])
            sign = "+" if delta > 0 else ""
            messages.success(
                request,
                f"Recorded {sign}{delta} pcs for '{log_doc['product_name']}'. New balance: {log_doc['new_stock']} pcs.",
            )
    except ValueError as exc:
        messages.error(request, str(exc))
    return _inventory_tab_redirect("finished")


@admin_required
@require_POST
def finished_abaya_threshold_view(request: HttpRequest, slug: str) -> HttpResponse:
    form = FinishedAbayaThresholdForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Please enter a valid non-negative low-stock threshold.")
        return _inventory_tab_redirect("finished")
    try:
        updated = InventoryRepository.update_finished_abaya_threshold(
            slug=slug,
            low_stock_threshold=form.cleaned_data["low_stock_threshold"],
        )
        messages.success(
            request,
            f"Updated low-stock alert threshold for '{updated['name']['en']}' to {updated['low_stock_threshold']} pcs (stock balance unchanged).",
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    return _inventory_tab_redirect("finished")


@admin_required
@require_POST
def material_purchase_view(request: HttpRequest, material_key: str) -> HttpResponse:
    return_tab = request.POST.get("return_tab", "shila").strip().lower()
    form = MaterialPurchaseForm(request.POST)
    if not form.is_valid():
        first_err = next(iter(form.errors.values()))[0] if form.errors else "Please check the purchase receipt fields."
        messages.error(request, str(first_err))
        return _inventory_tab_redirect(return_tab)

    actor_name, actor_id = _admin_actor(request)
    cd = form.cleaned_data
    p_date = cd["purchase_date"].isoformat() if cd.get("purchase_date") else ""
    try:
        purchase, was_duplicate = InventoryRepository.receive_material_purchase(
            material_key=material_key,
            quantity_received=cd["quantity_received"],
            supplier=cd.get("supplier", ""),
            unit_cost_bhd=cd.get("unit_cost_bhd"),
            purchase_date=p_date,
            notes=cd.get("notes", ""),
            actor=actor_name,
            actor_id=actor_id,
            submission_token=cd.get("submission_token", ""),
        )
        if was_duplicate:
            messages.info(request, "This purchase receipt was already recorded (duplicate submission prevented).")
        else:
            cost_note = (
                f" · Total Cost: {purchase['total_cost_bhd']:.3f} BHD"
                if purchase.get("total_cost_bhd") is not None
                else ""
            )
            messages.success(
                request,
                f"Received +{format_quantity(purchase['quantity_received'], purchase['unit_label'])} of "
                f"'{purchase['material_name']}'. New balance: "
                f"{format_quantity(purchase['new_stock'], purchase['unit_label'])}{cost_note}.",
            )
    except ValueError as exc:
        messages.error(request, str(exc))
    return _inventory_tab_redirect(return_tab)


@admin_required
@require_POST
def material_adjust_view(request: HttpRequest, material_key: str) -> HttpResponse:
    return_tab = request.POST.get("return_tab", "shila").strip().lower()
    form = MaterialAdjustmentForm(request.POST)
    if not form.is_valid():
        first_err = next(iter(form.errors.values()))[0] if form.errors else "Please check the stock adjustment fields."
        messages.error(request, str(first_err))
        return _inventory_tab_redirect(return_tab)

    actor_name, actor_id = _admin_actor(request)
    cd = form.cleaned_data
    qty = float(cd["quantity"]) if cd.get("quantity") is not None else 0.0
    threshold = cd.get("low_stock_threshold")
    try:
        if qty > 0:
            movement, was_duplicate = InventoryRepository.adjust_material_stock(
                material_key=material_key,
                direction=cd["direction"],
                quantity=qty,
                reason=cd.get("reason", ""),
                notes=cd.get("notes", ""),
                low_stock_threshold=threshold,
                actor=actor_name,
                actor_id=actor_id,
                submission_token=cd.get("submission_token", ""),
            )
            if was_duplicate:
                messages.info(request, "This stock adjustment was already recorded (duplicate submission prevented).")
            else:
                delta = float(movement["quantity_delta"])
                sign = "+" if delta > 0 else ""
                thresh_note = (
                    f" · Low-stock threshold: ≤ {format_quantity(threshold, movement['unit_label'])}"
                    if threshold is not None
                    else ""
                )
                messages.success(
                    request,
                    f"Adjusted '{movement['material_name']}' by {sign}{format_quantity(delta, movement['unit_label'])}. "
                    f"New balance: {format_quantity(movement['new_stock'], movement['unit_label'])}{thresh_note}.",
                )
        elif threshold is not None:
            updated = InventoryRepository.update_material_threshold(
                material_key=material_key,
                low_stock_threshold=threshold,
            )
            messages.success(
                request,
                f"Updated low-stock threshold for '{updated['name']}' to ≤ {updated['threshold_display']} "
                f"(current balance of {updated['quantity_display']} unchanged).",
            )
    except ValueError as exc:
        messages.error(request, str(exc))
    return _inventory_tab_redirect(return_tab)


@admin_required
@require_POST
def material_toggle_visibility_view(request: HttpRequest, material_key: str) -> HttpResponse:
    updated = InventoryRepository.toggle_shila_visibility(material_key)
    if not updated:
        messages.error(request, "Shila colour not found.")
    elif updated.get("is_visible_to_customers", True):
        messages.success(request, f"'{updated['name']}' is now visible to customers.")
    else:
        messages.info(request, f"'{updated['name']}' is now hidden from customer Shila options.")
    return _inventory_tab_redirect("shila")


@admin_required
@require_POST
def material_remove_view(request: HttpRequest, material_key: str) -> HttpResponse:
    actor_name, actor_id = _admin_actor(request)
    ok, msg, _ = InventoryRepository.safe_remove_shila(
        material_key,
        actor=actor_name,
        actor_id=actor_id,
    )
    if ok:
        messages.success(request, msg)
    else:
        messages.error(request, msg)
    return _inventory_tab_redirect("shila")


@admin_required
@require_POST
def material_settings_view(request: HttpRequest, material_key: str) -> HttpResponse:
    return_tab = request.POST.get("return_tab", "shila").strip().lower()
    form = MaterialSettingsForm(request.POST)
    if not form.is_valid():
        first_err = next(iter(form.errors.values()))[0] if form.errors else "Please check the material configuration fields."
        messages.error(request, str(first_err))
        return _inventory_tab_redirect(return_tab)

    cd = form.cleaned_data
    p_date = cd["last_purchase_date"].isoformat() if cd.get("last_purchase_date") else ""
    try:
        updated = InventoryRepository.update_material_settings(
            material_key=material_key,
            low_stock_threshold=cd["low_stock_threshold"],
            supplier=cd.get("supplier", ""),
            unit_cost_bhd=cd.get("unit_cost_bhd"),
            last_purchase_date=p_date,
            notes=cd.get("notes", ""),
        )
        messages.success(
            request,
            f"Saved threshold and details for '{updated['name']}' (current stock balance of {updated['quantity_display']} unchanged).",
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    return _inventory_tab_redirect(return_tab)


@admin_required
@require_POST
def product_delete_view(request: HttpRequest, slug: str) -> HttpResponse:
    ok, msg = CatalogRepository.safe_delete_product(slug)
    if ok:
        messages.success(request, msg)
    else:
        messages.error(request, msg)
    return _inventory_tab_redirect("finished")


# ==============================================================================
# 4. Collections Management (CRUD, Featured, Banners, Product Assignments)
# ==============================================================================
@admin_required
def collections_list_view(request: HttpRequest) -> HttpResponse:
    search = request.GET.get("q", "").strip()
    status_filter = request.GET.get("status", "all").strip().lower()
    featured_filter = request.GET.get("featured", "all").strip().lower()
    collections = [
        serialize_doc(c)
        for c in CatalogRepository.list_all_collections_with_counts(
            search=search,
            status_filter=status_filter,
            featured_filter=featured_filter,
        )
    ]
    catalogue_audit = CatalogRepository.get_catalogue_audit_report()
    return render(
        request,
        "atelier_admin/collections_list.html",
        {
            "active_nav": "collections",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "collections": collections,
            "catalogue_audit": catalogue_audit,
            "search": search,
            "selected_status": status_filter,
            "selected_featured": featured_filter,
        },
    )


@admin_required
def collection_create_view(request: HttpRequest) -> HttpResponse:
    form = CollectionForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        slug_hint = cd.get("slug") or cd["name_en"]
        try:
            cover_url = (
                _save_uploaded_image(cd["cover_image_upload"], "collections", f"{slug_hint}-cover")
                if cd.get("cover_image_upload")
                else (cd.get("cover_image_url") or "").strip()
            )
            banner_url = (
                _save_uploaded_image(cd["banner_image_upload"], "collections", f"{slug_hint}-banner")
                if cd.get("banner_image_upload")
                else (cd.get("banner_image_url") or "").strip()
            )
            col = CatalogRepository.create_collection(
                name_en=cd["name_en"],
                slug=cd.get("slug", ""),
                description_en=cd.get("description_en", ""),
                display_order=cd["display_order"],
                cover_image=cover_url,
                banner_image=banner_url,
                is_featured=cd.get("is_featured", False),
                is_active=cd.get("is_active", True),
                show_in_shop_filters=cd.get("show_in_shop_filters", True),
            )
            messages.success(request, f"Created collection '{col['name']['en']}'.")
            return redirect("atelier_admin:collection_detail", slug=col["slug"])
        except ValueError as exc:
            messages.error(request, str(exc))

    return render(
        request,
        "atelier_admin/collection_form.html",
        {
            "active_nav": "collections",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "form": form,
            "mode": "create",
        },
    )


@admin_required
def collection_edit_view(request: HttpRequest, slug: str) -> HttpResponse:
    col = CatalogRepository.get_collection_by_slug(slug)
    if not col:
        raise Http404("Collection not found.")

    initial = {
        "name_en": col.get("name", {}).get("en", ""),
        "slug": col.get("slug", ""),
        "description_en": col.get("description", {}).get("en", ""),
        "display_order": col.get("display_order", 10),
        "cover_image_url": col.get("cover_image", ""),
        "banner_image_url": col.get("banner_image", ""),
        "is_featured": col.get("is_featured", False),
        "is_active": col.get("is_active", True),
        "show_in_shop_filters": col.get("show_in_shop_filters", True),
    }
    form = CollectionForm(request.POST or None, request.FILES or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        slug_hint = cd.get("slug") or slug
        try:
            cover_url = (
                _save_uploaded_image(cd["cover_image_upload"], "collections", f"{slug_hint}-cover")
                if cd.get("cover_image_upload")
                else (cd.get("cover_image_url") or "").strip()
            )
            banner_url = (
                _save_uploaded_image(cd["banner_image_upload"], "collections", f"{slug_hint}-banner")
                if cd.get("banner_image_upload")
                else (cd.get("banner_image_url") or "").strip()
            )
            show_in_filters = bool(cd.get("show_in_shop_filters", True))
            updated = CatalogRepository.update_collection(
                slug,
                name_en=cd["name_en"],
                new_slug=cd.get("slug", slug),
                description_en=cd.get("description_en", ""),
                display_order=cd["display_order"],
                cover_image=cover_url,
                banner_image=banner_url,
                is_featured=cd.get("is_featured", False),
                is_active=cd.get("is_active", True),
                show_in_shop_filters=show_in_filters,
            )
            # Keep any saved Shop Filters override in sync with the collection's toggle
            try:
                col_group = ShopFiltersRepository.get_filter_group_detail("collections")
                if col_group:
                    opt = next(
                        (o for o in col_group.get("options", []) if o.get("linked_entity_slug") == updated["slug"]),
                        None,
                    )
                    if opt and bool(opt.get("filter_enabled")) != show_in_filters:
                        ShopFiltersRepository.edit_option(
                            "collections",
                            opt["option_key"],
                            label=opt["label"],
                            display_order=opt["display_order"],
                            is_active=show_in_filters,
                            show_when_empty=opt["show_when_empty"],
                        )
            except Exception:
                pass
            messages.success(request, f"Updated collection '{updated['name']['en']}'.")
            return redirect("atelier_admin:collection_detail", slug=updated["slug"])
        except ValueError as exc:
            messages.error(request, str(exc))

    return render(
        request,
        "atelier_admin/collection_form.html",
        {
            "active_nav": "collections",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "form": form,
            "mode": "edit",
            "collection": serialize_doc(col),
        },
    )


@admin_required
def collection_detail_view(request: HttpRequest, slug: str) -> HttpResponse:
    col = CatalogRepository.get_collection_by_slug(slug)
    if not col:
        raise Http404("Collection not found.")

    assigned_products = [serialize_doc(p) for p in CatalogRepository.get_collection_products(slug)]
    assigned_slugs = {p.get("slug") for p in assigned_products}
    all_products = [serialize_doc(p) for p in CatalogRepository.list_admin_inventory()]
    assignable_products = [p for p in all_products if p.get("slug") not in assigned_slugs]
    all_collections = [serialize_doc(c) for c in CatalogRepository.list_all_collections_with_counts()]

    return render(
        request,
        "atelier_admin/collection_detail.html",
        {
            "active_nav": "collections",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "collection": serialize_doc(col),
            "assigned_products": assigned_products,
            "assignable_products": assignable_products,
            "all_collections": all_collections,
        },
    )


@admin_required
@require_POST
def collection_toggle_view(request: HttpRequest, slug: str) -> HttpResponse:
    updated = CatalogRepository.toggle_collection_active(slug)
    if updated:
        state = "activated" if updated.get("is_active") else "deactivated"
        messages.success(
            request,
            f"Collection '{updated['name']['en']}' has been {state} (assigned abayas remain intact).",
        )
    return redirect("atelier_admin:collections")


@admin_required
@require_POST
def collection_toggle_featured_view(request: HttpRequest, slug: str) -> HttpResponse:
    updated = CatalogRepository.toggle_collection_featured(slug)
    if updated:
        state = "marked as Featured" if updated.get("is_featured") else "removed from Featured"
        messages.success(request, f"Collection '{updated['name']['en']}' {state}.")
    return redirect("atelier_admin:collections")


@admin_required
@require_POST
def collection_assign_product_view(request: HttpRequest, slug: str) -> HttpResponse:
    product_slug = request.POST.get("product_slug", "").strip()
    target_collection_slug = request.POST.get("target_collection_slug", slug).strip() or slug
    if not product_slug:
        messages.error(request, "Please select an abaya to assign.")
        return redirect("atelier_admin:collection_detail", slug=slug)
    try:
        updated = CatalogRepository.assign_product_to_collection(product_slug, target_collection_slug)
        if target_collection_slug != slug:
            messages.success(
                request,
                f"Moved '{updated['name']['en']}' to collection '{target_collection_slug}'.",
            )
        else:
            messages.success(request, f"Assigned '{updated['name']['en']}' to this collection.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("atelier_admin:collection_detail", slug=slug)


@admin_required
@require_POST
def collection_remove_product_view(request: HttpRequest, slug: str, product_slug: str) -> HttpResponse:
    try:
        updated = CatalogRepository.remove_product_from_collection(product_slug)
        messages.success(
            request,
            f"Removed '{updated['name']['en']}' from this collection without deleting the abaya.",
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("atelier_admin:collection_detail", slug=slug)


@admin_required
@require_POST
def collection_delete_view(request: HttpRequest, slug: str) -> HttpResponse:
    deleted, msg = CatalogRepository.safe_delete_collection(slug)
    if deleted:
        messages.success(request, msg)
    else:
        messages.warning(request, msg)
    return redirect("atelier_admin:collections")


# ==============================================================================
# 4b. Categories Management (CRUD, Images, Display Order & Product Assignments)
# ==============================================================================
@admin_required
def categories_list_view(request: HttpRequest) -> HttpResponse:
    search = request.GET.get("q", "").strip()
    status_filter = request.GET.get("status", "all").strip().lower()
    categories = [
        serialize_doc(c)
        for c in CatalogRepository.list_all_categories_with_counts(
            search=search,
            status_filter=status_filter,
        )
    ]
    catalogue_audit = CatalogRepository.get_catalogue_audit_report()
    return render(
        request,
        "atelier_admin/categories_list.html",
        {
            "active_nav": "categories",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "categories": categories,
            "catalogue_audit": catalogue_audit,
            "search": search,
            "selected_status": status_filter,
        },
    )


@admin_required
def category_create_view(request: HttpRequest) -> HttpResponse:
    form = CategoryForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        try:
            cat = CatalogRepository.create_category(
                name_en=cd["name_en"],
                slug=cd.get("slug", ""),
                description_en=cd.get("description_en", ""),
                is_active=cd.get("is_active", True),
            )
            messages.success(request, f"Created category '{cat['name']['en']}'.")
            return redirect("atelier_admin:category_detail", slug=cat["slug"])
        except ValueError as exc:
            messages.error(request, str(exc))
    return render(
        request,
        "atelier_admin/category_form.html",
        {
            "active_nav": "categories",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "form": form,
            "mode": "create",
        },
    )


@admin_required
def category_edit_view(request: HttpRequest, slug: str) -> HttpResponse:
    cat = CatalogRepository.get_category_by_slug(slug)
    if not cat:
        raise Http404("Category not found.")
    initial = {
        "name_en": cat.get("name", {}).get("en", ""),
        "slug": cat.get("slug", ""),
        "description_en": cat.get("description", {}).get("en", ""),
        "is_active": cat.get("is_active", True),
    }
    form = CategoryForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        try:
            # Pass image=None so any existing MongoDB category image path is preserved untouched
            updated = CatalogRepository.update_category(
                slug,
                name_en=cd["name_en"],
                new_slug=cd.get("slug", slug),
                description_en=cd.get("description_en", ""),
                image=None,
                is_active=cd.get("is_active", True),
            )
            messages.success(request, f"Updated category '{updated['name']['en']}'.")
            return redirect("atelier_admin:category_detail", slug=updated["slug"])
        except ValueError as exc:
            messages.error(request, str(exc))
    return render(
        request,
        "atelier_admin/category_form.html",
        {
            "active_nav": "categories",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "form": form,
            "mode": "edit",
            "category": serialize_doc(cat),
        },
    )


@admin_required
def category_detail_view(request: HttpRequest, slug: str) -> HttpResponse:
    cat = CatalogRepository.get_category_by_slug(slug)
    if not cat:
        raise Http404("Category not found.")

    assigned_products = [serialize_doc(p) for p in CatalogRepository.get_category_products(slug)]
    assigned_slugs = {p.get("slug") for p in assigned_products}
    all_products = [serialize_doc(p) for p in CatalogRepository.list_admin_inventory()]
    assignable_products = [p for p in all_products if p.get("slug") not in assigned_slugs]
    all_categories = [serialize_doc(c) for c in CatalogRepository.list_all_categories_with_counts()]

    return render(
        request,
        "atelier_admin/category_detail.html",
        {
            "active_nav": "categories",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "category": serialize_doc(cat),
            "assigned_products": assigned_products,
            "assignable_products": assignable_products,
            "all_categories": all_categories,
        },
    )


@admin_required
@require_POST
def category_assign_product_view(request: HttpRequest, slug: str) -> HttpResponse:
    product_slug = request.POST.get("product_slug", "").strip()
    target_category_slug = request.POST.get("target_category_slug", slug).strip() or slug
    if not product_slug:
        messages.error(request, "Please select an abaya to assign.")
        return redirect("atelier_admin:category_detail", slug=slug)
    try:
        updated = CatalogRepository.assign_product_to_category(product_slug, target_category_slug)
        if target_category_slug != slug:
            messages.success(
                request,
                f"Reassigned '{updated['name']['en']}' to category '{target_category_slug}'.",
            )
        else:
            messages.success(request, f"Assigned '{updated['name']['en']}' to this category.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("atelier_admin:category_detail", slug=slug)


@admin_required
@require_POST
def category_toggle_view(request: HttpRequest, slug: str) -> HttpResponse:
    updated = CatalogRepository.toggle_category_active(slug)
    if updated:
        state = "activated" if updated.get("is_active") else "deactivated"
        messages.success(request, f"Category '{updated['name']['en']}' has been {state}.")
    return redirect("atelier_admin:categories")


@admin_required
@require_POST
def category_delete_view(request: HttpRequest, slug: str) -> HttpResponse:
    deleted, msg = CatalogRepository.safe_delete_category(slug)
    if deleted:
        messages.success(request, msg)
    else:
        messages.warning(request, msg)
    return redirect("atelier_admin:categories")


# ==============================================================================
# 5. Order Management (Search, Filters, Status History, Cancellation Stock Restore)
# ==============================================================================
@admin_required
def orders_list_view(request: HttpRequest) -> HttpResponse:
    search = request.GET.get("q", "").strip()
    status_filter = request.GET.get("status", "").strip()
    order_type = request.GET.get("type", "").strip()

    orders = []
    from apps.core.phone_validation import format_gcc_phone_display

    for raw_ord in OrderRepository.list_all_orders(
        search=search,
        status=status_filter,
        order_type=order_type,
    ):
        ord_ser = serialize_doc(raw_ord)
        snap = ord_ser.get("customer_snapshot") or {}
        if snap.get("phone"):
            snap["phone"] = format_gcc_phone_display(snap["phone"])
        orders.append(ord_ser)

    return render(
        request,
        "atelier_admin/orders_list.html",
        {
            "active_nav": "orders",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "orders": orders,
            "allowed_statuses": OrderRepository.ALLOWED_STATUSES,
            "search": search,
            "selected_status": status_filter,
            "selected_type": order_type,
        },
    )


@admin_required
def order_detail_view(request: HttpRequest, order_number: str) -> HttpResponse:
    from apps.core.phone_validation import format_gcc_phone_display

    order = OrderRepository.get_order_by_number(order_number)
    if not order:
        raise Http404("Order not found.")

    actor_name = request.atelier_admin.get("full_name") or request.atelier_admin.get("username", "Atelier Admin")  # type: ignore[attr-defined]

    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "update_status":
            st_form = OrderStatusForm(request.POST)
            if st_form.is_valid():
                ok, msg = OrderRepository.update_order_status(
                    order_number,
                    st_form.cleaned_data["status"],
                    actor=actor_name,
                )
                if ok:
                    messages.success(request, msg)
                else:
                    messages.error(request, msg)
            else:
                messages.error(request, "Please select a valid order status.")
            return redirect("atelier_admin:order_detail", order_number=order_number)

        if action == "add_note":
            note_form = OrderInternalNoteForm(request.POST)
            if note_form.is_valid():
                OrderRepository.add_internal_note(
                    order_number,
                    note_form.cleaned_data["note_text"],
                    actor=actor_name,
                )
                messages.success(request, "Internal atelier note added.")
            return redirect("atelier_admin:order_detail", order_number=order_number)

    order_ser = serialize_doc(order)
    snap = order_ser.get("customer_snapshot") or {}
    if snap.get("phone"):
        snap["phone"] = format_gcc_phone_display(snap["phone"])

    admin_status = OrderRepository.get_admin_status_label(order.get("status", "Pending"))
    allowed_next_statuses = OrderRepository.get_allowed_next_statuses(order.get("status", "Pending"))
    is_terminal_status = admin_status in ("Delivered", "Cancelled")
    return render(
        request,
        "atelier_admin/order_detail.html",
        {
            "active_nav": "orders",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "order": order_ser,
            "admin_status": admin_status,
            "is_terminal_status": is_terminal_status,
            "status_form": OrderStatusForm(
                initial={"status": admin_status},
                status_choices=allowed_next_statuses,
            ),
            "note_form": OrderInternalNoteForm(),
        },
    )


# ==============================================================================
# 6. Customer Management (Safe Projection — Never Exposes Passwords/Secrets)
# ==============================================================================
@admin_required
def customers_list_view(request: HttpRequest) -> HttpResponse:
    from apps.core.phone_validation import format_gcc_phone_display

    search = request.GET.get("q", "").strip()
    customers = []
    for raw_c in CustomerRepository.list_customers_with_stats(search=search):
        c_ser = serialize_doc(raw_c)
        c_ser["customer_id"] = str(raw_c["_id"])
        c_ser["phone_display"] = format_gcc_phone_display(c_ser.get("phone"))
        customers.append(c_ser)
    return render(
        request,
        "atelier_admin/customers_list.html",
        {
            "active_nav": "customers",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "customers": customers,
            "search": search,
        },
    )


@admin_required
def customer_detail_view(request: HttpRequest, customer_id: str) -> HttpResponse:
    from apps.core.phone_validation import format_gcc_phone_display, split_stored_phone
    from .forms import AdminCustomerEditForm

    customer = CustomerRepository.get_by_id(customer_id)
    if not customer:
        raise Http404("Customer not found.")

    if request.method == "POST":
        edit_form = AdminCustomerEditForm(request.POST)
        if edit_form.is_valid():
            updates = {
                "full_name": edit_form.cleaned_data["full_name"],
                "phone": edit_form.cleaned_data["phone"],
                "phone_country": edit_form.cleaned_data["phone_country"],
                "delivery_location": edit_form.cleaned_data.get("delivery_location", ""),
            }
            if edit_form.cleaned_data.get("email"):
                updates["email"] = edit_form.cleaned_data["email"].strip().lower()
            try:
                CustomerRepository.update_customer(customer["_id"], updates)
                messages.success(request, "Customer contact details updated.")
                return redirect("atelier_admin:customer_detail", customer_id=customer_id)
            except ValueError as exc:
                messages.error(request, str(exc))
        else:
            for field_errors in edit_form.errors.values():
                for err in field_errors:
                    messages.error(request, err)
    else:
        phone_iso, phone_nat = split_stored_phone(
            customer.get("phone"), customer.get("phone_country") or customer.get("country") or "BH"
        )
        edit_form = AdminCustomerEditForm(
            initial={
                "full_name": customer.get("full_name", ""),
                "email": customer.get("email", ""),
                "phone_country": phone_iso,
                "phone": phone_nat,
                "delivery_location": customer.get("delivery_location", ""),
            }
        )

    customer_ser = serialize_doc(customer)
    customer_ser["customer_id"] = str(customer["_id"])
    customer_ser["phone_display"] = format_gcc_phone_display(customer_ser.get("phone"))
    orders = [serialize_doc(o) for o in OrderRepository.get_customer_orders(customer["_id"])]
    return render(
        request,
        "atelier_admin/customer_detail.html",
        {
            "active_nav": "customers",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "customer": customer_ser,
            "edit_form": edit_form,
            "orders": orders,
        },
    )


# ==============================================================================
# 8. Shop Filters Management (Storefront Sidebar Groups & Filter Options)
# ==============================================================================
@admin_required
def shop_filters_list_view(request: HttpRequest) -> HttpResponse:
    groups = ShopFiltersRepository.list_filter_groups(for_storefront=False)
    active_count = sum(1 for g in groups if g["is_active"])
    total_visible_opts = sum(g["visible_options_count"] for g in groups if g["is_active"])
    return render(
        request,
        "atelier_admin/shop_filters_list.html",
        {
            "active_nav": "shop_filters",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "filter_groups": groups,
            "active_group_count": active_count,
            "total_group_count": len(groups),
            "total_visible_options": total_visible_opts,
            "create_group_form": ShopFilterGroupCreateForm(),
        },
    )


@admin_required
@require_POST
def shop_filter_group_create_view(request: HttpRequest) -> HttpResponse:
    form = ShopFilterGroupCreateForm(request.POST)
    if not form.is_valid():
        first_err = next(iter(form.errors.values()))[0] if form.errors else "Please review the new filter group fields."
        messages.error(request, str(first_err))
        return redirect("atelier_admin:shop_filters")

    cd = form.cleaned_data
    try:
        created = ShopFiltersRepository.create_filter_group(
            label=cd["label"],
            description=cd.get("description", ""),
            control_type=cd["control_type"],
            display_order=cd.get("display_order"),
            is_active=bool(cd.get("is_active", True)),
            is_expanded_default=bool(cd.get("is_expanded_default", True)),
        )
        messages.success(
            request,
            f"Created custom filter group '{created['label']}'. Add options below and assign matching abayas to publish it on the storefront.",
        )
        return redirect("atelier_admin:shop_filter_detail", group_key=created["group_key"])
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("atelier_admin:shop_filters")


@admin_required
def shop_filter_group_detail_view(request: HttpRequest, group_key: str) -> HttpResponse:
    group = ShopFiltersRepository.get_filter_group_detail(group_key, for_storefront=False)
    if not group:
        raise Http404("Filter group not found.")

    initial = {
        "label": group["label"],
        "description": group.get("description", ""),
        "display_order": group["display_order"],
        "control_type": group["control_type"],
        "is_active": group["is_active"],
        "is_expanded_default": group["is_expanded_default"],
    }
    settings_form = ShopFilterGroupSettingsForm(
        request.POST if request.method == "POST" else None,
        allowed_controls=group["allowed_controls"],
        initial=initial,
    )
    if request.method == "POST":
        if settings_form.is_valid():
            cd = settings_form.cleaned_data
            try:
                updated = ShopFiltersRepository.update_group_settings(
                    group_key,
                    label=cd["label"],
                    description=cd.get("description", ""),
                    display_order=cd["display_order"],
                    control_type=cd["control_type"],
                    is_active=cd.get("is_active", False),
                    is_expanded_default=cd.get("is_expanded_default", False),
                )
                messages.success(request, f"Saved storefront filter settings for '{updated['label']}'.")
                return redirect("atelier_admin:shop_filter_detail", group_key=group_key)
            except ValueError as exc:
                messages.error(request, str(exc))
        else:
            first_err = next(iter(settings_form.errors.values()))[0] if settings_form.errors else "Please review the filter group settings."
            messages.error(request, str(first_err))

    # Load all non-archived abayas for explicit option assignment picker
    assignable_products: list[dict] = []
    if group.get("supports_product_assignment"):
        raw_prods = CatalogRepository.list_admin_inventory(include_archived=False)
        for p in raw_prods:
            assignable_products.append(
                {
                    "slug": str(p.get("slug") or ""),
                    "name": CatalogRepository._product_name_en(p),
                    "collection_name": str(p.get("collection_name") or ""),
                    "material": str(p.get("material") or ""),
                    "style": str(p.get("style") or ""),
                    "is_published": bool(p.get("is_published", True)),
                }
            )
        assignable_products.sort(key=lambda item: item["name"].lower())

    add_option_form = ShopFilterOptionAddForm(
        initial={"assignment_mode": "explicit" if group.get("is_custom_group") else "auto"}
    )
    return render(
        request,
        "atelier_admin/shop_filter_group_detail.html",
        {
            "active_nav": "shop_filters",
            "admin_user": request.atelier_admin,  # type: ignore[attr-defined]
            "group": group,
            "settings_form": settings_form,
            "add_option_form": add_option_form,
            "assignable_products": assignable_products,
        },
    )


@admin_required
@require_POST
def shop_filter_group_toggle_view(request: HttpRequest, group_key: str) -> HttpResponse:
    try:
        updated = ShopFiltersRepository.toggle_group_active(group_key)
        state_word = "Activated" if updated.get("is_active") else "Deactivated"
        messages.success(request, f"{state_word} storefront filter group '{updated.get('label', group_key)}'.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("atelier_admin:shop_filters")


@admin_required
@require_POST
def shop_filter_group_reorder_view(request: HttpRequest, group_key: str) -> HttpResponse:
    direction = (request.POST.get("direction") or "").strip().lower()
    if direction not in ("up", "down"):
        messages.error(request, "Invalid reorder direction.")
        return redirect("atelier_admin:shop_filters")
    try:
        ShopFiltersRepository.reorder_group(group_key, direction)
        messages.success(request, "Updated filter group display order.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("atelier_admin:shop_filters")


@admin_required
@require_POST
def shop_filter_option_add_view(request: HttpRequest, group_key: str) -> HttpResponse:
    form = ShopFilterOptionAddForm(request.POST)
    if not form.is_valid():
        first_err = next(iter(form.errors.values()))[0] if form.errors else "Please check the new filter option fields."
        messages.error(request, str(first_err))
        return redirect("atelier_admin:shop_filter_detail", group_key=group_key)

    cd = form.cleaned_data
    assigned_slugs = request.POST.getlist("assigned_product_slugs")
    raw_mode = (cd.get("assignment_mode") or request.POST.get("assignment_mode") or "").strip().lower() or None
    try:
        entry = ShopFiltersRepository.add_option(
            group_key,
            label=cd["label"],
            value=cd.get("value", ""),
            colour_hex=cd.get("colour_hex", ""),
            display_order=cd.get("display_order"),
            show_when_empty=bool(cd.get("show_when_empty", False)),
            assigned_product_slugs=assigned_slugs,
            assignment_mode=raw_mode,
        )
        assigned_count = len(entry.get("assigned_product_slugs") or [])
        if entry.get("assignment_mode") == "explicit":
            mode_note = f"Explicitly assigned to {assigned_count} abaya(s)."
        else:
            mode_note = "Matches automatically from product field values."
        messages.success(request, f"Added filter option '{entry['label']}'. {mode_note}")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("atelier_admin:shop_filter_detail", group_key=group_key)


@admin_required
@require_POST
def shop_filter_option_edit_view(request: HttpRequest, group_key: str, option_key: str) -> HttpResponse:
    form = ShopFilterOptionEditForm(request.POST)
    if not form.is_valid():
        first_err = next(iter(form.errors.values()))[0] if form.errors else "Please check the filter option fields."
        messages.error(request, str(first_err))
        return redirect("atelier_admin:shop_filter_detail", group_key=group_key)

    cd = form.cleaned_data
    has_assignment_field = "assignment_mode" in request.POST or "has_assignment_picker" in request.POST
    assigned_slugs = request.POST.getlist("assigned_product_slugs") if has_assignment_field else None
    raw_mode = (cd.get("assignment_mode") or request.POST.get("assignment_mode") or "").strip().lower() or None
    try:
        updated = ShopFiltersRepository.edit_option(
            group_key,
            option_key,
            label=cd["label"],
            display_order=cd["display_order"],
            is_active=bool(cd.get("is_active", False)),
            show_when_empty=bool(cd.get("show_when_empty", False)),
            colour_hex=cd.get("colour_hex", ""),
            assigned_product_slugs=assigned_slugs,
            assignment_mode=raw_mode,
        )
        if updated.get("assignment_mode") == "explicit":
            count_assigned = len(updated.get("assigned_product_slugs") or [])
            extra = f" Matching mode: Explicit Abaya Assignment ({count_assigned} selected)."
        else:
            extra = " Underlying product, category, and collection records were not modified."
        messages.success(
            request,
            f"Saved filter settings for '{updated['label']}'.{extra}",
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("atelier_admin:shop_filter_detail", group_key=group_key)


@admin_required
@require_POST
def shop_filter_option_toggle_view(request: HttpRequest, group_key: str, option_key: str) -> HttpResponse:
    try:
        updated = ShopFiltersRepository.toggle_option_active(group_key, option_key)
        state_word = "Activated" if updated.get("is_active") else "Deactivated"
        messages.success(
            request,
            f"{state_word} filter option '{updated['label']}'. Underlying store records were not altered.",
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("atelier_admin:shop_filter_detail", group_key=group_key)


@admin_required
@require_POST
def shop_filter_option_reorder_view(request: HttpRequest, group_key: str, option_key: str) -> HttpResponse:
    direction = (request.POST.get("direction") or "").strip().lower()
    if direction not in ("up", "down"):
        messages.error(request, "Invalid reorder direction.")
        return redirect("atelier_admin:shop_filter_detail", group_key=group_key)
    try:
        ShopFiltersRepository.reorder_option(group_key, option_key, direction)
        messages.success(request, "Updated filter option display order.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("atelier_admin:shop_filter_detail", group_key=group_key)


@admin_required
@require_POST
def shop_filter_option_remove_view(request: HttpRequest, group_key: str, option_key: str) -> HttpResponse:
    try:
        action, msg = ShopFiltersRepository.remove_or_deactivate_option(group_key, option_key)
        if action == "removed":
            messages.success(request, msg)
        else:
            messages.warning(request, msg)
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("atelier_admin:shop_filter_detail", group_key=group_key)

