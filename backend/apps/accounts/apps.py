from django.apps import AppConfig
from django.contrib.admin.apps import AdminConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"


class SiteOwnerAdminConfig(AdminConfig):
    default_site = "apps.accounts.site_owner.SiteOwnerAdmin"
