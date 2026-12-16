"""
Django Forms for the LUNA Atelier Administrator Dashboard.
All admin inputs (login, product CRUD, stock updates, collection CRUD, order
status changes, and internal notes) are validated server-side via Django Forms.
"""

from __future__ import annotations

import json

from django import forms

from apps.core.repositories import OrderRepository

STYLE_CHOICES = [
    ("Open Abaya", "Open Abaya"),
    ("Closed Abaya", "Closed Abaya"),
    ("Kimono", "Kimono"),
    ("Butterfly", "Butterfly"),
    ("Straight Cut", "Straight Cut"),
    ("Flared Abaya", "Flared Abaya"),
]

SLEEVE_CHOICES = [
    ("Regular Sleeves", "Regular Sleeves"),
    ("Wide Sleeves", "Wide Sleeves"),
    ("Bell Sleeves", "Bell Sleeves"),
    ("Cuffed Sleeves", "Cuffed Sleeves"),
]

MATERIAL_CHOICES = [
    ("Crepe", "Crepe"),
    ("Nida", "Nida"),
    ("Velvet", "Velvet"),
    ("Chiffon", "Chiffon"),
    ("Satin", "Satin"),
    ("Wool Blend", "Wool Blend"),
    ("Linen", "Linen"),
]

COLOUR_HEX_MAP = {
    "black": "#1E1D1C",
    "white": "#F3EFEA",
    "beige": "#DCCAB4",
    "brown": "#593D2F",
    "grey": "#84858A",
    "pink": "#C695A1",
    "purple": "#502636",
    "burgundy": "#651D37",
    "blue": "#273B59",
    "green": "#364B3A",
}

MAX_UPLOAD_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB
SAFE_IMAGE_URL_PREFIXES = ("/assets/", "/media/", "/static/", "https://", "http://")


def _clean_safe_image_url(value: str) -> str:
    url = (value or "").strip()
    if not url:
        return ""
    lower = url.lower()
    if any(lower.startswith(prefix) for prefix in SAFE_IMAGE_URL_PREFIXES):
        return url
    raise forms.ValidationError(
        "Image path must start with /assets/, /media/, /static/, http://, or https://."
    )


class AdminLoginForm(forms.Form):
    identifier = forms.CharField(
        label="Username or Email",
        max_length=150,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "admin or admin@luna-abayas.bh", "autofocus": True}),
    )
    password = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(attrs={"class": "form-control", "placeholder": "Enter administrator password"}),
    )


class ProductForm(forms.Form):
    name_en = forms.CharField(
        label="Abaya Name",
        max_length=100,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. Noir, Velour, Solstice"}),
    )
    slug = forms.SlugField(
        label="URL Slug (optional — auto-generated from name)",
        max_length=120,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. noir-abaya"}),
    )
    collection_id = forms.ChoiceField(
        label="Collection",
        choices=[],
        required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    category_id = forms.ChoiceField(
        label="Category (required for active abayas)",
        choices=[],
        required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    price_bhd = forms.DecimalField(
        label="Price (BHD)",
        min_value=0.5,
        max_digits=8,
        decimal_places=3,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.500"}),
    )
    original_price_bhd = forms.DecimalField(
        label="Original / Compare-at Price (BHD, optional for discounts)",
        required=False,
        min_value=0.5,
        max_digits=8,
        decimal_places=3,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.500", "placeholder": "Optional e.g. 38.000"}),
    )
    stock_quantity = forms.IntegerField(
        label="Computed Total Stock (Read-Only from Variants)",
        required=False,
        min_value=0,
        max_value=100000,
        widget=forms.HiddenInput(),
    )
    style = forms.ChoiceField(
        label="Cut / Style",
        choices=STYLE_CHOICES,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    sleeve_type = forms.ChoiceField(
        label="Sleeve Style",
        choices=SLEEVE_CHOICES,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    material = forms.ChoiceField(
        label="Primary Fabric / Material",
        choices=MATERIAL_CHOICES,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    badge = forms.CharField(
        label="Badge Label (optional)",
        max_length=40,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. New, Best Seller, Velvet Edition"}),
    )
    colours_csv = forms.CharField(
        label="Available Colours (comma-separated)",
        max_length=200,
        initial="Black, Beige, Brown",
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Black, Grey, Brown"}),
    )
    sizes_csv = forms.CharField(
        label="Available Gulf Sizes (comma-separated)",
        max_length=80,
        initial="52, 54, 56, 58, 60",
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    description_en = forms.CharField(
        label="Description",
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )
    front_image_url = forms.CharField(
        label="Front Image Path / URL",
        max_length=300,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "/assets/rtw/products/..._front.jpg"}),
    )
    side_image_url = forms.CharField(
        label="Side Image Path / URL",
        max_length=300,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "/assets/rtw/products/..._side.jpg"}),
    )
    back_image_url = forms.CharField(
        label="Back Image Path / URL",
        max_length=300,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "/assets/rtw/products/..._back.jpg"}),
    )
    front_image_upload = forms.ImageField(
        label="Or Upload Front Image (JPG/PNG/WEBP, max 5MB)",
        required=False,
        widget=forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
    )
    side_image_upload = forms.ImageField(
        label="Or Upload Side Image",
        required=False,
        widget=forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
    )
    back_image_upload = forms.ImageField(
        label="Or Upload Back Image",
        required=False,
        widget=forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
    )
    is_published = forms.BooleanField(
        label="Published & Visible on Storefront",
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    is_available = forms.BooleanField(
        label="Available for Purchase (legacy alias — controlled by stock)",
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    is_best_seller = forms.BooleanField(
        label="Mark as Best Seller",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    is_new_arrival = forms.BooleanField(
        label="Mark as New Arrival",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    allow_standard_sizes = forms.BooleanField(
        label="Enable Standard Gulf Sizes (50–62)",
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    allow_shila = forms.BooleanField(
        label="Enable Matching / Custom Shila Option",
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    allow_buttons = forms.BooleanField(
        label="Enable Button / Closure Options",
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    variant_stock_json = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )

    def __init__(self, *args, collections=None, categories=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["collection_id"].choices = [("", "— Unassigned —")] + [
            (str(c["_id"]), c["name"]["en"]) for c in (collections or [])
        ]
        self.fields["category_id"].choices = [("", "— Select Category —")] + [
            (str(cat["_id"]), cat["name"]["en"]) for cat in (categories or [])
        ]
        # Dynamically load Style, Sleeve, and Material choices from MongoDB products + Shop Filters
        try:
            from apps.core.shop_filters_repository import ShopFiltersRepository

            dynamic = ShopFiltersRepository.get_dynamic_product_attribute_choices()
            if dynamic.get("style"):
                self.fields["style"].choices = dynamic["style"]
            if dynamic.get("sleeve"):
                self.fields["sleeve_type"].choices = dynamic["sleeve"]
            if dynamic.get("material"):
                self.fields["material"].choices = dynamic["material"]
        except Exception:
            pass

        # Ensure any pre-existing initial value on an edited product remains selectable
        initial_data = kwargs.get("initial") or {}
        for field_name in ("style", "sleeve_type", "material"):
            init_val = str(initial_data.get(field_name) or "").strip()
            if init_val:
                existing_vals = {str(v).lower() for v, _ in self.fields[field_name].choices}
                if init_val.lower() not in existing_vals:
                    self.fields[field_name].choices = list(self.fields[field_name].choices) + [(init_val, init_val)]

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("is_published", True) and not (cleaned.get("category_id") or "").strip():
            self.add_error("category_id", "A valid category is required for published abayas.")
        raw_variants = (cleaned.get("variant_stock_json") or "").strip()
        parsed_valid_rows = 0
        if raw_variants:
            try:
                parsed = json.loads(raw_variants)
                if not isinstance(parsed, list):
                    raise ValueError("Invalid variant stock format.")
                for entry in parsed:
                    if not isinstance(entry, dict):
                        continue
                    v_col = str(entry.get("colour") or "").strip()
                    v_sz = str(entry.get("size") or "").strip()
                    if not v_col or not v_sz:
                        raise ValueError("Every variant row must include both a colour and a Gulf size.")
                    raw_q = entry.get("stock_quantity")
                    if raw_q is None and entry.get("stock_unverified"):
                        continue
                    qty = int(raw_q or 0)
                    if qty < 0:
                        raise ValueError("Variant stock quantity cannot be negative.")
                    parsed_valid_rows += 1
            except Exception as exc:
                self.add_error("variant_stock_json", f"Invalid per-variant stock entries: {exc}")
        if parsed_valid_rows == 0:
            self.add_error(
                "variant_stock_json",
                "Please add at least one Colour × Gulf Size variant row to manage finished abaya stock.",
            )
        return cleaned

    def parse_variant_stock(self) -> list[dict]:
        raw = (self.cleaned_data.get("variant_stock_json") or "").strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except Exception:
            return []
        if not isinstance(parsed, list):
            return []
        out = []
        for row in parsed:
            if not isinstance(row, dict):
                continue
            colour = " ".join(str(row.get("colour") or "").strip().split())
            size = str(row.get("size") or "").strip()
            if size.lower().startswith("gulf "):
                size = size[5:].strip()
            if size.lower().startswith("size "):
                size = size[5:].strip()
            if not colour or not size:
                continue
            raw_q = row.get("stock_quantity")
            if raw_q is None and row.get("stock_unverified"):
                continue
            raw_thresh = row.get("low_stock_threshold")
            thresh = 5 if raw_thresh in (None, "") else max(0, int(raw_thresh))
            out.append(
                {
                    "colour": colour,
                    "size": size,
                    "stock_quantity": max(0, int(raw_q or 0)),
                    "stock_unverified": False,
                    "low_stock_threshold": thresh,
                }
            )
        return out

    def _validate_upload(self, field_name: str):
        upload = self.cleaned_data.get(field_name)
        if upload and upload.size > MAX_UPLOAD_SIZE_BYTES:
            raise forms.ValidationError("Uploaded image must be smaller than 5 MB.")
        return upload

    def clean_front_image_url(self):
        return _clean_safe_image_url(self.cleaned_data.get("front_image_url", ""))

    def clean_side_image_url(self):
        return _clean_safe_image_url(self.cleaned_data.get("side_image_url", ""))

    def clean_back_image_url(self):
        return _clean_safe_image_url(self.cleaned_data.get("back_image_url", ""))

    def clean_front_image_upload(self):
        return self._validate_upload("front_image_upload")

    def clean_side_image_upload(self):
        return self._validate_upload("side_image_upload")

    def clean_back_image_upload(self):
        return self._validate_upload("back_image_upload")

    def parse_colours(self) -> list[dict]:
        raw = self.cleaned_data.get("colours_csv", "")
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        hex_lookup = dict(COLOUR_HEX_MAP)
        try:
            from apps.core.shop_filters_repository import DEFAULT_COLOUR_HEX_MAP, ShopFiltersRepository

            hex_lookup.update(DEFAULT_COLOUR_HEX_MAP)
            col_group = ShopFiltersRepository.get_filter_group_detail("colour")
            if col_group:
                for opt in col_group.get("options", []):
                    if opt.get("colour_hex"):
                        hex_lookup[str(opt.get("value", "")).strip().lower()] = str(opt["colour_hex"])
                        hex_lookup[str(opt.get("label", "")).strip().lower()] = str(opt["colour_hex"])
        except Exception:
            pass
        result = []
        for label in parts or ["Black"]:
            code = label.lower()
            result.append(
                {
                    "code": code,
                    "label": {"en": label, "ar": label},
                    "hex": hex_lookup.get(code, "#502636"),
                }
            )
        return result

    def parse_sizes(self) -> list[str]:
        raw = self.cleaned_data.get("sizes_csv", "")
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        return parts or ["52", "54", "56", "58"]


class StockUpdateForm(forms.Form):
    variant_colour = forms.CharField(required=True, max_length=60)
    variant_size = forms.CharField(required=True, max_length=20)
    stock_quantity = forms.IntegerField(min_value=0, max_value=10000)


class CollectionForm(forms.Form):
    name_en = forms.CharField(
        label="Collection Name",
        max_length=100,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. Autumn Couture Collection"}),
    )
    slug = forms.SlugField(
        label="URL Slug (optional)",
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. autumn-couture"}),
    )
    description_en = forms.CharField(
        label="Description",
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )
    display_order = forms.IntegerField(
        label="Display Order",
        min_value=1,
        max_value=999,
        initial=10,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
    )
    cover_image_url = forms.CharField(
        label="Cover Image Path / URL",
        max_length=300,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    cover_image_upload = forms.ImageField(
        label="Or Upload Cover Image (max 5MB)",
        required=False,
        widget=forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
    )
    banner_image_url = forms.CharField(
        label="Banner Image Path / URL",
        max_length=300,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "/media/collections/...-banner.jpg"}),
    )
    banner_image_upload = forms.ImageField(
        label="Or Upload Banner Image (max 5MB)",
        required=False,
        widget=forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
    )
    is_featured = forms.BooleanField(
        label="Featured Collection (Highlighted on Storefront)",
        required=False,
        initial=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    is_active = forms.BooleanField(
        label="Active & Visible on Storefront",
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    show_in_shop_filters = forms.BooleanField(
        label="Available as Storefront Filter Option (Occasions / Collections)",
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def clean_cover_image_url(self):
        return _clean_safe_image_url(self.cleaned_data.get("cover_image_url", ""))

    def clean_cover_image_upload(self):
        upload = self.cleaned_data.get("cover_image_upload")
        if upload and upload.size > MAX_UPLOAD_SIZE_BYTES:
            raise forms.ValidationError("Cover image must be smaller than 5 MB.")
        return upload

    def clean_banner_image_url(self):
        return _clean_safe_image_url(self.cleaned_data.get("banner_image_url", ""))

    def clean_banner_image_upload(self):
        upload = self.cleaned_data.get("banner_image_upload")
        if upload and upload.size > MAX_UPLOAD_SIZE_BYTES:
            raise forms.ValidationError("Banner image must be smaller than 5 MB.")
        return upload


class OrderStatusForm(forms.Form):
    status = forms.ChoiceField(
        label="Order Status",
        choices=[(st, st) for st in OrderRepository.ALLOWED_STATUSES],
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )

    def __init__(self, *args, status_choices=None, **kwargs):
        super().__init__(*args, **kwargs)
        if status_choices:
            self.fields["status"].choices = [(st, st) for st in status_choices]


class OrderInternalNoteForm(forms.Form):
    note_text = forms.CharField(
        label="Internal Atelier Note (Staff Only)",
        max_length=500,
        widget=forms.Textarea(attrs={"class": "form-control form-control-sm", "rows": 2, "placeholder": "Add atelier remarks, courier reference, or VIP handling note..."}),
    )


class CategoryForm(forms.Form):
    name_en = forms.CharField(
        label="Category Name",
        max_length=100,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. Everyday Abayas, Occasionwear"}),
    )
    slug = forms.SlugField(
        label="URL Slug (optional)",
        max_length=100,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. everyday"}),
    )
    description_en = forms.CharField(
        label="Description",
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3, "placeholder": "Short description of this garment category..."}),
    )
    is_active = forms.BooleanField(
        label="Active Category",
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )


class AdminCustomerEditForm(forms.Form):
    """Admin form to edit customer contact details with strict GCC mobile validation."""

    full_name = forms.CharField(
        label="Full Name",
        min_length=2,
        max_length=120,
        widget=forms.TextInput(attrs={"class": "form-control form-control-sm"}),
    )
    email = forms.EmailField(
        label="Email Address",
        max_length=150,
        required=False,
        widget=forms.EmailInput(attrs={"class": "form-control form-control-sm"}),
    )
    phone_country = forms.ChoiceField(
        label="Country Code",
        choices=[],
        initial="BH",
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    phone = forms.CharField(
        label="Mobile Number",
        min_length=6,
        max_length=24,
        widget=forms.TextInput(
            attrs={"class": "form-control form-control-sm", "inputmode": "numeric", "placeholder": "3775 5046"}
        ),
    )
    delivery_location = forms.CharField(
        label="Delivery Location",
        max_length=200,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control form-control-sm"}),
    )

    def __init__(self, *args, **kwargs):
        from apps.core.phone_validation import GCC_COUNTRY_CHOICES

        super().__init__(*args, **kwargs)
        self.fields["phone_country"].choices = GCC_COUNTRY_CHOICES

    def clean(self):
        from apps.core.phone_validation import PhoneValidationError, validate_gcc_mobile_number

        cleaned = super().clean()
        raw_phone = cleaned.get("phone") or ""
        country = cleaned.get("phone_country") or "BH"
        if raw_phone:
            try:
                res = validate_gcc_mobile_number(raw_phone, country)
                cleaned["phone"] = res["e164"]
                cleaned["phone_country"] = res["country_iso"]
            except PhoneValidationError as exc:
                self.add_error("phone", str(exc))
        return cleaned


class MaterialPurchaseForm(forms.Form):
    """Receive incoming fabric or embellishment purchase stock (adds to existing balance)."""

    quantity_received = forms.DecimalField(
        min_value=0.001,
        max_digits=10,
        decimal_places=3,
    )
    supplier = forms.CharField(required=False, max_length=150)
    unit_cost_bhd = forms.DecimalField(
        required=False,
        min_value=0,
        max_digits=10,
        decimal_places=3,
    )
    purchase_date = forms.DateField(required=False, input_formats=["%Y-%m-%d"])
    notes = forms.CharField(required=False, max_length=500)
    submission_token = forms.CharField(required=False, max_length=80)


class MaterialAdjustmentForm(forms.Form):
    """Manual increase or decrease on a Shila/material stock balance, plus low-stock threshold update."""

    direction = forms.ChoiceField(
        required=False,
        choices=[("increase", "Increase Stock"), ("decrease", "Decrease Stock")],
    )
    quantity = forms.DecimalField(
        required=False,
        min_value=0,
        max_digits=10,
        decimal_places=3,
    )
    low_stock_threshold = forms.DecimalField(
        required=False,
        min_value=0,
        max_digits=10,
        decimal_places=3,
    )
    reason = forms.CharField(required=False, max_length=160)
    notes = forms.CharField(required=False, max_length=500)
    submission_token = forms.CharField(required=False, max_length=80)

    def clean(self):
        cleaned = super().clean()
        qty = cleaned.get("quantity")
        threshold = cleaned.get("low_stock_threshold")
        direction = (cleaned.get("direction") or "increase").strip().lower()
        if direction not in ("increase", "decrease"):
            direction = "increase"
        cleaned["direction"] = direction
        has_qty = qty is not None and float(qty) > 0
        if not has_qty and threshold is None:
            self.add_error("quantity", "Enter a quantity greater than 0 metres or provide a low-stock threshold.")
        return cleaned


class MaterialSettingsForm(forms.Form):
    """Update material low-stock threshold and reference metadata without changing stock balance."""

    low_stock_threshold = forms.DecimalField(
        min_value=0,
        max_digits=10,
        decimal_places=3,
    )
    supplier = forms.CharField(required=False, max_length=150)
    unit_cost_bhd = forms.DecimalField(
        required=False,
        min_value=0,
        max_digits=10,
        decimal_places=3,
    )
    last_purchase_date = forms.DateField(required=False, input_formats=["%Y-%m-%d"])
    notes = forms.CharField(required=False, max_length=600)


class FinishedAbayaMovementForm(forms.Form):
    """Receive incoming finished-abaya stock or apply an audited manual increase/decrease."""

    mode = forms.ChoiceField(
        choices=[
            ("receive", "Receive Incoming Stock"),
            ("increase", "Manual Increase"),
            ("decrease", "Manual Decrease"),
        ],
    )
    quantity = forms.IntegerField(min_value=1, max_value=100000)
    variant_colour = forms.CharField(required=True, max_length=60)
    variant_size = forms.CharField(required=True, max_length=20)
    reason = forms.CharField(required=False, max_length=160)
    notes = forms.CharField(required=False, max_length=500)
    submission_token = forms.CharField(required=False, max_length=80)

    def clean(self):
        cleaned = super().clean()
        mode = cleaned.get("mode")
        reason = (cleaned.get("reason") or "").strip()
        if mode in ("increase", "decrease") and not reason:
            self.add_error("reason", "Please provide a reason for this manual stock adjustment.")
        if not (cleaned.get("variant_colour") or "").strip() or not (cleaned.get("variant_size") or "").strip():
            self.add_error("variant_colour", "Both variant colour and Gulf size are required.")
        return cleaned


class FinishedAbayaThresholdForm(forms.Form):
    """Configure finished-abaya low-stock alert threshold without modifying stock quantity."""

    low_stock_threshold = forms.IntegerField(min_value=0, max_value=10000)


CONTROL_TYPE_LABELS = {
    "checkbox": "Checkboxes",
    "colour_swatch": "Colour Swatches",
    "price_range": "Price Range (Min / Max BHD)",
    "availability": "Availability Checkboxes (Live Stock)",
}


class ShopFilterGroupSettingsForm(forms.Form):
    """Edit display settings for a single storefront Shop Filter group."""

    label = forms.CharField(
        label="Sidebar Group Heading",
        max_length=80,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. Abaya Style"}),
    )
    description = forms.CharField(
        label="Admin Note / Description (optional)",
        max_length=240,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Internal note describing how this filter group works"}),
    )
    display_order = forms.IntegerField(
        label="Display Order",
        min_value=1,
        max_value=999,
        initial=1,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
    )
    control_type = forms.ChoiceField(
        label="Filter Control Type",
        choices=[],
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    is_active = forms.BooleanField(
        label="Active on Storefront Sidebar",
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    is_expanded_default = forms.BooleanField(
        label="Expanded by Default",
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def __init__(self, *args, allowed_controls=None, **kwargs):
        super().__init__(*args, **kwargs)
        controls = list(allowed_controls or ("checkbox",))
        self.fields["control_type"].choices = [
            (c, CONTROL_TYPE_LABELS.get(c, c.replace("_", " ").title())) for c in controls
        ]


class ShopFilterGroupCreateForm(forms.Form):
    """Create a new custom storefront Shop Filter group matched by explicit abaya assignment."""

    label = forms.CharField(
        label="Filter Group Name",
        max_length=80,
        min_length=2,
        widget=forms.TextInput(attrs={"class": "form-control form-control-sm", "placeholder": "e.g. Occasion Fit, Embellishment, Season Edit"}),
    )
    description = forms.CharField(
        label="Admin Note / Description (optional)",
        max_length=240,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control form-control-sm", "placeholder": "Short explanation of how this filter helps customers"}),
    )
    control_type = forms.ChoiceField(
        label="Filter Control Type",
        choices=[
            ("checkbox", "Checkboxes"),
            ("colour_swatch", "Colour Swatches"),
        ],
        initial="checkbox",
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    display_order = forms.IntegerField(
        label="Display Order (optional)",
        min_value=1,
        max_value=999,
        required=False,
        widget=forms.NumberInput(attrs={"class": "form-control form-control-sm", "placeholder": "Auto"}),
    )
    is_active = forms.BooleanField(
        label="Active on Storefront Sidebar",
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    is_expanded_default = forms.BooleanField(
        label="Expanded by Default",
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )


class ShopFilterOptionAddForm(forms.Form):
    """Add a new filter option to an attribute, colour, or custom filter group."""

    label = forms.CharField(
        label="Display Label",
        max_length=80,
        widget=forms.TextInput(attrs={"class": "form-control form-control-sm", "placeholder": "e.g. Cyan, Cape Abaya, Silk Blend"}),
    )
    value = forms.CharField(
        label="Product Field Matching Value",
        max_length=80,
        required=False,
        help_text="Optional. The underlying value stored on abaya records (e.g. label 'Cyan' -> matches product field value 'cyan'). Leave blank to match the Display Label automatically.",
        widget=forms.TextInput(attrs={"class": "form-control form-control-sm", "placeholder": "Optional — leave blank to auto-match Display Label"}),
    )
    colour_hex = forms.CharField(
        label="Swatch Hex Colour",
        max_length=7,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control form-control-sm", "placeholder": "#502636"}),
    )
    display_order = forms.IntegerField(
        label="Display Order (optional)",
        min_value=0,
        max_value=999,
        required=False,
        widget=forms.NumberInput(attrs={"class": "form-control form-control-sm", "placeholder": "Auto"}),
    )
    assignment_mode = forms.ChoiceField(
        label="Matching Rule",
        choices=[
            ("auto", "Automatic from Product Field"),
            ("explicit", "Explicit Abaya Assignment"),
        ],
        required=False,
        initial="auto",
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    show_when_empty = forms.BooleanField(
        label="Show on storefront even when 0 products match",
        required=False,
        initial=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )


class ShopFilterOptionEditForm(forms.Form):
    """Edit display settings and optional explicit abaya assignment for a filter option."""

    label = forms.CharField(
        label="Display Label",
        max_length=80,
        widget=forms.TextInput(attrs={"class": "form-control form-control-sm"}),
    )
    display_order = forms.IntegerField(
        label="Order",
        min_value=0,
        max_value=999,
        widget=forms.NumberInput(attrs={"class": "form-control form-control-sm"}),
    )
    colour_hex = forms.CharField(
        label="Swatch Hex",
        max_length=7,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control form-control-sm", "placeholder": "#502636"}),
    )
    assignment_mode = forms.ChoiceField(
        label="Matching Rule",
        choices=[
            ("auto", "Automatic from Product Field"),
            ("explicit", "Explicit Abaya Assignment"),
        ],
        required=False,
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    is_active = forms.BooleanField(
        label="Active",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    show_when_empty = forms.BooleanField(
        label="Show when empty",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )




