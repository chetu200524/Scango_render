from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'accounts'
    verbose_name = 'Shop Owners'

    def ready(self):
        # Ensure Groups is not shown under Authentication and Authorization.
        from django.contrib import admin
        from django.contrib.auth.models import Group

        try:
            admin.site.unregister(Group)
        except admin.sites.NotRegistered:
            pass
