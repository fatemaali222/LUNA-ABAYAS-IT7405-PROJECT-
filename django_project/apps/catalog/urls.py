from django.urls import path

from . import views

app_name = "catalog"

urlpatterns = [
    path("", views.home_view, name="home"),
    path("categories/", views.categories_view, name="categories"),
    path("products/<slug:slug>/", views.product_detail_view, name="product_detail"),
    path("customise/", views.studio_view, name="studio"),
    # Storefront JSON APIs backed by MongoDB
    path("api/health/", views.api_health_view, name="api_health"),
    path("api/catalogue/", views.api_catalogue_view, name="api_catalogue"),
    path("api/products/<slug:slug>/", views.api_product_detail_view, name="api_product_detail"),
    path("api/shila/availability/", views.api_shila_availability_view, name="api_shila_availability"),
    path("api/shop-filters/", views.api_shop_filters_view, name="api_shop_filters"),
    path("api/studio/designs/", views.api_studio_designs_view, name="api_studio_designs"),
    path("api/studio/designs/<str:design_id>/", views.api_studio_design_delete_view, name="api_studio_design_delete"),
]
