"""
Idempotent Seed Script for `abaya_store` MongoDB Database (Zero SQLite).

Populates (without overwriting existing records, inventory quantities, or admin accounts):
  1. Canonical MongoDB indexes across all collections
  2. All 7 LUNA Collections (Ready-to-Wear, Winter, University, Wedding, Eid, Ramadan, Summer)
  3. All 4 Garment Categories
  4. All 30 Luxury One-Word LUNA Abayas with verified Front/Side/Back imagery & initial stock
  5. Sample Customer in `customers` (inserted only if not already present)
  6. Sample Order in `orders` using canonical `customer_snapshot` & `name_en` (inserted once)

Note: Administrator accounts in `admin_users` are managed separately via
`python manage.py create_luna_admin` and are NEVER created, reset, or modified here.

Run from `/django_project`:
    python scripts/seed_abaya_store.py
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from bson import ObjectId

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.contrib.auth.hashers import make_password  # noqa: E402

from apps.core.mongo import ensure_indexes, get_db  # noqa: E402

COLOUR_META = {
    "Black": {"code": "black", "label": {"en": "Black"}, "hex": "#1E1D1C"},
    "White": {"code": "white", "label": {"en": "White"}, "hex": "#F3EFEA"},
    "Beige": {"code": "beige", "label": {"en": "Beige"}, "hex": "#DCCAB4"},
    "Brown": {"code": "brown", "label": {"en": "Brown"}, "hex": "#593D2F"},
    "Grey": {"code": "grey", "label": {"en": "Grey"}, "hex": "#84858A"},
    "Pink": {"code": "pink", "label": {"en": "Pink"}, "hex": "#C695A1"},
    "Purple": {"code": "purple", "label": {"en": "Purple"}, "hex": "#502636"},
    "Burgundy": {"code": "burgundy", "label": {"en": "Burgundy"}, "hex": "#651D37"},
    "Blue": {"code": "blue", "label": {"en": "Blue"}, "hex": "#273B59"},
    "Green": {"code": "green", "label": {"en": "Green"}, "hex": "#364B3A"},
}


def _three_views(asset_key: str, primary_colour: str) -> tuple[list[str], dict[str, str]]:
    c_slug = primary_colour.lower()
    front = f"/assets/rtw/products/{asset_key}_{c_slug}_front.jpg"
    side = f"/assets/rtw/products/{asset_key}_{c_slug}_side.jpg"
    back = f"/assets/rtw/products/{asset_key}_{c_slug}_back.jpg"
    return [front, side, back], {"front": front, "side": side, "back": back}


def seed() -> None:
    db = get_db()
    now = datetime.now(timezone.utc)

    print("1. Creating canonical MongoDB indexes on `abaya_store`...")
    ensure_indexes(db)

    print("2. Seeding collections & categories (non-destructive on existing records)...")
    collections_data = [
        {
            "slug": "ready-to-wear",
            "name": {"en": "Ready-to-Wear"},
            "description": {"en": "Signature everyday silhouettes ready for immediate dispatch."},
            "display_order": 1,
            "is_active": True,
            "cover_image": "/assets/rtw/products/noor-abaya_black_front.jpg",
        },
        {
            "slug": "winter",
            "name": {"en": "Winter Collection"},
            "description": {"en": "Sumptuous silk velvet, brushed wool blends, and structured crepe for cooler evenings."},
            "display_order": 2,
            "is_active": True,
            "cover_image": "/assets/rtw/products/alya-navy-winter_blue_front.jpg",
        },
        {
            "slug": "university",
            "name": {"en": "University Collection"},
            "description": {"en": "Crease-resistant tailored blazer and practical daily abayas."},
            "display_order": 3,
            "is_active": True,
            "cover_image": "/assets/rtw/products/fay-blazer-uni_grey_front.jpg",
        },
        {
            "slug": "wedding",
            "name": {"en": "Wedding Collection"},
            "description": {"en": "Ceremonial silk-satin, French Dentelle lace, and hand-sewn pearl couture."},
            "display_order": 4,
            "is_active": True,
            "cover_image": "/assets/rtw/products/jawhara-wedding_purple_front.jpg",
        },
        {
            "slug": "eid",
            "name": {"en": "Eid Collection"},
            "description": {"en": "Festive bisht and A-line statement abayas for celebratory mornings."},
            "display_order": 5,
            "is_active": True,
            "cover_image": "/assets/rtw/products/lama-eid_beige_front.jpg",
        },
        {
            "slug": "ramadan",
            "name": {"en": "Ramadan Collection"},
            "description": {"en": "Fluid heritage drapes and Ghabga silhouettes in bronze, plum, and black."},
            "display_order": 6,
            "is_active": True,
            "cover_image": "/assets/rtw/products/latifa-ramadan_brown_front.jpg",
        },
        {
            "slug": "summer",
            "name": {"en": "Summer Collection"},
            "description": {"en": "Breathable natural linen and lightweight Korean nida (currently seasonal-paused)."},
            "display_order": 7,
            "is_active": False,
            "cover_image": "/assets/rtw/products/sara-abaya_beige_front.jpg",
        },
    ]

    col_ids: dict[str, ObjectId] = {}
    for col in collections_data:
        db.collections.update_one(
            {"slug": col["slug"]},
            {"$setOnInsert": {**col, "created_at": now, "updated_at": now}},
            upsert=True,
        )
        col_ids[col["slug"]] = db.collections.find_one({"slug": col["slug"]})["_id"]

    categories_data = [
        {"slug": "everyday", "name": {"en": "Everyday Abayas"}, "is_active": True},
        {"slug": "occasionwear", "name": {"en": "Occasionwear"}, "is_active": True},
        {"slug": "outerwear", "name": {"en": "Winter Outerwear"}, "is_active": True},
        {"slug": "bisht", "name": {"en": "Bisht & Draped"}, "is_active": True},
    ]
    cat_ids: dict[str, ObjectId] = {}
    for cat in categories_data:
        db.categories.update_one(
            {"slug": cat["slug"]},
            {"$setOnInsert": {**cat, "created_at": now, "updated_at": now}},
            upsert=True,
        )
        cat_ids[cat["slug"]] = db.categories.find_one({"slug": cat["slug"]})["_id"]

    print("3. Seeding all 30 luxury one-word LUNA Abayas (preserving existing stock & admin edits)...")
    # Tuple format: (slug, asset_key, name_en, collection_slug, cat_slug, style, sleeve, material, price, stock, colours, badge, best_seller, new_arr, desc)
    catalog_seed = [
        # Ready-to-Wear
        ("noir", "noor-abaya", "Noir", "ready-to-wear", "everyday", "Open Abaya", "Cuffed Sleeves", "Nida", 34.0, 18, ["Black", "Grey", "Brown"], "Best Seller", True, False, "Deep black-charcoal Korean nida abaya with tailored folded cuffs and fluid vertical drape."),
        ("dune", "sara-abaya", "Dune", "ready-to-wear", "everyday", "Straight Cut", "Cuffed Sleeves", "Crepe", 38.0, 14, ["Beige", "White", "Brown"], "Best Seller", True, False, "Soft sand Japanese crepe abaya featuring a clean shirt collar and matching shayla."),
        ("atelier", "lina-abaya", "Atelier", "ready-to-wear", "everyday", "Flared Abaya", "Regular Sleeves", "Crepe", 32.0, 11, ["Grey", "Beige", "Black"], "-15%", False, False, "Minimalist flared crepe silhouette with tonal piped seams for daily movement."),
        ("plisse", "haya-abaya", "Plissé", "ready-to-wear", "everyday", "Closed Abaya", "Bell Sleeves", "Crepe", 36.0, 4, ["Brown", "Black", "Burgundy"], "New", False, True, "Espresso matte crepe abaya elevated with architectural micro-pleated sleeves."),
        ("cascade", "rawan-abaya", "Cascade", "ready-to-wear", "bisht", "Kimono", "Wide Sleeves", "Crepe", 45.0, 9, ["Black", "Beige"], "New", False, True, "Sculptural asymmetrical waterfall cape-wrap kimono abaya in fluid Japanese crepe."),
        # Winter
        ("velour", "alya-navy-winter", "Velour", "winter", "outerwear", "Flared Abaya", "Regular Sleeves", "Velvet", 56.0, 10, ["Blue", "Purple"], "Velvet Edition", True, False, "Full sumptuous silk velvet winter evening abaya with structured mandarin collar."),
        ("bordeaux", "misk-abaya", "Bordeaux", "winter", "outerwear", "Kimono", "Wide Sleeves", "Velvet", 46.0, 3, ["Burgundy", "Black"], "-15%", False, False, "Rich burgundy-wine winter nida kimono abaya framed with plush velvet shawl lapels."),
        ("cashmere", "sahar-abaya", "Cashmere", "winter", "outerwear", "Open Abaya", "Regular Sleeves", "Wool Blend", 48.0, 12, ["Brown", "Grey"], "Best Seller", True, False, "Structured brushed wool-blend winter coat abaya with wide sculpted peak lapels."),
        ("sable", "tala-abaya", "Sable", "winter", "outerwear", "Flared Abaya", "Regular Sleeves", "Velvet", 52.0, 7, ["Purple", "Burgundy"], "Velvet & Lace", False, True, "Sumptuous deep plum silk velvet winter abaya finished with French Dentelle lace."),
        ("solstice", "joud-abaya", "Solstice", "winter", "outerwear", "Closed Abaya", "Cuffed Sleeves", "Crepe", 41.0, 15, ["Brown", "Black", "Blue"], "", False, False, "Warm espresso structured heavy crepe abaya with crisp turnback cuffs."),
        # University
        ("monolith", "fay-blazer-uni", "Monolith", "university", "everyday", "Straight Cut", "Regular Sleeves", "Crepe", 42.0, 16, ["Grey", "Brown"], "New", False, True, "Architectural long tailored blazer abaya with satin-piped peak lapels."),
        ("elan", "reem-uni", "Élan", "university", "everyday", "Straight Cut", "Regular Sleeves", "Crepe", 36.0, 20, ["Black"], "Best Seller", True, False, "Smart single-breasted notch-lapel campus blazer abaya in crease-resistant crepe."),
        ("travertine", "lama-uni", "Travertine", "university", "everyday", "Straight Cut", "Regular Sleeves", "Crepe", 38.0, 12, ["Beige", "Green", "Blue"], "Tailored", False, True, "Polished wrap-front tailored blazer abaya designed for campus and studio days."),
        ("cinder", "dima-abaya", "Cinder", "university", "everyday", "Closed Abaya", "Cuffed Sleeves", "Crepe", 31.0, 19, ["Grey", "Beige", "Black"], "Best Seller", True, False, "Crease-resistant taupe everyday crepe abaya with triple-buttoned cuffs and pockets."),
        ("silhouette", "dana-uni", "Silhouette", "university", "everyday", "Flared Abaya", "Regular Sleeves", "Crepe", 33.0, 5, ["Grey", "Black", "Pink"], "", False, False, "Breathable matte crepe A-line abaya with durable concealed snap closures."),
        # Wedding
        ("nacre", "mira-wedding", "Nacre", "wedding", "occasionwear", "Closed Abaya", "Regular Sleeves", "Chiffon", 68.0, 6, ["Beige", "Purple"], "Bridal", False, True, "Luminous chiffon-crepe occasion A-line abaya finished with hand-sewn pearl cuffs."),
        ("dentelle", "jawhara-wedding", "Dentelle", "wedding", "occasionwear", "Open Abaya", "Regular Sleeves", "Crepe", 74.0, 4, ["Purple", "Blue"], "Couture", False, True, "Structured ceremonial blazer abaya adorned with white French Dentelle floral lace."),
        ("amethyst", "zainab-plum-evening", "Amethyst", "wedding", "bisht", "Butterfly", "Wide Sleeves", "Satin", 62.0, 8, ["Purple", "Black"], "-14%", False, False, "Regal deep plum ceremonial bisht embellished with ornate crystal-pearl beadwork."),
        ("lumiere", "nada-wedding", "Lumière", "wedding", "occasionwear", "Flared Abaya", "Regular Sleeves", "Chiffon", 66.0, 9, ["Beige", "Black"], "", False, False, "Graceful floor-length A-line occasion abaya accented with hand-applied hemline pearls."),
        ("sovereign", "shamsa-wedding", "Sovereign", "wedding", "bisht", "Butterfly", "Wide Sleeves", "Satin", 72.0, 2, ["Blue", "Black"], "New", False, True, "Flowing ceremonial jacquard bisht framed with scalloped white French Dentelle lace."),
        # Eid
        ("champagne", "lama-eid", "Champagne", "eid", "bisht", "Butterfly", "Wide Sleeves", "Chiffon", 58.0, 11, ["Beige", "Brown"], "Best Seller", True, False, "Flowing champagne chiffon Eid bisht elevated with scattered hand-beaded pearl cuffs."),
        ("obsidian", "gala-eid", "Obsidian", "eid", "bisht", "Butterfly", "Wide Sleeves", "Chiffon", 64.0, 7, ["Beige", "Green"], "New", False, True, "Contemporary Eid bisht featuring ornate black French Dentelle floral lace down the front."),
        ("verdant", "marwa-eid", "Verdant", "eid", "occasionwear", "Flared Abaya", "Regular Sleeves", "Satin", 54.0, 10, ["Green", "Blue"], "", False, False, "Festive botanical-weave jacquard A-line abaya with shimmering crystal-filigree cuffs."),
        ("porcelain", "nourah-eid", "Porcelain", "eid", "occasionwear", "Straight Cut", "Regular Sleeves", "Crepe", 59.0, 8, ["Black", "Brown"], "New", False, True, "Celebratory tailored blazer abaya contrasted with crisp scalloped white Dentelle lace."),
        ("chiaroscuro", "farah-eid", "Chiaroscuro", "eid", "occasionwear", "Flared Abaya", "Cuffed Sleeves", "Chiffon", 56.0, 9, ["Beige", "Brown"], "", False, False, "Warm sand chiffon A-line Eid abaya accented with dramatic black French Dentelle lace."),
        # Ramadan
        ("oud", "latifa-ramadan", "Oud", "ramadan", "bisht", "Kimono", "Wide Sleeves", "Nida", 49.0, 13, ["Brown", "Purple"], "Best Seller", True, False, "Fluid bronze kimono-bisht abaya detailed with shimmering tonal filigree beadwork."),
        ("nocturne", "layali-ramadan", "Nocturne", "ramadan", "bisht", "Open Abaya", "Wide Sleeves", "Crepe", 55.0, 8, ["Black", "Green"], "Ramadan Edit", False, True, "Serene sweeping Ramadan bisht framed with continuous white French Dentelle lace."),
        ("majlis", "safa-ramadan", "Majlis", "ramadan", "occasionwear", "Straight Cut", "Regular Sleeves", "Crepe", 53.0, 10, ["Purple", "Black"], "", False, False, "Tailored evening blazer abaya styled for Ghabga gatherings with hand-sewn pearls."),
        ("arabesque", "dalal-ramadan", "Arabesque", "ramadan", "occasionwear", "Open Abaya", "Regular Sleeves", "Chiffon", 57.0, 6, ["Beige", "Green"], "New", False, True, "Architectural tailored evening blazer abaya accented with intricate black Dentelle lace."),
        ("filigree", "wafa-ramadan", "Filigree", "ramadan", "occasionwear", "Closed Abaya", "Regular Sleeves", "Crepe", 51.0, 0, ["Purple", "Brown"], "", False, False, "Refined Ramadan occasion crepe abaya featuring hand-finished tonal filigree detailing."),
    ]

    inserted_products = 0
    for (
        slug,
        asset_key,
        name_en,
        col_slug,
        cat_slug,
        style,
        sleeve,
        material,
        price,
        stock,
        colours,
        badge,
        best_seller,
        new_arr,
        desc,
    ) in catalog_seed:
        images, views = _three_views(asset_key, colours[0])
        col_label = col_slug.replace("-", " ").title() if col_slug != "ready-to-wear" else "Ready-to-Wear"
        seed_sizes = ["50", "52", "54", "56", "58", "60"]
        seed_colours = [COLOUR_META[c] for c in colours if c in COLOUR_META]
        per_variant_qty = max(10, int(stock or 10))
        variant_rows = [
            {
                "colour": c_obj["label"]["en"],
                "size": sz,
                "stock_quantity": per_variant_qty,
                "stock_unverified": False,
                "low_stock_threshold": 5,
            }
            for c_obj in seed_colours
            for sz in seed_sizes
        ]
        total_variant_stock = sum(v["stock_quantity"] for v in variant_rows)
        prod_doc = {
            "slug": slug,
            "name": {"en": name_en, "ar": name_en},
            "description": {"en": desc, "ar": desc},
            "collection_id": col_ids[col_slug],
            "category_id": cat_ids[cat_slug],
            "category_labels": [col_label],
            "price_bhd": price,
            "stock_quantity": total_variant_stock,
            "stock_needs_review": False,
            "variant_stock": variant_rows,
            "low_stock_threshold": 5,
            "is_published": True,
            "is_available": total_variant_stock > 0,
            "is_archived": False,
            "is_best_seller": best_seller,
            "is_new_arrival": new_arr,
            "is_customisable": False,
            "style": style,
            "sleeve_type": sleeve,
            "material": material,
            "badge": badge,
            "fabric_summary": {"en": f"{material} · {style}", "ar": f"{material} · {style}"},
            "available_sizes": seed_sizes,
            "available_colours": seed_colours,
            "images": images,
            "views": views,
            "sales_count": 0,
            "created_at": now,
            "updated_at": now,
        }
        # Strictly `$setOnInsert` so rerunning NEVER overwrites modified inventory stock or admin edits
        res = db.products.update_one(
            {"slug": slug},
            {"$setOnInsert": prod_doc},
            upsert=True,
        )
        if res.upserted_id is not None:
            inserted_products += 1

    print(f"   -> {inserted_products} new product(s) inserted; existing inventory quantities preserved.")

    print("4. Seeding sample customer in `customers` (non-destructive on existing customer)...")
    sample_phone = "+973 3900 1122"
    sample_digits = "97339001122"
    sample_email = "noora.almansoor@example.bh"
    sample_customer_password = os.environ.get("LUNA_DEMO_CUSTOMER_PASSWORD", "LunaCustomer2026!")
    db.customers.update_one(
        {"$or": [{"phone_digits": sample_digits}, {"email": sample_email}]},
        {
            "$setOnInsert": {
                "email": sample_email,
                "full_name": "Noora Al-Mansoor",
                "phone": sample_phone,
                "phone_digits": sample_digits,
                "password_hash": make_password(sample_customer_password),
                "role": "customer",
                "is_active": True,
                "country": "Bahrain",
                "delivery_location": "Villa 18, Road 2411, Riffa, Bahrain",
                "currency": "BHD",
                "language": "en",
                "default_size": "54",
                "order_alerts": True,
                "collection_alerts": True,
                "addresses": [],
                "wallet_balance_bhd": 0.0,
                "saved_cards": [],
                "wallet_transactions": [],
                "created_at": now,
                "updated_at": now,
            }
        },
        upsert=True,
    )
    customer = db.customers.find_one({"$or": [{"phone_digits": sample_digits}, {"email": sample_email}]})

    print("5. Seeding sample canonical order in `orders` (idempotent, no stock mutation)...")
    noir = db.products.find_one({"slug": "noir"})
    if customer and noir and not db.orders.find_one({"order_number": "LUNA-20261124-DEMO01"}):
        snapshot = {
            "full_name": customer["full_name"],
            "phone": customer["phone"],
            "address": customer["delivery_location"],
        }
        db.orders.insert_one(
            {
                "order_number": "LUNA-20261124-DEMO01",
                "customer_id": customer["_id"],
                "customer_snapshot": snapshot,
                "customer_info": snapshot,
                "items": [
                    {
                        "product_id": noir["_id"],
                        "product_slug": noir["slug"],
                        "name_en": noir["name"]["en"],
                        "product_name": noir["name"],
                        "image": noir["images"][0],
                        "colour": "Black",
                        "fabric": "Nida",
                        "cut": "Open Abaya",
                        "sleeves": "Cuffed Sleeves",
                        "size": "54",
                        "quantity": 1,
                        "is_customised": False,
                        "is_bespoke": False,
                        "base_price_bhd": 34.000,
                        "customisation_charge_bhd": 3.000,
                        "unit_price_bhd": 37.000,
                        "line_total_bhd": 37.000,
                        "customisation_specs": {
                            "size": "54",
                            "colour": "Black",
                            "fabric": "Nida",
                            "include_shila": True,
                            "shila_size": "2.0m",
                            "buttons": "Full Buttons",
                            "mode": "Ready-to-Wear",
                        },
                    }
                ],
                "item_count": 1,
                "subtotal_bhd": 37.000,
                "delivery_method": "delivery",
                "delivery_charge_bhd": 2.500,
                "total_bhd": 39.500,
                "payment_method": "benefitpay",
                "payment_status": "Confirmed (Demo)",
                "status": "Processing",
                # Seeded demo order does NOT deduct live warehouse inventory
                "stock_deducted": False,
                "stock_restored": False,
                "status_history": [
                    {"status": "Pending", "updated_at": now, "actor": "System", "note": "Seeded demonstration order received by LUNA Atelier."},
                    {"status": "Confirmed", "updated_at": now, "actor": "LUNA Atelier", "note": "Confirmed by atelier."},
                    {"status": "Processing", "updated_at": now, "actor": "LUNA Atelier", "note": "Quality inspection & steam pressing."},
                ],
                "internal_notes": [
                    {"text": "VIP Bahrain delivery — confirm evening drop-off window.", "author": "LUNA Atelier", "created_at": now}
                ],
                "created_at": now,
                "updated_at": now,
            }
        )

    print("Seed completed successfully for MongoDB database `abaya_store`.")
    print("Existing administrator accounts in `admin_users` were preserved untouched.")


if __name__ == "__main__":
    seed()
