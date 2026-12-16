"""
Comprehensive Automated Tests for Global GCC Mobile Number Validation (Django Backend).

Covers all six GCC countries (BH +973, SA +966, AE +971, KW +965, QA +974, OM +968):
  - Valid local and international mobile numbers (including +97337755046)
  - Missing digits / extra digits / non-numeric characters
  - Wrong mobile prefixes & landlines rejected
  - Duplicate country codes (+97397337755046, +973 97337755046, 97397337755046) rejected
  - Country-code conflicts (+966501234567 when BH is selected) rejected without silently switching
  - Country switching & canonical E.164 normalisation
  - Legacy malformed audit helper (`inspect_malformed_phone`)
  - Django Forms (`CustomerSignupForm`, `CheckoutForm`, `CustomerProfileForm`,
    `CustomerAddressForm`, `AdminCustomerEditForm`)
"""

from __future__ import annotations

from django.test import SimpleTestCase

from apps.atelier_admin.forms import AdminCustomerEditForm
from apps.core.phone_validation import (
    PhoneValidationError,
    format_gcc_phone_display,
    inspect_malformed_phone,
    split_stored_phone,
    validate_gcc_mobile_number,
)
from apps.orders.forms import (
    CheckoutForm,
    CustomerAddressForm,
    CustomerProfileForm,
    CustomerSignupForm,
)


class GccPhoneValidationTests(SimpleTestCase):
    def test_valid_local_and_international_all_six_gcc_countries(self):
        cases = [
            # (country, local_input, intl_input, expected_e164)
            ("BH", "37755046", "+97337755046", "+97337755046"),
            ("BH", "3775 5046", "+973 3775 5046", "+97337755046"),
            ("BH", "97337755046", "0097337755046", "+97337755046"),
            ("SA", "501234567", "+966501234567", "+966501234567"),
            ("SA", "050 123 4567", "+966 50 123 4567", "+966501234567"),
            ("AE", "501234567", "+971501234567", "+971501234567"),
            ("AE", "055 987 6543", "+971 55 987 6543", "+971559876543"),
            ("KW", "50123456", "+96550123456", "+96550123456"),
            ("KW", "9876 5432", "+965 9876 5432", "+96598765432"),
            ("QA", "55123456", "+97455123456", "+97455123456"),
            ("QA", "3312 3456", "+974 3312 3456", "+97433123456"),
            ("OM", "91234567", "+96891234567", "+96891234567"),
            ("OM", "7123 4567", "+968 7123 4567", "+96871234567"),
        ]
        for country, local_val, intl_val, expected in cases:
            with self.subTest(country=country, local_val=local_val):
                res_local = validate_gcc_mobile_number(local_val, country)
                self.assertEqual(res_local["e164"], expected)
                self.assertEqual(res_local["country_iso"], country)
            with self.subTest(country=country, intl_val=intl_val):
                res_intl = validate_gcc_mobile_number(intl_val, country)
                self.assertEqual(res_intl["e164"], expected)
                self.assertEqual(res_intl["country_iso"], country)

    def test_rejects_duplicated_country_codes(self):
        duplicates = [
            ("+97397337755046", "BH"),
            ("+973 97337755046", "BH"),
            ("97397337755046", "BH"),
            ("0097397337755046", "BH"),
            ("+966966501234567", "SA"),
            ("+971 971501234567", "AE"),
            ("+96596550123456", "KW"),
            ("+97497455123456", "QA"),
            ("+96896891234567", "OM"),
        ]
        for raw, country in duplicates:
            with self.subTest(raw=raw, country=country):
                with self.assertRaises(PhoneValidationError) as ctx:
                    validate_gcc_mobile_number(raw, country)
                self.assertIn("duplicated", str(ctx.exception).lower())

    def test_rejects_country_code_conflicts_without_silently_switching(self):
        conflicts = [
            ("+966501234567", "BH"),
            ("+971501234567", "BH"),
            ("+97337755046", "SA"),
            ("966501234567", "BH"),
            ("+96550123456", "QA"),
            ("+96891234567", "OM" if False else "AE"),
        ]
        for raw, selected_country in conflicts:
            with self.subTest(raw=raw, selected=selected_country):
                with self.assertRaises(PhoneValidationError):
                    validate_gcc_mobile_number(raw, selected_country)

    def test_rejects_missing_digits_extra_digits_wrong_prefixes_and_landlines(self):
        invalid_cases = [
            ("3775504", "BH"),        # missing digit (7 instead of 8)
            ("377550469", "BH"),      # extra digit (9 instead of 8)
            ("17004500", "BH"),       # Bahrain landline (starts with 17)
            ("50123456", "SA"),       # Saudi missing digit (8 instead of 9)
            ("5012345678", "SA"),     # Saudi extra digit (10 instead of 9)
            ("112345678", "SA"),      # Saudi landline (Riyadh 011)
            ("50123456", "AE"),       # UAE missing digit
            ("42345678", "AE"),       # UAE landline (Dubai 04)
            ("5012345", "KW"),        # Kuwait missing digit
            ("22234567", "KW"),       # Kuwait landline (starts with 2)
            ("5512345", "QA"),        # Qatar missing digit
            ("44123456", "QA"),       # Qatar landline (starts with 44)
            ("9123456", "OM"),        # Oman missing digit
            ("24123456", "OM"),       # Oman landline (starts with 24)
            ("3775abcd", "BH"),       # non-numeric chars
            ("", "BH"),               # empty
            ("+447911123456", "BH"),  # non-GCC country
        ]
        for raw, country in invalid_cases:
            with self.subTest(raw=raw, country=country):
                with self.assertRaises(PhoneValidationError):
                    validate_gcc_mobile_number(raw, country)

    def test_country_specific_exact_length_error_messages_and_leading_zeros(self):
        with self.assertRaises(PhoneValidationError) as bh_short:
            validate_gcc_mobile_number("3775504", "BH")
        self.assertEqual(str(bh_short.exception), "Bahrain mobile numbers must contain exactly 8 digits.")

        with self.assertRaises(PhoneValidationError) as bh_long:
            validate_gcc_mobile_number("377550469", "BH")
        self.assertEqual(str(bh_long.exception), "Bahrain mobile numbers must contain exactly 8 digits.")

        with self.assertRaises(PhoneValidationError) as bh_leading_zero:
            validate_gcc_mobile_number("037755046", "BH")
        self.assertIn("cannot start with 0", str(bh_leading_zero.exception))

        with self.assertRaises(PhoneValidationError) as sa_short:
            validate_gcc_mobile_number("50123456", "SA")
        self.assertEqual(str(sa_short.exception), "Saudi Arabia mobile numbers must contain exactly 9 digits.")

        with self.assertRaises(PhoneValidationError) as ae_long:
            validate_gcc_mobile_number("5012345678", "AE")
        self.assertEqual(str(ae_long.exception), "United Arab Emirates mobile numbers must contain exactly 9 digits.")

        # Saudi Arabia and UAE accept a single local trunk 0 and normalise to 9 national digits
        self.assertEqual(validate_gcc_mobile_number("0501234567", "SA")["e164"], "+966501234567")
        self.assertEqual(validate_gcc_mobile_number("0501234567", "AE")["e164"], "+971501234567")

    def test_country_switching_and_display_formatting(self):
        # Switching from BH to SA accepts SA number and rejects BH number
        sa_res = validate_gcc_mobile_number("501234567", "SA")
        self.assertEqual(sa_res["e164"], "+966501234567")
        with self.assertRaises(PhoneValidationError):
            validate_gcc_mobile_number("+97337755046", "SA")

        self.assertEqual(format_gcc_phone_display("+97337755046"), "+973 3775 5046")
        iso, nat = split_stored_phone("+97337755046")
        self.assertEqual((iso, nat), ("BH", "37755046"))

    def test_inspect_malformed_legacy_numbers(self):
        rep = inspect_malformed_phone("+973 97337755046")
        self.assertEqual(rep["status"], "duplicated_prefix")
        self.assertEqual(rep["suggested_e164"], "+97337755046")
        self.assertEqual(rep["country_iso"], "BH")

        ok_rep = inspect_malformed_phone("+97337755046")
        self.assertEqual(ok_rep["status"], "canonical")

        bad_rep = inspect_malformed_phone("+973 123")
        self.assertEqual(bad_rep["status"], "invalid_unrecoverable")
        self.assertIsNone(bad_rep["suggested_e164"])

    def test_django_forms_enforce_gcc_validation_and_e164_normalisation(self):
        signup_ok = CustomerSignupForm(
            {
                "full_name": "Mariam Ali",
                "email": "mariam@example.com",
                "country_code": "BH",
                "mobile": "3775 5046",
                "password": "StrongPassword123!",
                "confirm_password": "StrongPassword123!",
            }
        )
        self.assertTrue(signup_ok.is_valid(), signup_ok.errors)
        self.assertEqual(signup_ok.cleaned_data["phone_e164"], "+97337755046")

        signup_dup = CustomerSignupForm(
            {
                "full_name": "Mariam Ali",
                "email": "mariam@example.com",
                "country_code": "BH",
                "mobile": "+973 97337755046",
                "password": "StrongPassword123!",
                "confirm_password": "StrongPassword123!",
            }
        )
        self.assertFalse(signup_dup.is_valid())
        self.assertIn("mobile", signup_dup.errors)

        chk_ok = CheckoutForm(
            {
                "full_name": "Noora Al Saud",
                "phone_country": "SA",
                "phone": "0501234567",
                "address": "Olaya District, Riyadh",
            }
        )
        self.assertTrue(chk_ok.is_valid(), chk_ok.errors)
        self.assertEqual(chk_ok.cleaned_data["phone"], "+966501234567")

        profile_bad = CustomerProfileForm(
            {
                "name": "Fatima",
                "email": "fatima@example.com",
                "phone_country": "BH",
                "phone": "17004500",  # Bahrain landline rejected
            }
        )
        self.assertFalse(profile_bad.is_valid())
        self.assertIn("phone", profile_bad.errors)

        addr_ok = CustomerAddressForm(
            {
                "label": "Home",
                "recipient": "Hessa",
                "phone_country": "AE",
                "phone": "+971501234567",
                "area": "Dubai",
                "street": "Jumeirah Road",
            }
        )
        self.assertTrue(addr_ok.is_valid(), addr_ok.errors)
        self.assertEqual(addr_ok.cleaned_data["phone"], "+971501234567")

        admin_edit = AdminCustomerEditForm(
            {
                "full_name": "Fati",
                "email": "fati@example.com",
                "phone_country": "BH",
                "phone": "37755046",
                "delivery_location": "Riffa, Bahrain",
            }
        )
        self.assertTrue(admin_edit.is_valid(), admin_edit.errors)
        self.assertEqual(admin_edit.cleaned_data["phone"], "+97337755046")
