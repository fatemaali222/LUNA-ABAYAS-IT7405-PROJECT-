"""Django template filters for LUNA ABAYAS live currency conversion from BHD."""

from __future__ import annotations

from django import template

from apps.core.currency import format_price_from_bhd

register = template.Library()


@register.filter(name="luna_price")
def luna_price(amount_bhd, currency_code="BHD") -> str:
    """Format an authoritative BHD amount into the active storefront currency (full precision)."""
    return format_price_from_bhd(amount_bhd, currency_code, compact=False)


@register.filter(name="luna_price_compact")
def luna_price_compact(amount_bhd, currency_code="BHD") -> str:
    """Format an authoritative BHD amount cleanly for product cards and compact badges."""
    return format_price_from_bhd(amount_bhd, currency_code, compact=True)
