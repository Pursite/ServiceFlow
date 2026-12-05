from datetime import timedelta
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.accounts import owner_auth, support
from apps.accounts.models import (
    OwnerCommandReceipt,
    SupportAssignmentPreference,
    User,
)
from apps.accounts.services.errors import AccountError
from apps.tenants.models import Membership, Role, Tenant
from apps.tickets import assignment, services
from apps.tickets.models import Ticket, TicketAssignmentEvent, TicketReadState
from apps.tickets.policy import now_db
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.test import Client
from tests.bookings.test_bookings import flush_constraints
from tests.tenants.test_tenants_postgresql import account, public_session
from tests.tickets.conftest import ticket_budgets as ticket_budgets
from tests.tickets.conftest import ticket_media as ticket_media
from tests.tickets.support_helpers import (
    PASSWORD,
    SUPPORT,
    command,
    message,
    site_owner,
    support_browser,
)
from tests.tickets.test_concurrency import committed_tickets as committed_tickets
from tests.tickets.test_concurrency import race
from tests.tickets.test_tickets import API, post_ticket
from tests.tickets.test_unit import upload

OWNER = "/api/v1/backoffice/owner/"


@pytest.fixture
def owner_environment(settings, monkeypatch):
    owner = site_owner(settings)
    settings.BACKOFFICE_OWNER_ENABLED = True
    settings.ACCOUNTS_REDIS_SECURITY_ENABLED = True
    stamp = now_db()
    monkeypatch.setattr(owner_auth, "now_db", lambda: stamp)
    monkeypatch.setattr("apps.backoffice.session_api.consume", lambda *_, **__: None)
    monkeypatch.setattr("apps.backoffice.authentication.consume", lambda *_, **__: None)
    monkeypatch.setattr("apps.reports.api.consume", lambda *_, **__: None)
    return owner, stamp


def owner_login(owner, *, client=None, username=None, password=PASSWORD, **extra):
    if client is None:
        client = Client()
    response = client.post(
        OWNER + "session/login/",
        {"username": username or owner.username, "password": password},
        content_type="application/json",
        **extra,
    )
    return client, response


pytestmark = pytest.mark.postgresql


@pytest.mark.usefixtures("serviceflow_db")
def test_owner_csrf_factor_replay_rotation_and_session_isolation(owner_environment, settings):
    owner, stamp = owner_environment
    browser = Client(enforce_csrf_checks=True)
    _, failure = owner_login(owner, client=browser)
    assert failure.status_code == 403
    csrf = browser.get("/api/v1/account/auth/csrf/").json()["csrf_token"]
    browser, accepted = owner_login(owner, client=browser, HTTP_X_CSRFTOKEN=csrf)
    assert accepted.status_code == 200, accepted.content
    assert accepted["Cache-Control"] == "private, no-store"
    cookie = accepted.cookies[owner_auth.COOKIE]
    assert cookie["httponly"] and cookie["samesite"] == "Strict" and cookie["path"] == OWNER
    session = browser.get(OWNER + "session/").json()
    assert (
        session["role"] == "SITE_OWNER" and session["expires_at"] == accepted.json()["expires_at"]
    )
    assert browser.get("/admin/").status_code == 302
    earlier_key = browser.cookies[owner_auth.COOKIE].value
    _, renewed = owner_login(owner, client=browser, HTTP_X_CSRFTOKEN=csrf)
    assert renewed.status_code == 200
    assert browser.cookies[owner_auth.COOKIE].value != earlier_key
    old_browser = Client()
    old_browser.cookies[owner_auth.COOKIE] = earlier_key
    assert old_browser.get(OWNER + "session/").status_code == 403
    assert browser.get(OWNER + "session/").status_code == 200
    assert (
        browser.post(
            OWNER + "session/logout/", {}, content_type="application/json", HTTP_X_CSRFTOKEN=csrf
        ).status_code
        == 204
    )
    assert browser.get(OWNER + "session/").status_code == 403


@pytest.mark.usefixtures("serviceflow_db")
def test_exact_owner_shared_credentials_and_disabled_boundary(owner_environment, settings):
    from django.contrib.sessions.backends.db import SessionStore

    owner, stamp = owner_environment
    other = User.objects.create_superuser(username="other-backoffice-admin", password=PASSWORD)
    assert owner_login(other)[1].status_code == 403
    assert owner_login(account())[1].status_code == 403
    assert owner_login(owner, password="wrong-password")[1].status_code == 403
    assert owner_login(owner, username="wrong-username")[1].status_code == 403
    assert (
        Client()
        .post(
            OWNER + "session/login/",
            {"username": owner.username, "password": PASSWORD, "code": "123456"},
            content_type="application/json",
        )
        .status_code
        == 400
    )
    admin = Client()
    assert (
        admin.post(
            "/admin/login/",
            {
                "username": owner.username,
                "password": PASSWORD,
                "next": "/admin/",
            },
        ).status_code
        == 302
    )
    assert admin.get("/admin/").status_code == 200
    assert admin.get(OWNER + "session/").status_code == 403
    browser, ok = owner_login(owner)
    assert ok.status_code == 200
    assert browser.get("/admin/").status_code == 302
    prior = SessionStore()
    prior.update(
        {
            "backoffice_owner": owner.pk,
            "security_version": owner.security_version,
            "auth_hash": owner.get_session_auth_hash(),
            "factor_generation": 1,
        }
    )
    prior.create()
    legacy = Client()
    legacy.cookies[owner_auth.COOKIE] = prior.session_key
    assert legacy.get(OWNER + "session/").status_code == 403
    settings.BACKOFFICE_OWNER_ENABLED = False
    assert owner_login(owner)[1].status_code == 403
    assert browser.get(OWNER + "session/").status_code == 403
    settings.BACKOFFICE_OWNER_ENABLED = True
    settings.SITE_OWNER_USER_ID = None
    assert owner_login(owner)[1].status_code == 403
    assert browser.get(OWNER + "session/").status_code == 403


@pytest.mark.usefixtures("serviceflow_db", "ticket_budgets")
def test_high_risk_password_validation_revision_and_replay(owner_environment, caplog):
    owner, stamp = owner_environment
    browser, logged_in = owner_login(owner)
    assert logged_in.status_code == 200
    target = User.objects.create_user(
        email=f"{uuid4().hex}@example.invalid",
        email_verified_at=stamp,
        password=PASSWORD,
    )
    path = OWNER + f"support-members/{target.pk}/grant/"
    credentials = {"password": PASSWORD}
    grant_key = str(uuid4())

    def send(status, expected):
        return browser.post(
            path,
            {"status": status, "reauth": credentials},
            content_type="application/json",
            HTTP_IF_MATCH=f'"{expected}"',
            HTTP_IDEMPOTENCY_KEY=grant_key,
        )

    credentials["password"] = "wrong-synthetic-reauth-password"
    assert send("ACTIVE", 0).status_code == 403
    assert credentials["password"] not in caplog.text
    assert not OwnerCommandReceipt.objects.filter(owner=owner).exists()
    credentials["password"] = PASSWORD
    assert (
        browser.post(
            path,
            {"status": "ACTIVE", "reauth": credentials},
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY=grant_key,
        ).status_code
        == 428
    )
    assert send("ACTIVE", 12).status_code == 412
    accepted = send("ACTIVE", 0)
    assert accepted.status_code == 200, accepted.content
    assert send("ACTIVE", 0).json() == accepted.json()
    assert send("DISABLED", 1).status_code == 409
    receipt = OwnerCommandReceipt.objects.get(owner=owner)
    assert PASSWORD not in str(receipt.result)
    assert target.platformsupportgrant.events.count() == 1
    for revision, status in enumerate(("DISABLED", "REVOKED", "ACTIVE"), start=1):
        grant_key = str(uuid4())
        assert send(status, revision).status_code == 200
    assert target.platformsupportgrant.events.count() == 4
    flush_constraints()


@pytest.mark.usefixtures("serviceflow_db", "ticket_budgets")
def test_owner_can_read_every_directory_and_dashboard(owner_environment):
    owner, stamp = owner_environment
    browser, login = owner_login(owner)
    assert login.status_code == 200
    customer = account()
    tenant = Tenant.objects.create(name="Synthetic business")
    Membership.objects.create(tenant=tenant, user=customer, role=Role.OWNER)
    for route in (
        "customers/",
        "tenants/",
        "bookings/",
        "payments/",
        "wallets/",
        "support-members/",
        "tickets/",
        "dashboard/",
        "support/performance/",
        f"customers/{customer.pk}/",
        f"tenants/{tenant.pk}/",
        f"customers/{customer.pk}/records/bookings/",
    ):
        response = browser.get(OWNER + route)
        assert response.status_code == 200, (route, response.content)
        assert response["Cache-Control"] == "private, no-store"
    assert public_session(customer).get(OWNER + "customers/").status_code == 403


@pytest.mark.usefixtures("serviceflow_db", "ticket_budgets")
def test_assignment_avoids_submitter_and_does_not_starve_next_ticket(settings):
    owner = site_owner(settings)
    local, reviewer = support_browser(settings, owner)
    own = post_ticket(local).json()["id"]
    other = post_ticket(public_session(account())).json()["id"]
    assert assignment.assign_next() and not assignment.assign_next()
    assert Ticket.objects.get(pk=own).assigned_grant_id is None
    assert Ticket.objects.get(pk=other).assigned_grant_id == reviewer.pk
    assert message(local, own, "Customer reply").status_code == 201
    assert message(local, own, "Support reply", staff=True).status_code == 404
    assert command(local, own, "review", 1).status_code == 404
    with pytest.raises(IntegrityError), transaction.atomic():
        Ticket.objects.filter(pk=own).update(
            assigned_grant_id=reviewer.pk, assigned_grant_revision=1, assignment_revision=1
        )
    flush_constraints()


@pytest.mark.usefixtures("serviceflow_db", "ticket_budgets")
def test_least_loaded_and_pause_then_revocation(settings):
    owner = site_owner(settings)
    first, a = support_browser(settings, owner)
    second, b = support_browser(settings, owner)
    identifiers = [post_ticket(public_session(account())).json()["id"] for _ in range(4)]
    for identifier in identifiers[:3]:
        assert assignment.assign_next(identifier)
    lowest, highest = sorted((a.pk, b.pk))
    assert [Ticket.objects.get(pk=i).assigned_grant_id for i in identifiers[:3]] == [
        lowest,
        highest,
        lowest,
    ]
    paused = a if a.pk == highest else b
    SupportAssignmentPreference.objects.create(grant_id=paused.pk, accepting_tickets=False)
    assert assignment.assign_next(identifiers[3])
    assert Ticket.objects.get(pk=identifiers[3]).assigned_grant_id == lowest
    paused_browser = first if paused == a else second
    assert paused_browser.get(f"{SUPPORT}tickets/{identifiers[1]}/").status_code == 200
    support.set_grant(owner, paused.pk, "REVOKED", PASSWORD)
    support.set_grant(owner, paused.pk, "ACTIVE", PASSWORD)
    refreshed, _ = support_browser(settings, owner, paused)
    assert refreshed.get(f"{SUPPORT}tickets/{identifiers[1]}/").status_code == 404
    assert assignment.assign_next(identifiers[1])
    assert Ticket.objects.get(pk=identifiers[1]).assigned_grant_id == lowest


@pytest.mark.usefixtures("serviceflow_db", "ticket_budgets")
def test_expired_assigned_case_only_discloses_conversation(settings, monkeypatch, ticket_media):
    reviewer, _ = support_browser(settings)
    customer = public_session(account())
    identifier = post_ticket(customer, image=upload()).json()["id"]
    assert assignment.assign_next(identifier)
    assert message(reviewer, identifier, "Reply", staff=True).status_code == 201
    ticket = Ticket.objects.get(pk=identifier)
    monkeypatch.setattr("apps.tickets.policy.now_db", lambda: ticket.auto_close_at)
    monkeypatch.setattr("apps.tickets.conversation_api.now_db", lambda: ticket.auto_close_at)
    root = f"{SUPPORT}tickets/{identifier}/"
    assert reviewer.get(root).json()["status"] == "CLOSED"
    assert reviewer.get(root).json()["attachment"] is None
    assert reviewer.get(root + "messages/").status_code == 200
    assert reviewer.get(root + "attachment/").status_code == 404
    assert reviewer.get(root + "investigation/customer/?purpose=PAYMENT_REVIEW").status_code == 404
    assert customer.get(f"{API}{identifier}/attachment/").status_code == 200
    assert ticket.events.count() == 2


@pytest.mark.usefixtures("serviceflow_db", "ticket_budgets")
def test_acknowledgment_marks_only_contiguous_displayed_messages(settings):
    browser, _ = support_browser(settings)
    customer = public_session(account())
    identifier = post_ticket(customer).json()["id"]
    assert assignment.assign_next(identifier)
    for _ in range(26):
        assert message(browser, identifier, "Reply", staff=True).status_code == 201
    root = f"{API}{identifier}/"
    detail = customer.get(root).json()
    newest = customer.get(root + "messages/").json()
    old = customer.get(newest["next"]).json()

    def ack(snapshot):
        return customer.post(
            root + "acknowledge/", {"snapshot": snapshot}, content_type="application/json"
        )

    assert ack(detail["acknowledgment"]).status_code == 204
    assert ack(newest["acknowledgment"]).status_code == 204
    assert TicketReadState.objects.get(ticket_id=identifier).message_count == 0
    assert ack(old["acknowledgment"]).status_code == 204
    assert ack(newest["acknowledgment"]).status_code == 204
    assert TicketReadState.objects.get(ticket_id=identifier).message_count == 26
    assert customer.get(API + "me/unread/").json()["unread_count"] == 0
    assert message(browser, identifier, "Later reply", staff=True).status_code == 201
    assert ack(newest["acknowledgment"]).status_code == 204
    assert customer.get(API + "me/unread/").json()["unread_count"] == 1


@pytest.fixture
def scope_assignment(monkeypatch):
    accepting = assignment.accepting_grants

    def restrict(*members):
        identifiers = [member.pk for member in members]
        monkeypatch.setattr(
            assignment, "accepting_grants", lambda: accepting().filter(pk__in=identifiers)
        )

    return restrict


def test_concurrent_login_and_password_change_invalidate_old_credentials(
    committed_tickets, owner_environment
):
    owner, _ = owner_environment
    replacement = "replacement-synthetic-password"

    def authenticate():
        try:
            return owner_auth.login(SimpleNamespace(COOKIES={}), owner.username, PASSWORD)[1]
        except AccountError as failure:
            assert failure.code == "invalid_credentials"
            return None

    def change_password():
        current = User.objects.get(pk=owner.pk)
        current.set_password(replacement)
        current.save(update_fields=["password"])

    key, _ = race(authenticate, change_password)
    if key:
        with pytest.raises(PermissionDenied):
            owner_auth.require_session(SimpleNamespace(COOKIES={owner_auth.COOKIE: key}))
    assert owner_login(owner)[1].status_code == 403
    assert owner_login(owner, password=replacement)[1].status_code == 200


def test_committed_assignment_and_unassigned_submission_failures(
    committed_tickets, settings, monkeypatch, scope_assignment
):
    owner = site_owner(settings)
    _, first = support_browser(settings, owner)
    _, second = support_browser(settings, owner)
    scope_assignment(first, second)
    with monkeypatch.context() as patch:
        from django.db import OperationalError

        def fail(_identifier):
            raise OperationalError("synthetic assign failure")

        patch.setattr(assignment, "assign_next", fail)
        customer = public_session(account())
        key = uuid4()
        response = post_ticket(customer, key=key)
        row = Ticket.objects.get(pk=response.json()["id"])
        assert response.status_code == 201 and row.assigned_grant_id is None
        assert post_ticket(customer, key=key).status_code == 200
    outcomes = race(lambda: assignment.assign_next(row.pk), lambda: assignment.assign_next(row.pk))
    assert sorted(outcomes) == [False, True]
    row.refresh_from_db()
    assert row.assigned_grant_id in (first.pk, second.pk)
    assert TicketAssignmentEvent.objects.filter(ticket=row).count() == 1


@pytest.mark.parametrize(
    "commit_first", [False, True], ids=["natural-race", "commit-while-grant-locked"]
)
def test_reassignment_and_old_case_context_are_serialized(
    committed_tickets, owner_environment, settings, scope_assignment, monkeypatch, commit_first
):
    from apps.reports import support as support_reports
    from tests.reports.test_reports import tenant_for

    owner, stamp = owner_environment
    manager, accepted = owner_login(owner)
    assert accepted.status_code == 200
    previous, first = support_browser(settings, owner)
    current, second = support_browser(settings, owner)
    scope_assignment(first, second)
    customer = public_session(account())
    identifier = post_ticket(customer).json()["id"]
    row = Ticket.objects.get(pk=identifier)
    assert row.assigned_grant_id == first.pk
    root = f"{SUPPORT}tickets/{identifier}/"
    tenant = tenant_for(account())
    token_response = previous.post(
        root + "investigation/tenant-context/",
        {"tenant_id": str(tenant.pk), "purpose": "BUSINESS_COMPLAINT"},
        content_type="application/json",
    )
    assert token_response.status_code == 200
    token = token_response.json()["context"]
    url = root + "investigation/tenant/?purpose=BUSINESS_COMPLAINT"
    headers = {"HTTP_X_INVESTIGATION_CONTEXT": token}
    key = str(uuid4())

    def move():
        return manager.post(
            OWNER + f"tickets/{identifier}/assignment/",
            {
                "support_member_id": second.pk,
                "reauth": {"password": PASSWORD},
            },
            content_type="application/json",
            HTTP_IF_MATCH='"1"',
            HTTP_IDEMPOTENCY_KEY=key,
        )

    def read_case():
        return previous.get(url, **headers).status_code

    if commit_first:
        grant_locked = Event()
        reassignment_finished = Event()
        support_ticket = support_reports.support_ticket

        def wait_before_ticket_lock(*args, **kwargs):
            # Investigation already holds the grant lock from require_session().
            grant_locked.set()
            assert reassignment_finished.wait(timeout=10)
            return support_ticket(*args, **kwargs)

        def reassign_while_grant_is_locked():
            assert grant_locked.wait(timeout=10)
            try:
                return move().status_code
            finally:
                reassignment_finished.set()

        with monkeypatch.context() as patch:
            patch.setattr(support_reports, "support_ticket", wait_before_ticket_lock)
            moved, read = race(reassign_while_grant_is_locked, read_case)
    else:
        moved, read = race(lambda: move().status_code, read_case)
    assert moved == 200 and read in (200, 404)
    if commit_first:
        assert read == 404
    assert read_case() == 404
    assert message(previous, identifier, "Stale assignee", staff=True).status_code == 404
    assert message(current, identifier, "New assignee", staff=True).status_code == 201
    assert move().status_code == 200
    assert row.assignment_events.count() == 2
    from tests.tickets.support_helpers import assign_fixture

    assign_fixture(identifier, first)
    assert read_case() == 404
    stale = previous.post(
        root + "close/",
        {},
        content_type="application/json",
        HTTP_IF_MATCH='"2"',
        HTTP_IF_ASSIGNMENT_MATCH='"1"',
    )
    assert stale.status_code == 412
    assert row.messages.get().author_id == second.pk


def test_recovery_races_with_revocation_without_restoring_old_authority(
    committed_tickets, settings, scope_assignment
):
    owner = site_owner(settings)
    candidate, member = support_browser(settings, owner)
    scope_assignment(member)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(assignment, "try_assignment", lambda *args: False)
        identifier = post_ticket(public_session(account())).json()["id"]
    assigned, _ = race(
        lambda: assignment.assign_next(identifier),
        lambda: support.set_grant(owner, member.pk, "REVOKED", PASSWORD),
    )
    assert candidate.get(f"{SUPPORT}tickets/{identifier}/").status_code == 403
    ticket = Ticket.objects.get(pk=identifier)
    if assigned:
        assert ticket.assigned_grant_id == member.pk
        assert assignment.assign_next(identifier)
    ticket.refresh_from_db()
    assert ticket.assigned_grant_id is None


def test_committed_acknowledgment_does_not_hide_racing_reply(
    committed_tickets, settings, scope_assignment
):
    reviewer, member = support_browser(settings)
    scope_assignment(member)
    customer = public_session(account())
    identifier = post_ticket(customer).json()["id"]
    assert message(reviewer, identifier, "First response", staff=True).status_code == 201
    root = f"{API}{identifier}/"
    page = customer.get(root + "messages/").json()
    snapshot = page["acknowledgment"]
    initial = customer.get(root).json()["acknowledgment"]
    assert (
        customer.post(
            root + "acknowledge/", {"snapshot": initial}, content_type="application/json"
        ).status_code
        == 204
    )
    committed, acknowledged = race(
        lambda: message(reviewer, identifier, "New response", staff=True).status_code,
        lambda: (
            customer.post(
                root + "acknowledge/", {"snapshot": snapshot}, content_type="application/json"
            ).status_code
        ),
    )
    assert committed == 201 and acknowledged == 204
    assert TicketReadState.objects.get(ticket_id=identifier).message_count == 1
    assert customer.get(API + "me/unread/").json()["unread_count"] == 1


@pytest.mark.usefixtures("serviceflow_db", "ticket_budgets")
def test_effective_closure_is_one_unread_update_before_and_after_maintenance(settings, monkeypatch):
    customer = public_session(account())
    reviewer, _ = support_browser(settings)
    identifier = post_ticket(customer).json()["id"]
    assert assignment.assign_next(identifier)
    assert message(reviewer, identifier, "First response", staff=True).status_code == 201
    root = f"{API}{identifier}/"
    due = Ticket.objects.get(pk=identifier).auto_close_at
    monkeypatch.setattr("apps.tickets.notices.now_db", lambda: due)
    monkeypatch.setattr("apps.tickets.api.now_db", lambda: due)
    monkeypatch.setattr("apps.tickets.services.now_db", lambda: due)
    assert customer.get(root).json()["status"] == "CLOSED"
    for snapshot in (
        customer.get(root).json()["acknowledgment"],
        customer.get(root + "messages/").json()["acknowledgment"],
    ):
        assert (
            customer.post(
                root + "acknowledge/", {"snapshot": snapshot}, content_type="application/json"
            ).status_code
            == 204
        )
    assert customer.get(API + "me/unread/").json()["unread_count"] == 0
    assert services.close_next()
    assert customer.get(API + "me/unread/").json()["unread_count"] == 0


@pytest.mark.usefixtures("serviceflow_db", "ticket_budgets")
def test_owner_can_review_identity_and_verify_payout_without_disclosing_evidence(
    owner_environment, settings, monkeypatch
):
    from apps.accounts.models import OwnerIdentity, OwnerIdentityReviewAudit
    from apps.accounts.services.owner_identity import encrypt_value
    from apps.tenants.models import TenantLegalDetails, TenantPayoutReviewAudit
    from tests.accounts.test_owner_identity import synthetic_id
    from tests.wallets.test_wallets import synthetic_sheba

    owner, stamp = owner_environment
    browser, logged_in = owner_login(owner)
    assert logged_in.status_code == 200
    customer = account()
    tenant = Tenant.objects.create(name="Synthetic business")
    Membership.objects.create(tenant=tenant, user=customer, role=Role.OWNER)
    TenantLegalDetails.objects.create(tenant=tenant, legal_type="NATURAL_PERSON")
    settings.OWNER_IDENTITY_ACTIVE_KEY_ID = "test"
    settings.OWNER_IDENTITY_KEYS = {"test": b"I" * 32}
    settings.TENANT_PAYOUT_COLLECTION_ENABLED = True
    settings.TENANT_PAYOUT_KEYS = {"test": b"P" * 32}
    settings.TENANT_PAYOUT_ACTIVE_KEY_ID = "test"
    identifier = synthetic_id()
    OwnerIdentity.objects.create(
        user=customer,
        status="PENDING_REVIEW",
        submitted_at=stamp,
        **encrypt_value(customer.pk, identifier),
    )
    root = OWNER + f"tenants/{tenant.pk}/"

    def review(path, **data):
        return browser.post(
            root + path,
            {
                **data,
                "reauth": {
                    "password": PASSWORD,
                },
            },
            content_type="application/json",
            HTTP_IF_MATCH='"1"',
            HTTP_IDEMPOTENCY_KEY=str(uuid4()),
        )

    identity = review("owner-identity-review/", decision="approve")
    assert identity.status_code == 200 and identity.json()["status"] == "APPROVED"
    assert OwnerIdentityReviewAudit.objects.filter(owner=customer, outcome="approve").count() == 1
    assert identifier.encode() not in identity.content
    monkeypatch.setattr(owner_auth, "now_db", lambda: stamp + timedelta(seconds=60))
    monkeypatch.setattr("apps.wallets.api.require_budget_for", lambda *_, **__: None)
    sheba = synthetic_sheba(910)
    submitted = public_session(customer).put(
        f"/api/v1/tenants/{tenant.pk}/payout-account/",
        {"sheba": sheba},
        content_type="application/json",
        HTTP_IF_MATCH='"0"',
    )
    assert submitted.status_code == 200
    invalid = review("payout-review/", decision="VERIFIED", evidence_sheba=synthetic_sheba(911))
    assert invalid.status_code == 400
    verified = review("payout-review/", decision="VERIFIED", evidence_sheba=sheba)
    assert verified.status_code == 200 and verified.json()["status"] == "VERIFIED"
    assert TenantPayoutReviewAudit.objects.filter(reviewer=owner, decision="VERIFIED").count() == 1
    detail = browser.get(root)
    assert detail.status_code == 200
    assert sheba.encode() not in detail.content + verified.content
    assert identifier.encode() not in detail.content
    assert detail.json()["payout"]["masked_sheba"].endswith("0910")
    flush_constraints()


@pytest.mark.usefixtures("serviceflow_db")
@pytest.mark.parametrize("change", ["expired", "version", "inactive", "retired"])
def test_owner_session_checks_current_account_and_fixed_expiry(
    owner_environment, monkeypatch, change
):
    owner, stamp = owner_environment
    browser, accepted = owner_login(owner)
    assert accepted.status_code == 200
    assert int(accepted.cookies[owner_auth.COOKIE]["max-age"]) == 900
    if change == "expired":
        monkeypatch.setattr(owner_auth, "now_db", lambda: stamp + timedelta(seconds=900))
    elif change == "version":
        User.objects.filter(pk=owner.pk).update(security_version=owner.security_version + 1)
    else:
        changes = {"is_active": False}
        if change == "retired":
            changes = {
                "retired_at": stamp,
                "is_active": False,
                "is_staff": False,
                "is_superuser": False,
                "email": None,
                "phone_number": None,
            }
        User.objects.filter(pk=owner.pk).update(**changes)
        assert owner_login(owner)[1].status_code == 403
    assert browser.get(OWNER + "session/").status_code == 403


@pytest.mark.usefixtures("serviceflow_db", "ticket_budgets")
def test_maintenance_distinguishes_waiting_actionable_and_disabled_assignments(settings):
    from io import StringIO

    from django.core.management import call_command

    def maintenance():
        output = StringIO()
        call_command("maintain_tickets", limit=1, stdout=output)
        return dict(field.split("=") for field in output.getvalue().split())

    owner = site_owner(settings)
    settings.PLATFORM_SUPPORT_ENABLED = True
    assert maintenance()["due_work_remaining"] == "false"
    ticket_ids = [post_ticket(public_session(account())).json()["id"] for _ in range(2)]
    waiting = maintenance()
    assert waiting["unassigned_tickets"] == waiting["assignment_waiting"] == "2"
    assert waiting["due_work_remaining"] == "false"
    _, member = support_browser(settings, owner)
    first = maintenance()
    assert first["assignment_changes"] == first["actionable_assignments"] == "1"
    assert first["due_work_remaining"] == "true"
    assert Ticket.objects.filter(pk__in=ticket_ids, assigned_grant_id=member.pk).count() == 1
    support.set_grant(owner, member.pk, "REVOKED", PASSWORD)
    settings.PLATFORM_SUPPORT_ENABLED = False
    disabled = maintenance()
    assert disabled["assignment_enabled"] == "false"
    assert disabled["invalid_assignments"] == "1"
    assert disabled["actionable_assignments"] == "0"
    settings.PLATFORM_SUPPORT_ENABLED = True
    recovered = maintenance()
    assert recovered["assignment_changes"] == "1"
    assert recovered["assignment_waiting"] == "2"
    assert recovered["actionable_assignments"] == "0"
    assert TicketAssignmentEvent.objects.filter(ticket_id__in=ticket_ids).count() == 2


@pytest.mark.usefixtures("serviceflow_db")
def test_owner_password_rate_limit_and_redis_outage(
    owner_environment, settings, monkeypatch, isolated_redis
):
    from apps.accounts.security import request_budgets

    owner, _ = owner_environment
    settings.RATE_LIMIT_HMAC_KEY = b"r" * 32
    monkeypatch.setattr("apps.backoffice.session_api.consume", request_budgets.consume)
    monkeypatch.setattr(request_budgets, "redis_client", lambda _: None)
    assert owner_login(owner)[1].status_code == 503
    with isolated_redis("security") as repository:
        monkeypatch.setattr(request_budgets, "redis_client", lambda _: repository.client)
        for _ in range(5):
            assert owner_login(owner, password="synthetic-wrong-password")[1].status_code == 403
        result = owner_login(owner)[1]
        assert result.status_code == 429
        assert int(result.headers["Retry-After"]) > 0
