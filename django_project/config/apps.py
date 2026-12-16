"""
Custom Django Contrib AppConfigs for Official `django-mongodb-backend`.

MongoDB uses 12-byte BSON ObjectIds as primary keys rather than SQL integer
auto-increment IDs. These AppConfigs override `default_auto_field` for Django's
built-in contrib apps (`admin`, `auth`, `contenttypes`) so they store all records
directly in MongoDB with zero SQLite usage.
"""

from django.contrib.admin.apps import AdminConfig
from django.contrib.auth.apps import AuthConfig
from django.contrib.contenttypes.apps import ContentTypesConfig


class MongoAdminConfig(AdminConfig):
    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"


class MongoAuthConfig(AuthConfig):
    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"


class MongoContentTypesConfig(ContentTypesConfig):
    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"
