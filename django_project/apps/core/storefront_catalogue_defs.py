"""
Pure-data definitions of the existing LUNA ABAYAS storefront catalogue.

Used exclusively by `CatalogRepository.connect_existing_storefront_catalogue()` to
register existing storefront products in MongoDB `abaya_store.products` when the
collection is missing them — WITHOUT executing any seed script, overwriting any
existing MongoDB documents, or inventing stock quantities (`stock_quantity` is
always stored as `None` / Unverified for admin confirmation).
"""

from __future__ import annotations

COLOUR_META: dict[str, dict] = {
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

EXISTING_STOREFRONT_COLLECTIONS: list[dict] = [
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

EXISTING_STOREFRONT_CATEGORIES: list[dict] = [
    {"slug": "everyday", "name": {"en": "Everyday Abayas"}, "is_active": True},
    {"slug": "occasionwear", "name": {"en": "Occasionwear"}, "is_active": True},
    {"slug": "outerwear", "name": {"en": "Winter Outerwear"}, "is_active": True},
    {"slug": "bisht", "name": {"en": "Bisht & Draped"}, "is_active": True},
]

# Tuple format (NO invented stock!):
# (slug, asset_key, name_en, collection_slug, cat_slug, style, sleeve, material, price_bhd, colours, badge, best_seller, new_arr, desc)
_RAW_STOREFRONT_PRODUCTS = [
    # Ready-to-Wear
    ("noir", "noor-abaya", "Noir", "ready-to-wear", "everyday", "Open Abaya", "Cuffed Sleeves", "Nida", 34.0, ["Black", "Grey", "Brown"], "Best Seller", True, False, "Deep black-charcoal Korean nida abaya with tailored folded cuffs and fluid vertical drape."),
    ("dune", "sara-abaya", "Dune", "ready-to-wear", "everyday", "Straight Cut", "Cuffed Sleeves", "Crepe", 38.0, ["Beige", "White", "Brown"], "Best Seller", True, False, "Soft sand Japanese crepe abaya featuring a clean shirt collar and matching shayla."),
    ("atelier", "lina-abaya", "Atelier", "ready-to-wear", "everyday", "Flared Abaya", "Regular Sleeves", "Crepe", 32.0, ["Grey", "Beige", "Black"], "-15%", False, False, "Minimalist flared crepe silhouette with tonal piped seams for daily movement."),
    ("plisse", "haya-abaya", "Plissé", "ready-to-wear", "everyday", "Closed Abaya", "Bell Sleeves", "Crepe", 36.0, ["Brown", "Black", "Burgundy"], "New", False, True, "Espresso matte crepe abaya elevated with architectural micro-pleated sleeves."),
    ("cascade", "rawan-abaya", "Cascade", "ready-to-wear", "bisht", "Kimono", "Wide Sleeves", "Crepe", 45.0, ["Black", "Beige"], "New", False, True, "Sculptural asymmetrical waterfall cape-wrap kimono abaya in fluid Japanese crepe."),
    # Winter
    ("velour", "alya-navy-winter", "Velour", "winter", "outerwear", "Flared Abaya", "Regular Sleeves", "Velvet", 56.0, ["Blue", "Purple"], "Velvet Edition", True, False, "Full sumptuous silk velvet winter evening abaya with structured mandarin collar."),
    ("bordeaux", "misk-abaya", "Bordeaux", "winter", "outerwear", "Kimono", "Wide Sleeves", "Velvet", 46.0, ["Burgundy", "Black"], "-15%", False, False, "Rich burgundy-wine winter nida kimono abaya framed with plush velvet shawl lapels."),
    ("cashmere", "sahar-abaya", "Cashmere", "winter", "outerwear", "Open Abaya", "Regular Sleeves", "Wool Blend", 48.0, ["Brown", "Grey"], "Best Seller", True, False, "Structured brushed wool-blend winter coat abaya with wide sculpted peak lapels."),
    ("sable", "tala-abaya", "Sable", "winter", "outerwear", "Flared Abaya", "Regular Sleeves", "Velvet", 52.0, ["Purple", "Burgundy"], "Velvet & Lace", False, True, "Sumptuous deep plum silk velvet winter abaya finished with French Dentelle lace."),
    ("solstice", "joud-abaya", "Solstice", "winter", "outerwear", "Closed Abaya", "Cuffed Sleeves", "Crepe", 41.0, ["Brown", "Black", "Blue"], "", False, False, "Warm espresso structured heavy crepe abaya with crisp turnback cuffs."),
    # University
    ("monolith", "fay-blazer-uni", "Monolith", "university", "everyday", "Straight Cut", "Regular Sleeves", "Crepe", 42.0, ["Grey", "Brown"], "New", False, True, "Architectural long tailored blazer abaya with satin-piped peak lapels."),
    ("elan", "reem-uni", "Élan", "university", "everyday", "Straight Cut", "Regular Sleeves", "Crepe", 36.0, ["Black"], "Best Seller", True, False, "Smart single-breasted notch-lapel campus blazer abaya in crease-resistant crepe."),
    ("travertine", "lama-uni", "Travertine", "university", "everyday", "Straight Cut", "Regular Sleeves", "Crepe", 38.0, ["Beige", "Green", "Blue"], "Tailored", False, True, "Polished wrap-front tailored blazer abaya designed for campus and studio days."),
    ("cinder", "dima-abaya", "Cinder", "university", "everyday", "Closed Abaya", "Cuffed Sleeves", "Crepe", 31.0, ["Grey", "Beige", "Black"], "Best Seller", True, False, "Crease-resistant taupe everyday crepe abaya with triple-buttoned cuffs and pockets."),
    ("silhouette", "dana-uni", "Silhouette", "university", "everyday", "Flared Abaya", "Regular Sleeves", "Crepe", 33.0, ["Grey", "Black", "Pink"], "", False, False, "Breathable matte crepe A-line abaya with durable concealed snap closures."),
    # Wedding
    ("nacre", "mira-wedding", "Nacre", "wedding", "occasionwear", "Closed Abaya", "Regular Sleeves", "Chiffon", 68.0, ["Beige", "Purple"], "Bridal", False, True, "Luminous chiffon-crepe occasion A-line abaya finished with hand-sewn pearl cuffs."),
    ("dentelle", "jawhara-wedding", "Dentelle", "wedding", "occasionwear", "Open Abaya", "Regular Sleeves", "Crepe", 74.0, ["Purple", "Blue"], "Couture", False, True, "Structured ceremonial blazer abaya adorned with white French Dentelle floral lace."),
    ("amethyst", "zainab-plum-evening", "Amethyst", "wedding", "bisht", "Butterfly", "Wide Sleeves", "Satin", 62.0, ["Purple", "Black"], "-14%", False, False, "Regal deep plum ceremonial bisht embellished with ornate crystal-pearl beadwork."),
    ("lumiere", "nada-wedding", "Lumière", "wedding", "occasionwear", "Flared Abaya", "Regular Sleeves", "Chiffon", 66.0, ["Beige", "Black"], "", False, False, "Graceful floor-length A-line occasion abaya accented with hand-applied hemline pearls."),
    ("sovereign", "shamsa-wedding", "Sovereign", "wedding", "bisht", "Butterfly", "Wide Sleeves", "Satin", 72.0, ["Blue", "Black"], "New", False, True, "Flowing ceremonial jacquard bisht framed with scalloped white French Dentelle lace."),
    # Eid
    ("champagne", "lama-eid", "Champagne", "eid", "bisht", "Butterfly", "Wide Sleeves", "Chiffon", 58.0, ["Beige", "Brown"], "Best Seller", True, False, "Flowing champagne chiffon Eid bisht elevated with scattered hand-beaded pearl cuffs."),
    ("obsidian", "gala-eid", "Obsidian", "eid", "bisht", "Butterfly", "Wide Sleeves", "Chiffon", 64.0, ["Beige", "Green"], "New", False, True, "Contemporary Eid bisht featuring ornate black French Dentelle floral lace down the front."),
    ("verdant", "marwa-eid", "Verdant", "eid", "occasionwear", "Flared Abaya", "Regular Sleeves", "Satin", 54.0, ["Green", "Blue"], "", False, False, "Festive botanical-weave jacquard A-line abaya with shimmering crystal-filigree cuffs."),
    ("porcelain", "nourah-eid", "Porcelain", "eid", "occasionwear", "Straight Cut", "Regular Sleeves", "Crepe", 59.0, ["Black", "Brown"], "New", False, True, "Celebratory tailored blazer abaya contrasted with crisp scalloped white Dentelle lace."),
    ("chiaroscuro", "farah-eid", "Chiaroscuro", "eid", "occasionwear", "Flared Abaya", "Cuffed Sleeves", "Chiffon", 56.0, ["Beige", "Brown"], "", False, False, "Warm sand chiffon A-line Eid abaya accented with dramatic black French Dentelle lace."),
    # Ramadan
    ("oud", "latifa-ramadan", "Oud", "ramadan", "bisht", "Kimono", "Wide Sleeves", "Nida", 49.0, ["Brown", "Purple"], "Best Seller", True, False, "Fluid bronze kimono-bisht abaya detailed with shimmering tonal filigree beadwork."),
    ("nocturne", "layali-ramadan", "Nocturne", "ramadan", "bisht", "Open Abaya", "Wide Sleeves", "Crepe", 55.0, ["Black", "Green"], "Ramadan Edit", False, True, "Serene sweeping Ramadan bisht framed with continuous white French Dentelle lace."),
    ("majlis", "safa-ramadan", "Majlis", "ramadan", "occasionwear", "Straight Cut", "Regular Sleeves", "Crepe", 53.0, ["Purple", "Black"], "", False, False, "Tailored evening blazer abaya styled for Ghabga gatherings with hand-sewn pearls."),
    ("arabesque", "dalal-ramadan", "Arabesque", "ramadan", "occasionwear", "Open Abaya", "Regular Sleeves", "Chiffon", 57.0, ["Beige", "Green"], "New", False, True, "Architectural tailored evening blazer abaya accented with intricate black Dentelle lace."),
    ("filigree", "wafa-ramadan", "Filigree", "ramadan", "occasionwear", "Closed Abaya", "Regular Sleeves", "Crepe", 51.0, ["Purple", "Brown"], "", False, False, "Refined Ramadan occasion crepe abaya featuring hand-finished tonal filigree detailing."),
]


def _three_views(asset_key: str, primary_colour: str) -> tuple[list[str], dict[str, str]]:
    c_slug = primary_colour.lower()
    front = f"/assets/rtw/products/{asset_key}_{c_slug}_front.jpg"
    side = f"/assets/rtw/products/{asset_key}_{c_slug}_side.jpg"
    back = f"/assets/rtw/products/{asset_key}_{c_slug}_back.jpg"
    return [front, side, back], {"front": front, "side": side, "back": back}


def get_existing_storefront_products() -> list[dict]:
    """Return all 30 existing storefront abayas with exact metadata and NO invented stock."""
    out: list[dict] = []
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
        colours,
        badge,
        best_seller,
        new_arr,
        desc,
    ) in _RAW_STOREFRONT_PRODUCTS:
        images, views = _three_views(asset_key, colours[0])
        col_label = col_slug.replace("-", " ").title() if col_slug != "ready-to-wear" else "Ready-to-Wear"
        out.append(
            {
                "slug": slug,
                "name": {"en": name_en, "ar": name_en},
                "description": {"en": desc, "ar": desc},
                "collection_slug": col_slug,
                "category_slug": cat_slug,
                "category_labels": [col_label],
                "price_bhd": price,
                "is_best_seller": best_seller,
                "is_new_arrival": new_arr,
                "is_customisable": False,
                "style": style,
                "sleeve_type": sleeve,
                "material": material,
                "badge": badge,
                "fabric_summary": {"en": f"{material} · {style}", "ar": f"{material} · {style}"},
                "available_sizes": ["50", "52", "54", "56", "58", "60"],
                "available_colours": [COLOUR_META[c] for c in colours if c in COLOUR_META],
                "images": images,
                "views": views,
            }
        )
    return out
