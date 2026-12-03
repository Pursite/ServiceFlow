from datetime import UTC

from django.db import DatabaseError
from django.utils.translation import get_language
from drf_spectacular.utils import extend_schema
from rest_framework import serializers as s
from rest_framework.response import Response

from apps.bookings.models import AdmissionMode, Booking
from apps.bookings.models import State as BookingState
from apps.scheduling.rate_limits import require_budget_for
from apps.scheduling.serializers import StrictSerializer
from apps.tenants import api as tenants
from apps.tenants.services import TenantError, fail
from apps.wallets.policy import deposit_amount, now_db

from . import services
from .configuration import checkout_enabled, config
from .models import Disposition, Method, PaymentApplication, PaymentIntent, Purpose, State


class Acknowledgement(StrictSerializer):
    terms_version = s.IntegerField(
        min_value=services.TERMS_VERSION, max_value=services.TERMS_VERSION
    )
    accepted_terms = s.BooleanField()

    def validate_accepted_terms(self, value):
        if not value:
            raise s.ValidationError("Acknowledge the payment terms.", code="required")
        return value


class TopUpInput(Acknowledgement):
    amount_tomans = s.RegexField(r"\A[1-9][0-9]{5,7}\Z", max_length=8)

    def validate_amount_tomans(self, value):
        try:
            return services.validate_top_up(int(value))
        except ValueError:
            raise s.ValidationError(
                "Enter an amount within the allowed range.", code="invalid"
            ) from None


class CheckoutInput(Acknowledgement):
    method = s.ChoiceField(choices=Method.values)


class PaymentOutput(s.Serializer):
    id = s.UUIDField()
    attempt_id = s.UUIDField()
    purpose = s.ChoiceField(choices=Purpose.values)
    method = s.ChoiceField(choices=Method.values)
    state = s.ChoiceField(
        choices=[*State.values, "CREDITED", "CONFIRMED", "RECONCILIATION_REQUIRED"]
    )
    disposition = s.ChoiceField(choices=Disposition.values, allow_null=True)
    amount_tomans = s.CharField()
    price_unit = s.CharField()
    booking_id = s.UUIDField(allow_null=True)
    created_at = s.DateTimeField(default_timezone=UTC)
    checkout_url = s.CharField(allow_null=True)
    revision = s.CharField()


class CheckoutOutput(s.Serializer):
    booking_id = s.UUIDField()
    total_tomans = s.CharField()
    deposit_tomans = s.CharField()
    remaining_tomans = s.CharField()
    price_unit = s.CharField()
    server_time = s.DateTimeField(default_timezone=UTC)
    hold_expires_at = s.DateTimeField(default_timezone=UTC)
    revision = s.CharField()
    methods = s.ListField(child=s.ChoiceField(choices=Method.values))
    terms_version = s.IntegerField()
    payment = PaymentOutput(allow_null=True)


class CapabilityOutput(s.Serializer):
    enabled = s.BooleanField()
    terms_version = s.IntegerField()
    minimum_tomans = s.CharField()
    maximum_tomans = s.CharField()


def _locale():
    return "fa" if get_language() == "fa" else "en"


def _available_gateway(amount):
    try:
        return services.gateway_profile(amount)
    except TenantError:
        return None


def view_attempt(attempt, *, reveal_link=False, evaluated_at=None):
    if not attempt:
        return None
    intent = attempt.intent
    application = PaymentApplication.objects.filter(receipt__attempt=attempt).first()
    checkout_url = None
    now = evaluated_at or now_db()
    if reveal_link and attempt.authority and attempt.state == State.AWAITING_CUSTOMER:
        profile = config().profiles.get(attempt.profile)
        booking = intent.booking
        if profile and (attempt.redirect_until is None or now < attempt.redirect_until):
            if not booking or (
                attempt.redirect_until
                and booking.state == BookingState.HELD
                and now < booking.hold_expires_at
            ):
                checkout_url = profile.redirect(attempt.authority, intent.pk)
    disposition = application.disposition if application else None
    state = {
        Disposition.BOOKING: "CONFIRMED",
        Disposition.TOP_UP: "CREDITED",
        Disposition.ALTERNATIVE_CREDIT: "CREDITED",
    }.get(disposition, attempt.state)
    if (
        not application
        and attempt.state == State.VERIFIED
        and attempt.cases.filter(resolved_at__isnull=True).exists()
    ):
        state = "RECONCILIATION_REQUIRED"
    return dict(
        id=intent.pk,
        attempt_id=attempt.pk,
        purpose=intent.purpose,
        method=attempt.method,
        state=state,
        disposition=disposition,
        amount_tomans=intent.amount_tomans,
        price_unit=intent.price_unit,
        booking_id=intent.booking_id,
        created_at=intent.created_at,
        checkout_url=checkout_url,
        revision=attempt.revision,
    )


def _response(attempt, status):
    return tenants.with_revision(
        PaymentOutput(view_attempt(attempt, reveal_link=True)).data, attempt.revision, status=status
    )


class PaymentView(tenants.PrivateView):
    def check_permissions(self, request):
        super().check_permissions(request)
        reading = request.method in ("GET", "HEAD")
        require_budget_for(
            request,
            namespace="payments",
            operation="read" if reading else "write",
            limits=(60, 240, 1200) if reading else (10, 60, 300),
        )

    def get_exception_handler(self):
        def handle(error, context):
            if isinstance(error, DatabaseError):
                error = TenantError("payment_unavailable", 503, retry_after=1)
            return tenants.api_exception(error, context)

        return handle


class TopUpView(PaymentView):
    @tenants.schema(CapabilityOutput)
    def get(self, request, tenant_id=None):
        if tenant_id:
            services._owner(tenant_id, request.user.pk)
        return Response(
            CapabilityOutput(
                {
                    "enabled": _available_gateway(100_000) is not None,
                    "terms_version": services.TERMS_VERSION,
                    "minimum_tomans": "100000",
                    "maximum_tomans": "10000000",
                }
            ).data
        )

    @extend_schema(request=TopUpInput, responses={200: PaymentOutput, 202: PaymentOutput})
    def post(self, request, tenant_id=None):
        data = tenants.validated(request, TopUpInput)
        attempt, replay = services.start_top_up(
            request,
            tenant_id,
            data["amount_tomans"],
            tenants.idempotency_key(request),
            locale=_locale(),
        )
        return _response(attempt, 200 if replay else 202)


class BookingCheckout(PaymentView):
    @tenants.schema(CheckoutOutput)
    def get(self, request, booking_id):
        booking = Booking.objects.filter(pk=booking_id, customer=request.user).first()
        if not booking:
            fail("not_found", 404)
        now = now_db()
        deposit = deposit_amount(booking.total_tomans)
        methods = []
        if (
            checkout_enabled()
            and booking.admission_mode == AdmissionMode.CHECKOUT
            and booking.state == BookingState.HELD
            and now < booking.hold_expires_at
        ):
            from apps.wallets.eligibility import is_restricted

            if not is_restricted(booking.tenant_id, now=now):
                methods.append(Method.WALLET)
                profile = _available_gateway(deposit)
                if profile and services.fits_before_initiation(
                    profile, booking.hold_expires_at, now, config().timeout
                ):
                    methods.append(Method.GATEWAY)
        attempt = _latest(PaymentIntent.objects.filter(booking=booking).first())
        return tenants.with_revision(
            CheckoutOutput(
                {
                    "booking_id": booking.pk,
                    "total_tomans": booking.total_tomans,
                    "deposit_tomans": deposit,
                    "remaining_tomans": booking.total_tomans - deposit,
                    "price_unit": booking.price_unit,
                    "server_time": now,
                    "hold_expires_at": booking.hold_expires_at,
                    "revision": booking.revision,
                    "methods": methods,
                    "terms_version": services.TERMS_VERSION,
                    "payment": view_attempt(attempt, reveal_link=True, evaluated_at=now),
                }
            ).data,
            booking.revision,
        )

    @extend_schema(
        request=CheckoutInput,
        responses={200: PaymentOutput, 201: PaymentOutput, 202: PaymentOutput},
    )
    def post(self, request, booking_id):
        data = tenants.validated(request, CheckoutInput)
        attempt, replay = services.start_booking(
            request,
            booking_id,
            data["method"],
            tenants.revision(request),
            tenants.idempotency_key(request),
            locale=_locale(),
        )
        return _response(
            attempt, 200 if replay else 201 if attempt.method == Method.WALLET else 202
        )


def _latest(intent):
    return (
        intent.attempts.select_related("intent__booking").order_by("-created_at", "-id").first()
        if intent
        else None
    )


class PaymentStatus(PaymentView):
    @tenants.schema(PaymentOutput)
    def get(self, request, identifier):
        attempt = _latest(services.authorized_intent(request.user, identifier))
        if not attempt:
            fail("not_found", 404)
        return _response(attempt, 200)


class RetryView(PaymentView):
    @extend_schema(request=None, responses={200: PaymentOutput, 202: PaymentOutput})
    def post(self, request, identifier):
        if request.data:
            fail("validation_error", 400)
        attempt, replay = services.recover(
            request, identifier, tenants.revision(request), tenants.idempotency_key(request)
        )
        return _response(attempt, 200 if replay else 202)


class HistoryOutput(s.Serializer):
    next = s.CharField(allow_null=True)
    previous = s.CharField(allow_null=True)
    results = PaymentOutput(many=True)


class PaymentHistory(PaymentView):
    pagination_class = tenants.TenantPagination
    query_fields = ("cursor",)

    @extend_schema(responses=HistoryOutput)
    def get(self, request, tenant_id=None):
        intents = PaymentIntent.objects.filter(payer=request.user)
        if tenant_id:
            services._owner(tenant_id, request.user.pk)
            intents = intents.filter(tenant_id=tenant_id, purpose=Purpose.TENANT_TOP_UP)
        else:
            intents = intents.exclude(purpose=Purpose.TENANT_TOP_UP)
        now = now_db()
        # Paginate intents so retry attempts do not duplicate customer history rows.
        items = [
            view_attempt(_latest(intent), evaluated_at=now)
            for intent in self.paginate_queryset(intents)
        ]
        return self.get_paginated_response(
            PaymentOutput([item for item in items if item], many=True).data
        )
