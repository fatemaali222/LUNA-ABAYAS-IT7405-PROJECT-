"""
Multi-account security regression tests for LUNA ABAYAS Customer Saved Address Isolation.

Covers all mandatory isolation guarantees without touching or resetting any real MongoDB data:
1. Newly registered customer has no access to another customer's saved addresses
   (including same-browser session transition after logout, direct signup, or stale legacy `luna_addresses`).
2. Customer A can retrieve their own saved addresses.
3. Customer B cannot retrieve Customer A's saved addresses.
4. Customer B cannot delete Customer A's saved address (HTML form, JSON API, or repository layer).
5. Customer B cannot modify Customer A's saved address (HTML form, JSON API, or repository layer).
6. Newly created addresses are always stored against the server-authenticated customer ID
   (ignoring any forged client-supplied `customer_id`).
7. Pre-existing customer addresses (including legacy addresses without `address_id`) remain intact
   and strictly associated with their owning customer.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from django.test import Client, SimpleTestCase

from apps.core.repositories import CustomerRepository
from apps.orders.views import DEV_OTP_CODE
from tests.test_integrity_visibility_cart_repairs import _FakeDB


def _make_address_payload(
    *,
    label: str = "Home",
    recipient: str = "Fatema Alqallaf",
    phone_country: str = "BH",
    phone: str = "33001122",
    house_number: str = "179",
    road_number: str = "4603",
    block_number: str = "746",
    area: str = "Riffa",
    city: str = "Manama",
    country: str = "Bahrain",
) -> dict:
    return {
        "label": label,
        "recipient": recipient,
        "phone_country": phone_country,
        "phone": phone,
        "house_number": house_number,
        "road_number": road_number,
        "block_number": block_number,
        "area": area,
        "city": city,
        "country": country,
    }


class CustomerAddressIsolationSecurityTests(SimpleTestCase):
    """End-to-end multi-account address isolation & ownership verification suite."""

    def setUp(self) -> None:
        self.db = _FakeDB()
        self.db_patchers = [
            patch("apps.core.mongo.get_db", return_value=self.db),
            patch("apps.core.repositories.get_db", return_value=self.db),
        ]
        for p in self.db_patchers:
            p.start()
            self.addCleanup(p.stop)

        # Create Customer A (Fatema) with a saved residential address
        self.customer_a = CustomerRepository.register_customer(
            full_name="Fatema Alqallaf",
            email="fatema.alqallaf@example.com",
            phone_display="33112233",
            password="StrongPasswordA!2026",
            phone_country="BH",
        )
        self.customer_a_oid = self.customer_a["_id"]
        saved_a = CustomerRepository.upsert_saved_address(
            self.customer_a_oid,
            {
                "label": "Home",
                "recipient": "Fatema Alqallaf",
                "phone": "+97333112233",
                "phone_country": "BH",
                "house_number": "179",
                "road_number": "4603",
                "block_number": "746",
                "area": "Riffa",
                "city": "Manama",
                "country": "Bahrain",
            },
        )
        self.customer_a_addr_id = saved_a[0]["address_id"]

    def _login_client_as(self, client: Client, email: str, password: str) -> None:
        res_login = client.post(
            "/account/login/",
            {"identifier": email, "password": password},
        )
        self.assertEqual(res_login.status_code, 302)
        res_otp = client.post(
            "/account/otp/",
            {"otp_code": DEV_OTP_CODE},
        )
        self.assertEqual(res_otp.status_code, 302)

    def _register_and_verify_client(
        self,
        client: Client,
        *,
        full_name: str,
        email: str,
        phone: str,
        password: str,
    ) -> None:
        res_signup = client.post(
            "/account/signup/",
            {
                "name": full_name,
                "email": email,
                "phone_country": "BH",
                "phone": phone,
                "password": password,
                "confirm_password": password,
            },
        )
        self.assertEqual(res_signup.status_code, 302)
        res_otp = client.post(
            "/account/otp/",
            {"otp_code": DEV_OTP_CODE},
        )
        self.assertEqual(res_otp.status_code, 302)

    # ------------------------------------------------------------------
    # Test 1: Newly registered customer has NO access to another customer's saved addresses
    # ------------------------------------------------------------------
    def test_newly_registered_customer_on_same_browser_sees_no_other_customer_addresses(self):
        client = Client()

        # Customer A signs in, adds/views her saved address, then logs out via HTML logout_view
        self._login_client_as(client, "fatema.alqallaf@example.com", "StrongPasswordA!2026")
        resp_a = client.get("/account/?section=addresses")
        self.assertEqual(resp_a.status_code, 200)
        self.assertContains(resp_a, "Fatema Alqallaf")
        self.assertContains(resp_a, "House/Bldg 179")

        # Simulate a legacy pre-fix session cookie that still carried `luna_addresses`
        session = client.session
        session["luna_addresses"] = CustomerRepository.get_saved_addresses(self.customer_a_oid)
        session.save()

        # Customer A logs out
        logout_resp = client.post("/account/logout/")
        self.assertEqual(logout_resp.status_code, 302)
        self.assertNotIn("luna_addresses", client.session)

        # Customer B (Zahraa) registers a brand-new account on the SAME browser client
        self._register_and_verify_client(
            client,
            full_name="Zahraa",
            email="zahraa.ali.azhar@gmail.com",
            phone="39445566",
            password="StrongPasswordB!2026",
        )

        # Even if stale `luna_addresses` were injected before opening the page, it must NEVER be used
        session = client.session
        session["luna_addresses"] = CustomerRepository.get_saved_addresses(self.customer_a_oid)
        session.save()

        resp_b = client.get("/account/?section=addresses")
        self.assertEqual(resp_b.status_code, 200)
        self.assertEqual(resp_b.context["addresses"], [])
        self.assertNotContains(resp_b, "Fatema Alqallaf")
        self.assertNotContains(resp_b, "3311 2233")
        self.assertNotContains(resp_b, "House/Bldg 179")
        self.assertNotIn("luna_addresses", client.session)

        # Verify JSON APIs also return zero addresses for Customer B
        api_addr_resp = client.get("/api/account/addresses/")
        self.assertEqual(api_addr_resp.status_code, 200)
        self.assertEqual(api_addr_resp.json()["addresses"], [])

        api_me_resp = client.get("/api/auth/me/")
        self.assertEqual(api_me_resp.status_code, 200)
        self.assertEqual(api_me_resp.json()["user"]["addresses"], [])

    # ------------------------------------------------------------------
    # Test 2: Customer A can retrieve their own saved addresses
    # ------------------------------------------------------------------
    def test_customer_a_can_retrieve_own_saved_addresses(self):
        client_a = Client()
        self._login_client_as(client_a, "fatema.alqallaf@example.com", "StrongPasswordA!2026")

        page_resp = client_a.get("/account/?section=addresses")
        self.assertEqual(page_resp.status_code, 200)
        self.assertEqual(len(page_resp.context["addresses"]), 1)
        self.assertEqual(page_resp.context["addresses"][0]["recipient"], "Fatema Alqallaf")
        self.assertEqual(page_resp.context["addresses"][0]["address_id"], self.customer_a_addr_id)

        api_resp = client_a.get("/api/account/addresses/")
        self.assertEqual(api_resp.status_code, 200)
        data = api_resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["addresses"]), 1)
        self.assertEqual(data["addresses"][0]["recipient"], "Fatema Alqallaf")
        self.assertEqual(data["addresses"][0]["address_id"], self.customer_a_addr_id)

    # ------------------------------------------------------------------
    # Test 3: Customer B cannot retrieve Customer A's addresses
    # ------------------------------------------------------------------
    def test_customer_b_cannot_retrieve_customer_a_addresses(self):
        customer_b = CustomerRepository.register_customer(
            full_name="Zahraa",
            email="zahraa.isolated@example.com",
            phone_display="39556677",
            password="StrongPasswordB!2026",
            phone_country="BH",
        )
        client_b = Client()
        self._login_client_as(client_b, "zahraa.isolated@example.com", "StrongPasswordB!2026")

        # Attempt to pass Customer A's ID via query parameters
        page_resp = client_b.get(f"/account/?section=addresses&customer_id={self.customer_a_oid}")
        self.assertEqual(page_resp.status_code, 200)
        self.assertEqual(page_resp.context["addresses"], [])
        self.assertNotContains(page_resp, "Fatema Alqallaf")
        self.assertNotContains(page_resp, "House/Bldg 179")

        api_resp = client_b.get(f"/api/account/addresses/?customer_id={self.customer_a_oid}")
        self.assertEqual(api_resp.status_code, 200)
        self.assertEqual(api_resp.json()["addresses"], [])
        self.assertEqual(CustomerRepository.get_saved_addresses(customer_b["_id"]), [])

    # ------------------------------------------------------------------
    # Test 4: Customer B cannot delete Customer A's address
    # ------------------------------------------------------------------
    def test_customer_b_cannot_delete_customer_a_address(self):
        customer_b = CustomerRepository.register_customer(
            full_name="Zahraa",
            email="zahraa.delete.test@example.com",
            phone_display="39667788",
            password="StrongPasswordB!2026",
            phone_country="BH",
        )
        client_b = Client()
        self._login_client_as(client_b, "zahraa.delete.test@example.com", "StrongPasswordB!2026")

        # 1. Direct repository ownership check
        deleted, _ = CustomerRepository.delete_saved_address(
            customer_b["_id"], address_id=self.customer_a_addr_id
        )
        self.assertFalse(deleted)

        # 2. HTML form delete attempt targeting Customer A's address_id, index 0, and forged customer_id
        post_resp = client_b.post(
            "/account/?section=addresses",
            {
                "action": "delete_address",
                "address_id": self.customer_a_addr_id,
                "delete_index": "0",
                "customer_id": str(self.customer_a_oid),
            },
        )
        self.assertEqual(post_resp.status_code, 302)

        # 3. JSON API DELETE attempt targeting Customer A's address_id
        api_del_resp = client_b.delete(
            "/api/account/addresses/",
            data=json.dumps(
                {
                    "address_id": self.customer_a_addr_id,
                    "customer_id": str(self.customer_a_oid),
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(api_del_resp.status_code, 404)

        # Customer A's address MUST remain completely intact
        addrs_a = CustomerRepository.get_saved_addresses(self.customer_a_oid)
        self.assertEqual(len(addrs_a), 1)
        self.assertEqual(addrs_a[0]["address_id"], self.customer_a_addr_id)
        self.assertEqual(addrs_a[0]["recipient"], "Fatema Alqallaf")

    # ------------------------------------------------------------------
    # Test 5: Customer B cannot modify Customer A's address
    # ------------------------------------------------------------------
    def test_customer_b_cannot_modify_customer_a_address(self):
        customer_b = CustomerRepository.register_customer(
            full_name="Zahraa",
            email="zahraa.modify.test@example.com",
            phone_display="39778899",
            password="StrongPasswordB!2026",
            phone_country="BH",
        )
        client_b = Client()
        self._login_client_as(client_b, "zahraa.modify.test@example.com", "StrongPasswordB!2026")

        tampered = _make_address_payload(
            label="Hijacked",
            recipient="Attacker Name",
            phone="39990000",
            house_number="999",
            road_number="9999",
            block_number="999",
            area="Seef",
            city="Manama",
        )

        # 1. Repository layer rejects cross-account address_id update
        updated, _ = CustomerRepository.update_saved_address(
            customer_b["_id"], tampered, address_id=self.customer_a_addr_id
        )
        self.assertFalse(updated)

        # 2. HTML form save_address with Customer A's address_id and forged customer_id
        post_resp = client_b.post(
            "/account/?section=addresses",
            {
                "action": "save_address",
                "address_id": self.customer_a_addr_id,
                "edit_index": "0",
                "customer_id": str(self.customer_a_oid),
                **tampered,
            },
        )
        self.assertEqual(post_resp.status_code, 302)

        # 3. JSON API PUT attempt targeting Customer A's address_id
        api_put_resp = client_b.put(
            "/api/account/addresses/",
            data=json.dumps(
                {
                    "address_id": self.customer_a_addr_id,
                    "customer_id": str(self.customer_a_oid),
                    "address": tampered,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(api_put_resp.status_code, 404)

        # Customer A's original address MUST remain completely unmodified
        addrs_a = CustomerRepository.get_saved_addresses(self.customer_a_oid)
        self.assertEqual(len(addrs_a), 1)
        self.assertEqual(addrs_a[0]["recipient"], "Fatema Alqallaf")
        self.assertEqual(addrs_a[0]["house_number"], "179")
        self.assertEqual(addrs_a[0]["area"], "Riffa")
        # Customer B still has 0 addresses (failed cross-account edit did not create one)
        self.assertEqual(CustomerRepository.get_saved_addresses(customer_b["_id"]), [])

    # ------------------------------------------------------------------
    # Test 6: Newly created addresses are stored against the authenticated customer only
    # ------------------------------------------------------------------
    def test_newly_created_addresses_stored_strictly_against_authenticated_customer(self):
        customer_b = CustomerRepository.register_customer(
            full_name="Zahraa",
            email="zahraa.create.test@example.com",
            phone_display="39889900",
            password="StrongPasswordB!2026",
            phone_country="BH",
        )
        client_b = Client()
        self._login_client_as(client_b, "zahraa.create.test@example.com", "StrongPasswordB!2026")

        zahraa_addr = _make_address_payload(
            label="Villa",
            recipient="Zahraa Ali",
            phone="39889900",
            house_number="42",
            road_number="1205",
            block_number="512",
            area="Saar",
            city="Northern",
        )

        # Submit with forged `customer_id` belonging to Customer A
        resp = client_b.post(
            "/account/?section=addresses",
            {
                "action": "save_address",
                "edit_index": "-1",
                "customer_id": str(self.customer_a_oid),
                **zahraa_addr,
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("luna_addresses", client_b.session)

        # Stored ONLY on Customer B with a distinct address_id
        addrs_b = CustomerRepository.get_saved_addresses(customer_b["_id"])
        self.assertEqual(len(addrs_b), 1)
        self.assertEqual(addrs_b[0]["recipient"], "Zahraa Ali")
        self.assertEqual(addrs_b[0]["area"], "Saar")
        self.assertTrue(addrs_b[0].get("address_id"))
        self.assertNotEqual(addrs_b[0]["address_id"], self.customer_a_addr_id)
        self.assertNotIn("customer_id", addrs_b[0])

        # Customer A's addresses remain strictly her own
        addrs_a = CustomerRepository.get_saved_addresses(self.customer_a_oid)
        self.assertEqual(len(addrs_a), 1)
        self.assertEqual(addrs_a[0]["recipient"], "Fatema Alqallaf")

    # ------------------------------------------------------------------
    # Test 7: Existing customer addresses (including legacy entries without address_id)
    # remain intact and properly scoped
    # ------------------------------------------------------------------
    def test_existing_legacy_customer_addresses_remain_intact_and_isolated(self):
        # Insert a legacy address without `address_id` directly on Customer A (simulating pre-fix data)
        legacy_addr = {
            "label": "Family Home",
            "recipient": "Fatema Legacy",
            "phone": "+97333112233",
            "phone_country": "BH",
            "house_number": "88",
            "road_number": "2210",
            "block_number": "322",
            "area": "Adliya",
            "city": "Manama",
            "country": "Bahrain",
            "formatted_address": "House/Bldg 88, Road 2210, Block 322, Adliya, Manama, Bahrain",
        }
        self.db.customers.update_one(
            {"_id": self.customer_a_oid},
            {"$set": {"addresses": [legacy_addr]}},
        )

        # Customer B registers and cannot see Customer A's legacy address
        customer_b = CustomerRepository.register_customer(
            full_name="Zahraa",
            email="zahraa.legacy.test@example.com",
            phone_display="39112244",
            password="StrongPasswordB!2026",
            phone_country="BH",
        )
        self.assertEqual(CustomerRepository.get_saved_addresses(customer_b["_id"]), [])

        # Customer A can still view and remove her own legacy address cleanly
        client_a = Client()
        self._login_client_as(client_a, "fatema.alqallaf@example.com", "StrongPasswordA!2026")
        resp_a = client_a.get("/account/?section=addresses")
        self.assertEqual(resp_a.status_code, 200)
        self.assertContains(resp_a, "Fatema Legacy")
        self.assertEqual(len(resp_a.context["addresses"]), 1)

        # Deleting by index works strictly for Customer A's own legacy address
        del_resp = client_a.post(
            "/account/?section=addresses",
            {"action": "delete_address", "address_id": "", "delete_index": "0"},
        )
        self.assertEqual(del_resp.status_code, 302)
        self.assertEqual(CustomerRepository.get_saved_addresses(self.customer_a_oid), [])
