from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import AdminPasswordChangeForm, AdminUserCreationForm
from django.contrib.auth.models import Group

from .models import ShopOwner


class NoPasswordRestrictionMixin:
    """Allow shop owners to use any password without validator restrictions."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if 'password1' in self.fields:
            self.fields['password1'].help_text = ''

    def validate_password_for_user(self, user, password_field_name='password2'):
        return None


class ShopOwnerCreationForm(NoPasswordRestrictionMixin, AdminUserCreationForm):
    class Meta(AdminUserCreationForm.Meta):
        model = ShopOwner


class ShopOwnerPasswordChangeForm(NoPasswordRestrictionMixin, AdminPasswordChangeForm):
    pass


# Hide Django's Groups from the admin (Authentication and Authorization).
try:
    admin.site.unregister(Group)
except admin.sites.NotRegistered:
    pass


@admin.register(ShopOwner)
class ShopOwnerAdmin(UserAdmin):
    """
    Only real shop owners — superusers / staff admins are never listed here.
    """

    add_form = ShopOwnerCreationForm
    change_password_form = ShopOwnerPasswordChangeForm

    list_display = (
        'username',
        'shop_display_name',
        'email',
        'phone',
        'is_active',
        'must_change_password',
    )
    list_filter = ('is_active', 'must_change_password')
    search_fields = ('username', 'shop_display_name', 'email', 'phone')
    ordering = ('username',)

    fieldsets = (
        (None, {'fields': ('username', 'password')}),
        (
            'Shop profile',
            {
                'fields': (
                    'shop_display_name',
                    'first_name',
                    'last_name',
                    'email',
                    'phone',
                )
            },
        ),
        (
            'Access',
            {
                'fields': (
                    'is_active',
                    'must_change_password',
                )
            },
        ),
    )
    add_fieldsets = (
        (
            None,
            {
                'classes': ('wide',),
                'fields': (
                    'username',
                    'usable_password',
                    'password1',
                    'password2',
                    'shop_display_name',
                    'phone',
                    'email',
                    'must_change_password',
                ),
            },
        ),
    )

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        # Never show Django superusers in Shop Owners.
        return qs.filter(is_superuser=False)

    def save_model(self, request, obj, form, change):
        # Shop owners created here are never superusers / staff.
        obj.is_shop_owner = True
        if not obj.is_superuser:
            obj.is_staff = False
        super().save_model(request, obj, form, change)

        # Keep Shop Details aligned with owner profile fields.
        from billing_api.models import DEFAULT_RECEIPT_FOOTER, ShopDetails

        shop, _ = ShopDetails.objects.get_or_create(owner=obj)
        if obj.shop_display_name:
            shop.name = obj.shop_display_name.strip()
        if obj.phone:
            shop.phone_number = obj.phone.strip()
        if not (shop.footer_text or '').strip():
            shop.footer_text = DEFAULT_RECEIPT_FOOTER
        shop.save()
