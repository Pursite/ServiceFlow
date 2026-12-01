import uuid

from django.db import migrations, models

# Immutable fixture fingerprints from before and after the market cutover.
DEMO_MANIFESTS = {
    "olive": (
        "4cee28f92b8bae3f0c4988d34dd2c767eff9b27c950dd056d33a5c3ef1e8f658",
        "3dae78b995ca7bfdfae0285c2d2b55bb92a6faa7b742ee7400c64ea00c8c9f56",
    ),
    "verde": (
        "28f2c6f0cf9559bfaa6940dd65530e31177d6a2634b90c373bbdf6c3cf7b7003",
        "d36bc80d81e53c4413215a5d08efe29abad53706c900ed2216cd6a5d3da27399",
    ),
    "bloom": (
        "6de482e30eb4afdc25dde070133df8967997a6f5cf1064d37879a04ea83fc24f",
        "1b2118b05e257eccd683c7a105213a6cb5c5cf46c337500e637885254d2f2c3c",
    ),
    "balance": (
        "61d4cfb80af5226fafd3d5a869239fe5a1cb2c8e5a259e1498e4ffd2444f02ed",
        "99ca65f40d7f95438e574bd8893b971078e583a7215596c0a510efd5accfd10f",
    ),
    "form": (
        "c04879a965797b6ea1a549747bab26d95c6845a15f8e8ad0402ce0175f5336c4",
        "dd1bfc1b16a90e9098361e255dd082d150e97c99921c7dbb0140a2b109bf3cd7",
    ),
    "sage": (
        "408038fa4c0a04561673a67374a9c930efabfda38ad54cf27c5cc07e3dcf2cbe",
        "63facc3d42202281a1ff1b25aea77ef124ab6a9c7fbd6c156e0aed9e6136a9c4",
    ),
}
DEMO_NAMESPACE = uuid.UUID("b4893fe4-eee6-4c85-9e3e-8bd0e518785d")


def verify_and_refresh(apps, schema_editor):
    alias = schema_editor.connection.alias
    Tenant = apps.get_model("tenants", "Tenant")
    Location = apps.get_model("tenants", "BusinessLocation")
    Invitation = apps.get_model("tenants", "Invitation")
    User = apps.get_model("accounts", "User")
    Audit = apps.get_model("tenants", "TenantAuditEvent")
    Offering = apps.get_model("catalog", "StaffService")
    Service = apps.get_model("catalog", "Service")
    demo_ids = {uuid.uuid5(DEMO_NAMESPACE, key): key for key in DEMO_MANIFESTS}
    from apps.common.contacts import iran_business_contact, is_iran_mobile

    if any(
        not is_iran_mobile(phone)
        for phone in User.objects.using(alias)
        .exclude(phone_number=None)
        .values_list("phone_number", flat=True)
        .iterator()
    ):
        raise ValueError("Resolve unsupported verified account phones before the market cutover.")
    if any(
        not is_iran_mobile(phone)
        for phone in Invitation.objects.using(alias)
        .filter(status="PENDING")
        .values_list("destination_phone", flat=True)
        .iterator()
    ):
        raise ValueError("Resolve unsupported pending invitation phones before the market cutover.")
    contacts = Tenant.objects.using(alias).exclude(pk__in=demo_ids).exclude(contact_phone="")
    for phone in contacts.values_list("contact_phone", flat=True).iterator():
        if iran_business_contact(phone) != phone:
            raise ValueError("Resolve unsupported business contacts before the market cutover.")
    if Location.objects.using(alias).exclude(operational_timezone="Asia/Tehran").exists():
        raise ValueError("Review legacy operational timezones before the market cutover.")
    demos = Tenant.objects.using(alias).filter(pk__in=demo_ids)
    if demos.exists() and demos.count() != len(demo_ids):
        raise ValueError("The reserved demo namespace is partially populated.")
    for tenant in demos.select_for_update().order_by("pk"):
        key = demo_ids[tenant.pk]
        old_digest, new_digest = DEMO_MANIFESTS[key]
        original = (
            Audit.objects.using(alias).filter(tenant=tenant, event_type="demo_provisioned").first()
        )
        member = tenant.memberships.get(
            role="OWNER", user__email="landing-fixture@serviceflow.invalid"
        )
        offering = Offering.objects.using(alias).get(
            tenant=tenant, staff_profile_id=member.pk, service__tenant=tenant
        )
        if (
            tenant.status != "APPROVED"
            or tenant.memberships.count() != 1
            or tenant.invitations.exists()
            or tenant.images.exists()
            or tenant.tenantmediaobject_set.exists()
            or tenant.tenantcommandreceipt_set.exists()
            or member.staff.staffprofession_set.exists()
            or Service.objects.using(alias).filter(tenant=tenant).count() != 1
            or Offering.objects.using(alias).filter(tenant=tenant).count() != 1
            or offering.creation_key != uuid.uuid5(DEMO_NAMESPACE, key + ":offering")
            or offering.price_tomans != 75_000
            or tenant.contact_phone != f"+120255501{list(DEMO_MANIFESTS).index(key):02d}"
            or original is None
            or original.metadata
            != {
                "manifest": old_digest,
                "revision": tenant.revision,
                "offering_revision": offering.revision,
            }
        ):
            raise ValueError("A reserved demo fixture does not match the reviewed original.")
        tenant.contact_phone = ""
        tenant.revision += 1
        tenant.save(using=alias, update_fields=["contact_phone", "revision", "updated_at"])
        Audit.objects.using(alias).create(
            tenant=tenant,
            event_type="demo_market_refreshed",
            metadata={
                "manifest": new_digest,
                "revision": tenant.revision,
                "offering_revision": offering.revision,
            },
        )


class Migration(migrations.Migration):
    dependencies = [
        ("tenants", "0005_medical_classification"),
        ("catalog", "0004_backfill_toman_prices"),
        ("accounts", "0006_iranian_account_phones"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="tenant",
            name="tenants_completion_ck",
        ),
        migrations.RunPython(verify_and_refresh),
        migrations.RemoveConstraint(
            model_name="businesslocation",
            name="tenant_timezone_source_ck",
        ),
        migrations.RemoveConstraint(
            model_name="invitation",
            name="tenant_invitation_state_ck",
        ),
        migrations.RemoveConstraint(
            model_name="tenant",
            name="tenant_service_currency_ck",
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    'ALTER TABLE "tenants_businesslocation" DROP COLUMN "timezone_source" RESTRICT'
                )
            ],
            state_operations=[
                migrations.RemoveField(model_name="businesslocation", name="timezone_source")
            ],
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    'ALTER TABLE "tenants_tenant" DROP COLUMN "service_currency_code" RESTRICT'
                )
            ],
            state_operations=[
                migrations.RemoveField(model_name="tenant", name="service_currency_code")
            ],
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    'ALTER TABLE "tenants_tenant" DROP COLUMN "service_currency_minor_units" RESTRICT'
                )
            ],
            state_operations=[
                migrations.RemoveField(model_name="tenant", name="service_currency_minor_units")
            ],
        ),
        migrations.AlterField(
            model_name="businesslocation",
            name="operational_timezone",
            field=models.CharField(default="Asia/Tehran", max_length=64),
        ),
        migrations.AddConstraint(
            model_name="businesslocation",
            constraint=models.CheckConstraint(
                condition=models.Q(("operational_timezone", "Asia/Tehran")),
                name="tenant_timezone_tehran_ck",
            ),
        ),
        migrations.AddConstraint(
            model_name="invitation",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("destination_digest__isnull", False),
                        ("destination_phone__isnull", False),
                        ("destination_phone__regex", "^\\+989[0-9]{9}$"),
                        ("resolved_at__isnull", True),
                        ("status", "PENDING"),
                    ),
                    models.Q(
                        ("destination_phone__isnull", True),
                        ("resolved_at__isnull", False),
                        ("status__in", ["ACCEPTED", "DECLINED", "REVOKED", "EXPIRED"]),
                    ),
                    _connector="OR",
                ),
                name="tenant_invitation_state_ck",
            ),
        ),
        migrations.AddConstraint(
            model_name="tenant",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("contact_phone", ""),
                    ("contact_phone__regex", "^\\+98[1-9][0-9]{5,9}$"),
                    _connector="OR",
                ),
                name="tenant_contact_iran_ck",
            ),
        ),
        migrations.AddConstraint(
            model_name="tenant",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("registration_completed_at__isnull", True),
                        ("status__in", ["DRAFT", "ARCHIVED"]),
                    ),
                    models.Q(
                        ("category__isnull", False),
                        ("description__regex", "[^[:space:]]"),
                        ("mode__isnull", False),
                        ("name__regex", "[^[:space:]]"),
                        ("registration_completed_at__isnull", False),
                        models.Q(
                            ("contact_phone__regex", "^\\+98[1-9][0-9]{5,9}$"),
                            models.Q(
                                ("contact_phone", ""),
                                (
                                    "pk__in",
                                    (
                                        uuid.UUID("dcfd03c7-5e7d-5e94-bf34-ce1af6cb40ef"),
                                        uuid.UUID("8f56ad86-804b-52e1-9951-131534fe2920"),
                                        uuid.UUID("8f3c2d34-0e5c-5585-b793-28ad42299da5"),
                                        uuid.UUID("8095910f-18d3-59e4-8a5e-4839807889cd"),
                                        uuid.UUID("442f6443-2aaf-598e-bb1d-655889027815"),
                                        uuid.UUID("23638d05-7fc0-5fa9-ade9-7a1bce48cbfe"),
                                    ),
                                ),
                            ),
                            _connector="OR",
                        ),
                    ),
                    _connector="OR",
                ),
                name="tenants_completion_ck",
            ),
        ),
    ]
