import json
import uuid
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework import permissions, status, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from .customer_auth import CustomerVisitAuthentication, get_active_visit
from .models import (
    EXIT_QR_TYPE,
    MART_QR_TYPE,
    CustomerVisit,
    Mart,
    Order,
    OrderItem,
    Product,
    ShopDetails,
)
from .serializers import (
    CustomerProductSerializer,
    CustomerVisitSerializer,
    MartSerializer,
)


def _parse_qr_payload(raw):
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    text = str(raw).strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {'mart_id': text}


def _find_mart(payload):
    mart_id = (
        payload.get('mart_id')
        or payload.get('public_id')
        or payload.get('id')
        or ''
    )
    code = payload.get('code') or payload.get('mart_code') or ''
    qs = Mart.objects.select_related('owner').filter(is_active=True)
    mart = None
    if mart_id:
        mart = qs.filter(public_id=mart_id).first()
    if mart is None and code:
        mart = qs.filter(code__iexact=str(code).strip()).first()
    return mart


def _ensure_shop_and_default_mart(owner):
    shop, _ = ShopDetails.objects.get_or_create(owner=owner)
    shop.apply_owner_defaults(save=True)
    return shop.ensure_default_mart()


class CustomerMartResolveView(APIView):
    """Public: resolve a scanned mart QR into mart details."""

    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        payload = _parse_qr_payload(
            request.data.get('qr')
            or request.data.get('payload')
            or request.data
        )
        if payload.get('type') and payload.get('type') != MART_QR_TYPE:
            return Response(
                {'detail': 'This is not a ScanGO mart QR code.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        mart = _find_mart(payload)
        if mart is None:
            return Response(
                {'detail': 'Mart not found. Ask staff for a valid store QR.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(MartSerializer(mart).data)


class CustomerVisitEnterView(APIView):
    """Public: start a shopping session after scanning the mart QR."""

    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        payload = _parse_qr_payload(
            request.data.get('qr')
            or request.data.get('payload')
            or request.data
        )
        mart = _find_mart(payload)
        if mart is None:
            return Response(
                {'detail': 'Mart not found. Scan the store QR again.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        if not mart.is_active:
            return Response(
                {'detail': 'This mart is not accepting customer shopping.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        visit = CustomerVisit.objects.create(
            mart=mart,
            customer_name=request.data.get('customer_name', '') or '',
            customer_phone=request.data.get('customer_phone', '') or '',
        )
        data = CustomerVisitSerializer(visit).data
        data['session_token'] = str(visit.token)
        return Response(data, status=status.HTTP_201_CREATED)


class CustomerSessionMixin:
    authentication_classes = [CustomerVisitAuthentication]
    permission_classes = [permissions.IsAuthenticated]


class CustomerSessionMeView(CustomerSessionMixin, APIView):
    def get(self, request):
        visit = get_active_visit(request)
        visit = (
            CustomerVisit.objects.select_related('mart', 'mart__owner', 'order')
            .prefetch_related('order__items')
            .get(pk=visit.pk)
        )
        return Response(CustomerVisitSerializer(visit).data)


class CustomerProductLookupView(CustomerSessionMixin, APIView):
    def get(self, request):
        visit = get_active_visit(request)
        if visit.status != CustomerVisit.Status.SHOPPING:
            return Response(
                {'detail': 'This visit is no longer in shopping mode.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        barcode = (request.query_params.get('barcode') or '').strip()
        if not barcode:
            return Response(
                {'detail': 'barcode is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        product = (
            Product.objects.filter(owner=visit.mart.owner, barcode=barcode)
            .order_by('-updated_at')
            .first()
        )
        if product is None:
            return Response(
                {'detail': f'Product not found for barcode {barcode}.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(CustomerProductSerializer(product).data)


class CustomerCheckoutView(CustomerSessionMixin, APIView):
    def post(self, request):
        visit = get_active_visit(request)
        if visit.status not in (
            CustomerVisit.Status.SHOPPING,
            CustomerVisit.Status.PAID,
        ):
            return Response(
                {'detail': 'Cannot checkout this visit.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if visit.order_id:
            visit = (
                CustomerVisit.objects.select_related('mart', 'mart__owner', 'order')
                .prefetch_related('order__items')
                .get(pk=visit.pk)
            )
            return Response(CustomerVisitSerializer(visit).data)

        items = request.data.get('items') or []
        if not isinstance(items, list) or not items:
            return Response(
                {'detail': 'Cart is empty.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        owner = visit.mart.owner
        resolved = []
        total = Decimal('0')
        for raw in items:
            barcode = str(raw.get('barcode') or '').strip()
            product_id = str(raw.get('id') or raw.get('product_id') or '').strip()
            qty = int(raw.get('quantity') or 1)
            if qty < 1:
                return Response(
                    {'detail': 'Quantity must be at least 1.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            product = None
            if product_id:
                product = Product.objects.filter(
                    owner=owner, client_id=product_id
                ).first()
            if product is None and barcode:
                product = (
                    Product.objects.filter(owner=owner, barcode=barcode)
                    .order_by('-updated_at')
                    .first()
                )
            if product is None:
                return Response(
                    {'detail': f'Unknown product: {barcode or product_id}.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if product.stock < qty:
                return Response(
                    {
                        'detail': (
                            f'Not enough stock for {product.name}. '
                            f'Available: {product.stock}.'
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            line_total = product.price * qty
            total += line_total
            resolved.append((product, qty))

        name = (request.data.get('customer_name') or visit.customer_name or '').strip()
        phone = (request.data.get('customer_phone') or visit.customer_phone or '').strip()
        now = timezone.now()
        client_id = f'cust_{uuid.uuid4().hex[:16]}'
        receipt = f'SG-{visit.mart.code}-{now.strftime("%y%m%d%H%M%S")}'

        with transaction.atomic():
            order = Order.objects.create(
                owner=owner,
                client_id=client_id,
                store_id=str(visit.mart.public_id),
                checkout_session_id=str(visit.token),
                total_amount=total,
                status='payment_pending',
                receipt_code=receipt,
                customer_name=name,
                customer_phone=phone,
                payment_method='Online',
                source='customer',
                created_at=now,
                updated_at=now,
            )
            for product, qty in resolved:
                OrderItem.objects.create(
                    order=order,
                    product_client_id=product.client_id,
                    product_name=product.name,
                    barcode=product.barcode,
                    price=product.price,
                    mrp=product.mrp,
                    cost_price=product.cost_price,
                    quantity=qty,
                )
            visit.order = order
            visit.customer_name = name
            visit.customer_phone = phone
            visit.save(
                update_fields=[
                    'order',
                    'customer_name',
                    'customer_phone',
                    'updated_at',
                ]
            )

        visit = (
            CustomerVisit.objects.select_related('mart', 'mart__owner', 'order')
            .prefetch_related('order__items')
            .get(pk=visit.pk)
        )
        return Response(CustomerVisitSerializer(visit).data, status=status.HTTP_201_CREATED)


class CustomerPayView(CustomerSessionMixin, APIView):
    """Confirm online payment, then return the exit-verification QR."""

    def post(self, request):
        visit = get_active_visit(request)
        if visit.order_id is None:
            return Response(
                {'detail': 'Checkout first before paying.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if visit.status == CustomerVisit.Status.SHOPPING:
            now = timezone.now()
            order = visit.order
            with transaction.atomic():
                for item in order.items.all():
                    product = Product.objects.filter(
                        owner=visit.mart.owner, client_id=item.product_client_id
                    ).first()
                    if product is None:
                        continue
                    Product.objects.filter(pk=product.pk).update(
                        stock=max(0, product.stock - item.quantity)
                    )
                visit.status = CustomerVisit.Status.PAID
                visit.paid_at = now
                visit.save(update_fields=['status', 'paid_at', 'updated_at'])
                order.status = 'payment_confirmed'
                order.payment_method = 'Online'
                order.updated_at = now
                order.save(update_fields=['status', 'payment_method', 'updated_at'])
        visit = (
            CustomerVisit.objects.select_related('mart', 'mart__owner', 'order')
            .prefetch_related('order__items')
            .get(pk=visit.pk)
        )
        return Response(CustomerVisitSerializer(visit).data)


class CustomerLeaveView(CustomerSessionMixin, APIView):
    def post(self, request):
        visit = get_active_visit(request)
        if visit.status not in (
            CustomerVisit.Status.VERIFIED,
            CustomerVisit.Status.LEFT,
        ):
            return Response(
                {
                    'detail': (
                        'Exit QR must be verified at the gate before leaving the store.'
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if visit.status != CustomerVisit.Status.LEFT:
            visit.mark_left()
        visit = (
            CustomerVisit.objects.select_related('mart', 'order')
            .prefetch_related('order__items')
            .get(pk=visit.pk)
        )
        return Response(CustomerVisitSerializer(visit).data)


class MartViewSet(viewsets.ModelViewSet):
    serializer_class = MartSerializer

    def get_queryset(self):
        _ensure_shop_and_default_mart(self.request.user)
        return Mart.objects.filter(owner=self.request.user)

    def perform_create(self, serializer):
        mart = serializer.save(owner=self.request.user)
        if not Mart.objects.filter(owner=self.request.user, is_default=True).exists():
            mart.is_default = True
            mart.save(update_fields=['is_default'])


class VerifyExitView(APIView):
    """Staff: scan the customer's exit QR and authenticate the bill."""

    def post(self, request):
        payload = _parse_qr_payload(
            request.data.get('qr')
            or request.data.get('payload')
            or request.data
        )
        if payload.get('type') and payload.get('type') != EXIT_QR_TYPE:
            return Response(
                {'detail': 'This is not a ScanGO exit verification QR.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        visit_id = payload.get('visit_id') or payload.get('token') or ''
        receipt = payload.get('receipt_code') or ''
        visit = None
        qs = CustomerVisit.objects.select_related(
            'mart', 'order'
        ).prefetch_related('order__items')
        if visit_id:
            visit = qs.filter(token=visit_id, mart__owner=request.user).first()
        if visit is None and receipt:
            visit = qs.filter(
                order__receipt_code=receipt, mart__owner=request.user
            ).first()
        if visit is None:
            return Response(
                {'detail': 'Exit pass not found for this mart.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        if visit.status == CustomerVisit.Status.SHOPPING:
            return Response(
                {'detail': 'Customer has not completed payment yet.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if visit.status == CustomerVisit.Status.LEFT:
            return Response(
                {
                    'detail': 'This exit pass was already used. Customer has left.',
                    'already_verified': True,
                    'visit': CustomerVisitSerializer(visit).data,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        now = timezone.now()
        if visit.status != CustomerVisit.Status.VERIFIED:
            visit.status = CustomerVisit.Status.VERIFIED
            visit.verified_at = now
            visit.save(update_fields=['status', 'verified_at', 'updated_at'])
            if visit.order_id:
                order = visit.order
                order.status = 'completed'
                order.verified_at = now
                order.updated_at = now
                order.save(update_fields=['status', 'verified_at', 'updated_at'])
            visit = qs.get(pk=visit.pk)
        return Response(
            {
                'ok': True,
                'message': 'Exit QR authenticated. Customer may leave the store.',
                'visit': CustomerVisitSerializer(visit).data,
                'bill': visit.exit_payload(),
            }
        )
