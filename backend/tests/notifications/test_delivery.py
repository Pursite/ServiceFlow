import socket
from pathlib import Path
from smtplib import SMTPDataError
from uuid import UUID

import pytest
from apps.notifications.adapters.email import DjangoEmailProvider
from apps.notifications.adapters.fake import FakeSMSProvider
from apps.notifications.contracts import DeliveryOutcome, SMSMessage
from apps.notifications.provider_settings import FILE_EMAIL_BACKEND, LOCMEM_EMAIL_BACKEND
from apps.notifications.rendering import EmailTemplate, SMSTemplate, render_email, render_sms
from django.core import mail

DELIVERY_ID = UUID("4f8d24b6-a2eb-4f04-bc3a-9acf15486238")
OTP = "012345"


@pytest.fixture(autouse=True)
def forbid_network(monkeypatch):
    def reject_connection(*args, **kwargs):
        pytest.fail("Delivery foundations must not contact the network in unit tests.")

    monkeypatch.setattr(socket, "create_connection", reject_connection)
    monkeypatch.setattr(socket.socket, "connect", reject_connection)
    monkeypatch.setattr(socket.socket, "connect_ex", reject_connection)


@pytest.fixture
def sms_context():
    return {
        "delivery_id": DELIVERY_ID,
        "destination": "+12025550123",
        "app_name": "ServiceFlow",
        "code": OTP,
        "expiration_minutes": 5,
    }


@pytest.fixture
def email_context():
    return {
        "delivery_id": DELIVERY_ID,
        "destination": "customer@example.invalid",
        "app_name": "ServiceFlow",
        "code": OTP,
        "expiration_minutes": 5,
    }


def test_raw_sms_content(sms_context):
    message = render_sms(**sms_context, template=SMSTemplate.PHONE_LOGIN, locale="en")
    assert (
        message.text
        == "ServiceFlow login code: 012345. Valid for 5 min from request. Do not share it."
    )
    assert message.approved_template is None


@pytest.mark.parametrize("template", list(SMSTemplate))
def test_persian_sms_templates_render_unicode(template, sms_context):
    message = render_sms(**sms_context, template=template, locale="fa")
    assert message.text is not None
    assert "کد" in message.text
    assert "ServiceFlow" in message.text
    assert OTP in message.text
    assert "5 دقیقه" in message.text


def test_approved_sms_has_only_allowlisted_variables(sms_context):
    message = render_sms(
        **sms_context,
        template=SMSTemplate.SET_PASSWORD,
        locale="fa",
        approved_templates={(SMSTemplate.SET_PASSWORD, "fa"): "approved-password-fa"},
    )
    assert message.text is None
    assert message.approved_template.provider_template_id == "approved-password-fa"
    assert dict(message.approved_template.variables) == {
        "app_name": "ServiceFlow",
        "code": OTP,
        "expiration_minutes": "5",
    }
    assert OTP not in repr(message.approved_template)
    assert OTP not in repr(message)
    assert sms_context["destination"] not in repr(message)


def test_missing_provider_template_cannot_fall_back_to_raw_text(sms_context):
    with pytest.raises(ValueError, match="no approved template"):
        render_sms(
            **sms_context, template=SMSTemplate.CHANGE_PHONE, locale="fa", approved_templates={}
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"code": "12345"},
        {"code": "۱۲۳۴۵۶"},
        {"code": "012345\n"},
        {"expiration_minutes": -1},
        {"expiration_minutes": True},
        {"app_name": "header\nInjection"},
        {"locale": "../en"},
        {"template": "../phone_login"},
    ],
)
def test_rejects_unapproved_sms_context(sms_context, overrides):
    arguments = {**sms_context, "template": SMSTemplate.PHONE_LOGIN, "locale": "en", **overrides}
    with pytest.raises(ValueError):
        render_sms(**arguments)


def test_sms_message_requires_one_transport_representation():
    with pytest.raises(ValueError, match="exactly one"):
        SMSMessage(DELIVERY_ID, "+12025550123", "phone_login", "en")


@pytest.mark.parametrize("outcome", list(DeliveryOutcome))
def test_fake_sms_provider_delivers_only_on_acceptance(sms_context, outcome):
    provider = FakeSMSProvider(outcome)
    message = render_sms(**sms_context, template=SMSTemplate.PHONE_LOGIN, locale="en")
    assert provider.send(message) == outcome
    assert provider.messages == ([message] if outcome == DeliveryOutcome.ACCEPTED else [])


def test_email_subject_plaintext_html_and_safe_repr(email_context):
    message = render_email(**email_context, template=EmailTemplate.CONFIRM_EMAIL, locale="en")
    assert message.subject == "ServiceFlow | Confirm your email address"
    assert "verification code is 012345" in message.text
    assert "<strong>012345</strong>" in message.html
    assert OTP not in repr(message)
    assert email_context["destination"] not in repr(message)


def test_email_notice_forbids_otp_and_renders_persian(email_context):
    with pytest.raises(ValueError, match="cannot include"):
        render_email(**email_context, template=EmailTemplate.SECURITY_NOTICE, locale="fa")
    message = render_email(
        delivery_id=DELIVERY_ID,
        destination=email_context["destination"],
        template=EmailTemplate.SECURITY_NOTICE,
        locale="fa",
        app_name="ServiceFlow",
    )
    assert "اطلاعیه امنیتی حساب" in message.subject
    assert 'lang="fa" dir="rtl"' in message.html
    assert OTP not in message.text


def _email_adapter(settings):
    from apps.notifications.provider_settings import EmailSettings

    return DjangoEmailProvider(
        EmailSettings(
            enabled=settings.EMAIL_ENABLED,
            backend=settings.EMAIL_BACKEND,
            file_path=Path(settings.EMAIL_FILE_PATH),
            from_address=settings.DEFAULT_FROM_EMAIL,
        )
    )


def test_locmem_email_has_both_message_parts(settings, email_context):
    settings.EMAIL_BACKEND = LOCMEM_EMAIL_BACKEND
    settings.EMAIL_ENABLED = True
    message = render_email(**email_context, template=EmailTemplate.CONFIRM_EMAIL, locale="en")
    assert _email_adapter(settings).send(message) == DeliveryOutcome.ACCEPTED
    sent = mail.outbox[-1]
    assert sent.subject == message.subject
    assert sent.body == message.text
    assert sent.alternatives == [(message.html, "text/html")]


def test_file_email_is_visible_outside_worker_memory(settings, email_context, tmp_path):
    settings.EMAIL_BACKEND = FILE_EMAIL_BACKEND
    settings.EMAIL_FILE_PATH = tmp_path
    settings.EMAIL_ENABLED = True
    message = render_email(**email_context, template=EmailTemplate.CONFIRM_EMAIL, locale="en")
    assert _email_adapter(settings).send(message) == DeliveryOutcome.ACCEPTED
    (capture,) = tmp_path.iterdir()
    contents = capture.read_text()
    assert message.subject in contents
    assert OTP in contents


@pytest.mark.parametrize(
    ("stage", "expected"),
    [("open", DeliveryOutcome.RETRYABLE_REJECTION), ("send", DeliveryOutcome.UNKNOWN)],
)
def test_email_timeout_classification(settings, email_context, monkeypatch, stage, expected):
    settings.EMAIL_BACKEND = LOCMEM_EMAIL_BACKEND
    settings.EMAIL_ENABLED = True
    connection = mail.get_connection()

    def provider_timeout(*args):
        raise TimeoutError("Synthetic transport timeout.")

    method = "open" if stage == "open" else "send_messages"
    monkeypatch.setattr(connection, method, provider_timeout)
    monkeypatch.setattr(
        "apps.notifications.adapters.email.get_connection", lambda **kwargs: connection
    )
    message = render_email(**email_context, template=EmailTemplate.CONFIRM_EMAIL, locale="en")
    assert _email_adapter(settings).send(message) == expected


@pytest.mark.parametrize(
    ("status", "expected"),
    [(451, DeliveryOutcome.RETRYABLE_REJECTION), (550, DeliveryOutcome.PERMANENT_REJECTION)],
)
def test_explicit_smtp_rejection_is_classified(
    settings, email_context, monkeypatch, status, expected
):
    settings.EMAIL_BACKEND = LOCMEM_EMAIL_BACKEND
    settings.EMAIL_ENABLED = True
    connection = mail.get_connection()

    def reject_message(*args):
        raise SMTPDataError(status, b"synthetic provider response")

    monkeypatch.setattr(connection, "send_messages", reject_message)
    monkeypatch.setattr(
        "apps.notifications.adapters.email.get_connection", lambda **kwargs: connection
    )
    message = render_email(**email_context, template=EmailTemplate.CONFIRM_EMAIL, locale="en")
    assert _email_adapter(settings).send(message) == expected


def test_disabled_email_never_opens_connection(settings, email_context, monkeypatch):
    settings.EMAIL_ENABLED = False

    def unexpected_connection(**kwargs):
        pytest.fail("A disabled email adapter must not open a connection.")

    monkeypatch.setattr("apps.notifications.adapters.email.get_connection", unexpected_connection)
    message = render_email(**email_context, template=EmailTemplate.CONFIRM_EMAIL, locale="en")
    assert _email_adapter(settings).send(message) == DeliveryOutcome.PERMANENT_REJECTION


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    (
        (201, b'{"sid":"SMtest","status":"queued"}', DeliveryOutcome.ACCEPTED),
        (201, b'{"sid":"SMtest","status":"failed"}', DeliveryOutcome.UNKNOWN),
        (201, b"invalid JSON", DeliveryOutcome.UNKNOWN),
        (302, b"", DeliveryOutcome.UNKNOWN),
        (400, b"", DeliveryOutcome.PERMANENT_REJECTION),
        (429, b"", DeliveryOutcome.RETRYABLE_REJECTION),
        (503, b"", DeliveryOutcome.UNKNOWN),
        (None, b"", DeliveryOutcome.UNKNOWN),
    ),
)
def test_twilio_submits_only_to_pinned_origin_and_classifies_outcomes(
    sms_context,
    settings,
    monkeypatch,
    status,
    body,
    expected,
):
    from dataclasses import replace
    from unittest.mock import Mock
    from urllib.parse import parse_qs

    from apps.notifications.adapters.twilio import TwilioSMSProvider

    settings.SMS = replace(
        settings.SMS,
        api_key="fake-test-key",
        api_secret="fake-test-secret",
        sender_id="ServiceFlow",
        twilio_account_sid="AC" + "0" * 32,
        twilio_allowed_regions=frozenset({"US"}),
    )
    transport = Mock()
    connection = transport.return_value
    if status is None:
        connection.getresponse.side_effect = TimeoutError
    else:
        connection.getresponse.return_value.status = status
        connection.getresponse.return_value.read.return_value = body
    monkeypatch.setattr("apps.notifications.adapters.twilio.HTTPSConnection", transport)
    message = render_sms(**sms_context, template=SMSTemplate.PHONE_LOGIN, locale="fa")
    assert TwilioSMSProvider(settings.SMS).send(message) == expected
    transport.assert_called_once_with("api.twilio.com", timeout=settings.SMS.timeout)
    method, path, content, headers = connection.request.call_args.args
    assert method == "POST"
    assert path == f"/2010-04-01/Accounts/{settings.SMS.twilio_account_sid}/Messages.json"
    assert parse_qs(content) == {
        "To": [message.destination],
        "From": ["ServiceFlow"],
        "Body": [message.text],
    }
    assert headers["Authorization"].startswith("Basic ")
    connection.close.assert_called_once()


def test_twilio_does_not_submit_unsupported_destinations(sms_context, settings):
    from dataclasses import replace

    from apps.notifications.adapters.twilio import TwilioSMSProvider

    settings.SMS = replace(settings.SMS, twilio_allowed_regions=frozenset({"DE"}))
    message = render_sms(**sms_context, template=SMSTemplate.PHONE_LOGIN, locale="en")
    assert TwilioSMSProvider(settings.SMS).send(message) == DeliveryOutcome.PERMANENT_REJECTION
