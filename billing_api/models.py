import calendar
from datetime import timedelta
import json
import uuid

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone

DEFAULT_RECEIPT_FOOTER = 'Thankyou , Visit again!!!'
MART_QR_TYPE = 'scango_mart_v1'
EXIT_QR_TYPE = 'scango_exit_v1'
FREE_TRIAL_DAYS = 11
FREE_TRIAL_PLAN_CODE = 'free-trial'


def add_calendar_months(dt, months=1):
    """Add exact calendar months, clamping month-end days (e.g. Jan 31 -> Feb 28)."""
    month_index = (dt.month - 1) + months
    year = dt.year + month_index // 12
    month = month_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return dt.replace(year=year, month=month, day=min(dt.day, last_day))


def add_plan_duration(dt, plan):
    """Return exact +1 calendar year for yearly plans or +1 calendar month for monthly plans."""
    code = (plan.code or '').lower()
    if plan.duration_days >= 180 or 'year' in code:
        return add_calendar_months(dt, 12)
    return add_calendar_months(dt, 1)


class SubscriptionPlan(models.Model):
    """Global plans managed by super admin — shown to all shop owners."""

    name = models.CharField(max_length=120)
    code = models.SlugField(unique=True)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    duration_days = models.PositiveIntegerField(default=30)
    description = models.TextField(blank=True, default='')
    features = models.TextField(
        blank=True,
        default='',
        help_text='One feature per line',
    )
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['sort_order', 'price']

    def __str__(self):
        return self.name

    def features_list(self):
        return [f.strip() for f in self.features.splitlines() if f.strip()]


class ShopSubscription(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        EXPIRED = 'expired', 'Expired'
        TRIAL = 'trial', 'Trial'
        CANCELLED = 'cancelled', 'Cancelled'

    owner = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='subscription',
    )
    plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.PROTECT,
        related_name='subscriptions',
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.ACTIVE
    )
    starts_at = models.DateField()
    expires_at = models.DateField()
    notes = models.TextField(blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.owner.username} → {self.plan.name}'

    @property
    def is_valid(self):
        today = timezone.localdate()
        if self.status in (self.Status.ACTIVE, self.Status.CANCELLED):
            return self.expires_at >= today
        if self.status == self.Status.TRIAL:
            # On the 0th day (expires_at == today), the free trial has ended.
            return self.expires_at > today
        return False

    @property
    def days_left(self):
        today = timezone.localdate()
        if self.expires_at <= today:
            return 0
        return (self.expires_at - today).days


def ensure_free_trial(owner, days=FREE_TRIAL_DAYS):
    """Assign an 11-day free trial if the shop owner has no subscription yet."""
    existing = (
        ShopSubscription.objects.select_related('plan')
        .filter(owner=owner)
        .first()
    )
    if existing is not None:
        return existing

    plan, _ = SubscriptionPlan.objects.get_or_create(
        code=FREE_TRIAL_PLAN_CODE,
        defaults={
            'name': f'Free Trial ({days} Days)',
            'price': 0,
            'duration_days': days,
            'description': f'Full access free trial for {days} days.',
            'features': 'Unlimited billing\nBarcode scanning & labels\nUdhar (Khata)\nSales analytics',
            'is_active': False,
            'sort_order': 0,
        },
    )
    today = timezone.localdate()
    return ShopSubscription.objects.create(
        owner=owner,
        plan=plan,
        status=ShopSubscription.Status.TRIAL,
        starts_at=today,
        expires_at=today + timedelta(days=days),
        notes=f'Auto-assigned {days}-day free trial.',
    )


class ShopDetails(models.Model):
    owner = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='shop_details',
    )
    name = models.CharField(max_length=200, blank=True, default='')
    address_line1 = models.CharField(max_length=300, blank=True, default='')
    address_line2 = models.CharField(max_length=300, blank=True, default='')
    phone_number = models.CharField(max_length=30, blank=True, default='')
    upi_id = models.CharField(max_length=120, blank=True, default='')
    footer_text = models.CharField(
        max_length=300,
        blank=True,
        default=DEFAULT_RECEIPT_FOOTER,
    )
    gst_no = models.CharField(max_length=50, blank=True, default='')
    fssai_no = models.CharField(max_length=50, blank=True, default='')
    qr_image = models.ImageField(upload_to='shop_qr/', blank=True, null=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name or f'Shop of {self.owner.username}'

    def apply_owner_defaults(self, save=True):
        """
        Prefill from shop owner profile:
        - name ← shop_display_name
        - phone ← phone
        - footer ← shared default for all owners (if empty)
        """
        owner = self.owner
        changed = False
        if not (self.name or '').strip() and (owner.shop_display_name or '').strip():
            self.name = owner.shop_display_name.strip()
            changed = True
        if not (self.phone_number or '').strip() and (owner.phone or '').strip():
            self.phone_number = owner.phone.strip()
            changed = True
        if not (self.footer_text or '').strip():
            self.footer_text = DEFAULT_RECEIPT_FOOTER
            changed = True
        if changed and save:
            self.save()
        return self

    def ensure_default_mart(self):
        """Every shop gets one default mart so customer QR always exists."""
        existing = self.owner.marts.filter(is_default=True).first()
        if existing:
            return existing
        first = self.owner.marts.order_by('created_at').first()
        if first:
            first.is_default = True
            first.save(update_fields=['is_default'])
            return first
        return Mart.objects.create(
            owner=self.owner,
            name=self.name or self.owner.shop_display_name or self.owner.username,
            address_line1=self.address_line1,
            address_line2=self.address_line2,
            phone_number=self.phone_number,
            city='',
            is_default=True,
            is_active=True,
        )


class LowStockSetting(models.Model):
    owner = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='low_stock_setting',
    )
    threshold = models.PositiveIntegerField(default=5)

    def __str__(self):
        return f'{self.owner.username}: ≤{self.threshold}'


class Product(models.Model):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='products',
    )
    client_id = models.CharField(
        max_length=64,
        help_text='UUID from Flutter client',
    )
    name = models.CharField(max_length=255)
    barcode = models.CharField(max_length=128, blank=True, default='')
    price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    mrp = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    cost_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    stock = models.IntegerField(default=0)
    # Optional per-shop image override; NEVER modifies GlobalProduct.
    custom_image = models.ImageField(
        upload_to='shop_product_images/', blank=True, null=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [('owner', 'client_id')]
        indexes = [
            models.Index(fields=['owner', 'barcode']),
        ]

    def __str__(self):
        return self.name


class Order(models.Model):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='orders',
    )
    client_id = models.CharField(max_length=64)
    store_id = models.CharField(max_length=64, blank=True, default='')
    checkout_session_id = models.CharField(max_length=64, blank=True, default='')
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status = models.CharField(max_length=40, default='completed')
    receipt_code = models.CharField(max_length=64, blank=True, default='')
    customer_name = models.CharField(max_length=200, blank=True, default='')
    customer_phone = models.CharField(max_length=40, blank=True, default='')
    payment_method = models.CharField(max_length=40, blank=True, default='')
    source = models.CharField(max_length=20, default='pos')
    verified_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField()
    updated_at = models.DateTimeField()

    class Meta:
        unique_together = [('owner', 'client_id')]
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.client_id} ({self.total_amount})'


class OrderItem(models.Model):
    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name='items'
    )
    product_client_id = models.CharField(max_length=64, blank=True, default='')
    product_name = models.CharField(max_length=255)
    barcode = models.CharField(max_length=128, blank=True, default='')
    price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    mrp = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    cost_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    quantity = models.PositiveIntegerField(default=1)

    def __str__(self):
        return f'{self.product_name} x{self.quantity}'


class Mart(models.Model):
    """Physical store location. One shop owner can run many marts."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='marts',
    )
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=200)
    address_line1 = models.CharField(max_length=300, blank=True, default='')
    address_line2 = models.CharField(max_length=300, blank=True, default='')
    city = models.CharField(max_length=120, blank=True, default='')
    phone_number = models.CharField(max_length=30, blank=True, default='')
    is_active = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_default', 'name']

    def __str__(self):
        return f'{self.name} ({self.code})'

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = self._generate_code()
        super().save(*args, **kwargs)
        if self.is_default:
            Mart.objects.filter(owner=self.owner).exclude(pk=self.pk).update(
                is_default=False
            )

    def _generate_code(self):
        prefix = ''.join(ch for ch in (self.name or 'MART').upper() if ch.isalnum())
        prefix = (prefix[:6] or 'MART')
        for _ in range(12):
            candidate = f'{prefix}-{uuid.uuid4().hex[:6].upper()}'
            if not Mart.objects.filter(code=candidate).exists():
                return candidate
        return f'MART-{uuid.uuid4().hex[:8].upper()}'

    def qr_payload(self):
        shop = getattr(self.owner, 'shop_details', None)
        return {
            'type': MART_QR_TYPE,
            'mart_id': str(self.public_id),
            'code': self.code,
            'name': self.name,
            'city': self.city,
            'address': ' '.join(
                part for part in (self.address_line1, self.address_line2) if part
            ).strip(),
            'phone': self.phone_number,
            'shop_name': (shop.name if shop else '') or self.owner.shop_display_name,
        }

    def qr_payload_json(self):
        return json.dumps(self.qr_payload(), separators=(',', ':'))


class CustomerVisit(models.Model):
    class Status(models.TextChoices):
        SHOPPING = 'shopping', 'Shopping'
        PAID = 'paid', 'Paid'
        VERIFIED = 'verified', 'Verified'
        LEFT = 'left', 'Left store'

    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    mart = models.ForeignKey(Mart, on_delete=models.CASCADE, related_name='visits')
    customer_name = models.CharField(max_length=200, blank=True, default='')
    customer_phone = models.CharField(max_length=40, blank=True, default='')
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.SHOPPING
    )
    order = models.OneToOneField(
        Order,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='customer_visit',
    )
    paid_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    left_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['token']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f'{self.mart.code} visit {self.token}'

    def exit_payload(self):
        order = self.order
        items = []
        total = 0
        if order:
            total = float(order.total_amount)
            for item in order.items.all():
                amount = float(item.price) * item.quantity
                items.append(
                    {
                        'name': item.product_name,
                        'quantity': item.quantity,
                        'price': float(item.price),
                        'amount': round(amount, 2),
                    }
                )
        return {
            'type': EXIT_QR_TYPE,
            'visit_id': str(self.token),
            'order_id': order.client_id if order else '',
            'receipt_code': (order.receipt_code if order else '') or '',
            'mart_id': str(self.mart.public_id),
            'mart_code': self.mart.code,
            'mart_name': self.mart.name,
            'customer_name': self.customer_name,
            'items': items,
            'total_amount': total,
            'paid_at': self.paid_at.isoformat() if self.paid_at else None,
            'status': self.status,
        }

    def exit_payload_json(self):
        return json.dumps(self.exit_payload(), separators=(',', ':'))

    def mark_left(self):
        self.status = self.Status.LEFT
        self.left_at = timezone.now()
        self.save(update_fields=['status', 'left_at', 'updated_at'])


class GlobalProduct(models.Model):
    """
    Shared master product catalog available to ALL mart owners and guests.
    Imported from master_kirana_mart_catalog_embedded_images.xlsx.
    """

    barcode = models.CharField(max_length=128, unique=True, db_index=True)
    name = models.CharField(max_length=500, db_index=True)
    image = models.ImageField(
        upload_to='global_products/', blank=True, null=True
    )
    brand = models.CharField(
        max_length=200, blank=True, default='', db_index=True
    )
    quantity_label = models.CharField(
        max_length=120, blank=True, default='', verbose_name='Quantity'
    )
    department = models.CharField(
        max_length=150, blank=True, default='', db_index=True
    )
    sub_category = models.CharField(
        max_length=200, blank=True, default='', db_index=True
    )
    market = models.CharField(max_length=120, blank=True, default='')
    countries = models.CharField(max_length=300, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name', 'barcode']
        indexes = [
            models.Index(fields=['department', 'sub_category']),
            models.Index(fields=['brand']),
        ]
        verbose_name = 'Global Product'
        verbose_name_plural = 'Global Products'

    def __str__(self):
        return f'{self.name} ({self.barcode})'


class SubscriptionPayment(models.Model):
    """Tracks every Cashfree order & payment for subscription activations."""

    class Status(models.TextChoices):
        CREATED = 'created', 'Created'
        PAID = 'paid', 'Paid'
        FAILED = 'failed', 'Failed'

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='subscription_payments',
    )
    plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.PROTECT,
        related_name='payments',
    )
    order_id = models.CharField(max_length=100, unique=True)
    payment_session_id = models.CharField(max_length=255, blank=True, default='')
    cf_payment_id = models.CharField(
        max_length=100, blank=True, default='', db_index=True
    )
    environment = models.CharField(max_length=20, default='SANDBOX')
    amount_paise = models.PositiveIntegerField()
    currency = models.CharField(max_length=10, default='INR')
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.CREATED
    )
    failure_reason = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.owner.username} · {self.plan.code} · {self.status}'

    def activate_subscription(self, cf_payment_id='', is_renewal=False):
        """Idempotently mark payment paid and activate/extend ShopSubscription."""
        with transaction.atomic():
            locked = (
                SubscriptionPayment.objects.select_for_update()
                .select_related('owner', 'plan')
                .get(pk=self.pk)
            )
            if locked.status == self.Status.PAID:
                return ShopSubscription.objects.select_related('plan').get(
                    owner=locked.owner
                )

            locked.status = self.Status.PAID
            if cf_payment_id:
                locked.cf_payment_id = str(cf_payment_id)
            locked.paid_at = timezone.now()
            locked.failure_reason = ''
            locked.save(
                update_fields=[
                    'status',
                    'cf_payment_id',
                    'paid_at',
                    'failure_reason',
                    'updated_at',
                ]
            )

            today = timezone.localdate()
            existing = (
                ShopSubscription.objects.select_for_update()
                .filter(owner=locked.owner)
                .first()
            )
            if (
                is_renewal
                and existing is not None
                and existing.status == ShopSubscription.Status.ACTIVE
                and existing.expires_at > today
            ):
                base_date = existing.expires_at
                starts_at = existing.starts_at
            else:
                base_date = today
                starts_at = today

            expires_at = add_plan_duration(base_date, locked.plan)
            sub, _ = ShopSubscription.objects.update_or_create(
                owner=locked.owner,
                defaults={
                    'plan': locked.plan,
                    'status': ShopSubscription.Status.ACTIVE,
                    'starts_at': starts_at,
                    'expires_at': expires_at,
                    'notes': f'Paid via Cashfree ({locked.cf_payment_id or locked.order_id})',
                },
            )
            return ShopSubscription.objects.select_related('plan').get(pk=sub.pk)
