from uuid import UUID

TASK_NAME = "notifications.deliver"
QUEUE = "notifications"


def register_delivery_task(
    app,
    check_guard,
    *,
    check_invitation=None,
    check_booking=None,
    check_financial=None,
    check_payment=None,
):
    """Wire one guard at project setup without importing Accounts into Notifications."""

    @app.task(name=TASK_NAME, ignore_result=True, shared=False)
    def deliver_notification(delivery_id):
        from django.conf import settings

        from .worker import process_delivery

        if not settings.NOTIFICATIONS_DISPATCH_ENABLED:
            return
        try:
            identifier = UUID(delivery_id)
        except ValueError, TypeError, AttributeError:
            return
        if (
            check_invitation is None
            and check_booking is None
            and check_financial is None
            and check_payment is None
        ):
            process_delivery(identifier, check_guard=check_guard)
        else:
            process_delivery(
                identifier,
                check_guard=check_guard,
                check_invitation=check_invitation,
                check_booking=check_booking,
                check_financial=check_financial,
                **({"check_payment": check_payment} if check_payment else {}),
            )

    return deliver_notification
