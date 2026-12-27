from django.db import migrations


MONTHLY_CODE = 'monthly-99'
YEARLY_CODE = 'yearly-949'


def set_two_plans(apps, schema_editor):
    SubscriptionPlan = apps.get_model('billing_api', 'SubscriptionPlan')
    ShopSubscription = apps.get_model('billing_api', 'ShopSubscription')

    monthly, _ = SubscriptionPlan.objects.update_or_create(
        code=MONTHLY_CODE,
        defaults={
            'name': 'Monthly Plan',
            'price': '99.00',
            'duration_days': 30,
            'description': 'Full billing & shop management for 1 month.',
            'features': '\n'.join([
                'Unlimited billing & receipts',
                'Barcode scanning & label printing',
                'Udhar (Khata) tracking',
                'Sales & profit analytics',
                'WhatsApp PDF bills & cloud sync',
            ]),
            'is_active': True,
            'sort_order': 1,
        },
    )

    yearly, _ = SubscriptionPlan.objects.update_or_create(
        code=YEARLY_CODE,
        defaults={
            'name': 'Yearly Plan',
            'price': '949.00',
            'duration_days': 365,
            'description': 'Best value — save ₹239 every year (12 months access).',
            'features': '\n'.join([
                'Everything in Monthly Plan',
                'Save ₹239 compared to monthly',
                'Full 1 year access',
                'Priority support & cloud sync',
            ]),
            'is_active': True,
            'sort_order': 2,
        },
    )

    # Reassign any existing subscriptions from old plans before removing them.
    old_plans = SubscriptionPlan.objects.exclude(
        code__in=[MONTHLY_CODE, YEARLY_CODE, 'free-trial']
    )
    for old_plan in old_plans:
        target = yearly if old_plan.duration_days >= 180 else monthly
        ShopSubscription.objects.filter(plan=old_plan).update(plan=target)

    # Deactivate any stray active plans and remove old unused plans.
    old_plans.delete()


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ('billing_api', '0005_product_custom_image'),
    ]

    operations = [
        migrations.RunPython(set_two_plans, noop_reverse),
    ]
