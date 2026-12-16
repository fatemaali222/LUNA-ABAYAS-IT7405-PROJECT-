"""
Django Forms for LUNA Abayas Catalogue Filtering and Ready-to-Wear Add-to-Cart.
Provides clean server-side validation for GET queries and POST cart submissions.
"""

from __future__ import annotations

from django import forms


class CatalogueFilterForm(forms.Form):
    q = forms.CharField(required=False, max_length=120)
    sort = forms.ChoiceField(
        required=False,
        choices=[
            ("recommended", "Recommended"),
            ("newest", "Newest arrivals"),
            ("price_asc", "Price: Low to High"),
            ("price_desc", "Price: High to Low"),
            ("best_selling", "Best Selling"),
        ],
    )
    min_price = forms.DecimalField(required=False, min_value=0, max_digits=8, decimal_places=3)
    max_price = forms.DecimalField(required=False, min_value=0, max_digits=8, decimal_places=3)
    page = forms.IntegerField(required=False, min_value=1, max_value=100)

    def clean(self):
        cleaned = super().clean()
        min_p = cleaned.get("min_price")
        max_p = cleaned.get("max_price")
        if min_p is not None and max_p is not None and min_p > max_p:
            raise forms.ValidationError("Minimum price cannot exceed maximum price.")
        return cleaned


class AddToCartForm(forms.Form):
    quantity = forms.IntegerField(min_value=1, max_value=20, initial=1)
    size = forms.CharField(max_length=40, initial="54")
    colour = forms.CharField(required=False, max_length=60)
    fabric = forms.CharField(required=False, max_length=60)
    cut = forms.CharField(required=False, max_length=60)
    sleeves = forms.CharField(required=False, max_length=60)
    include_shila = forms.BooleanField(required=False, initial=True)
    shila_size = forms.ChoiceField(
        required=False,
        choices=[("1.5m", "1.5m"), ("1.75m", "1.75m"), ("2.0m", "2.0m"), ("2.5m", "2.5m")],
        initial="2.0m",
    )
    buttons = forms.ChoiceField(
        required=False,
        choices=[
            ("No Buttons", "No Buttons"),
            ("One Button", "One Button"),
            ("Full Buttons", "Full Buttons"),
        ],
        initial="Full Buttons",
    )
    notes = forms.CharField(required=False, max_length=300)
