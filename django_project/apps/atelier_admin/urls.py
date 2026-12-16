from django.urls import path

from . import views

app_name = "atelier_admin"

urlpatterns = [
    path("login/", views.admin_login_view, name="login"),
    path("logout/", views.admin_logout_view, name="logout"),
    path("", views.admin_root_redirect_view, name="root"),
    path("dashboard/", views.dashboard_view, name="dashboard"),
    # Protected Admin JSON API (returns 401/403 for non-admin requests)
    path("api/overview/", views.admin_api_overview_view, name="api_overview"),
    # Inventory / Products / Raw Materials & Consumption Rules
    path("inventory/", views.inventory_list_view, name="inventory"),
    path("inventory/new/", views.product_create_view, name="product_create"),
    path("inventory/audit-catalogue/", views.catalogue_audit_run_view, name="catalogue_audit_run"),
    path("inventory/connect-catalogue/", views.connect_catalogue_view, name="connect_catalogue"),
    path("inventory/materials/reconcile/", views.reconcile_materials_view, name="reconcile_materials"),
    path("inventory/materials/<str:material_key>/resolve-conflict/", views.resolve_material_conflict_view, name="resolve_material_conflict"),
    path("inventory/materials/<str:material_key>/purchase/", views.material_purchase_view, name="material_purchase"),
    path("inventory/materials/<str:material_key>/adjust/", views.material_adjust_view, name="material_adjust"),
    path("inventory/materials/<str:material_key>/settings/", views.material_settings_view, name="material_settings"),
    path("inventory/materials/<str:material_key>/toggle-visibility/", views.material_toggle_visibility_view, name="material_toggle_visibility"),
    path("inventory/materials/<str:material_key>/remove/", views.material_remove_view, name="material_remove"),
    path("inventory/<slug:slug>/edit/", views.product_edit_view, name="product_edit"),
    path("inventory/<slug:slug>/toggle-published/", views.product_toggle_published_view, name="product_toggle_published"),
    path("inventory/<slug:slug>/stock/", views.product_stock_update_view, name="product_stock"),
    path("inventory/<slug:slug>/movement/", views.finished_abaya_movement_view, name="finished_abaya_movement"),
    path("inventory/<slug:slug>/threshold/", views.finished_abaya_threshold_view, name="finished_abaya_threshold"),
    path("inventory/<slug:slug>/delete/", views.product_delete_view, name="product_delete"),
    # Collections
    path("collections/", views.collections_list_view, name="collections"),
    path("collections/new/", views.collection_create_view, name="collection_create"),
    path("collections/<slug:slug>/", views.collection_detail_view, name="collection_detail"),
    path("collections/<slug:slug>/edit/", views.collection_edit_view, name="collection_edit"),
    path("collections/<slug:slug>/toggle/", views.collection_toggle_view, name="collection_toggle"),
    path("collections/<slug:slug>/featured/", views.collection_toggle_featured_view, name="collection_toggle_featured"),
    path("collections/<slug:slug>/assign/", views.collection_assign_product_view, name="collection_assign_product"),
    path("collections/<slug:slug>/remove/<slug:product_slug>/", views.collection_remove_product_view, name="collection_remove_product"),
    path("collections/<slug:slug>/delete/", views.collection_delete_view, name="collection_delete"),
    # Categories
    path("categories/", views.categories_list_view, name="categories"),
    path("categories/new/", views.category_create_view, name="category_create"),
    path("categories/<slug:slug>/", views.category_detail_view, name="category_detail"),
    path("categories/<slug:slug>/edit/", views.category_edit_view, name="category_edit"),
    path("categories/<slug:slug>/toggle/", views.category_toggle_view, name="category_toggle"),
    path("categories/<slug:slug>/assign/", views.category_assign_product_view, name="category_assign_product"),
    path("categories/<slug:slug>/delete/", views.category_delete_view, name="category_delete"),
    # Shop Filters Management
    path("shop-filters/", views.shop_filters_list_view, name="shop_filters"),
    path("shop-filters/create/", views.shop_filter_group_create_view, name="shop_filter_group_create"),
    path("shop-filters/<slug:group_key>/", views.shop_filter_group_detail_view, name="shop_filter_detail"),
    path("shop-filters/<slug:group_key>/toggle/", views.shop_filter_group_toggle_view, name="shop_filter_group_toggle"),
    path("shop-filters/<slug:group_key>/reorder/", views.shop_filter_group_reorder_view, name="shop_filter_group_reorder"),
    path("shop-filters/<slug:group_key>/options/add/", views.shop_filter_option_add_view, name="shop_filter_option_add"),
    path("shop-filters/<slug:group_key>/options/<slug:option_key>/edit/", views.shop_filter_option_edit_view, name="shop_filter_option_edit"),
    path("shop-filters/<slug:group_key>/options/<slug:option_key>/toggle/", views.shop_filter_option_toggle_view, name="shop_filter_option_toggle"),
    path("shop-filters/<slug:group_key>/options/<slug:option_key>/reorder/", views.shop_filter_option_reorder_view, name="shop_filter_option_reorder"),
    path("shop-filters/<slug:group_key>/options/<slug:option_key>/remove/", views.shop_filter_option_remove_view, name="shop_filter_option_remove"),
    # Orders
    path("orders/", views.orders_list_view, name="orders"),
    path("orders/<str:order_number>/", views.order_detail_view, name="order_detail"),
    # Customers
    path("customers/", views.customers_list_view, name="customers"),
    path("customers/<str:customer_id>/", views.customer_detail_view, name="customer_detail"),
]
