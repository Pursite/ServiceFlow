import re
from collections.abc import Mapping
from urllib.parse import urlsplit

from django.template.loader import render_to_string
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django.utils.translation import override

from apps.common.contacts import normalize_email_address, normalize_phone_number

from .contracts import (
    BOOKING_TEMPLATE,
    FINANCIAL_TEMPLATE,
    INVITATION_TEMPLATES,
    PAYMENT_TEMPLATE,
    ApprovedSMSTemplate,
    EmailMessage,
    EmailTemplate,
    FinancialNoticePurpose,
    SMSMessage,
    SMSTemplate,
)

SUPPORTED_LOCALES = frozenset({"en", "fa"})


EMAIL_SUBJECTS = {
    "en": {
        EmailTemplate.PASSWORD_RESET: "Reset your password",
        EmailTemplate.CONFIRM_EMAIL: "Confirm your email address",
        EmailTemplate.RECLAIM_EMAIL: "Reclaim your email address",
        EmailTemplate.CHANGE_EMAIL: "Verify your new email address",
        EmailTemplate.VERIFY_EMAIL_OWNER: "Verify your email for password recovery",
        EmailTemplate.SECURITY_NOTICE: "Account security notice",
        EmailTemplate.SUPPORT_ELEVATION: "ServiceFlow support access code",
    },
    "fa": {
        EmailTemplate.PASSWORD_RESET: "بازنشانی گذرواژه",
        EmailTemplate.CONFIRM_EMAIL: "نشانی ایمیل خود را تأیید کنید",
        EmailTemplate.RECLAIM_EMAIL: "نشانی ایمیل خود را بازیابی کنید",
        EmailTemplate.CHANGE_EMAIL: "نشانی ایمیل جدید را تأیید کنید",
        EmailTemplate.VERIFY_EMAIL_OWNER: "ایمیل خود را برای بازیابی گذرواژه تأیید کنید",
        EmailTemplate.SECURITY_NOTICE: "اطلاعیه امنیتی حساب",
        EmailTemplate.SUPPORT_ELEVATION: "کد دسترسی پشتیبانی سرویس‌فلو",
    },
}


def _branding(locale, app_name):
    if locale not in SUPPORTED_LOCALES:
        raise ValueError("Unsupported authentication message locale.")
    if (
        not isinstance(app_name, str)
        or not re.fullmatch(r"[\w -]{1,32}", app_name)
        or app_name != app_name.strip()
    ):
        raise ValueError("Invalid authentication message application name.")
    return {"app_name": app_name, "locale": locale, "direction": "rtl" if locale == "fa" else "ltr"}


def _otp_variables(code, expiration_minutes):
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("Authentication message requires a six-digit code.")
    if type(expiration_minutes) is not int or not 1 <= expiration_minutes <= 5:
        raise ValueError("Authentication message requires a bounded expiration.")
    return {"code": code, "expiration_minutes": expiration_minutes}


def render_localized(template, context):
    with override(context["locale"]):
        return render_to_string(template, context)


def render_sms(
    *,
    delivery_id,
    destination,
    template,
    locale,
    app_name,
    code,
    expiration_minutes,
    approved_templates: Mapping[tuple[SMSTemplate, str], str] | None = None,
):
    template = SMSTemplate(template)
    context = _branding(locale, app_name)
    context.update(_otp_variables(code, expiration_minutes))
    message = {
        "delivery_id": delivery_id,
        "destination": normalize_phone_number(destination),
        "template": template.value,
        "locale": locale,
    }
    if approved_templates is not None:
        provider_id = approved_templates.get((template, locale))
        if not provider_id or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", provider_id):
            raise ValueError("Provider has no approved template for this message and locale.")
        variables = tuple(
            (name, str(context[name])) for name in ("code", "expiration_minutes", "app_name")
        )
        return SMSMessage(**message, approved_template=ApprovedSMSTemplate(provider_id, variables))
    text = render_localized(f"notifications/sms/{locale}/{template.value}.txt", context).strip()
    return SMSMessage(**message, text=text)


def render_invitation_sms(*, delivery_id, destination, template, locale, app_name, landing_url):
    url = urlsplit(landing_url)
    if (
        template not in INVITATION_TEMPLATES
        or url.scheme not in {"https", "http"}
        or not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
        or url.path not in {"/app/invitations", "/signup"}
        or any(char.isspace() for char in landing_url)
    ):
        raise ValueError("Invalid invitation message.")
    context = _branding(locale, app_name)
    context["landing_url"] = landing_url
    return SMSMessage(
        delivery_id=delivery_id,
        destination=normalize_phone_number(destination),
        locale=locale,
        template=template,
        text=render_localized(f"notifications/sms/{locale}/{template}.txt", context).strip(),
    )


def render_email(
    *, delivery_id, destination, template, locale, app_name, code=None, expiration_minutes=None
):
    template = EmailTemplate(template)
    context = _branding(locale, app_name)
    is_otp = template != EmailTemplate.SECURITY_NOTICE
    if is_otp:
        context.update(_otp_variables(code, expiration_minutes))
    elif code is not None or expiration_minutes is not None:
        raise ValueError("Security notices cannot include verification codes.")
    context["title"] = EMAIL_SUBJECTS[locale][template]
    context["is_otp"] = is_otp
    path = f"notifications/email/{locale}/message"
    return EmailMessage(
        delivery_id=delivery_id,
        destination=normalize_email_address(destination),
        template=template.value,
        locale=locale,
        subject=f"{app_name} | {context['title']}",
        text=render_localized(f"{path}.txt", context).strip(),
        html=render_localized(f"{path}.html", context),
    )


def render_booking_message(
    *, delivery_id, destination, template, locale, app_name, appointments_url, channel
):
    url = urlsplit(appointments_url)
    if (
        template != BOOKING_TEMPLATE
        or url.scheme not in {"https", "http"}
        or not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
        or url.path != "/app/appointments"
        or any(char.isspace() for char in appointments_url)
    ):
        raise ValueError("Invalid booking notification.")
    context = _branding(locale, app_name)
    context["appointments_url"] = appointments_url
    path = f"notifications/booking/{locale}/message"
    text = render_localized(f"{path}.txt", context).strip()
    if channel == "sms":
        return SMSMessage(
            delivery_id, normalize_phone_number(destination), template, locale, text=text
        )
    subject = "Appointment update" if locale == "en" else "به‌روزرسانی نوبت"
    return EmailMessage(
        delivery_id,
        normalize_email_address(destination),
        template,
        locale,
        subject,
        text,
        render_localized(f"{path}.html", context),
    )


FINANCIAL_COPY = {
    FinancialNoticePurpose.TOP_UP: _(
        "Your verified top-up was credited to your ServiceFlow wallet."
    ),
    FinancialNoticePurpose.BOOKING_RETURN: _(
        "Your payment was verified, but the reservation could not be completed. The funds were credited to your personal ServiceFlow wallet."
    ),
    FinancialNoticePurpose.REFUND: _(
        "Your appointment deposit was returned to your ServiceFlow wallet."
    ),
    FinancialNoticePurpose.CUSTOMER_ASSESSMENT: _(
        "Your appointment deposit was returned. The business must settle the additional compensation within 48 hours of cancellation."
    ),
    FinancialNoticePurpose.OWNER_ASSESSMENT: _(
        "Settle the appointment compensation within 48 hours of cancellation."
    ),
    FinancialNoticePurpose.OWNER_NEGATIVE: _(
        "Settle the appointment compensation within 48 hours of cancellation. Your business wallet has a negative net balance."
    ),
    FinancialNoticePurpose.REMINDER: _(
        "An unpaid compensation obligation is within six hours of its deadline."
    ),
    FinancialNoticePurpose.OVERDUE: _(
        "Compensation is overdue. New bookings are unavailable until all overdue compensation is settled."
    ),
    FinancialNoticePurpose.CREDITED: _("Compensation was credited to your ServiceFlow wallet."),
    FinancialNoticePurpose.REOPENED: _(
        "All overdue compensation has been settled. The financial restriction on new bookings has been removed."
    ),
}


def render_financial_message(*, delivery_id, destination, template, locale, app_name, context):
    url = urlsplit(context.wallet_url)
    if (
        template not in (FINANCIAL_TEMPLATE, PAYMENT_TEMPLATE)
        or url.scheme not in {"https", "http"}
        or not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
        or any(char.isspace() for char in context.wallet_url)
        or (
            url.path != "/app/wallet"
            and not re.fullmatch(r"/app/businesses/[0-9a-f-]{36}", url.path)
            and not (
                template == PAYMENT_TEMPLATE
                and re.fullmatch(r"/app/payments/[0-9a-f-]{36}", url.path)
            )
        )
    ):
        raise ValueError("Invalid financial notification.")
    _branding(locale, app_name)
    with override(locale):
        subject = str(_("Wallet update"))
        label = str(_("Open ServiceFlow"))
        message = str(FINANCIAL_COPY[context.purpose])
    return EmailMessage(
        delivery_id,
        normalize_email_address(destination),
        template,
        locale,
        f"{app_name} | {subject}",
        f"{message}\n\n{label}: {context.wallet_url}",
        str(
            format_html(
                '<div lang="{}" dir="{}"><p>{}</p><p><a href="{}">{}</a></p></div>',
                locale,
                "rtl" if locale == "fa" else "ltr",
                message,
                context.wallet_url,
                label,
            )
        ),
    )
