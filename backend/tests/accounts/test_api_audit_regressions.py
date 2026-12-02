from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from apps.accounts.models import ChallengePurpose, RecoveryPurpose
from apps.accounts.security.repository import OtpContext
from apps.accounts.services import challenges, registration
from apps.accounts.services.authentication import FLOWS
from apps.accounts.services.errors import AccountError
from apps.notifications.contracts import ProviderUnavailable


def test_pending_flow_update_merges_latest_disjoint_flow(monkeypatch):
    original = {"id": "old"}
    replacement = {"id": "new"}
    other = {"id": "concurrent"}
    session = Mock()
    session.get.return_value = {ChallengePurpose.CONFIRM_EMAIL: original}
    stored = Mock()
    data = {FLOWS: {ChallengePurpose.CONFIRM_EMAIL: original, RecoveryPurpose.EMAIL: other}}
    monkeypatch.setattr(registration.transaction, "atomic", lambda **kwargs: nullcontext())
    monkeypatch.setattr(registration, "_lock_session", lambda request: (stored, data))

    registration._persist_flow(
        SimpleNamespace(session=session), ChallengePurpose.CONFIRM_EMAIL, replacement
    )

    assert session.encode.call_args.args[0][FLOWS] == {
        ChallengePurpose.CONFIRM_EMAIL: replacement,
        RecoveryPurpose.EMAIL: other,
    }
    stored.save.assert_called_once_with(update_fields=["session_data"])


def test_stale_flow_update_preserves_the_newer_flow(monkeypatch):
    stored = Mock()
    data = {FLOWS: {ChallengePurpose.CONFIRM_EMAIL: {"id": "newer"}}}
    request = SimpleNamespace(session={FLOWS: {ChallengePurpose.CONFIRM_EMAIL: {"id": "old"}}})
    monkeypatch.setattr(registration.transaction, "atomic", lambda **kwargs: nullcontext())
    monkeypatch.setattr(registration, "_lock_session", lambda request: (stored, data))

    with pytest.raises(AccountError, match="session_changed"):
        registration._persist_flow(request, ChallengePurpose.CONFIRM_EMAIL, {"id": "stale"})
    stored.save.assert_not_called()


def test_delivery_configuration_is_checked_before_lookup(monkeypatch):
    context = OtpContext(RecoveryPurpose.EMAIL, "a" * 64, "b" * 64)
    monkeypatch.setattr(registration, "context_for", lambda *args, **kwargs: context)
    monkeypatch.setattr(registration, "issue_permit", Mock())
    check = Mock(side_effect=ProviderUnavailable)
    lookup = Mock()
    monkeypatch.setattr(registration, "check_delivery_configuration", check)
    monkeypatch.setattr(registration, "user_for_contact", lookup)

    with pytest.raises(ProviderUnavailable):
        registration.start(None, RecoveryPurpose.EMAIL, "person@example.invalid")
    check.assert_called_once_with("email")
    lookup.assert_not_called()


def test_authenticated_resend_keeps_the_original_locale(monkeypatch):
    enqueue = Mock()
    monkeypatch.setattr(challenges, "enqueue_authorized_otp", enqueue)
    context = OtpContext(ChallengePurpose.CHANGE_PHONE, "a" * 64, "b" * 64, locale="fa")

    challenges.queue(None, context, "+989120000123", "en", resend="prior")
    assert enqueue.call_args.kwargs["locale"] == "fa"


def test_stale_resend_keeps_the_authorized_predecessor_for_expiry(monkeypatch):
    from dataclasses import asdict
    from uuid import uuid4

    from apps.accounts.security.repository import ResendUnavailable
    from django.utils import timezone

    prior, flow_id = uuid4(), uuid4()
    purpose = ChallengePurpose.PHONE_LOGIN
    context = OtpContext(purpose, "a" * 64, "b" * 64, phone_revision=0)
    flow = {
        "id": str(flow_id),
        "deadline": challenges.milliseconds(timezone.now()) + 120_000,
        "response": {"challenge_id": str(prior)},
        "context": asdict(context),
        "locale": "en",
    }
    monkeypatch.setattr(registration, "context_for", lambda *args: context)
    monkeypatch.setattr(registration, "_flow", lambda *args: flow)
    monkeypatch.setattr(registration, "issue_permit", lambda *args: SimpleNamespace(epoch=None))
    monkeypatch.setattr(registration, "_check_delivery", Mock())
    monkeypatch.setattr(registration.transaction, "atomic", lambda **kwargs: nullcontext())
    monkeypatch.setattr(registration, "fence_epoch", Mock())
    monkeypatch.setattr(registration, "phone_snapshot", lambda *args: 0)
    monkeypatch.setattr(registration, "user_for_contact", lambda *args: None)
    repository = Mock()
    repository.challenge_context.return_value = (context, "test")
    monkeypatch.setattr(registration, "security_repository", lambda: repository)
    monkeypatch.setattr(registration, "queue", Mock(side_effect=ResendUnavailable))
    persist = Mock()
    monkeypatch.setattr(registration, "_persist_flow", persist)

    response = registration.resend(None, purpose, "+989120000123", flow_id, prior)
    assert response["challenge_id"] != str(prior)
    updated = persist.call_args.args[2]
    assert updated["context"] == flow["context"]
    assert updated["redis_challenge"] == str(prior)
