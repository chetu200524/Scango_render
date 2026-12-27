from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .customer_views import (
    CustomerCheckoutView,
    CustomerLeaveView,
    CustomerMartResolveView,
    CustomerPayView,
    CustomerProductLookupView,
    CustomerSessionMeView,
    CustomerVisitEnterView,
    MartViewSet,
    VerifyExitView,
)
from .views import (
    CancelSubscriptionView,
    CashfreeWebhookView,
    CreateSubscriptionOrderView,
    GlobalProductListView,
    GlobalProductLookupView,
    LowStockSettingView,
    MySubscriptionView,
    OrderViewSet,
    ProductBulkSyncView,
    ProductViewSet,
    SalesSummaryView,
    ShopDetailsView,
    ShopQrImageView,
    SubscriptionPlansListView,
    VerifySubscriptionPaymentView,
)

router = DefaultRouter()
router.register(r'products', ProductViewSet, basename='products')
router.register(r'orders', OrderViewSet, basename='orders')
router.register(r'marts', MartViewSet, basename='marts')

urlpatterns = [
    path('products/sync/', ProductBulkSyncView.as_view(), name='products-sync'),
    path('shop/', ShopDetailsView.as_view(), name='shop-details'),
    path('shop/qr/', ShopQrImageView.as_view(), name='shop-qr'),
    path('low-stock/', LowStockSettingView.as_view(), name='low-stock'),
    path('subscription/', MySubscriptionView.as_view(), name='my-subscription'),
    path('subscription/create-order/', CreateSubscriptionOrderView.as_view(), name='subscription-create-order'),
    path('subscription/verify-payment/', VerifySubscriptionPaymentView.as_view(), name='subscription-verify-payment'),
    path('subscription/cancel/', CancelSubscriptionView.as_view(), name='subscription-cancel'),
    path('subscription/webhook/', CashfreeWebhookView.as_view(), name='subscription-webhook'),
    path('plans/', SubscriptionPlansListView.as_view(), name='plans'),
    path('sales/summary/', SalesSummaryView.as_view(), name='sales-summary'),
    path('global-products/', GlobalProductListView.as_view(), name='global-products'),
    path('global-products/lookup/', GlobalProductLookupView.as_view(), name='global-products-lookup'),
    path('verify/exit/', VerifyExitView.as_view(), name='verify-exit'),
    path('customer/mart/resolve/', CustomerMartResolveView.as_view(), name='customer-mart-resolve'),
    path('customer/visit/enter/', CustomerVisitEnterView.as_view(), name='customer-visit-enter'),
    path('customer/session/', CustomerSessionMeView.as_view(), name='customer-session'),
    path('customer/products/lookup/', CustomerProductLookupView.as_view(), name='customer-product-lookup'),
    path('customer/checkout/', CustomerCheckoutView.as_view(), name='customer-checkout'),
    path('customer/pay/', CustomerPayView.as_view(), name='customer-pay'),
    path('customer/leave/', CustomerLeaveView.as_view(), name='customer-leave'),
    path('', include(router.urls)),
]
