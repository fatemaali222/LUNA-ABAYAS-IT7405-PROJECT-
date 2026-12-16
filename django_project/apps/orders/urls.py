from django.urls import path

from . import views

app_name = "orders"

urlpatterns = [
    path("cart/", views.cart_view, name="cart"),
    path("cart/add/<slug:slug>/", views.add_to_cart_view, name="add_to_cart"),
    path("cart/add-custom/", views.add_custom_to_cart_view, name="add_custom_to_cart"),
    path("cart/update/<int:index>/", views.update_cart_view, name="update_cart"),
    path("cart/remove/<int:index>/", views.remove_from_cart_view, name="remove_from_cart"),
    path("checkout/", views.checkout_page_view, name="checkout_page"),
    path("cart/checkout/", views.checkout_view, name="checkout"),
    path("delivery-country/", views.set_delivery_country_view, name="set_delivery_country"),
    path("api/delivery-country/", views.api_set_delivery_country_view, name="api_set_delivery_country"),
    path("currency/", views.set_currency_view, name="set_currency"),
    path("api/currency/", views.api_set_currency_view, name="api_set_currency"),
    path("wishlist/", views.wishlist_view, name="wishlist"),
    path("wishlist/toggle/<slug:slug>/", views.toggle_wishlist_view, name="toggle_wishlist"),
    path("account/", views.account_view, name="account"),
    path("account/orders/<str:order_number>/", views.customer_order_detail_view, name="order_detail"),
    path("account/orders/<str:order_number>/cancel/", views.cancel_order_view, name="cancel_order"),
    path("account/login/", views.login_view, name="login"),
    path("account/signup/", views.signup_view, name="signup"),
    path("account/otp/", views.otp_verify_view, name="otp_verify"),
    path("account/otp/resend/", views.otp_resend_view, name="otp_resend"),
    path("account/logout/", views.logout_view, name="logout"),
    # Storefront & Unified Auth JSON APIs (MongoDB-backed, CSRF-protected)
    path("api/csrf/", views.api_csrf_view, name="api_csrf"),
    path("api/auth/login/", views.api_auth_login_view, name="api_auth_login"),
    path("api/auth/signup/", views.api_auth_signup_view, name="api_auth_signup"),
    path("api/auth/otp/verify/", views.api_auth_otp_verify_view, name="api_auth_otp_verify"),
    path("api/auth/otp/resend/", views.api_auth_otp_resend_view, name="api_auth_otp_resend"),
    path("api/auth/logout/", views.api_auth_logout_view, name="api_auth_logout"),
    path("api/auth/me/", views.api_auth_me_view, name="api_auth_me"),
    path("api/account/profile/", views.api_account_profile_view, name="api_account_profile"),
    path("api/account/addresses/", views.api_account_addresses_view, name="api_account_addresses"),
    path("api/cart/", views.api_cart_view, name="api_cart"),
    path("api/wishlist/", views.api_wishlist_view, name="api_wishlist"),
    path("api/checkout/", views.api_checkout_view, name="api_checkout"),
    path("api/orders/me/", views.api_my_orders_view, name="api_my_orders"),
    path("api/orders/<str:order_number>/", views.api_order_detail_view, name="api_order_detail"),
    path("api/orders/<str:order_number>/cancel/", views.api_order_cancel_view, name="api_order_cancel"),
]
