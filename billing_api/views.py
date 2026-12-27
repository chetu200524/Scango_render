from datetime import timedelta
from decimal import Decimal
import base64
import hashlib
import hmac
import json
import re
import uuid

import requests
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from rest_framework import generics, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    DEFAULT_RECEIPT_FOOTER,
    GlobalProduct,
    LowStockSetting,
    Order,
    OrderItem,
    Product,
    ShopDetails,
    ShopSubscription,
    SubscriptionPayment,
    SubscriptionPlan,
    add_calendar_months,
    add_plan_duration,
)
from .serializers import (
    GlobalProductSerializer,
    LowStockSettingSerializer,
    OrderSerializer,
    ProductSerializer,
    ShopDetailsSerializer,
    ShopSubscriptionSerializer,
    SubscriptionPlanSerializer,
)


class OwnerScopedMixin:
    def get_queryset(self):
        return super().get_queryset().filter(owner=self.request.user)


def _global_image_map_for_products(products):
    barcodes = {
        (p.barcode or '').strip()
        for p in products
        if (p.barcode or '').strip()
    }
    if not barcodes:
        return {}
    rows = GlobalProduct.objects.filter(barcode__in=barcodes).exclude(
        image=''
    ).exclude(image__isnull=True).only('barcode', 'image')
    return {gp.barcode: gp.image.url for gp in rows if gp.image}


class ProductViewSet(OwnerScopedMixin, viewsets.ModelViewSet):
    serializer_class = ProductSerializer
    queryset = Product.objects.all()
    lookup_field = 'client_id'

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        return ctx

    def list(self, request, *args, **kwargs):
        queryset = list(self.filter_queryset(self.get_queryset()))
        ctx = self.get_serializer_context()
        ctx['global_image_map'] = _global_image_map_for_products(queryset)
        serializer = self.get_serializer(queryset, many=True, context=ctx)
        return Response(serializer.data)

    def create(self, request, *args, **kwargs):
        client_id = request.data.get('id')
        if not client_id:
            return Response(
                {'id': ['This field is required.']},
                status=status.HTTP_400_BAD_REQUEST,
            )
        obj, _ = Product.objects.update_or_create(
            owner=request.user,
            client_id=client_id,
            defaults={
                'name': request.data.get('name', ''),
                'barcode': request.data.get('barcode', ''),
                'price': request.data.get('price', 0),
                'mrp': request.data.get('mrp', 0),
                'cost_price': request.data.get('cost_price', 0),
                'stock': request.data.get('stock', 0),
            },
        )
        return Response(
            ProductSerializer(obj, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        for field, key in (
            ('name', 'name'),
            ('barcode', 'barcode'),
            ('price', 'price'),
            ('mrp', 'mrp'),
            ('cost_price', 'cost_price'),
            ('stock', 'stock'),
        ):
            if key in request.data:
                setattr(instance, field, request.data[key])
        instance.save()
        return Response(
            ProductSerializer(instance, context={'request': request}).data
        )

    @action(
        detail=True,
        methods=['post', 'delete'],
        url_path='image',
        parser_classes=[MultiPartParser, FormParser],
    )
    def image(self, request, client_id=None):
        """
        Upload or remove a custom image for THIS shop owner's product only.
        Never modifies the shared GlobalProduct catalog.
        """
        product = self.get_object()
        if request.method == 'DELETE':
            if product.custom_image:
                product.custom_image.delete(save=False)
                product.custom_image = None
                product.save(update_fields=['custom_image', 'updated_at'])
            return Response(
                ProductSerializer(product, context={'request': request}).data
            )

        uploaded = request.FILES.get('image')
        if not uploaded:
            return Response(
                {'detail': 'No image file provided (field name: image).'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if product.custom_image:
            product.custom_image.delete(save=False)
        product.custom_image = uploaded
        product.save(update_fields=['custom_image', 'updated_at'])
        return Response(
            ProductSerializer(product, context={'request': request}).data,
            status=status.HTTP_200_OK,
        )


class ProductBulkSyncView(APIView):
    def post(self, request):
        items = (
            request.data
            if isinstance(request.data, list)
            else request.data.get('products', [])
        )
        kept_ids = []
        for raw in items:
            client_id = raw.get('id')
            if not client_id:
                continue
            kept_ids.append(client_id)
            Product.objects.update_or_create(
                owner=request.user,
                client_id=client_id,
                defaults={
                    'name': raw.get('name', ''),
                    'barcode': raw.get('barcode', ''),
                    'price': raw.get('price', 0),
                    'mrp': raw.get('mrp', 0),
                    'cost_price': raw.get('cost_price', 0),
                    'stock': raw.get('stock', 0),
                },
            )
        Product.objects.filter(owner=request.user).exclude(
            client_id__in=kept_ids
        ).delete()
        qs = list(Product.objects.filter(owner=request.user))
        image_map = _global_image_map_for_products(qs)
        return Response(
            ProductSerializer(
                qs,
                many=True,
                context={'request': request, 'global_image_map': image_map},
            ).data
        )


class OrderViewSet(OwnerScopedMixin, viewsets.ModelViewSet):
    serializer_class = OrderSerializer
    queryset = Order.objects.prefetch_related('items').all()
    lookup_field = 'client_id'

    def create(self, request, *args, **kwargs):
        data = request.data
        client_id = data.get('id') or data.get('client_id')
        if not client_id:
            return Response(
                {'id': ['This field is required.']},
                status=status.HTTP_400_BAD_REQUEST,
            )
        order, _ = Order.objects.update_or_create(
            owner=request.user,
            client_id=client_id,
            defaults={
                'store_id': data.get('store_id', ''),
                'checkout_session_id': data.get('checkout_session_id', ''),
                'total_amount': data.get('total_amount', 0),
                'status': data.get('status', 'completed'),
                'receipt_code': data.get('receipt_code') or '',
                'customer_name': data.get('customer_name', ''),
                'customer_phone': data.get('customer_phone', ''),
                'payment_method': data.get('payment_method', ''),
                'created_at': data.get('created_at') or timezone.now(),
                'updated_at': data.get('updated_at') or timezone.now(),
            },
        )
        order.items.all().delete()
        for item in data.get('items', []):
            product = item.get('product') or {}
            OrderItem.objects.create(
                order=order,
                product_client_id=product.get('id', ''),
                product_name=product.get('name', ''),
                barcode=product.get('barcode', ''),
                price=product.get('price', 0),
                mrp=product.get('mrp', 0),
                cost_price=product.get('cost_price', 0),
                quantity=item.get('quantity', 1),
            )
        order.refresh_from_db()
        return Response(
            OrderSerializer(order).data, status=status.HTTP_201_CREATED
        )


class ShopDetailsView(APIView):
    def _get_shop(self, user):
        shop, created = ShopDetails.objects.get_or_create(owner=user)
        # Always apply missing defaults from shop-owner profile.
        shop.apply_owner_defaults(save=True)
        return shop

    def get(self, request):
        shop = self._get_shop(request.user)
        shop.ensure_default_mart()
        return Response(
            ShopDetailsSerializer(shop, context={'request': request}).data
        )

    def put(self, request):
        shop = self._get_shop(request.user)
        serializer = ShopDetailsSerializer(
            shop, data=request.data, partial=True, context={'request': request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        # If client cleared footer, restore shared default.
        shop.refresh_from_db()
        if not (shop.footer_text or '').strip():
            shop.footer_text = DEFAULT_RECEIPT_FOOTER
            shop.save(update_fields=['footer_text', 'updated_at'])
        return Response(
            ShopDetailsSerializer(shop, context={'request': request}).data
        )

    def patch(self, request):
        return self.put(request)


class ShopQrImageView(APIView):
    """Upload or remove the persistent payment QR image for this shop owner."""

    parser_classes = [MultiPartParser, FormParser]

    def _get_shop(self, user):
        shop, _ = ShopDetails.objects.get_or_create(owner=user)
        shop.apply_owner_defaults(save=True)
        return shop

    def post(self, request):
        uploaded = request.FILES.get('qr_image') or request.FILES.get('image')
        if not uploaded:
            return Response(
                {'detail': 'No QR image provided (field name: qr_image).'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        shop = self._get_shop(request.user)
        if shop.qr_image:
            shop.qr_image.delete(save=False)
        shop.qr_image = uploaded
        shop.save(update_fields=['qr_image', 'updated_at'])
        return Response(
            ShopDetailsSerializer(shop, context={'request': request}).data,
            status=status.HTTP_200_OK,
        )

    def delete(self, request):
        shop = self._get_shop(request.user)
        if shop.qr_image:
            shop.qr_image.delete(save=False)
            shop.qr_image = None
            shop.save(update_fields=['qr_image', 'updated_at'])
        return Response(
            ShopDetailsSerializer(shop, context={'request': request}).data,
            status=status.HTTP_200_OK,
        )


class LowStockSettingView(APIView):
    def get(self, request):
        setting, _ = LowStockSetting.objects.get_or_create(owner=request.user)
        return Response(LowStockSettingSerializer(setting).data)

    def put(self, request):
        setting, _ = LowStockSetting.objects.get_or_create(owner=request.user)
        serializer = LowStockSettingSerializer(setting, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class SubscriptionPlansListView(generics.ListAPIView):
    """Same active plans for every authenticated shop owner."""

    serializer_class = SubscriptionPlanSerializer
    queryset = SubscriptionPlan.objects.filter(is_active=True)


class MySubscriptionView(APIView):
    def get(self, request):
        from .models import ensure_free_trial

        sub = ensure_free_trial(request.user)
        return Response(ShopSubscriptionSerializer(sub).data)


class SalesSummaryView(APIView):
    def get(self, request):
        orders = Order.objects.filter(owner=request.user)
        total_sales = sum((float(o.total_amount) for o in orders), start=0.0)
        return Response(
            {
                'order_count': orders.count(),
                'total_sales': total_sales,
            }
        )


class GlobalProductListView(APIView):
    """Public read-only paginated master catalog shared across ALL mart owners."""

    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        qs = GlobalProduct.objects.all()

        q = (request.query_params.get('q') or '').strip()
        if q:
            qs = qs.filter(
                Q(barcode__icontains=q)
                | Q(name__icontains=q)
                | Q(brand__icontains=q)
                | Q(sub_category__icontains=q)
            )

        department = (request.query_params.get('department') or '').strip()
        if department:
            qs = qs.filter(department__iexact=department)

        sub_category = (request.query_params.get('sub_category') or '').strip()
        if sub_category:
            qs = qs.filter(sub_category__iexact=sub_category)

        brand = (request.query_params.get('brand') or '').strip()
        if brand:
            qs = qs.filter(brand__iexact=brand)

        try:
            page = max(1, int(request.query_params.get('page', 1)))
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = int(request.query_params.get('page_size', 30))
        except (TypeError, ValueError):
            page_size = 30
        page_size = max(1, min(100, page_size))

        total = qs.count()
        start = (page - 1) * page_size
        end = start + page_size
        items = list(qs[start:end])

        serializer = GlobalProductSerializer(
            items, many=True, context={'request': request}
        )
        return Response(
            {
                'count': total,
                'page': page,
                'page_size': page_size,
                'has_next': end < total,
                'results': serializer.data,
            }
        )


class GlobalProductLookupView(APIView):
    """Public read-only exact barcode lookup against the global master catalog."""

    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        barcode = (request.query_params.get('barcode') or '').strip()
        if not barcode:
            return Response(
                {'detail': 'barcode query parameter is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        product = GlobalProduct.objects.filter(barcode=barcode).first()
        if product is None:
            return Response(
                {'detail': f'No global catalog product found for barcode {barcode}.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(
            GlobalProductSerializer(product, context={'request': request}).data
        )


def _cashfree_config():
    app_id = getattr(settings, 'CASHFREE_APP_ID', '').strip()
    secret_key = getattr(settings, 'CASHFREE_SECRET_KEY', '').strip()
    env = getattr(settings, 'CASHFREE_ENV', 'SANDBOX').strip().upper()
    if env not in ('SANDBOX', 'PRODUCTION'):
        env = 'SANDBOX'
    api_version = getattr(settings, 'CASHFREE_API_VERSION', '2025-01-01').strip()
    base_url = (
        'https://api.cashfree.com/pg'
        if env == 'PRODUCTION'
        else 'https://sandbox.cashfree.com/pg'
    )
    return app_id, secret_key, env, api_version, base_url


def _cashfree_headers(app_id, secret_key, api_version):
    return {
        'Content-Type': 'application/json',
        'x-api-version': api_version,
        'x-client-id': app_id,
        'x-client-secret': secret_key,
    }


def _sanitize_phone(raw_phone):
    digits = re.sub(r'\D', '', raw_phone or '')
    if len(digits) > 10:
        digits = digits[-10:]
    if len(digits) == 10:
        return digits
    return '9999999999'


def _ensure_cashfree_plan(plan, app_id, secret_key, api_version, base_url):
    """Ensure a recurring Cashfree PERIODIC plan exists for this DB plan."""
    is_yearly = plan.duration_days >= 180 or 'year' in plan.code.lower()
    cf_plan_id = f"scango_{re.sub(r'[^a-zA-Z0-9_]', '_', plan.code)}"
    amount_float = float(Decimal(str(plan.price)).quantize(Decimal('0.01')))
    payload = {
        'plan_id': cf_plan_id,
        'plan_name': f'ScanGO {plan.name}'[:40],
        'plan_type': 'PERIODIC',
        'plan_currency': 'INR',
        'plan_recurring_amount': amount_float,
        'plan_max_amount': amount_float,
        'plan_max_cycles': 10 if is_yearly else 120,
        'plan_intervals': 1,
        'plan_interval_type': 'YEAR' if is_yearly else 'MONTH',
        'plan_note': f'ScanGO auto-debit {plan.name}',
    }
    resp = requests.post(
        f'{base_url}/plans',
        headers=_cashfree_headers(app_id, secret_key, api_version),
        json=payload,
        timeout=15,
    )
    if resp.status_code in (200, 201, 409):
        return cf_plan_id, None
    try:
        body = resp.json()
    except Exception:
        body = {}
    msg = str(body.get('message') or '')
    if 'already' in msg.lower() and 'exist' in msg.lower():
        return cf_plan_id, None
    return None, msg or f'Could not create Cashfree plan (HTTP {resp.status_code}).'


class CreateSubscriptionOrderView(APIView):
    """Create a recurring Cashfree AutoPay subscription (monthly ₹99 / yearly ₹949)."""

    def post(self, request):
        app_id, secret_key, env, api_version, base_url = _cashfree_config()
        if not app_id or not secret_key:
            return Response(
                {
                    'detail': (
                        'Cashfree keys are not configured on the server yet. '
                        'Set CASHFREE_APP_ID and CASHFREE_SECRET_KEY in backend/.env.'
                    )
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        plan_code = (request.data.get('plan_code') or '').strip()
        plan_id = request.data.get('plan_id')

        plan = None
        if plan_code:
            plan = SubscriptionPlan.objects.filter(
                code=plan_code, is_active=True
            ).first()
        elif plan_id is not None:
            try:
                plan = SubscriptionPlan.objects.filter(
                    pk=int(plan_id), is_active=True
                ).first()
            except (TypeError, ValueError):
                plan = None

        if plan is None:
            return Response(
                {'detail': 'Invalid or inactive subscription plan.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        amount_decimal = Decimal(str(plan.price)).quantize(Decimal('0.01'))
        amount_paise = int((amount_decimal * 100).quantize(Decimal('1')))
        if amount_paise <= 0:
            return Response(
                {'detail': 'Plan price must be greater than zero.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            cf_plan_id, plan_err = _ensure_cashfree_plan(
                plan, app_id, secret_key, api_version, base_url
            )
        except Exception as exc:
            return Response(
                {'detail': f'Could not reach Cashfree plans API: {exc}'},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        if plan_err or not cf_plan_id:
            return Response(
                {'detail': plan_err or 'Failed to configure Cashfree plan.'},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        subscription_id = f'scango_sub_{request.user.id}_{uuid.uuid4().hex[:10]}'
        phone = _sanitize_phone(getattr(request.user, 'phone', ''))
        email = (getattr(request.user, 'email', '') or '').strip() or 'owner@scango.app'
        name = (
            getattr(request.user, 'first_name', '')
            or getattr(request.user, 'shop_display_name', '')
            or request.user.username
        )[:100]

        is_yearly = plan.duration_days >= 180 or 'year' in plan.code.lower()
        now_ist = timezone.localtime(timezone.now())
        first_charge_at = add_plan_duration(now_ist, plan)
        # Cashfree requires mandate expiry > first_charge_time.
        # Monthly: auto-debits every month on the exact date (mandate valid 1 exact year).
        # Yearly: auto-debits every year on the exact date (mandate valid 5 exact years).
        mandate_expiry_at = add_calendar_months(now_ist, 60 if is_yearly else 12)

        payload = {
            'subscription_id': subscription_id,
            'customer_details': {
                'customer_name': name,
                'customer_email': email,
                'customer_phone': phone,
            },
            'plan_details': {
                'plan_id': cf_plan_id,
            },
            'authorization_details': {
                'authorization_amount': float(amount_decimal),
                'authorization_amount_refund': False,
                'payment_methods': ['upi', 'card', 'enach'],
            },
            'subscription_meta': {
                'return_url': 'scango://cashfree-return',
                'notification_channel': ['EMAIL', 'SMS'],
            },
            'subscription_first_charge_time': first_charge_at.isoformat(
                timespec='seconds'
            ),
            'subscription_expiry_time': mandate_expiry_at.isoformat(
                timespec='seconds'
            ),
        }

        try:
            resp = requests.post(
                f'{base_url}/subscriptions',
                headers=_cashfree_headers(app_id, secret_key, api_version),
                json=payload,
                timeout=15,
            )
            data = resp.json()
        except Exception as exc:
            return Response(
                {'detail': f'Could not reach Cashfree subscriptions API: {exc}'},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        session_id = (
            data.get('subscription_session_id') if isinstance(data, dict) else ''
        ) or ''
        if resp.status_code not in (200, 201) or not session_id:
            err_msg = (
                data.get('message') if isinstance(data, dict) else None
            ) or 'Failed to create Cashfree AutoPay subscription.'
            return Response(
                {'detail': err_msg},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        SubscriptionPayment.objects.create(
            owner=request.user,
            plan=plan,
            order_id=subscription_id,
            payment_session_id=session_id,
            environment=env,
            amount_paise=amount_paise,
            currency='INR',
            status=SubscriptionPayment.Status.CREATED,
        )

        return Response(
            {
                'subscription_id': subscription_id,
                'subscription_session_id': session_id,
                'environment': env,
                'amount': float(amount_decimal),
                'currency': 'INR',
                'starts_at': now_ist.date().isoformat(),
                'current_period_end': first_charge_at.date().isoformat(),
                'mandate_end': mandate_expiry_at.date().isoformat(),
                'plan': SubscriptionPlanSerializer(plan).data,
            },
            status=status.HTTP_201_CREATED,
        )


class VerifySubscriptionPaymentView(APIView):
    """Verify Cashfree AutoPay subscription status server-to-server."""

    def post(self, request):
        app_id, secret_key, _env, api_version, base_url = _cashfree_config()
        if not app_id or not secret_key:
            return Response(
                {'detail': 'Cashfree keys are not configured on the server.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        subscription_id = (
            request.data.get('subscription_id')
            or request.data.get('order_id')
            or ''
        ).strip()
        if not subscription_id:
            return Response(
                {'detail': 'subscription_id is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        payment = (
            SubscriptionPayment.objects.select_related('plan', 'owner')
            .filter(owner=request.user, order_id=subscription_id)
            .first()
        )
        if payment is None:
            return Response(
                {'detail': 'Subscription record not found.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if payment.status == SubscriptionPayment.Status.PAID:
            sub = ShopSubscription.objects.select_related('plan').get(
                owner=request.user
            )
            return Response(
                {
                    'detail': 'AutoPay subscription is active.',
                    'subscription': ShopSubscriptionSerializer(sub).data,
                },
                status=status.HTTP_200_OK,
            )

        try:
            resp = requests.get(
                f'{base_url}/subscriptions/{subscription_id}',
                headers=_cashfree_headers(app_id, secret_key, api_version),
                timeout=15,
            )
            cf_data = resp.json()
        except Exception as exc:
            return Response(
                {'detail': f'Could not verify subscription with Cashfree: {exc}'},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if resp.status_code != 200 or not isinstance(cf_data, dict):
            return Response(
                {'detail': 'Failed to fetch subscription status from Cashfree.'},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        cf_status = (cf_data.get('subscription_status') or '').upper()
        if cf_status not in ('ACTIVE', 'BANK_APPROVAL_PENDING'):
            return Response(
                {'detail': f'AutoPay not authorized yet (status: {cf_status}).'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if cf_status == 'BANK_APPROVAL_PENDING':
            return Response(
                {
                    'detail': (
                        'Mandate submitted and waiting for bank approval. '
                        'Your plan will activate automatically once confirmed.'
                    )
                },
                status=status.HTTP_202_ACCEPTED,
            )

        cf_sub_id = str(cf_data.get('cf_subscription_id') or '')
        sub = payment.activate_subscription(cf_payment_id=cf_sub_id)
        return Response(
            {
                'detail': 'AutoPay subscription activated successfully.',
                'subscription': ShopSubscriptionSerializer(sub).data,
            },
            status=status.HTTP_200_OK,
        )


class CashfreeWebhookView(APIView):
    """Server-to-server Cashfree Subscriptions webhook (mandate + auto-renewals)."""

    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        _app_id, secret_key, _env, _api_version, _base_url = _cashfree_config()
        if not secret_key:
            return Response(
                {'detail': 'Cashfree secret not configured.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        received_sig = request.headers.get('x-webhook-signature', '').strip()
        timestamp = request.headers.get('x-webhook-timestamp', '').strip()
        raw_body = request.body or b''

        if not received_sig or not timestamp:
            return Response(
                {'detail': 'Missing Cashfree webhook signature headers.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        signed_payload = timestamp.encode('utf-8') + raw_body
        digest = hmac.new(
            secret_key.encode('utf-8'), signed_payload, hashlib.sha256
        ).digest()
        expected_sig = base64.b64encode(digest).decode('utf-8')

        if not hmac.compare_digest(expected_sig, received_sig):
            return Response(
                {'detail': 'Invalid webhook signature.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            payload = json.loads(raw_body.decode('utf-8'))
        except Exception:
            return Response({'detail': 'Invalid JSON.'}, status=status.HTTP_400_BAD_REQUEST)

        event_type = (payload.get('type') or '').upper()
        data = payload.get('data') or {}
        sub_details = data.get('subscription_details') or {}
        subscription_id = (
            sub_details.get('subscription_id')
            or data.get('subscription_id')
            or ''
        ).strip()
        cf_payment_id = str(
            data.get('cf_payment_id')
            or (data.get('payment') or {}).get('cf_payment_id')
            or sub_details.get('cf_subscription_id')
            or ''
        ).strip()

        if not subscription_id:
            return Response({'status': 'ignored'})

        base_record = (
            SubscriptionPayment.objects.select_related('owner', 'plan')
            .filter(order_id=subscription_id)
            .first()
        )
        if base_record is None:
            return Response({'status': 'ignored'})

        if event_type == 'SUBSCRIPTION_STATUS_CHANGED':
            new_status = (sub_details.get('subscription_status') or '').upper()
            if new_status == 'ACTIVE':
                base_record.activate_subscription(cf_payment_id=cf_payment_id)
                return Response({'status': 'activated'})
            if new_status in ('CANCELLED', 'EXPIRED'):
                ShopSubscription.objects.filter(owner=base_record.owner).update(
                    status=(
                        ShopSubscription.Status.CANCELLED
                        if new_status == 'CANCELLED'
                        else ShopSubscription.Status.EXPIRED
                    )
                )
                return Response({'status': f'marked_{new_status.lower()}'})
            return Response({'status': 'ok'})

        if event_type == 'SUBSCRIPTION_PAYMENT_SUCCESS':
            # First authorization activation vs recurring auto-debit renewal.
            if base_record.status != SubscriptionPayment.Status.PAID:
                base_record.activate_subscription(cf_payment_id=cf_payment_id)
                return Response({'status': 'initial_activated'})

            # Prevent duplicate webhook retries from double-extending.
            if cf_payment_id and SubscriptionPayment.objects.filter(
                cf_payment_id=cf_payment_id,
                status=SubscriptionPayment.Status.PAID,
            ).exists():
                return Response({'status': 'already_processed'})

            renewal = SubscriptionPayment.objects.create(
                owner=base_record.owner,
                plan=base_record.plan,
                order_id=f'{subscription_id}_ren_{cf_payment_id or uuid.uuid4().hex[:8]}',
                cf_payment_id=cf_payment_id,
                environment=base_record.environment,
                amount_paise=base_record.amount_paise,
                currency=base_record.currency,
                status=SubscriptionPayment.Status.CREATED,
            )
            renewal.activate_subscription(
                cf_payment_id=cf_payment_id, is_renewal=True
            )
            return Response({'status': 'renewed'})

        if event_type == 'SUBSCRIPTION_PAYMENT_FAILED':
            if base_record.status != SubscriptionPayment.Status.PAID:
                base_record.status = SubscriptionPayment.Status.FAILED
                base_record.failure_reason = str(
                    data.get('failure_details') or 'AutoPay debit failed'
                )
                base_record.save(
                    update_fields=['status', 'failure_reason', 'updated_at']
                )
            return Response({'status': 'failed_recorded'})

        return Response({'status': 'ok'})


class CancelSubscriptionView(APIView):
    """Cancel the user's active Cashfree AutoPay mandate so no future charge occurs."""

    def post(self, request):
        sub = (
            ShopSubscription.objects.select_related('plan')
            .filter(owner=request.user)
            .first()
        )
        if sub is None:
            return Response(
                {'detail': 'No subscription found.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if sub.status == ShopSubscription.Status.CANCELLED:
            return Response(
                {
                    'detail': 'Subscription is already cancelled. No future charges will be made.',
                    'subscription': ShopSubscriptionSerializer(sub).data,
                },
                status=status.HTTP_200_OK,
            )

        # Find the latest paid Cashfree AutoPay mandate ID (exclude _ren_ rows).
        mandate_record = (
            SubscriptionPayment.objects.filter(
                owner=request.user,
                status=SubscriptionPayment.Status.PAID,
            )
            .exclude(order_id__contains='_ren_')
            .order_by('-paid_at', '-created_at')
            .first()
        )

        cashfree_note = ''
        if mandate_record is not None:
            app_id, secret_key, _env, api_version, base_url = _cashfree_config()
            if app_id and secret_key:
                try:
                    resp = requests.post(
                        f'{base_url}/subscriptions/{mandate_record.order_id}/manage',
                        headers=_cashfree_headers(app_id, secret_key, api_version),
                        json={
                            'subscription_id': mandate_record.order_id,
                            'action': 'CANCEL',
                        },
                        timeout=15,
                    )
                    if resp.status_code in (200, 201):
                        cashfree_note = f' (Cashfree mandate {mandate_record.order_id} cancelled)'
                    else:
                        body = {}
                        try:
                            body = resp.json()
                        except Exception:
                            pass
                        msg = str(body.get('message') or '').lower()
                        # Ignore if already cancelled/expired/not active on Cashfree side.
                        if (
                            'already' in msg
                            or 'cancel' in msg
                            or 'not active' in msg
                            or 'not found' in msg
                            or 'expired' in msg
                            or 'cannot' in msg
                        ):
                            cashfree_note = f' (Cashfree status note: {body.get("message")})'
                        else:
                            return Response(
                                {
                                    'detail': body.get('message')
                                    or 'Could not cancel AutoPay mandate on Cashfree.'
                                },
                                status=status.HTTP_502_BAD_GATEWAY,
                            )
                except Exception as exc:
                    return Response(
                        {'detail': f'Could not reach Cashfree to cancel AutoPay: {exc}'},
                        status=status.HTTP_502_BAD_GATEWAY,
                    )

        sub.status = ShopSubscription.Status.CANCELLED
        sub.notes = f'AutoPay cancelled by owner{cashfree_note}. No future charges.'
        sub.save(update_fields=['status', 'notes', 'updated_at'])

        return Response(
            {
                'detail': 'Subscription cancelled. No money will be deducted next cycle.',
                'subscription': ShopSubscriptionSerializer(sub).data,
            },
            status=status.HTTP_200_OK,
        )
