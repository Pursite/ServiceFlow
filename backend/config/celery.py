import os

from apps.notifications.tasks import register_delivery_task
from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("serviceflow")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


def check_otp_delivery_guard(request):
    from apps.accounts.security.delivery_guard import check_delivery_guard

    return check_delivery_guard(request)


def check_invitation_delivery_guard(request):
    from apps.tenants.delivery import check_delivery_guard

    return check_delivery_guard(request)


def check_booking_delivery_guard(request):
    from apps.bookings.delivery import check_delivery_guard

    return check_delivery_guard(request)


def check_financial_delivery_guard(request):
    from apps.wallets.delivery import check_delivery_guard

    return check_delivery_guard(request)


def check_payment_delivery_guard(request):
    from apps.payments.delivery import check_delivery_guard

    return check_delivery_guard(request)


register_delivery_task(
    app,
    check_otp_delivery_guard,
    check_invitation=check_invitation_delivery_guard,
    check_booking=check_booking_delivery_guard,
    check_financial=check_financial_delivery_guard,
    check_payment=check_payment_delivery_guard,
)
