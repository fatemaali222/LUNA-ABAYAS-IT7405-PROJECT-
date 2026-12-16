"""
Django Settings for LUNA Abayas — Pure MongoDB Architecture (Zero SQLite).

Both Django's built-in framework collections (sessions, auth, admin, contenttypes)
and all LUNA e-commerce collections (products, collections, categories, customers,
admin_users, carts, orders) are stored exclusively in MongoDB (`abaya_store`).
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

_DEFAULT_DEV_SECRET = "dev-only-change-in-env-luna-abayas-2026"
DEBUG = os.environ.get("DJANGO_DEBUG", "True").lower() in ("true", "1", "yes")
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", _DEFAULT_DEV_SECRET)
if not DEBUG and (not SECRET_KEY or SECRET_KEY == _DEFAULT_DEV_SECRET):
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY must be set to a strong unique value in .env when DJANGO_DEBUG is False."
    )

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
    if host.strip()
]
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        "DJANGO_CSRF_TRUSTED_ORIGINS",
        "http://localhost:8000,http://127.0.0.1:8000",
    ).split(",")
    if origin.strip()
]

# Official django-mongodb-backend AppConfigs ensure ObjectIdAutoField across contrib apps.
INSTALLED_APPS = [
    "config.apps.MongoAdminConfig",
    "config.apps.MongoAuthConfig",
    "config.apps.MongoContentTypesConfig",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.core",
    "apps.catalog",
    "apps.orders",
    "apps.atelier_admin",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.i18n",
                "apps.orders.context_processors.cart_summary",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# ==============================================================================
# MONGODB-ONLY DATABASE CONFIGURATION (ZERO SQLITE)
# ==============================================================================
MONGODB_URI = os.environ.get("MONGODB_URI", "mongodb://127.0.0.1:27017/")
MONGODB_DB_NAME = os.environ.get("MONGODB_DB_NAME", "abaya_store")

DATABASES = {
    "default": {
        "ENGINE": "django_mongodb_backend",
        "HOST": MONGODB_URI,
        "NAME": MONGODB_DB_NAME,
    }
}

DEFAULT_AUTO_FIELD = "django_mongodb_backend.fields.ObjectIdAutoField"

# Redirect built-in contrib migrations to MongoDB-compatible migration packages.
MIGRATION_MODULES = {
    "admin": "mongo_migrations.admin",
    "auth": "mongo_migrations.auth",
    "contenttypes": "mongo_migrations.contenttypes",
}

# Sessions are stored in MongoDB (`django_session` collection) via django_mongodb_backend.
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"

# Storefront Business Configuration
BRAND_NAME = os.environ.get("BRAND_NAME", "LUNA ABAYAS")
DEFAULT_CURRENCY = os.environ.get("DEFAULT_CURRENCY", "BHD")
DELIVERY_FEE_BHD = float(os.environ.get("DELIVERY_FEE_BHD", "2.500"))
FREE_DELIVERY_THRESHOLD_BHD = float(os.environ.get("FREE_DELIVERY_THRESHOLD_BHD", "50.000"))
_RAW_WHATSAPP_NUMBER = "".join(
    ch for ch in os.environ.get("WHATSAPP_BUSINESS_NUMBER", "97337755046") if ch.isdigit()
)
WHATSAPP_BUSINESS_NUMBER = (
    "97337755046"
    if not _RAW_WHATSAPP_NUMBER or _RAW_WHATSAPP_NUMBER in {"97317004500", "17004500"}
    else _RAW_WHATSAPP_NUMBER
)

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en"
LANGUAGES = [
    ("en", "English"),
    ("ar", "Arabic"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]

TIME_ZONE = "Asia/Bahrain"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Ready-to-Wear storefront photography stored inside Django static assets (Front/Side/Back views)
RTW_ASSETS_DIR = BASE_DIR / "static" / "images" / "rtw"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

LOGIN_URL = "/atelier-admin/login/"
