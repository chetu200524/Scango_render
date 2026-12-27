from rest_framework import serializers

from .models import (
    CustomerVisit,
    GlobalProduct,
    LowStockSetting,
    Mart,
    Order,
    OrderItem,
    Product,
    ShopDetails,
    ShopSubscription,
    SubscriptionPlan,
)


class SubscriptionPlanSerializer(serializers.ModelSerializer):
    features = serializers.SerializerMethodField()

    class Meta:
        model = SubscriptionPlan
        fields = (
            'id',
            'name',
            'code',
            'price',
            'duration_days',
            'description',
            'features',
            'is_active',
        )

    def get_features(self, obj):
        return obj.features_list()


class ShopSubscriptionSerializer(serializers.ModelSerializer):
    plan = SubscriptionPlanSerializer(read_only=True)
    is_valid = serializers.BooleanField(read_only=True)
    days_left = serializers.IntegerField(read_only=True)

    class Meta:
        model = ShopSubscription
        fields = (
            'plan',
            'status',
            'starts_at',
            'expires_at',
            'is_valid',
            'days_left',
            'notes',
            'updated_at',
        )


class ShopDetailsSerializer(serializers.ModelSerializer):
    qr_image_url = serializers.SerializerMethodField()

    class Meta:
        model = ShopDetails
        fields = (
            'name',
            'address_line1',
            'address_line2',
            'phone_number',
            'upi_id',
            'footer_text',
            'gst_no',
            'fssai_no',
            'qr_image_url',
            'updated_at',
        )

    def get_qr_image_url(self, obj):
        if not obj.qr_image:
            return ''
        request = self.context.get('request')
        url = obj.qr_image.url
        return request.build_absolute_uri(url) if request else url


class ProductSerializer(serializers.ModelSerializer):
    id = serializers.CharField(source='client_id')
    image_url = serializers.SerializerMethodField()
    has_custom_image = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = (
            'id',
            'name',
            'barcode',
            'price',
            'mrp',
            'cost_price',
            'stock',
            'image_url',
            'has_custom_image',
            'updated_at',
        )

    def get_has_custom_image(self, obj):
        return bool(obj.custom_image)

    def get_image_url(self, obj):
        request = self.context.get('request')
        # 1. Shop owner's own custom image override takes priority.
        if obj.custom_image:
            rel_url = obj.custom_image.url
            return request.build_absolute_uri(rel_url) if request else rel_url

        # 2. Fall back to shared global catalog image (read-only).
        barcode = (obj.barcode or '').strip()
        if not barcode:
            return ''
        image_map = self.context.get('global_image_map')
        if image_map is not None:
            rel_url = image_map.get(barcode, '')
        else:
            gp = (
                GlobalProduct.objects.filter(barcode=barcode)
                .only('image')
                .first()
            )
            rel_url = gp.image.url if (gp and gp.image) else ''
        if not rel_url:
            return ''
        return request.build_absolute_uri(rel_url) if request else rel_url


class OrderItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrderItem
        fields = (
            'product_client_id',
            'product_name',
            'barcode',
            'price',
            'mrp',
            'cost_price',
            'quantity',
        )


class OrderSerializer(serializers.ModelSerializer):
    id = serializers.CharField(source='client_id')
    items = OrderItemSerializer(many=True)

    class Meta:
        model = Order
        fields = (
            'id',
            'store_id',
            'checkout_session_id',
            'total_amount',
            'status',
            'receipt_code',
            'customer_name',
            'customer_phone',
            'payment_method',
            'created_at',
            'updated_at',
            'items',
        )

    def create(self, validated_data):
        items_data = validated_data.pop('items', [])
        owner = self.context['request'].user
        order, _ = Order.objects.update_or_create(
            owner=owner,
            client_id=validated_data['client_id'],
            defaults={**validated_data, 'owner': owner},
        )
        order.items.all().delete()
        for item in items_data:
            OrderItem.objects.create(order=order, **item)
        return order

    def update(self, instance, validated_data):
        items_data = validated_data.pop('items', None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if items_data is not None:
            instance.items.all().delete()
            for item in items_data:
                OrderItem.objects.create(order=instance, **item)
        return instance


class LowStockSettingSerializer(serializers.ModelSerializer):
    class Meta:
        model = LowStockSetting
        fields = ('threshold',)


class MartSerializer(serializers.ModelSerializer):
    qr_payload = serializers.SerializerMethodField()
    qr_payload_json = serializers.SerializerMethodField()

    class Meta:
        model = Mart
        fields = (
            'id',
            'public_id',
            'code',
            'name',
            'address_line1',
            'address_line2',
            'city',
            'phone_number',
            'is_active',
            'is_default',
            'qr_payload',
            'qr_payload_json',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'public_id',
            'code',
            'qr_payload',
            'qr_payload_json',
            'created_at',
            'updated_at',
        )

    def get_qr_payload(self, obj):
        return obj.qr_payload()

    def get_qr_payload_json(self, obj):
        return obj.qr_payload_json()


class CustomerProductSerializer(serializers.ModelSerializer):
    id = serializers.CharField(source='client_id')

    class Meta:
        model = Product
        fields = ('id', 'name', 'barcode', 'price', 'mrp', 'stock')


class CustomerVisitSerializer(serializers.ModelSerializer):
    mart = MartSerializer(read_only=True)
    exit_payload = serializers.SerializerMethodField()
    exit_payload_json = serializers.SerializerMethodField()
    upi_id = serializers.SerializerMethodField()
    shop_name = serializers.SerializerMethodField()
    order_id = serializers.SerializerMethodField()
    total_amount = serializers.SerializerMethodField()

    class Meta:
        model = CustomerVisit
        fields = (
            'token',
            'status',
            'customer_name',
            'customer_phone',
            'mart',
            'upi_id',
            'shop_name',
            'order_id',
            'total_amount',
            'exit_payload',
            'exit_payload_json',
            'paid_at',
            'verified_at',
            'left_at',
            'created_at',
        )

    def get_exit_payload(self, obj):
        if obj.status in (
            CustomerVisit.Status.PAID,
            CustomerVisit.Status.VERIFIED,
            CustomerVisit.Status.LEFT,
        ) and obj.order_id:
            return obj.exit_payload()
        return None

    def get_exit_payload_json(self, obj):
        payload = self.get_exit_payload(obj)
        return obj.exit_payload_json() if payload else ''

    def get_upi_id(self, obj):
        shop = getattr(obj.mart.owner, 'shop_details', None)
        return (shop.upi_id if shop else '') or ''

    def get_shop_name(self, obj):
        shop = getattr(obj.mart.owner, 'shop_details', None)
        return (shop.name if shop else '') or obj.mart.name

    def get_order_id(self, obj):
        return obj.order.client_id if obj.order_id else ''

    def get_total_amount(self, obj):
        return float(obj.order.total_amount) if obj.order_id else 0


class GlobalProductSerializer(serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField()
    quantity = serializers.CharField(source='quantity_label', read_only=True)

    class Meta:
        model = GlobalProduct
        fields = (
            'id',
            'barcode',
            'name',
            'image_url',
            'brand',
            'quantity',
            'department',
            'sub_category',
            'market',
            'countries',
            'updated_at',
        )
        read_only_fields = fields

    def get_image_url(self, obj):
        if not obj.image:
            return ''
        request = self.context.get('request')
        url = obj.image.url
        if request is not None:
            return request.build_absolute_uri(url)
        return url
