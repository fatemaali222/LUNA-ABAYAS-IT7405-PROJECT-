"""
Server-Side Django Forms for Unified Authentication, Checkout, and Account Management.
"""

from __future__ import annotations

from django import forms

from apps.core.addresses import canonicalize_country_name, validate_structured_address
from apps.core.phone_validation import (
    GCC_COUNTRIES,
    PhoneValidationError,
    validate_gcc_mobile_number,
)

GCC_FORM_COUNTRY_CHOICES = [
    (c.iso, f"{c.flag} {c.name} ({c.dial_code})") for c in GCC_COUNTRIES
] + [(c.dial_code, f"{c.flag} {c.name} ({c.dial_code})") for c in GCC_COUNTRIES]

GCC_ADDRESS_COUNTRY_CHOICES = [
    ("Bahrain", "Bahrain"),
    ("Saudi Arabia", "Saudi Arabia"),
    ("United Arab Emirates", "United Arab Emirates"),
    ("Kuwait", "Kuwait"),
    ("Qatar", "Qatar"),
    ("Oman", "Oman"),
]


class UnifiedLoginForm(forms.Form):
    """Single sign-in form accepting email (or admin username) and password."""

    identifier = forms.CharField(max_length=150, required=True)
    password = forms.CharField(max_length=128, required=True, widget=forms.PasswordInput)

    def clean_identifier(self) -> str:
        val = (self.cleaned_data.get("identifier") or "").strip().lower()
        if not val:
            raise forms.ValidationError("Please enter your email address.")
        return val


class CustomerLoginForm(forms.Form):
    """Legacy mobile form preserved for backward compatibility with OTP route."""

    phone_country = forms.CharField(max_length=12, required=False, initial="BH")
    mobile = forms.CharField(max_length=24, required=True)

    def clean(self):
        cleaned = super().clean()
        raw = cleaned.get("mobile") or ""
        country = cleaned.get("phone_country") or None
        if raw:
            try:
                res = validate_gcc_mobile_number(raw, country)
                cleaned["mobile"] = res["e164"]
                cleaned["phone_country"] = res["country_iso"]
            except PhoneValidationError as exc:
                self.add_error("mobile", str(exc))
        return cleaned


class CustomerSignupForm(forms.Form):
    full_name = forms.CharField(min_length=2, max_length=100, required=True)
    email = forms.EmailField(max_length=150, required=True)
    country_code = forms.ChoiceField(
        choices=GCC_FORM_COUNTRY_CHOICES,
        initial="BH",
        required=False,
    )
    mobile = forms.CharField(max_length=24, required=True)
    password = forms.CharField(min_length=8, max_length=128, required=True, widget=forms.PasswordInput)
    confirm_password = forms.CharField(max_length=128, required=False, widget=forms.PasswordInput)
    referral_code = forms.CharField(max_length=40, required=False)

    def clean_email(self) -> str:
        return self.cleaned_data["email"].strip().lower()

    def clean(self):
        cleaned = super().clean()
        pw = cleaned.get("password") or ""
        confirm = cleaned.get("confirm_password") or ""
        if confirm and pw != confirm:
            self.add_error("confirm_password", "Passwords do not match.")

        raw_mobile = cleaned.get("mobile") or ""
        country_code = cleaned.get("country_code") or "BH"
        if raw_mobile:
            try:
                res = validate_gcc_mobile_number(raw_mobile, country_code)
                cleaned["phone_e164"] = res["e164"]
                cleaned["phone_country"] = res["country_iso"]
                cleaned["phone_display"] = res["display"]
                cleaned["mobile"] = res["e164"]
            except PhoneValidationError as exc:
                self.add_error("mobile", str(exc))
        return cleaned


class OtpVerificationForm(forms.Form):
    otp_code = forms.CharField(min_length=5, max_length=5, required=True)

    def clean_otp_code(self) -> str:
        code = "".join(ch for ch in self.cleaned_data["otp_code"] if ch.isdigit())
        if len(code) != 5:
            raise forms.ValidationError("Please enter a valid 5-digit verification code.")
        return code


class CheckoutForm(forms.Form):
    """
    Dedicated customer checkout form enforcing mandatory structured delivery addresses
    (either selected from saved structured addresses or entered explicitly).
    """

    full_name = forms.CharField(min_length=2, max_length=120, required=True)
    phone_country = forms.CharField(max_length=12, required=False)
    phone = forms.CharField(min_length=6, max_length=24, required=True)
    delivery_country = forms.CharField(max_length=60, required=False)

    # Saved address selection ("new" or integer index into customer's saved addresses)
    address_choice = forms.CharField(max_length=20, required=False, initial="new")
    address_label = forms.CharField(max_length=40, required=False, initial="Home")

    # Mandatory structured delivery address fields
    house_number = forms.CharField(max_length=60, required=False)
    road_number = forms.CharField(max_length=60, required=False)
    block_number = forms.CharField(max_length=60, required=False)
    area = forms.CharField(max_length=120, required=False)
    city = forms.CharField(max_length=120, required=False)
    country = forms.CharField(max_length=80, required=False)

    delivery_method = forms.ChoiceField(
        choices=[("delivery", "Standard Delivery"), ("pickup", "Atelier Pickup")],
        initial="delivery",
        required=False,
    )
    payment_method = forms.ChoiceField(
        choices=[
            ("benefitpay", "BenefitPay / Bank Transfer"),
            ("card", "Debit / Credit Card"),
            ("cod", "Cash on Delivery"),
            ("applepay", "Apple Pay"),
        ],
        initial="benefitpay",
        required=False,
    )
    checkout_token = forms.CharField(max_length=80, required=False)

    def __init__(self, *args, saved_addresses: list[dict] | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.saved_addresses = list(saved_addresses or [])

    def clean(self):
        cleaned = super().clean()
        raw_phone = cleaned.get("phone") or ""
        country = (cleaned.get("phone_country") or "").strip() or None
        if raw_phone:
            try:
                res = validate_gcc_mobile_number(raw_phone, country)
                cleaned["phone"] = res["e164"]
                cleaned["phone_country"] = res["country_iso"]
            except PhoneValidationError as exc:
                self.add_error("phone", str(exc))

        choice = str(cleaned.get("address_choice") or "new").strip()
        selected_saved = None
        if choice and choice != "new":
            try:
                idx = int(choice)
                if 0 <= idx < len(self.saved_addresses):
                    selected_saved = self.saved_addresses[idx]
            except (TypeError, ValueError):
                selected_saved = None

        if selected_saved is not None:
            ok, structured, errors = validate_structured_address(selected_saved)
            if not ok:
                self.add_error(
                    None,
                    "This saved address is missing required details (House/Building, Road, Block, Area, City, Country). Please enter a complete delivery address below.",
                )
            else:
                structured["label"] = str(selected_saved.get("label") or "Home").strip() or "Home"
                cleaned["structured_address"] = structured
                cleaned["address"] = structured["formatted_address"]
                cleaned["delivery_country"] = structured["country"]
                cleaned["used_saved_address"] = True
        else:
            raw_addr = {
                "house_number": cleaned.get("house_number", ""),
                "road_number": cleaned.get("road_number", ""),
                "block_number": cleaned.get("block_number", ""),
                "area": cleaned.get("area", ""),
                "city": cleaned.get("city", ""),
                "country": cleaned.get("country") or cleaned.get("delivery_country") or "",
            }
            ok, structured, errors = validate_structured_address(raw_addr)
            if not ok:
                for field_name, err_msg in errors.items():
                    self.add_error(field_name, err_msg)
            else:
                structured["label"] = str(cleaned.get("address_label") or "Home").strip() or "Home"
                cleaned["structured_address"] = structured
                cleaned["address"] = structured["formatted_address"]
                cleaned["delivery_country"] = canonicalize_country_name(
                    cleaned.get("delivery_country") or structured["country"]
                )
                cleaned["used_saved_address"] = False

        return cleaned


class CustomerProfileForm(forms.Form):
    name = forms.CharField(min_length=2, max_length=120, required=True)
    email = forms.EmailField(max_length=150, required=True)
    phone_country = forms.CharField(max_length=12, required=False)
    phone = forms.CharField(min_length=6, max_length=24, required=True)

    def clean(self):
        cleaned = super().clean()
        raw_phone = cleaned.get("phone") or ""
        country = (cleaned.get("phone_country") or "").strip() or None
        if raw_phone:
            try:
                res = validate_gcc_mobile_number(raw_phone, country)
                cleaned["phone"] = res["e164"]
                cleaned["phone_country"] = res["country_iso"]
            except PhoneValidationError as exc:
                self.add_error("phone", str(exc))
        return cleaned


class CustomerAddressForm(forms.Form):
    """Structured mandatory GCC delivery address form for Saved Addresses."""

    label = forms.CharField(max_length=40, initial="Home", required=True)
    recipient = forms.CharField(min_length=2, max_length=120, required=True)
    phone_country = forms.CharField(max_length=12, required=False)
    phone = forms.CharField(min_length=6, max_length=24, required=True)
    house_number = forms.CharField(max_length=60, required=True)
    road_number = forms.CharField(max_length=60, required=True)
    block_number = forms.CharField(max_length=60, required=True)
    area = forms.CharField(max_length=120, required=True)
    city = forms.CharField(max_length=120, required=True)
    country = forms.ChoiceField(choices=GCC_ADDRESS_COUNTRY_CHOICES, required=True)
    address_id = forms.CharField(max_length=64, required=False)
    edit_index = forms.IntegerField(required=False, initial=-1)

    def clean(self):
        cleaned = super().clean()
        raw_phone = cleaned.get("phone") or ""
        country = (cleaned.get("phone_country") or "").strip() or None
        if raw_phone:
            try:
                res = validate_gcc_mobile_number(raw_phone, country)
                cleaned["phone"] = res["e164"]
                cleaned["phone_country"] = res["country_iso"]
            except PhoneValidationError as exc:
                self.add_error("phone", str(exc))

        ok, structured, errors = validate_structured_address(
            {
                "house_number": cleaned.get("house_number", ""),
                "road_number": cleaned.get("road_number", ""),
                "block_number": cleaned.get("block_number", ""),
                "area": cleaned.get("area", ""),
                "city": cleaned.get("city", ""),
                "country": cleaned.get("country", ""),
            }
        )
        if not ok:
            for f_name, msg in errors.items():
                self.add_error(f_name, msg)
        else:
            cleaned["structured_address"] = structured
            cleaned["formatted_address"] = structured["formatted_address"]
        return cleaned
