from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("atelier-admin/", include("apps.atelier_admin.urls")),
    path("i18n/", include("django.conf.urls.i18n")),
    path("", include("apps.catalog.urls")),
    path("", include("apps.orders.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    # Serve Ready-to-Wear product photography under /assets/rtw/ so existing MongoDB image paths resolve natively in Django
    if getattr(settings, "RTW_ASSETS_DIR", None) and settings.RTW_ASSETS_DIR.exists():
        urlpatterns += static("/assets/rtw/", document_root=settings.RTW_ASSETS_DIR)
