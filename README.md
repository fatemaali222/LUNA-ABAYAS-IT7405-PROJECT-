# LUNA ABAYAS — Luxury Abaya E-Commerce Platform (Django + MongoDB)

**LUNA ABAYAS** is a full-stack web application built for **IT7405 — Web Development with Non-Relational Databases (Bahrain Polytechnic)** using **Python 3.11/3.12, Django 5.2 LTS, `django-mongodb-backend`, PyMongo, HTML5, CSS3, Bootstrap 5, and lightweight vanilla JavaScript**, backed exclusively by **MongoDB (`abaya_store`)**.

> **Zero-SQLite Pure MongoDB Architecture:** SQLite is completely absent from `django_project/config/settings.py`. Django's built-in framework collections (`django_session`, `auth_user`, `django_content_type`, `django_admin_log`) run on MongoDB via `django-mongodb-backend` (using `ObjectIdAutoField` and the custom `mongo_migrations/` packages), while all LUNA ABAYAS domain collections are accessed through a server-authoritative PyMongo Repository / Document-Mapping Layer in `abaya_store`.

---

## 1. Core Features

- **Customer Storefront (Django MVT + Bootstrap 5):** Luxury editorial homepage carousel, dynamic Featured Collections spotlight, curated collections, multi-group shop filtering, live search and sorting, 3-angle product detail view (Front / Side / Back) with colour-specific image galleries, Gulf sizing, optional Shila add-on (`+3.000 BHD`) with live colour and metre availability validation, shopping cart, wishlist, and customer account dashboard.
- **Customer Authentication & OTP Verification:** Mandatory sign-in or registration before checkout, preserving guest cart and wishlist seamlessly, with GCC phone validation and OTP verification (`12345`).
- **Atelier Admin Portal (`/atelier-admin/`):** Role-based server-side administration (`super_admin`, `atelier_admin`, `staff`) covering Operations Overview, Inventory & Stock Management (Finished Abayas with colour × Gulf-size variant stock, Colour-Specific Images management, Shila Inventory by colour in metres, Stock Purchases & Movements ledger), Collections (including Featured toggles), Categories, Shop Filters, Orders (synchronised workflow and tracking timeline), and Customers.
- **Pure MongoDB Persistence (`abaya_store`):** Canonical MongoDB collections with compound and partial unique indexes, atomic `find_one_and_update` stock deductions/restorations, and zero SQLite files.

---

## 2. Canonical MongoDB Schema (`abaya_store`)

1. **`collections`**: `{ _id, slug, name: {en}, description: {en}, display_order, cover_image, banner_image, is_featured, is_active, created_at, updated_at }`
2. **`categories`**: `{ _id, slug, name: {en}, description: {en}, is_active }`
3. **`products`**: `{ _id, slug, sku, name: {en}, description: {en}, collection_id (ObjectId ref), category_id (ObjectId ref), price_bhd, stock_quantity, low_stock_threshold, variant_stock: [...], is_available, is_published, is_archived, style, sleeve_type, material, badge, available_sizes, available_colours, images, views: {front, side, back}, colour_views: { <colour_key>: {front, side, back} }, sales_count, created_at, updated_at }`
4. **`customers`**: `{ _id, full_name, email, phone, phone_digits, password_hash, role: "customer", country, delivery_location, currency, language, default_size, addresses, saved_cards (masked), wallet_transactions, created_at, updated_at }`
5. **`admin_users`**: `{ _id, username, email, full_name, password_hash (PBKDF2), role ("super_admin" | "atelier_admin" | "staff"), is_active, last_login_at, created_at, updated_at }`
6. **`carts`**: `{ _id, customer_id (ObjectId | null), session_key, items: [...], wishlist_slugs: [...], updated_at }` *(referenced by `customer_id` for signed-in customers and `session_key` with `customer_id: null` for guests; `CartRepository` targets one active cart per logged-in customer via `update_one(..., upsert=True)`, **not** a database-enforced 1:1 relationship because `idx_carts_customer_id` is a non-unique sparse index)*
7. **`orders`**: `{ _id, order_number, customer_id, customer_snapshot: {full_name, phone, address}, items: [... immutable snapshots including Shila add-on details ...], item_count, subtotal_bhd, delivery_charge_bhd, total_bhd, payment_method, status, stock_deducted, stock_restored, shila_deductions: [...], status_history: [...], internal_notes: [...], checkout_token, created_at, updated_at }`
8. **`inventory_materials`**: Independent Shila colour inventory tracked in metres (`category: "shila"`, 10 canonical colours with `canonical_identity` partial unique index, `stock_quantity`, `low_stock_threshold`, `unit: "metres"`).
9. **`material_purchases`**, **`material_stock_movements`**, **`inventory_logs`**: Immutable stock purchase receipts (`material_purchases`) and audit trails for Raw Materials / Shila (`material_stock_movements`) and Finished Abayas (`inventory_logs`).
10. **`shop_filter_groups`**: Configurable storefront sidebar filter groups and options.

---

## 3. Prerequisites

- **MongoDB Community Server 6.0 / 7.0 / 8.0** (or MongoDB Atlas)
- **Python 3.11 or 3.12**

> No Node.js, npm, or Vite server is required to run LUNA ABAYAS. Bootstrap 5.3.3 is loaded directly in the Django templates.

---

## 4. Local Installation & Startup Guide (macOS, Windows & Linux)

### Step 1: Start MongoDB and Verify Connectivity
- **macOS (Homebrew):**
  ```bash
  brew services start mongodb-community@8.0
  mongosh --eval "db.runCommand({ ping: 1 })"
  ```
- **Windows (PowerShell as Administrator):**
  ```powershell
  net start MongoDB
  mongosh --eval "db.runCommand({ ping: 1 })"
  ```
- **Linux (Ubuntu / Debian systemd):**
  ```bash
  sudo systemctl start mongod
  mongosh --eval "db.runCommand({ ping: 1 })"
  ```

### Step 2: Create & Activate the Python Virtual Environment
```bash
cd django_project
python3 -m venv .venv
```
- **macOS / Linux (bash / zsh / VSCodium terminal):**
  ```bash
  source .venv/bin/activate
  ```
- **Windows (PowerShell):**
  ```powershell
  .venv\Scripts\Activate.ps1
  ```
- **Windows (Command Prompt):**
  ```cmd
  .venv\Scripts\activate.bat
  ```

### Step 3: Install Python Dependencies
With `.venv` active inside `django_project/`:
```bash
pip install --upgrade pip
pip install -r requirements.txt
```

### Step 4: Configure Environment Variables (`.env`)
Copy the template file and review its settings (do **not** commit `.env` to Git):
```bash
# macOS / Linux
cp .env.example .env

# Windows (PowerShell)
Copy-Item .env.example .env
```
Configure the key values inside `django_project/.env`:
- `DJANGO_SECRET_KEY`: Strong unique secret key (required when `DJANGO_DEBUG=False`)
- `DJANGO_DEBUG`: `True` for local development
- `MONGODB_URI`: `mongodb://127.0.0.1:27017/` (or your MongoDB Atlas URI without a production DB path when running the isolated Task 2 lab)
- `MONGODB_DB_NAME`: `abaya_store`
- `BRAND_NAME`, `DEFAULT_CURRENCY`, `DELIVERY_FEE_BHD`, `FREE_DELIVERY_THRESHOLD_BHD`, `WHATSAPP_BUSINESS_NUMBER`

### Step 5: First-Time Blank Database Setup Only (Skip If `abaya_store` Already Has Data)
> **Protecting Existing MongoDB Data:** Never drop or reseed an already-populated `abaya_store` database. Run the commands below **only** when setting up a brand-new blank database:
```bash
# 1. Create MongoDB-compatible migrations/collections for Django contrib apps (uses mongo_migrations/)
python manage.py makemigrations admin auth contenttypes
python manage.py migrate

# 2. (Optional, idempotent via $setOnInsert) Seed initial collections, categories, and Ready-to-Wear abayas
python manage.py seed_luna_store

# 3. Create an Atelier Admin account (PBKDF2 hashed in admin_users)
python manage.py create_luna_admin --username admin --email admin@luna-abayas.bh --password YourSecurePassword

# 4. (Optional) Create a Django built-in superuser for /django-admin/
python manage.py createsuperuser
```

### Step 6: Verify Django & Start the Development Server
```bash
python manage.py check
python manage.py runserver 127.0.0.1:8000
```
Open **`http://127.0.0.1:8000/`** in your browser.

---

## 5. Key Application URLs

| Surface | URL |
|---|---|
| Customer Storefront Home | `http://127.0.0.1:8000/` |
| Shop / Category Catalogue & Filters | `http://127.0.0.1:8000/categories/` |
| Shopping Cart & Checkout | `http://127.0.0.1:8000/cart/` & `http://127.0.0.1:8000/checkout/` |
| Sign In / Register / OTP (`12345`) | `http://127.0.0.1:8000/account/login/`, `/account/signup/`, `/account/otp/` |
| Customer Account, Orders & Tracking | `http://127.0.0.1:8000/account/` |
| Atelier Admin Dashboard (RBAC) | `http://127.0.0.1:8000/atelier-admin/dashboard/` |
| Django Built-in Admin (MongoDB-backed) | `http://127.0.0.1:8000/django-admin/` |
| MongoDB Health Check API | `http://127.0.0.1:8000/api/health/` |
| Shila Live Availability API | `http://127.0.0.1:8000/api/shila/availability/` |

---

## 6. IT7405 Task 2 & Task 3 — MongoDB Integration & Isolated Lab Guide

This repository intentionally pairs **two complementary layers of MongoDB evidence** required by the official IT7405 brief:

1. **Task 3 — Real Website MongoDB Integration (`abaya_store`):** Every customer storefront action and Atelier Admin workflow executes genuine PyMongo CRUD operations through the repository layer (`apps/core/mongo.py`, `apps/core/repositories.py`, `apps/core/inventory_repository.py`). No artificial demo buttons or synthetic records are mixed into live application views.
2. **Task 2 — Isolated Standalone MongoDB Lab (`django_project/scripts/task2_mongodb_lab.py` -> `abaya_store_task2_lab`):** Demonstrates every specific Task 2 operator (`insert_one`, `insert_many`, `find`, `find_one`, projections, sorting, `$and`, `$or`, `$nin`, `$gt`, `$lt`, `$elemMatch`, `$exists`, `update_one` with `$inc`/`$set`/`$push`, `update_many`, `replace_one`, `delete_one`, `delete_many`), Python vs BSON storage data types (verified via MongoDB `$type`), embedding vs referencing & accurate cardinality (1:1 embedded subdocuments, non-enforced `customers -> carts` reference, and 1:N referenced/embedded relationships), relevant indexes, and two genuine unindexed-vs-indexed `explain("executionStats")` analyses with independent per-call winning-stage verification — completely isolated from production `abaya_store`.

### 6.1 Real Website MongoDB Operations (Task 3 Live Walkthrough & Code Locations)

| Live Website Workflow | Storefront / Admin URL | MongoDB Operation & Collection | Repository Code Location |
|---|---|---|---|
| Browse, filter & sort abayas by category and price | `/categories/` (and `/` & `/products/<slug>/`) | `db.products.find(...)` + `.sort(...)` (`idx_products_category_price`, `idx_products_collection_avail_price`) | `apps/core/repositories.py` -> `CatalogRepository.filter_catalogue()` (`/categories/`) & `CatalogRepository.query_products()` (`/` & `/products/<slug>/`) |
| Add a new abaya in Atelier Admin | `/atelier-admin/inventory/new/` | `db.products.insert_one(...)` with embedded `variant_stock`, `available_colours`, `views` | `apps/core/repositories.py` -> `CatalogRepository.create_product()` |
| Edit abaya details, variants & colour-specific images | `/atelier-admin/inventory/<slug>/edit/` | `db.products.update_one(..., {"$set": ...})` | `apps/core/repositories.py` -> `CatalogRepository.update_product()` |
| Adjust Ready-to-Wear variant stock & audit log | `/atelier-admin/inventory/` (POST `/atelier-admin/inventory/<slug>/stock/` & `/atelier-admin/inventory/<slug>/movement/`) | `db.products.update_one(...)` + `db.inventory_logs.insert_one(...)` | `apps/core/repositories.py` -> `CatalogRepository.update_product_stock()` & `apps/core/inventory_repository.py` -> `InventoryRepository.adjust_finished_abaya_stock()` |
| Register, sign in & look up customer accounts | `/account/signup/`, `/account/login/`, `/account/` | `db.customers.insert_one(...)`, `find_one(...)` using `idx_customers_phone_unique` & `idx_customers_email_unique` | `apps/core/repositories.py` -> `CustomerRepository.register_customer()`, `authenticate_customer()`, `find_by_phone()`, `find_by_email()`, `get_by_id()` |
| Persist cart, wishlist & merge guest cart on login | `/cart/`, `/cart/add/<slug>/` | `db.carts.find_one(...)`, `update_one(..., upsert=True)` using non-unique sparse `idx_carts_customer_id` & `idx_carts_session_key` | `apps/core/repositories.py` -> `CartRepository.get_cart_doc()`, `save_cart_items()`, `merge_guest_cart_into_customer()` |
| Checkout order placement with atomic stock deduction | `/cart/` -> `/checkout/` (POST `/cart/checkout/`) | `db.products.find_one_and_update(...)` (`$inc`) + `db.orders.insert_one(...)` with embedded `items` & `status_history` | `apps/core/repositories.py` -> `OrderRepository.create_order()` |
| View Customer Order History (newest-first) | `/account/` & `/account/orders/<order_number>/` | `db.orders.find({"customer_id": ...}).sort("created_at", -1)` using `idx_orders_customer_recent` | `apps/core/repositories.py` -> `OrderRepository.get_customer_orders()` |
| Update order workflow status in Atelier Admin | `/atelier-admin/orders/<order_number>/` | `db.orders.update_one(..., {"$set": ..., "$push": {"status_history": ...}})` | `apps/core/repositories.py` -> `OrderRepository.update_order_status()` |
| Connection pool & index definitions | App startup / `/api/health/` | Singleton `MongoClient`, `get_db()`, `ensure_indexes()` | `apps/core/mongo.py` |

### 6.2 Running the Isolated Task 2 MongoDB Lab Script

Run manually from inside `django_project/` with your `.venv` activated and local MongoDB running:

```bash
# Run all Task 2 CRUD, query operator, modelling, index & dual explain("executionStats") demos
python scripts/task2_mongodb_lab.py

# Optional: save the full genuine JSON output for screenshots and IT7405 report tables
python scripts/task2_mongodb_lab.py --output task2_lab_output.json
```

### 6.3 How Production Database Isolation Works

`django_project/scripts/task2_mongodb_lab.py` enforces strict multi-layer isolation so live LUNA ABAYAS data in `abaya_store` can **never** be modified or deleted:
- **Hard-Locked Lab Database:** Connects directly via PyMongo to `abaya_store_task2_lab` and never imports or calls `apps.core.mongo.get_db()`.
- **Fail-Safe Configuration Guards:** Raises `RuntimeError` immediately if `MONGODB_URI` is missing/invalid, if the URI path specifies `abaya_store` (or anything other than `abaya_store_task2_lab`), or if `TASK2_LAB_DB_NAME` is set to anything other than `abaya_store_task2_lab`.
- **Tagged Synthetic Records Only:** Every inserted document carries `lab_tag: "it7405-task2-isolated-lab"` and a unique `lab_run_id`.
- **Scoped Cleanup:** Cleanup in the `finally` block deletes **only** documents matching `{"lab_tag": "it7405-task2-isolated-lab"}` inside `abaya_store_task2_lab` — never performing unfiltered `{}` deletes and never dropping databases.

### 6.4 Task 2 Requirements Traceability & Exact Code Locations

| IT7405 Task 2 Requirement | Exact Code Location in `django_project/scripts/task2_mongodb_lab.py` | Corresponding Live App Module (`django_project/apps/core/`) |
|---|---|---|
| MongoDB connection & isolated DB check | `resolve_isolated_lab_config()`, `_connect_isolated_lab_db()`, Section `0` | `mongo.py` -> `get_mongo_client()`, `get_db()`, `ping_mongodb()` |
| CREATE (`insert_one`, `insert_many`) | `run_task2_lab()` Section `1` (`1_create_operations`) | `repositories.py` -> `CatalogRepository.create_product()`, `OrderRepository.create_order()`, `CustomerRepository.register_customer()` |
| READ (`find_one`, `find`, equality, projections, sort, `$and`, `$or`, `$nin`, `$gt`, `$lt`, `$elemMatch`, `$exists`) | `run_task2_lab()` Section `2` (`2_read_operations`) | `repositories.py` -> `CatalogRepository.filter_catalogue()`, `query_products()`, `OrderRepository.get_customer_orders()` |
| UPDATE (`update_one` `$inc`/`$set`/`$push`, `update_many`) & REPLACE (`replace_one`) | `run_task2_lab()` Section `3` (`3_update_and_replace`) | `repositories.py` -> `CatalogRepository.update_product()`, `OrderRepository.update_order_status()`; `inventory_repository.py` -> `adjust_finished_abaya_stock()` |
| BSON Data Types (Python vs BSON `$type`) & Modelling (Embedding vs Referencing, 1:1 & 1:N) | `run_task2_lab()` Section `4` (`4_bson_types_and_data_modelling`) | `mongo.py` & `repositories.py` document schemas across `products`, `orders`, `customers`, `carts`, `collections`, `categories` |
| Relevant MongoDB Indexes | `run_task2_lab()` Section `5` (`5_relevant_indexes`) | `mongo.py` -> `ensure_indexes()` |
| `explain("executionStats")` Analysis A (`products`) | `_run_explain_execution_stats()`, `_verify_explain_stage()`, `_validate_explain_comparison()`, Section `6A` | `repositories.py` -> `CatalogRepository.query_products()` & `filter_catalogue()`; index `idx_products_category_price` in `mongo.py` |
| `explain("executionStats")` Analysis B (`orders`) | `_run_explain_execution_stats()`, `_verify_explain_stage()`, `_validate_explain_comparison()`, Section `6B` | `repositories.py` -> `OrderRepository.get_customer_orders()`; index `idx_orders_customer_recent` in `mongo.py` |
| DELETE (`delete_one`, `delete_many`, tag-scoped cleanup) | `run_task2_lab()` Section `7` (`7_delete_operations`) & `_cleanup_tagged_lab_records()` | Isolated lab demonstration only (production orders & inventory logs are immutable) |

### 6.5 Python vs BSON Storage Data Types Used in LUNA ABAYAS

PyMongo automatically serializes Python objects into MongoDB's binary **BSON** storage types. Section 4 of `scripts/task2_mongodb_lab.py` inspects both the Python runtime types and MongoDB's actual server-side BSON storage types (via `$type`):

| BSON Storage Type | Python / PyMongo Type | Example Fields in LUNA ABAYAS | Why Used |
|---|---|---|---|
| **ObjectId** (`objectId`, 12 bytes) | `bson.objectid.ObjectId` | `_id`, `collection_id`, `category_id`, `customer_id`, `product_id` | Compact, globally unique primary keys and cross-collection references with an embedded creation timestamp. |
| **String** (`string`, UTF-8) | `str` | `slug`, `sku`, `order_number`, `status`, `phone_digits`, `name.en`, `available_sizes[]` | Stores URL slugs, English UTF-8 product titles and descriptions, SKUs, statuses, and normalized GCC phone digits. |
| **Double** (`double`, 64-bit IEEE 754) | `float` | `price_bhd`, `subtotal_bhd`, `delivery_charge_bhd`, `total_bhd`, Shila `stock_quantity` (metres) | Represents 3-decimal Bahraini Dinar (BHD) prices for range queries (`$gte`/`$lte`) and fractional Shila metre balances. |
| **Int32 / Int64** (`int` 32-bit / `long` 64-bit) | `int` (serialized as `int` for normal counts; `long` if outside ±2,147,483,647 or `bson.Int64`) | `stock_quantity` (units), `low_stock_threshold`, `variant_stock[].stock_quantity`, `order.items[].quantity`, `collections.display_order`, `sales_count` | Whole-number counts supporting atomic `$inc` stock updates and exact collection ordering. |
| **Boolean** (`bool`) | `bool` | `is_available`, `is_published`, `is_archived`, `is_featured`, `stock_deducted`, `include_shila` | Compact true/false flags for storefront visibility, featured toggles, Shila add-ons, and idempotent stock guards. |
| **Date** (`date`, 64-bit UTC ms since epoch) | `datetime.datetime` (UTC-aware) | `created_at`, `updated_at`, `status_history[].updated_at` | Enables chronological sorting and compound indexing (`idx_orders_customer_recent`) across timezones before converting to `Asia/Bahrain` for display. |
| **Embedded Document** (`object`) | `dict` | `name.{en}`, `views.{front,side,back}`, `colour_views.<colour>`, `orders.customer_snapshot` | Co-locates tightly coupled 1:1 sub-structures so one read returns structured labels, imagery, or immutable checkout details. |
| **Array** (`array`, scalars & embedded docs) | `list` (`list[str]`, `list[dict]`) | `available_sizes`, `tags`, `available_colours`, `variant_stock`, `order.items`, `status_history`, `customers.addresses` | Stores bounded multi-valued attributes and nested line items inside their aggregate root, queried atomically with `$elemMatch` and `$push`. |

### 6.6 Data Modelling: Embedding vs Referencing & Cart Relationship Accuracy

- **1:1 Embedded Subdocuments:** `products.views` (`{front, side, back}`), `products.name` (`{en}`), and `orders.customer_snapshot` (`{full_name, phone, address}`) are strictly 1:1 sub-structures co-located inside their parent document for single-read retrieval and historical immutability.
- **1:N Referenced Relationships:** `collections (1) -> products (N)` via `products.collection_id`, `categories (1) -> products (N)` via `products.category_id`, and `customers (1) -> orders (N)` via `orders.customer_id` (referenced so collections, categories, and customer documents never grow unboundedly as products and orders accumulate).
- **1:N Embedded Arrays:** `orders -> items` and `status_history` (preserves immutable price/variant/Shila snapshots at purchase time), `products -> variant_stock` and `available_colours` (read atomically on product pages), and `customers -> addresses` (bounded delivery address book).
- **`customers -> carts` (Referenced, NOT Database-Enforced 1:1):** In `apps/core/mongo.py`, `idx_carts_customer_id` is created with `sparse=True` and **without** `unique=True`. While `CartRepository.save_cart_items()` and `save_wishlist_slugs()` intend one active cart per logged-in customer via application-level `update_one({"customer_id": customer_id}, ..., upsert=True)` (and merge anonymous guest carts whose `customer_id` is `null` on login), MongoDB does **not** enforce uniqueness on `carts.customer_id`. Enforcing a strict database-level 1:1 constraint in production would first require auditing existing `abaya_store.carts` documents for duplicates before creating a partial unique index on `{"customer_id": {"$type": "objectId"}}`.

### 6.7 Two Genuine `explain("executionStats")` Analyses & How to Interpret Them

Inside isolated `abaya_store_task2_lab`, the script seeds 160 synthetic products (across 8 categories) and 160 synthetic orders (across 10 customers) and runs MongoDB's **natural query planner** twice per query — first with competing indexes on those fields dropped, then after creating the supporting compound index. Immediately after **each** explain call, `_verify_explain_stage()` inspects the actual `winningPlan` (and `executionStages` fallback for MongoDB 7/8 SBE plans) to verify `COLLSCAN` (no index) on the unindexed run and `IXSCAN` (exact expected index name) on the indexed run. Both actual results are printed before raising an error if either check fails — no statistics are ever fabricated or assumed.

1. **Analysis A (`products` — Storefront Category + Price Range + Ascending Sort):**
   - **Matched Live Query (`apps/core/repositories.py` -> `CatalogRepository.query_products()` & `filter_catalogue()`):**
     - Filter: `{"is_archived": {"$ne": True}, "is_published": {"$ne": False}, "category_id": <target_id>, "price_bhd": {"$gte": 35.0, "$lte": 55.0}}`
     - Sort: `{"price_bhd": 1}`
   - **Supporting Index (`apps/core/mongo.py`):** `idx_products_category_price` on `(category_id: 1, price_bhd: 1)`.
2. **Analysis B (`orders` — Customer Order History Newest-First):**
   - **Matched Live Query (`apps/core/repositories.py` -> `OrderRepository.get_customer_orders()`):**
     - Filter: `{"customer_id": <target_id>}`
     - Sort: `{"created_at": -1}`
   - **Supporting Index (`apps/core/mongo.py`):** `idx_orders_customer_recent` on `(customer_id: 1, created_at: -1)`.

**How to interpret the actual `executionStats` fields printed by the script:**
- `executionStage` & `pipelineStages`: Shows whether MongoDB scanned the entire collection (`COLLSCAN`) or traversed a B-tree index (`IXSCAN` + `FETCH`).
- `indexUsed`: `null` on an unindexed `COLLSCAN`; shows the exact index name (`idx_products_category_price` or `idx_orders_customer_recent`) when the planner uses the supporting compound index.
- `inMemorySortRequired`: `true` when MongoDB must add a blocking in-memory `SORT` stage; `false` when the compound index key order (`price_bhd: 1` or `created_at: -1`) already delivers documents in the requested sort order.
- `totalKeysExamined` & `totalDocsExamined` vs `nReturned`: On an unindexed `COLLSCAN`, `totalKeysExamined` is `0` and `totalDocsExamined` equals every document in the collection (e.g., all 160+ synthetic docs). With an effective compound index, `totalDocsExamined` drops sharply toward `nReturned` (6 for Analysis A; 16 for Analysis B), proving far less I/O work per query.
- `executionTimeMillis`: Actual server execution time in milliseconds reported by MongoDB (for small 160-document local datasets this is often `0`–`2` ms, so `executionStage`, `inMemorySortRequired`, and `totalDocsExamined` vs `nReturned` are the primary diagnostic indicators).

---

## 7. Verification, Tests & Management Commands

Run all commands from inside `django_project/` with `.venv` activated:

```bash
# 1. Django system configuration check
python manage.py check

# 2. Full automated test suite (runs against isolated `abaya_store_test` DB — never modifies `abaya_store`)
python manage.py test tests --verbosity=2

# 3. IT7405 Task 2 isolated MongoDB lab (targets `abaya_store_task2_lab` — never touches `abaya_store`)
python scripts/task2_mongodb_lab.py

# 4. Non-destructive inventory & catalogue integrity audit (manual admin tool)
python manage.py repair_inventory_integrity

# 5. Non-destructive Ready-to-Wear variant stock availability utility (preview first with --dry-run)
python manage.py set_rtw_stock_available --dry-run
```

---

## 8. Project Organisation

- `README.md` & `README.docx`: Authoritative setup, execution, and IT7405 Task 2/Task 3 guide (Markdown for GitHub, Word document for Moodle submission).
- `django_project/config/`: Django settings (`settings.py`), URL routing (`urls.py`), WSGI entry point, and `django-mongodb-backend` AppConfigs (`apps.py`).
- `django_project/mongo_migrations/`: MongoDB-compatible migration packages for Django's `admin`, `auth`, and `contenttypes` apps (required by `MIGRATION_MODULES`).
- `django_project/apps/core/`: MongoDB connection & index management (`mongo.py`), PyMongo repositories (`repositories.py`, `inventory_repository.py`, `shop_filters_repository.py`), currency/address/phone utilities, template tags, and Django management commands (`management/commands/`).
- `django_project/apps/catalog/`: Storefront homepage, collections, shop filtering, search, and product detail views/forms (including colour-specific image galleries).
- `django_project/apps/orders/`: Cart, checkout, customer authentication/OTP, wishlist, account, and order tracking views/forms.
- `django_project/apps/atelier_admin/`: Role-based Atelier Admin dashboard, inventory, colour-specific images, orders, collections, categories, shop filters, and customer management views/forms.
- `django_project/templates/` & `django_project/static/`: Django HTML templates (Bootstrap 5 + DTL), custom CSS (`abaya.css`), vanilla JS, and all product/collection imagery.
- `django_project/scripts/`: Isolated IT7405 Task 2 MongoDB lab (`task2_mongodb_lab.py`), initial database seeder (`seed_abaya_store.py`, imported by `seed_luna_store`), and optional read-only/opt-in maintenance utilities (`audit_and_fix_phones.py`, `verify_admin_account.py`).
- `django_project/tests/`: Isolated Django + MongoDB automated test suites.
