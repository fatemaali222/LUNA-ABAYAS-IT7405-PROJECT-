from django.apps import AppConfig


class AtelierAdminConfig(AppConfig):
    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"
    name = "apps.atelier_admin"
    verbose_name = "LUNA Atelier Administrator Dashboard"
