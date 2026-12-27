from django.contrib.auth.models import AbstractUser
from django.db import models


class ShopOwner(AbstractUser):
    """
    Each shop owner logs in with username (login ID) + password.
    Created by super admin via Django admin.
    """

    shop_display_name = models.CharField(max_length=200, blank=True, default='')
    phone = models.CharField(max_length=20, blank=True, default='')
    is_shop_owner = models.BooleanField(default=True)
    must_change_password = models.BooleanField(default=False)

    class Meta:
        verbose_name = 'Shop Owner'
        verbose_name_plural = 'Shop Owners'

    def __str__(self):
        return self.username
