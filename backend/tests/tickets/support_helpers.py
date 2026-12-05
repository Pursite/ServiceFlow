from datetime import timedelta
from uuid import uuid4

from apps.accounts import support
from apps.accounts.models import PlatformSupportGrant, SupportGrantStatus, User
from apps.tickets import assignment
from apps.tickets.models import Ticket
from apps.tickets.policy import now_db
from django.contrib.sessions.backends.db import SessionStore
from django.db import transaction
from django.test import Client
from django.utils import timezone
from tests.tenants.test_tenants_postgresql import public_session

PASSWORD = "Synthetic-Owner-Access-Phrase-74!"
SUPPORT = "/api/v1/support/"


def site_owner(settings):
    owner = User.objects.create_superuser(username=f"site-owner-{uuid4().hex}", password=PASSWORD)
    settings.SITE_OWNER_USER_ID = owner.pk
    return owner


def support_browser(settings, owner=None, actor=None):
    owner = owner or site_owner(settings)
    actor = actor or User.objects.create_user(
        email=f"{uuid4().hex}@example.invalid",
        email_verified_at=timezone.now(),
        password=PASSWORD,
    )
    settings.PLATFORM_SUPPORT_ENABLED = True
    grant = support.set_grant(owner, actor.pk, SupportGrantStatus.ACTIVE, PASSWORD)
    client = public_session(actor)
    session = SessionStore()
    origin = client.session
    binding_request = type("Origin", (), {"session": origin})()
    session.update(
        {
            "support_user": actor.pk,
            "security_version": actor.security_version,
            "grant_revision": grant.revision,
            "public_binding": support._public_binding(binding_request),
        }
    )
    session.set_expiry(timezone.now() + timedelta(minutes=15))
    session.create()
    client.cookies[support.COOKIE] = session.session_key
    return client, actor


@transaction.atomic
def assign_fixture(ticket_id, actor):
    """Set up an assigned case without bypassing the assignment history constraints."""
    ticket = Ticket.objects.select_for_update().get(pk=ticket_id)
    grant = PlatformSupportGrant.objects.get(user=actor)
    if (ticket.assigned_grant_id, ticket.assigned_grant_revision) != (grant.pk, grant.revision):
        assignment._record(ticket, grant, now_db())


def assignment_header(ticket_id):
    revision = Ticket.objects.get(pk=ticket_id).assignment_revision
    return {"HTTP_IF_ASSIGNMENT_MATCH": f'"{revision}"'}


def command(client, ticket_id, action, revision):
    return client.post(
        f"{SUPPORT}tickets/{ticket_id}/{action}/",
        {},
        content_type="application/json",
        HTTP_IF_MATCH=f'"{revision}"',
        **assignment_header(ticket_id),
    )


def message(client, ticket_id, body, *, staff=False, key=None):
    base = SUPPORT + "tickets/" if staff else "/api/v1/tickets/"
    return client.post(
        f"{base}{ticket_id}/messages/",
        {"body": body},
        content_type="application/json",
        HTTP_IDEMPOTENCY_KEY=str(key or uuid4()),
        **(assignment_header(ticket_id) if staff else {}),
    )


def owner_browser(owner):
    browser = Client()
    browser.force_login(owner)
    return browser
