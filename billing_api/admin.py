from django.contrib import admin
from django.utils.html import format_html

from .models import (
    GlobalProduct,
    LowStockSetting,
    Mart,
    Order,
    OrderItem,
    Product,
    ShopDetails,
    ShopSubscription,
    SubscriptionPayment,
    SubscriptionPlan,
)


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'price', 'duration_days', 'is_active', 'sort_order')
    list_filter = ('is_active',)
    prepopulated_fields = {'code': ('name',)}
    search_fields = ('name', 'code')


@admin.register(ShopSubscription)
class ShopSubscriptionAdmin(admin.ModelAdmin):
    list_display = ('owner', 'plan', 'status', 'starts_at', 'expires_at')
    list_filter = ('status', 'plan')
    search_fields = ('owner__username', 'owner__shop_display_name')
    autocomplete_fields = ('owner', 'plan')


@admin.register(SubscriptionPayment)
class SubscriptionPaymentAdmin(admin.ModelAdmin):
    list_display = (
        'owner',
        'plan',
        'amount_paise',
        'environment',
        'status',
        'order_id',
        'cf_payment_id',
        'paid_at',
    )
    list_filter = ('status', 'environment', 'plan')
    search_fields = (
        'owner__username',
        'order_id',
        'cf_payment_id',
    )
    readonly_fields = ('created_at', 'paid_at', 'updated_at')


@admin.register(ShopDetails)
class ShopDetailsAdmin(admin.ModelAdmin):
    list_display = ('name', 'owner', 'phone_number', 'gst_no')
    search_fields = ('name', 'owner__username')


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('name', 'owner', 'barcode', 'price', 'stock')
    list_filter = ('owner',)
    search_fields = ('name', 'barcode', 'client_id')


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        'client_id',
        'owner',
        'customer_name',
        'total_amount',
        'payment_method',
        'created_at',
    )
    list_filter = ('owner', 'payment_method')
    search_fields = ('client_id', 'customer_name', 'customer_phone')
    inlines = [OrderItemInline]


@admin.register(LowStockSetting)
class LowStockSettingAdmin(admin.ModelAdmin):
    list_display = ('owner', 'threshold')


@admin.register(Mart)
class MartAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'owner', 'city', 'is_active', 'is_default')
    list_filter = ('is_active', 'is_default')
    search_fields = ('name', 'code', 'owner__username', 'public_id')
    readonly_fields = ('public_id', 'code')


@admin.register(GlobalProduct)
class GlobalProductAdmin(admin.ModelAdmin):
    list_display = (
        'image_preview',
        'barcode',
        'name',
        'brand',
        'quantity_label',
        'department',
        'sub_category',
        'market',
    )
    list_filter = ('department', 'market', 'sub_category')
    search_fields = ('barcode', 'name', 'brand', 'sub_category', 'countries')
    readonly_fields = ('image_preview', 'created_at', 'updated_at')

    @admin.display(description='Image')
    def image_preview(self, obj):
        if obj.image:
            return format_html(
                '<img src="{}" style="height:44px;width:44px;object-fit:contain;'
                'border-radius:6px;border:1px solid #e5e7eb;background:#fff;" />',
                obj.image.url,
            )
        return '—'
