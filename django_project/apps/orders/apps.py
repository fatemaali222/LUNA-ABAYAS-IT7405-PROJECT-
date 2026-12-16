from django.apps import AppConfig


class OrdersConfig(AppConfig):
    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"
    name = "apps.orders"
    verbose_name = "Shopping Cart & Orders"
