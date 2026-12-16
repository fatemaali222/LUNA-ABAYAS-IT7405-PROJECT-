"""
Global GCC Mobile Number Validation & E.164 Normalisation (Django Backend).

Uses Google's `phonenumbers` library alongside explicit country-specific national
digit-length and trunk-zero rules across all six GCC countries:
  - Bahrain (BH): +973 (8 national digits, no trunk 0)
  - Saudi Arabia (SA): +966 (9 national digits, trunk 0 allowed)
  - United Arab Emirates (AE): +971 (9 national digits, trunk 0 allowed)
  - Kuwait (KW): +965 (8 national digits, no trunk 0)
  - Qatar (QA): +974 (8 national digits, no trunk 0)
  - Oman (OM): +968 (8 national digits, no trunk 0)

Canonical stored format: E.164 (e.g. "+97337755046").
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

try:
    import phonenumbers
    from phonenumbers import NumberParseException, PhoneNumberFormat, PhoneNumberType

    HAS_PHONENUMBERS = True
except ImportError:  # pragma: no cover - fallback when phonenumbers is not installed in minimal environments
    phonenumbers = None  # type: ignore[assignment]
    NumberParseException = ValueError  # type: ignore[assignment,misc]
    PhoneNumberFormat = None  # type: ignore[assignment]
    PhoneNumberType = None  # type: ignore[assignment]
    HAS_PHONENUMBERS = False


@dataclass(frozen=True)
class GccCountrySpec:
    iso: str
    name: str
    dial_code: str
    calling_digits: str
    flag: str
    example_local: str
    example_e164: str
    national_length: int
    allows_trunk_zero: bool
    mobile_start_digits: tuple[str, ...]


GCC_COUNTRIES: tuple[GccCountrySpec, ...] = (
    GccCountrySpec("BH", "Bahrain", "+973", "973", "🇧🇭", "3775 5046", "+97337755046", 8, False, ("3", "6")),
    GccCountrySpec("SA", "Saudi Arabia", "+966", "966", "🇸🇦", "50 123 4567", "+966501234567", 9, True, ("5",)),
    GccCountrySpec("AE", "United Arab Emirates", "+971", "971", "🇦🇪", "50 123 4567", "+971501234567", 9, True, ("5",)),
    GccCountrySpec("KW", "Kuwait", "+965", "965", "🇰🇼", "5012 3456", "+96550123456", 8, False, ("4", "5", "6", "9")),
    GccCountrySpec("QA", "Qatar", "+974", "974", "🇶🇦", "5512 3456", "+97455123456", 8, False, ("3", "5", "6", "7")),
    GccCountrySpec("OM", "Oman", "+968", "968", "🇴🇲", "9123 4567", "+96891234567", 8, False, ("7", "9")),
)

GCC_BY_ISO: dict[str, GccCountrySpec] = {c.iso: c for c in GCC_COUNTRIES}
GCC_BY_DIAL: dict[str, GccCountrySpec] = {c.calling_digits: c for c in GCC_COUNTRIES}
GCC_COUNTRY_CHOICES: list[tuple[str, str]] = [
    (c.iso, f"{c.flag} {c.name} ({c.dial_code})") for c in GCC_COUNTRIES
]
GCC_DIAL_CHOICES: list[tuple[str, str]] = [
    (c.dial_code, f"{c.flag} {c.name} ({c.dial_code})") for c in GCC_COUNTRIES
]

ALLOWED_MOBILE_TYPES = (
    {PhoneNumberType.MOBILE, PhoneNumberType.FIXED_LINE_OR_MOBILE}
    if HAS_PHONENUMBERS
    else set()
)
_INVALID_CHARS_RE = re.compile(r"[^0-9+\s().-]")


class PhoneValidationError(ValueError):
    """Raised when a submitted mobile number fails GCC validation."""


def resolve_gcc_country(country_input: str | None = None) -> GccCountrySpec:
    raw = (country_input or "").strip()
    if not raw:
        return GCC_BY_ISO["BH"]

    upper = raw.upper()
    if upper in GCC_BY_ISO:
        return GCC_BY_ISO[upper]

    digits = "".join(ch for ch in raw if ch.isdigit())
    if digits in GCC_BY_DIAL:
        return GCC_BY_DIAL[digits]

    lower = raw.lower()
    if "bahrain" in lower:
        return GCC_BY_ISO["BH"]
    if "saudi" in lower:
        return GCC_BY_ISO["SA"]
    if "emirates" in lower or lower == "uae":
        return GCC_BY_ISO["AE"]
    if "kuwait" in lower:
        return GCC_BY_ISO["KW"]
    if "qatar" in lower:
        return GCC_BY_ISO["QA"]
    if "oman" in lower:
        return GCC_BY_ISO["OM"]

    return GCC_BY_ISO["BH"]


def _exact_length_error(spec: GccCountrySpec) -> str:
    return f"{spec.name} mobile numbers must contain exactly {spec.national_length} digits."


def _has_valid_fallback_mobile_prefix(national: str, spec: GccCountrySpec) -> bool:
    if not national:
        return False
    if spec.iso == "KW" and national.startswith("4"):
        return national.startswith("41")
    return any(national.startswith(p) for p in spec.mobile_start_digits)


def _format_national_display(national: str, spec: GccCountrySpec) -> str:
    if spec.national_length == 8 and len(national) == 8:
        return f"{national[:4]} {national[4:]}"
    if spec.national_length == 9 and len(national) == 9:
        return f"{national[:2]} {national[2:5]} {national[5:]}"
    return national


def _extract_national_for_country(
    trimmed: str,
    digits_only: str,
    selected: GccCountrySpec,
    explicit_country: bool,
) -> tuple[GccCountrySpec, str]:
    """
    Resolve the target GCC country and extract the national digits (without calling code),
    enforcing country-conflict checks, duplicate country code rejection, leading-zero rules,
    and exact country-specific national digit length.
    """
    stripped_zeroes = digits_only[2:] if digits_only.startswith("00") else digits_only

    # Explicit duplicate country code rejection (e.g. +973 97337755046 or 97397337755046)
    for gcc in GCC_COUNTRIES:
        if stripped_zeroes.startswith(gcc.calling_digits + gcc.calling_digits):
            raise PhoneValidationError(
                f"This number contains a duplicated {gcc.name} country code ({gcc.dial_code}). "
                f"Enter only your local mobile number (e.g. {gcc.example_local}) without repeating {gcc.dial_code}."
            )

    has_intl_prefix = trimmed.startswith("+") or trimmed.startswith("00")

    if has_intl_prefix:
        intl_digits = digits_only[2:] if trimmed.startswith("00") else digits_only
        matched_gcc = next((g for g in GCC_COUNTRIES if intl_digits.startswith(g.calling_digits)), None)
        if explicit_country:
            if not matched_gcc or matched_gcc.iso != selected.iso:
                if matched_gcc:
                    raise PhoneValidationError(
                        f"This number belongs to {matched_gcc.name} ({matched_gcc.dial_code}), which does not match "
                        f"the selected country ({selected.name} {selected.dial_code}). Please switch the country selector."
                    )
                raise PhoneValidationError(
                    f"Only GCC mobile numbers matching the selected country ({selected.name} {selected.dial_code}) are supported."
                )
        else:
            if not matched_gcc:
                raise PhoneValidationError(
                    "Only mobile numbers from GCC countries (Bahrain, Saudi Arabia, UAE, Kuwait, Qatar, Oman) are supported."
                )
            selected = matched_gcc

        national = intl_digits[len(selected.calling_digits):]
        if selected.allows_trunk_zero and national.startswith("0") and len(national) == selected.national_length + 1:
            national = national[1:]
    else:
        # Check if user pasted digits starting with another GCC country's code without '+'
        matched_other = None
        for other in GCC_COUNTRIES:
            if (
                other.iso != selected.iso
                and digits_only.startswith(other.calling_digits)
                and len(digits_only) == len(other.calling_digits) + other.national_length
                and _has_valid_fallback_mobile_prefix(digits_only[len(other.calling_digits):], other)
            ):
                matched_other = other
                break

        if matched_other is not None:
            if explicit_country:
                raise PhoneValidationError(
                    f"This number starts with {matched_other.name}'s code ({matched_other.dial_code}), which does not match "
                    f"the selected country ({selected.name} {selected.dial_code}). Please select {matched_other.name}."
                )
            selected = matched_other
            national = digits_only[len(selected.calling_digits):]
        elif (
            digits_only.startswith(selected.calling_digits)
            and len(digits_only) == len(selected.calling_digits) + selected.national_length
        ):
            national = digits_only[len(selected.calling_digits):]
        elif (
            selected.allows_trunk_zero
            and digits_only.startswith(selected.calling_digits + "0")
            and len(digits_only) == len(selected.calling_digits) + 1 + selected.national_length
        ):
            national = digits_only[len(selected.calling_digits) + 1:]
        else:
            national = digits_only

    # Enforce country-specific leading-zero handling
    if national.startswith("0"):
        if selected.allows_trunk_zero:
            if len(national) == selected.national_length + 1 and not national.startswith("00"):
                national = national[1:]
            else:
                raise PhoneValidationError(_exact_length_error(selected))
        else:
            raise PhoneValidationError(
                f"{selected.name} mobile numbers cannot start with 0 and must contain exactly "
                f"{selected.national_length} digits (e.g. {selected.example_local})."
            )

    # Enforce exact country-specific national digit length
    if len(national) != selected.national_length:
        raise PhoneValidationError(_exact_length_error(selected))

    return selected, national


def validate_gcc_mobile_number(
    raw_input: str,
    country_input: str | None = None,
) -> dict[str, Any]:
    """
    Validate and normalise a GCC mobile number into canonical E.164 format.

    Returns dict with keys:
      `e164`, `display`, `national`, `country_iso`, `country_name`, `dial_code`, `phone_digits`.
    Raises `PhoneValidationError` with a user-facing message on any invalid input.
    """
    trimmed = (raw_input or "").strip()
    explicit_country = bool((country_input or "").strip())
    selected = resolve_gcc_country(country_input)

    if not trimmed:
        raise PhoneValidationError(
            f"Please enter a valid {selected.name} mobile number (e.g. {selected.example_local})."
        )

    if _INVALID_CHARS_RE.search(trimmed) or trimmed.count("+") > 1 or (
        "+" in trimmed and not trimmed.startswith("+")
    ):
        raise PhoneValidationError(
            "Mobile number contains invalid characters. Use digits and optional spaces only."
        )

    digits_only = "".join(ch for ch in trimmed if ch.isdigit())
    if not digits_only:
        raise PhoneValidationError(f"Please enter a valid {selected.name} mobile number.")

    selected, national = _extract_national_for_country(trimmed, digits_only, selected, explicit_country)
    candidate_e164 = f"{selected.dial_code}{national}"

    if HAS_PHONENUMBERS:
        try:
            parsed = phonenumbers.parse(candidate_e164, None)
        except NumberParseException as exc:
            raise PhoneValidationError(
                f"Please enter a valid {selected.name} mobile number (e.g. {selected.dial_code} {selected.example_local})."
            ) from exc

        region = phonenumbers.region_code_for_number(parsed)
        if region != selected.iso or not phonenumbers.is_valid_number_for_region(parsed, selected.iso):
            raise PhoneValidationError(
                f"Please enter a valid {selected.name} mobile number (e.g. {selected.dial_code} {selected.example_local})."
            )

        num_type = phonenumbers.number_type(parsed)
        if num_type not in ALLOWED_MOBILE_TYPES:
            raise PhoneValidationError(
                f"Please enter a valid {selected.name} mobile number rather than a landline or service number "
                f"(e.g. {selected.dial_code} {selected.example_local})."
            )

        e164 = phonenumbers.format_number(parsed, PhoneNumberFormat.E164)
        display = phonenumbers.format_number(parsed, PhoneNumberFormat.INTERNATIONAL)
        parsed_national = str(parsed.national_number)
        if len(parsed_national) != selected.national_length:
            raise PhoneValidationError(_exact_length_error(selected))
        return {
            "e164": e164,
            "display": display,
            "national": parsed_national,
            "country_iso": selected.iso,
            "country_name": selected.name,
            "dial_code": selected.dial_code,
            "phone_digits": e164.lstrip("+"),
        }

    # Pure-Python fallback when `phonenumbers` is unavailable in minimal test environments
    if not _has_valid_fallback_mobile_prefix(national, selected):
        raise PhoneValidationError(
            f"Please enter a valid {selected.name} mobile number rather than a landline or service number "
            f"(e.g. {selected.dial_code} {selected.example_local})."
        )
    return {
        "e164": candidate_e164,
        "display": f"{selected.dial_code} {_format_national_display(national, selected)}",
        "national": national,
        "country_iso": selected.iso,
        "country_name": selected.name,
        "dial_code": selected.dial_code,
        "phone_digits": candidate_e164.lstrip("+"),
    }


def format_gcc_phone_display(raw_value: str | None) -> str:
    """Format a stored E.164 GCC phone number into clean international display format."""
    raw = (raw_value or "").strip()
    if not raw:
        return ""
    if HAS_PHONENUMBERS:
        try:
            candidate = raw if raw.startswith("+") else f"+{''.join(ch for ch in raw if ch.isdigit())}"
            parsed = phonenumbers.parse(candidate, None)
            region = phonenumbers.region_code_for_number(parsed)
            if region in GCC_BY_ISO and phonenumbers.is_valid_number_for_region(parsed, region):
                return phonenumbers.format_number(parsed, PhoneNumberFormat.INTERNATIONAL)
        except NumberParseException:
            pass
    digits = "".join(ch for ch in raw if ch.isdigit())
    for gcc in GCC_COUNTRIES:
        if digits.startswith(gcc.calling_digits) and len(digits) == len(gcc.calling_digits) + gcc.national_length:
            nat = digits[len(gcc.calling_digits):]
            return f"{gcc.dial_code} {_format_national_display(nat, gcc)}"
    return raw


def split_stored_phone(raw_value: str | None, fallback_country: str = "BH") -> tuple[str, str]:
    """Return `(country_iso, national_digits)` for populating country selector + local input."""
    fallback = resolve_gcc_country(fallback_country)
    raw = (raw_value or "").strip()
    if not raw:
        return fallback.iso, ""
    if HAS_PHONENUMBERS:
        try:
            parsed = phonenumbers.parse(raw, None if raw.startswith("+") else fallback.iso)
            region = phonenumbers.region_code_for_number(parsed)
            if region in GCC_BY_ISO and phonenumbers.is_valid_number_for_region(parsed, region):
                return region, str(parsed.national_number)
        except NumberParseException:
            pass
    digits = "".join(ch for ch in raw if ch.isdigit())
    for gcc in GCC_COUNTRIES:
        if digits.startswith(gcc.calling_digits):
            return gcc.iso, digits[len(gcc.calling_digits):]
    return fallback.iso, raw


def inspect_malformed_phone(raw_value: str | None) -> dict[str, Any]:
    """
    Audit a stored phone value for malformed formatting (such as duplicated country
    codes like "+973 97337755046") and suggest a verified E.164 correction if unambiguous.
    """
    raw = (raw_value or "").strip()
    if not raw:
        return {"status": "empty", "raw": raw, "suggested_e164": None, "reason": "Empty phone field"}

    # Check if already valid canonical E.164
    if raw.startswith("+"):
        try:
            res = validate_gcc_mobile_number(raw, None)
            if raw == res["e164"]:
                return {"status": "canonical", "raw": raw, "suggested_e164": res["e164"], "country_iso": res["country_iso"]}
            return {
                "status": "non_canonical_valid",
                "raw": raw,
                "suggested_e164": res["e164"],
                "country_iso": res["country_iso"],
                "reason": "Valid number not yet stored in canonical E.164 format",
            }
        except PhoneValidationError:
            pass

    digits = "".join(ch for ch in raw if ch.isdigit())
    # Check duplicated GCC calling code (e.g. "+973 97337755046" -> digits "97397337755046")
    for gcc in GCC_COUNTRIES:
        doubled = gcc.calling_digits + gcc.calling_digits
        if digits.startswith(doubled):
            deduped = digits[len(gcc.calling_digits):]
            try:
                res = validate_gcc_mobile_number(f"+{deduped}", gcc.iso)
                return {
                    "status": "duplicated_prefix",
                    "raw": raw,
                    "suggested_e164": res["e164"],
                    "country_iso": res["country_iso"],
                    "reason": f"Duplicated {gcc.name} country code ({gcc.dial_code})",
                }
            except PhoneValidationError:
                pass

    # Check missing '+' on valid GCC digits
    for gcc in GCC_COUNTRIES:
        if digits.startswith(gcc.calling_digits):
            try:
                res = validate_gcc_mobile_number(f"+{digits}", gcc.iso)
                return {
                    "status": "missing_plus",
                    "raw": raw,
                    "suggested_e164": res["e164"],
                    "country_iso": res["country_iso"],
                    "reason": "Missing leading '+' for E.164 format",
                }
            except PhoneValidationError:
                pass

    return {
        "status": "invalid_unrecoverable",
        "raw": raw,
        "suggested_e164": None,
        "reason": "Does not match a valid GCC mobile number; manual review required",
    }
