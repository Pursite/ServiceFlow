from datetime import timedelta
from types import SimpleNamespace

import pytest
from apps.accounts.api.owner_identity import OwnerIdentityInput
from apps.accounts.models import OwnerIdentity, OwnerIdentityReviewAudit
from apps.accounts.services import owner_identity
from apps.accounts.services.errors import AccountError
from apps.common.iran_identifiers import national_id
from apps.tenants import services
from apps.tenants.models import Membership, Role, Tenant, TenantStatus
from django.test import Client
from django.utils import timezone
from tests.tenants.test_tenants_postgresql import (
    account,
    draft,
    public_session,
    setup_business,
    write,
)
from tests.tenants.test_tenants_postgresql import geography as geography

URL = "/api/v1/account/me/owner-identity/"


def synthetic_id(value="012345678"):
    remainder = (
        sum(int(digit) * weight for digit, weight in zip(value, range(10, 1, -1), strict=True)) % 11
    )
    return value + str(remainder if remainder < 2 else 11 - remainder)


@pytest.fixture
def identity_keys(settings):
    settings.OWNER_IDENTITY_ACTIVE_KEY_ID = "synthetic"
    settings.OWNER_IDENTITY_KEYS = {"synthetic": b"I" * 32}
    settings.OWNER_IDENTITY_COLLECTION_ENABLED = True


def test_owner_identifier_preserves_leading_zero_and_rejects_invalid_placeholders():
    value = synthetic_id()
    localized = value.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))
    assert national_id(localized) == value
    for invalid in ("0" * 10, value[:9] + str((int(value[-1]) + 1) % 10), value[1:]):
        form = OwnerIdentityInput(
            data={"first_name": "Test", "last_name": "Owner", "national_id": invalid}
        )
        assert not form.is_valid()
        assert form.errors["national_id"][0].code == "invalid_national_id"


def test_owner_envelope_is_randomized_and_bound_to_subject(identity_keys):
    value = synthetic_id()
    first = owner_identity.encrypt_value(5, value)
    second = owner_identity.encrypt_value(5, value)
    assert first["nonce"] != second["nonce"]
    assert value.encode() not in first["ciphertext"]
    row = SimpleNamespace(user_id=5, envelope_version=1, **first)
    assert owner_identity.decrypt_value(row) == value
    row.user_id = 6
    with pytest.raises(AccountError, match="owner_identity_unavailable"):
        owner_identity.decrypt_value(row)


@pytest.mark.postgresql
@pytest.mark.usefixtures("serviceflow_db")
def test_review_and_name_change_withdraw_publication_for_all_owned_businesses(
    geography, identity_keys
):
    user = account()
    browser = public_session(user)
    person_without_workspace = public_session(account())
    assert person_without_workspace.get(URL).status_code == 403
    business, _ = setup_business(browser, geography)
    second, _ = setup_business(browser, geography)
    OwnerIdentity.objects.filter(user=user).delete()
    operator = account()
    Membership.objects.create(tenant_id=business["id"], user=operator, role=Role.MANAGER)
    assert (
        public_session(operator)
        .get("/api/v1/tenants/" + business["id"] + "/legal-details/")
        .status_code
        == 403
    )
    assert browser.get(URL).json()["status"] == "NOT_SUBMITTED"
    value = synthetic_id()
    body = {"first_name": "Test", "last_name": "Owner", "national_id": value}
    response = browser.put(URL, body, content_type="application/json", HTTP_IF_MATCH='"0"')
    assert response.status_code == 200, response.content
    assert value.encode() not in response.content
    assert response.json()["masked_national_id"].endswith(value[-4:])
    assert response.headers["Cache-Control"] == "no-store"
    assert (
        browser.put(URL, body, content_type="application/json", HTTP_IF_MATCH='"0"').status_code
        == 412
    )

    from apps.accounts.models import User

    staff = User.objects.create(username="identity-reviewer", is_staff=True, is_superuser=True)
    for item in (business, second):
        tenant = Tenant.objects.get(pk=item["id"])
        submitted = write(
            browser, "post", item["id"] + "/moderation/submit/", etag=f'"{tenant.revision}"'
        )
        assert submitted.status_code == 200
        with pytest.raises(services.TenantError, match="owner_identity_review_required"):
            services.moderate(staff, tenant.pk, "approve", submitted.json()["revision"])
    with pytest.raises(AccountError, match="forbidden"):
        owner_identity.review(operator, user.pk, 1, "approve")
    row = owner_identity.review(staff, user.pk, 1, "approve")
    assert OwnerIdentityReviewAudit.objects.filter(
        owner=user, actor=staff, outcome="approve"
    ).exists()
    assert row.revision == 2
    for item in (business, second):
        tenant = Tenant.objects.get(pk=item["id"])
        services.moderate(staff, tenant.pk, "approve", tenant.revision)
        assert Client().get(f"/api/v1/tenants/public/{tenant.pk}/").status_code == 200
    with services.transaction.atomic():
        user.first_name = "New name"
        user.save(update_fields=("first_name",))
        owner_identity.invalidate_changed_names(user)
    assert (
        Tenant.objects.filter(
            pk__in=[business["id"], second["id"]], status=TenantStatus.DRAFT
        ).count()
        == 2
    )
    assert browser.get(URL).json()["status"] == "REQUIRES_RESUBMISSION"


@pytest.mark.postgresql
@pytest.mark.usefixtures("serviceflow_db")
def test_disabled_owner_identity_collection_does_not_save_input(settings):
    settings.OWNER_IDENTITY_COLLECTION_ENABLED = False
    user = account()
    browser = public_session(user)
    draft(browser)
    result = browser.put(URL, {}, content_type="application/json", HTTP_IF_MATCH='"0"')
    assert result.status_code == 503
    assert not OwnerIdentity.objects.filter(user=user).exists()
    assert not browser.get(URL).json()["collection_enabled"]


@pytest.mark.postgresql
@pytest.mark.usefixtures("serviceflow_db")
def test_synthetic_business_onboarding_keeps_private_identifiers_out_of_public_menus(
    geography, identity_keys, settings, caplog
):
    from apps.accounts.models import User
    from apps.tenants.models import Invitation, TenantAuditEvent
    from tests.catalog.test_tenant_catalog_postgresql import add_offering, enable_currency
    from tests.tenants.test_tenants_postgresql import invite, prepare_business, review

    settings.PHONE_OWNERSHIP_HMAC_KEY = b"I" * 32
    settings.NOTIFICATIONS_DISPATCH_ENABLED = False
    owner = account()
    browser = public_session(owner)
    enterprise = "00012345678"
    item, etag = prepare_business(
        browser,
        geography,
        legal_details={
            "legal_type": "LEGAL_ENTITY",
            "legal_entity_id": enterprise,
        },
    )
    tenant_id = item["id"]
    prefix = f"{tenant_id}/"
    recipient = public_session(account("+12025550161"))
    invitation = invite(browser, tenant_id, "+12025550161", "EMPLOYEE")
    assert invitation.status_code == 201
    assert recipient.get("/api/v1/tenants/me/invitations/").json()["results"] == []
    assert invitation.json()[0]["delivery_status"] == "AWAITING_APPROVAL"
    value = synthetic_id("012346578")
    identity_data = {"first_name": "Synthetic", "last_name": "Owner", "national_id": value}
    response = browser.put(URL, identity_data, content_type="application/json", HTTP_IF_MATCH='"0"')
    assert response.status_code == 200 and value.encode() not in response.content
    reviewer = User.objects.create(username="synthetic-reviewer", is_staff=True, is_superuser=True)
    rejected = owner_identity.review(reviewer, owner.pk, 1, "reject", reason="inconsistent")
    assert rejected.status == OwnerIdentity.Status.REJECTED
    assert write(browser, "post", prefix + "registration/complete/", etag=etag).status_code == 409
    OwnerIdentity.objects.filter(pk=owner.pk).update(
        submitted_at=timezone.now() - timedelta(minutes=1)
    )
    resubmitted = browser.put(
        URL, identity_data, content_type="application/json", HTTP_IF_MATCH='"2"'
    )
    assert resubmitted.status_code == 200
    row = owner_identity.review(reviewer, owner.pk, 3, "approve")
    assert row.status == OwnerIdentity.Status.APPROVED
    completed = write(browser, "post", prefix + "registration/complete/", etag=etag)
    assert completed.status_code == 200, completed.content
    currency = enable_currency(browser, prefix + "catalog/", completed["ETag"])
    assert currency.status_code == 200
    offering = add_offering(browser, prefix + "catalog/", name_fa="خدمت آزمایشی", is_active=True)
    assert offering.status_code == 201, offering.content
    provider = completed.json()["membership_id"]
    assert (
        write(
            browser, "put", prefix + f"members/{provider}/provider-eligibility/", {"enabled": True}
        ).status_code
        == 200
    )
    review(browser, tenant_id)
    assert recipient.get("/api/v1/tenants/me/invitations/").json()["results"]
    assert Invitation.objects.filter(tenant_id=tenant_id, status="PENDING").exists()
    for locale in ("en", "fa"):
        public = Client()
        base = f"/api/v1/tenants/public/{tenant_id}/"
        for endpoint in ("", "providers/", f"providers/{provider}/services/"):
            response = public.get(base + endpoint, {"lang": locale})
            assert response.status_code == 200, response.content
            assert (
                value.encode() not in response.content
                and enterprise.encode() not in response.content
            )
            assert b"latitude" not in response.content and b"longitude" not in response.content
            if endpoint.endswith("services/"):
                assert len(response.json()["results"]) == 1
    assert value not in caplog.text
    assert all(
        value not in str(meta)
        for meta in TenantAuditEvent.objects.filter(tenant_id=tenant_id).values_list(
            "metadata", flat=True
        )
    )
