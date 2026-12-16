"""
Server-Side Administrator Authentication & Role-Based Access Control (RBAC).

Security Guarantees:
  1. Administrator accounts live in MongoDB `admin_users` (separate from `customers`)
     OR as Django staff/superusers stored in MongoDB via `django-mongodb-backend`.
  2. Strict session-scope mutual exclusion (`luna_auth_scope`: "admin" vs "customer"):
     An active customer session (`luna_is_authenticated` / `luna_customer_id`) can NEVER
     resolve to an administrator even if a stale Django staff user cookie/key existed.
  3. Ordinary customer sessions and non-staff Django users NEVER grant admin access and
     receive HTTP 403 Forbidden on every protected `/atelier-admin/` GET and POST route.
  4. Unauthenticated visitors are redirected to `/atelier-admin/login/` (or HTTP 401
     on API/AJAX requests).
  5. Cross-portal flash messages are drained across all login/logout/role transitions so
     customer greetings never leak into the Atelier Admin portal.
"""

from __future__ import annotations

from functools import wraps
from typing import Callable
from urllib.parse import quote

from django.contrib import messages
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render

from apps.core.repositories import AdminUserRepository

ALLOWED_ADMIN_ROLES: frozenset[str] = frozenset(AdminUserRepository.ALLOWED_ROLES)

AUTH_SCOPE_SESSION_KEY = "luna_auth_scope"
ADMIN_AUTH_SCOPE = "admin"
CUSTOMER_AUTH_SCOPE = "customer"

_DJANGO_AUTH_SESSION_KEYS: tuple[str, ...] = (
    "_auth_user_id",
    "_auth_user_backend",
    "_auth_user_hash",
)

_CUSTOMER_SESSION_KEYS: tuple[str, ...] = (
    "luna_customer_id",
    "luna_profile",
    "luna_addresses",
    "luna_account_inline_notice",
    "luna_recent_order_number",
    "luna_pending_auth",
    "luna_pending_otp",
    "luna_post_auth_next",
)


def drain_messages(request: HttpRequest) -> None:
    """Consume and discard any queued Django flash messages across auth/role transitions."""
    try:
        storage = messages.get_messages(request)
        if storage is not None:
            for _ in storage:
                pass
            if hasattr(storage, "used"):
                storage.used = True
    except Exception:
        pass


def clear_django_auth_state(request: HttpRequest) -> None:
    """
    Remove Django's `auth_user` session keys and reset `request.user` to AnonymousUser
    without destroying safe non-auth storefront preferences (e.g. delivery country).
    """
    for key in _DJANGO_AUTH_SESSION_KEYS:
        request.session.pop(key, None)
    try:
        from django.contrib.auth.models import AnonymousUser

        request.user = AnonymousUser()  # type: ignore[assignment]
    except Exception:
        user = getattr(request, "user", None)
        if user is not None:
            try:
                user.is_authenticated = False
                user.is_staff = False
                user.is_superuser = False
            except Exception:
                pass


def clear_admin_session_state(request: HttpRequest, *, clear_django_user: bool = True) -> None:
    """Clear all administrator session markers (both MongoDB `admin_users` and Django staff)."""
    request.session.pop("luna_admin_id", None)
    request.session.pop("luna_admin_role", None)
    if request.session.get(AUTH_SCOPE_SESSION_KEY) == ADMIN_AUTH_SCOPE:
        request.session.pop(AUTH_SCOPE_SESSION_KEY, None)
    if clear_django_user:
        clear_django_auth_state(request)


def clear_customer_session_state(request: HttpRequest) -> None:
    """Clear all customer-scoped session markers so customer identity never leaks into admin or another account."""
    request.session["luna_is_authenticated"] = False
    for key in _CUSTOMER_SESSION_KEYS:
        request.session.pop(key, None)
    if request.session.get(AUTH_SCOPE_SESSION_KEY) == CUSTOMER_AUTH_SCOPE:
        request.session.pop(AUTH_SCOPE_SESSION_KEY, None)


def _is_json_or_api_request(request: HttpRequest) -> bool:
    accept = str(request.headers.get("Accept") or "")
    xrw = str(request.headers.get("X-Requested-With") or "")
    return (
        request.path.startswith("/atelier-admin/api/")
        or "application/json" in accept
        or xrw == "XMLHttpRequest"
    )


def _is_active_customer_session(request: HttpRequest) -> bool:
    """Return True when the session explicitly represents an authenticated storefront customer."""
    if request.session.get(AUTH_SCOPE_SESSION_KEY) == CUSTOMER_AUTH_SCOPE:
        return True
    if bool(request.session.get("luna_is_authenticated")) and bool(request.session.get("luna_customer_id")):
        return True
    return False


def _is_authenticated_non_admin(request: HttpRequest) -> bool:
    """Return True when the requester is authenticated as a customer or non-staff user."""
    if _is_active_customer_session(request):
        return True
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        if not (getattr(user, "is_staff", False) or getattr(user, "is_superuser", False)):
            return True
    return False


def get_authenticated_admin(request: HttpRequest) -> dict | None:
    """
    Resolve and strictly verify the active administrator from MongoDB `admin_users` or Django staff.

    Security invariant:
      - An active customer session can NEVER inherit or coexist with administrator privileges.
      - If a customer session is active, immediately return None (enforcing HTTP 403 on admin routes).
    """
    if _is_active_customer_session(request):
        return None

    admin_id = request.session.get("luna_admin_id")
    if admin_id:
        admin_doc = AdminUserRepository.get_admin_by_id(admin_id)
        if (
            admin_doc
            and admin_doc.get("is_active", True) is True
            and str(admin_doc.get("role") or "").strip() in ALLOWED_ADMIN_ROLES
        ):
            display_name = str(admin_doc.get("full_name") or "").strip() or str(admin_doc.get("username") or "").strip()
            return {
                **admin_doc,
                "full_name": display_name,
                "auth_source": "mongo_admin",
            }
        # Invalid, unauthorized-role, or deactivated admin session — clear immediately and deny
        clear_admin_session_state(request, clear_django_user=False)
        request.session.modified = True
        return None

    # Allow active Django superusers / staff users stored in MongoDB (`auth_user`)
    # strictly when the session is NOT scoped to a customer.
    user = getattr(request, "user", None)
    if (
        user is not None
        and getattr(user, "is_authenticated", False)
        and getattr(user, "is_active", True)
        and (getattr(user, "is_staff", False) or getattr(user, "is_superuser", False))
    ):
        get_full_name = getattr(user, "get_full_name", None)
        full_name = str(get_full_name() if callable(get_full_name) else "").strip() or str(user.username).strip()
        return {
            "_id": str(user.pk),
            "username": user.username,
            "email": getattr(user, "email", ""),
            "full_name": full_name,
            "role": "super_admin" if user.is_superuser else "atelier_admin",
            "is_active": True,
            "auth_source": "django_staff",
        }

    return None


def admin_forbidden_response(request: HttpRequest) -> HttpResponse:
    """Return a clean HTTP 403 Forbidden response for authenticated non-admin users."""
    if _is_json_or_api_request(request):
        return JsonResponse(
            {"ok": False, "error": "Forbidden. Administrator access is required."},
            status=403,
        )
    return render(
        request,
        "atelier_admin/403.html",
        {"requested_path": request.path},
        status=403,
    )


def admin_required(view_func: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """
    Server-side RBAC decorator enforcing strict admin authorization:
      - Unauthenticated visitor -> HTTP 401 JSON (API/AJAX) or redirect to `/atelier-admin/login/?next=...`
      - Authenticated customer / non-admin -> HTTP 403 Forbidden (JSON or styled 403 page)
      - Verified active admin -> attaches `request.atelier_admin` and allows request
    """

    @wraps(view_func)
    def _wrapped(request: HttpRequest, *args, **kwargs) -> HttpResponse:
        admin_user = get_authenticated_admin(request)
        if not admin_user:
            if _is_authenticated_non_admin(request):
                return admin_forbidden_response(request)
            if _is_json_or_api_request(request):
                return JsonResponse(
                    {"ok": False, "error": "Administrator authentication required."},
                    status=401,
                )
            messages.error(
                request,
                "Administrator authentication is required to access the LUNA Atelier Dashboard.",
                extra_tags="admin_portal",
            )
            next_url = quote(request.get_full_path(), safe="")
            return redirect(f"/atelier-admin/login/?next={next_url}")
        request.atelier_admin = admin_user  # type: ignore[attr-defined]
        return view_func(request, *args, **kwargs)

    return _wrapped
