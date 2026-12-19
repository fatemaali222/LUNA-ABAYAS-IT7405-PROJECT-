# LUNA ABAYAS

### Abaya E-Commerce and Atelier Management Website

## 1. Project Overview

LUNA ABAYAS is a full-stack abaya e-commerce website developed for IT7405 – Web Development with Non-Relational Databases at Bahrain Polytechnic.

The application provides an online storefront where customers can browse and purchase ready-to-wear abayas. It also includes an Atelier Admin portal for managing products, inventory, customers and orders.

The application uses Django and Python for the backend, HTML, CSS, Bootstrap and JavaScript for the frontend, and MongoDB as its database.

## 2. Main Features

### Customer Storefront

- Browse ready-to-wear abayas and seasonal collections.
- Search, filter and sort products.
- View product images from different angles and available colours.
- Select Gulf sizes and check stock availability.
- Choose optional matching Shila accessories.
- Add products to the shopping cart and wishlist.
- Register, log in and manage customer account details.
- Place orders with GCC delivery options.
- View order history and track order progress.

### Atelier Admin Portal

- Manage products and product images.
- Create and update collections and categories.
- Manage storefront filter groups.
- Adjust abaya stock by colour and size.
- Manage Shila fabric inventory by colour and metres.
- Record supplier purchases and stock movements.
- View and manage customer orders.
- Access customer information and administrative functions according to staff permissions.

## 3. Technologies Used

| Technology | Purpose |
|---|---|
| Python 3.11 / 3.12 | Backend programming |
| Django 5.2 | Web application framework |
| Django MongoDB Backend | Django database integration |
| PyMongo | MongoDB operations |
| MongoDB | Non-relational database |
| HTML5 and CSS3 | Website structure and styling |
| Bootstrap 5.3.3 | Responsive interface |
| JavaScript | Frontend interactions |

Node.js, npm and Vite are not required to run the application.

## 4. Prerequisites

Install the following before running the project:

- Python 3.11 or 3.12.
- MongoDB Community Server 8.0 or MongoDB Atlas.
- MongoDB Shell (`mongosh`).
- A code editor such as Visual Studio Code or VSCodium.

## 5. Installation and Setup

Choose the instructions for your operating system.

### 5.1 macOS – Intel Processor

**Step 1: Check your processor**

```text
uname -m
```

An Intel Mac returns `x86_64`.

**Step 2: Install Homebrew**

If Homebrew is not installed, follow:

https://brew.sh/

**Step 3: Install MongoDB**

```text
brew tap mongodb/brew
brew install mongodb-community@8.0
brew install mongosh
```

**Step 4: Start MongoDB**

```text
brew services start mongodb-community@8.0
```

Verify the connection:

```text
mongosh --eval "db.runCommand({ ping: 1 })"
```

**Step 5: Navigate to the project directory**

If the project is in Downloads:

```text
cd ~/Downloads/LUNA_ABAYAS/django_project
```

Confirm that you are inside the correct directory:

```text
ls
```

You should see `manage.py`, `requirements.txt` and `.env.example`.

**Step 6: Create and activate the virtual environment**

```text
python3 -m venv .venv
source .venv/bin/activate
```

**Step 7: Install dependencies**

```text
python -m pip install --upgrade pip
pip install -r requirements.txt
```

**Step 8: Configure the environment**

```text
cp .env.example .env
```

Open `.env` and review the configuration.

**Step 9: Check and run the application**

```text
python manage.py check
python manage.py runserver 127.0.0.1:8000
```

Open `http://127.0.0.1:8000/`.

### 5.2 macOS – Apple Silicon (M1, M2, M3, M4 and later)

**Step 1: Check your processor**

```text
uname -m
```

An Apple Silicon Mac returns `arm64`.

**Step 2: Install Homebrew**

If Homebrew is not installed, follow:

https://brew.sh/

Apple Silicon Homebrew normally uses `/opt/homebrew`.

**Step 3: Install MongoDB**

```text
brew tap mongodb/brew
brew install mongodb-community@8.0
brew install mongosh
```

**Step 4: Start MongoDB**

```text
brew services start mongodb-community@8.0
```

Verify the connection:

```text
mongosh --eval "db.runCommand({ ping: 1 })"
```

**Step 5: Navigate to the project directory**

If the project is in Downloads:

```text
cd ~/Downloads/LUNA_ABAYAS/django_project
```

Confirm that you are inside the correct directory:

```text
ls
```

You should see `manage.py`, `requirements.txt` and `.env.example`.

**Step 6: Create and activate the virtual environment**

```text
python3 -m venv .venv
source .venv/bin/activate
```

**Step 7: Install dependencies**

```text
python -m pip install --upgrade pip
pip install -r requirements.txt
```

**Step 8: Configure the environment**

```text
cp .env.example .env
```

Open `.env` and review the configuration.

**Step 9: Check and run the application**

```text
python manage.py check
python manage.py runserver 127.0.0.1:8000
```

Open `http://127.0.0.1:8000/`.

### 5.3 Windows

**Step 1: Install prerequisites**

- Install Python 3.12 from https://www.python.org/downloads/windows/ and select **Add Python to PATH**.
- Install MongoDB Community Server from https://www.mongodb.com/try/download/community.
- Install MongoDB Shell from https://www.mongodb.com/try/download/shell.

**Step 2: Start MongoDB**

Open PowerShell as Administrator:

```text
net start MongoDB
```

Verify:

```text
mongosh --eval "db.runCommand({ ping: 1 })"
```

**Step 3: Navigate to the project directory**

```text
cd "$HOME\Downloads\LUNA_ABAYAS\django_project"
```

Confirm that you are inside the correct directory:

```text
Get-ChildItem
```

You should see `manage.py`, `requirements.txt` and `.env.example`.

**Step 4: Create and activate the virtual environment**

```text
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
```

**Step 5: Install dependencies**

```text
python -m pip install --upgrade pip
pip install -r requirements.txt
```

**Step 6: Configure the environment**

```text
Copy-Item .env.example .env
```

Open `.env` and review the configuration.

**Step 7: Check and run the application**

```text
python manage.py check
python manage.py runserver 127.0.0.1:8000
```

Open `http://127.0.0.1:8000/`.

### 5.4 Linux (Ubuntu/Debian)

**Step 1: Install prerequisites**

Install Python and virtual environment support:

```text
sudo apt update
sudo apt install -y python3 python3-venv python3-pip
```

Install MongoDB Community Server 8.0 using the official instructions for your Ubuntu version:

https://www.mongodb.com/docs/manual/tutorial/install-mongodb-on-ubuntu/

Install MongoDB Shell:

https://www.mongodb.com/docs/mongodb-shell/install/

**Step 2: Start MongoDB**

```text
sudo systemctl start mongod
```

Verify:

```text
mongosh --eval "db.runCommand({ ping: 1 })"
```

**Step 3: Navigate to the project directory**

```text
cd ~/Downloads/LUNA_ABAYAS/django_project
```

Confirm that you are inside the correct directory:

```text
ls
```

You should see `manage.py`, `requirements.txt` and `.env.example`.

**Step 4: Create and activate the virtual environment**

```text
python3 -m venv .venv
source .venv/bin/activate
```

**Step 5: Install dependencies**

```text
python -m pip install --upgrade pip
pip install -r requirements.txt
```

**Step 6: Configure the environment**

```text
cp .env.example .env
```

Open `.env` and review the configuration.

**Step 7: Check and run the application**

```text
python manage.py check
python manage.py runserver 127.0.0.1:8000
```

Open `http://127.0.0.1:8000/`.

### 5.5 Environment Configuration

The `.env` file contains the application's local settings.

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | Django secret key |
| `DJANGO_DEBUG` | Development setting |
| `MONGODB_URI` | MongoDB connection URI |
| `MONGODB_DB_NAME` | Main database name: `abaya_store` |
| `BRAND_NAME` | Website brand name |
| `DEFAULT_CURRENCY` | Default currency |
| `DELIVERY_FEE_BHD` | Delivery fee |
| `FREE_DELIVERY_THRESHOLD_BHD` | Free delivery threshold |
| `WHATSAPP_BUSINESS_NUMBER` | Business contact number |

For local MongoDB, use:

```text
mongodb://127.0.0.1:27017/
```

Do not commit `.env` or private credentials to Git. Keep `.env.example` in the repository.

### 5.6 Database Configuration

The LUNA ABAYAS application database, `abaya_store`, has already been configured and populated for the project demonstration.

- No additional database creation or seeding is required for the existing demonstration environment.
- The application connects to MongoDB using the settings in the `.env` file.
- Make sure MongoDB is running before starting the application.
- Do not drop, overwrite or reseed the existing database, as this may remove application data.

**Note:** When running the project on another computer, configure a MongoDB connection in that computer's `.env` file. The local MongoDB database itself is not automatically transferred with the project files.

## 6. Main Application URLs

| Application Area | URL |
|---|---|
| Customer Storefront | `http://127.0.0.1:8000/` |
| Shop Catalogue | `http://127.0.0.1:8000/categories/` |
| Shopping Cart | `http://127.0.0.1:8000/cart/` |
| Checkout | `http://127.0.0.1:8000/checkout/` |
| Customer Login | `http://127.0.0.1:8000/account/login/` |
| Customer Registration | `http://127.0.0.1:8000/account/signup/` |
| Customer Account | `http://127.0.0.1:8000/account/` |
| Atelier Admin Dashboard | `http://127.0.0.1:8000/atelier-admin/dashboard/` |
| Django Admin | `http://127.0.0.1:8000/django-admin/` |

The demonstration OTP is `12345`.

## 7. MongoDB Task 2 Lab

The project includes a standalone MongoDB lab for demonstrating the database operations required in IT7405 Task 2.

The live application uses `abaya_store`, while the isolated Task 2 lab uses `abaya_store_task2_lab`.

Make sure MongoDB is running and the virtual environment is activated. Run the following commands from inside `django_project/`.

**Run the Task 2 lab:**

```text
python scripts/task2_mongodb_lab.py
```

**Save the output as JSON:**

```text
python scripts/task2_mongodb_lab.py --output task2_lab_output.json
```

The lab demonstrates CRUD operations, query operators, BSON data types, data modelling, indexes and query execution analysis.

Keep the Task 2 lab database separate from the live application database.

## 8. Project Structure

```text
django_project/
│
├── config/
├── apps/
│   ├── core/
│   ├── catalog/
│   ├── orders/
│   └── atelier_admin/
│
├── mongo_migrations/
├── templates/
├── static/
├── scripts/
├── tests/
├── media/
├── manage.py
├── requirements.txt
├── .env.example
└── README.md
```

### Main Directories

- `config/` – Django settings and URL configuration.
- `apps/core/` – MongoDB connection, repositories and shared utilities.
- `apps/catalog/` – Storefront and product catalogue.
- `apps/orders/` – Cart, checkout, accounts and order tracking.
- `apps/atelier_admin/` – Administrative dashboard and management functions.
- `mongo_migrations/` – Django MongoDB migration modules.
- `templates/` – Django HTML templates.
- `static/` – CSS, JavaScript and website assets.
- `scripts/` – Database and Task 2 lab scripts.
- `tests/` – Automated tests.

## 9. Useful Commands

Run these commands from inside `django_project/` with `.venv` activated.

**Check Django configuration**

```text
python manage.py check
```

**Run automated tests**

```text
python manage.py test tests --verbosity=2
```

**Run the Task 2 lab**

```text
python scripts/task2_mongodb_lab.py
```

**Save Task 2 output**

```text
python scripts/task2_mongodb_lab.py --output task2_lab_output.json
```

**Start the development server**

```text
python manage.py runserver 127.0.0.1:8000
```

## 10. Important Notes

- Navigate into `django_project/` before running project commands.
- `requirements.txt`, `manage.py` and `.env.example` are located inside `django_project/`.
- MongoDB must be running before starting the application.
- Activate the Python virtual environment before running Django commands.
- Do not commit `.env`, private credentials or customer information.
- The `.venv` folder does not need to be included in the submission.
- The live application and Task 2 lab use separate MongoDB databases.
- Do not run initial migrations or seeding commands against the existing populated database.
- Keep the terminal open while using the development server.


### Demo Login Credentials

The following credentials are provided for the lecturer to test the application:

### Demo Login Credentials

| Account Type | Username / Access | Login Details |
|---|---|---|
| Customer & Admin Login | Customer & Admin login | OTP: `12345` |
| Atelier Admin | `a202403099@gmail.com` | Password: `a1234` |
| Djange Super User username | `a202403099` | Password: `a1234` |

**Note:** The actual administrator passwords will be provided to the lecturer separately.
---

**Project:** LUNA ABAYAS  
**Module:** IT7405 – Web Development with Non-Relational Databases  
**Institution:** Bahrain Polytechnic