from functools import partial
from io import StringIO

import pytest
from apps.accounts.models import User
from apps.catalog.models import BusinessCategory, Profession, ServiceTemplate
from django.conf import settings
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.test import Client, override_settings
from django.urls import reverse

pytestmark = [pytest.mark.postgresql, pytest.mark.usefixtures("serviceflow_db")]


def check_constraint(name, write, *, deferred=False):
    with pytest.raises(IntegrityError) as violation, transaction.atomic():
        write()
        if deferred:
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    actual = violation.value.__cause__.diag.constraint_name
    if name is not None:
        assert actual == name
    else:
        assert violation.value.__cause__.sqlstate == "23503"


@pytest.mark.parametrize("model", [BusinessCategory, Profession, ServiceTemplate])
def test_constraints_apply_when_model_validation_is_bypassed(model):
    table = model._meta.db_table
    model.objects.create(slug="catalog-example", name="Catalog example")
    for suffix, fields in (
        ("slug_uniq", {"slug": "catalog-example"}),
        ("slug_ck", {"slug": "Upper"}),
        ("name_ck", {"name": " \t "}),
        ("name_fa_ck", {"name_fa": "  "}),
    ):
        values = {"slug": "other-example", "name": "Other example", **fields}
        check_constraint(f"{table}_{suffix}", partial(model.objects.create, **values))
    with pytest.raises(IntegrityError), transaction.atomic():
        model.objects.create(slug="negative", name="Negative ordering", sort_order=-1)


def test_template_duration_and_case_insensitive_name_constraint():
    ServiceTemplate.objects.create(slug="curling", name="Hair Curling")
    check_constraint(
        "catalog_servicetemplate_name_ci_uniq",
        lambda: ServiceTemplate.objects.create(slug="curl", name="hair curling"),
    )
    check_constraint(
        "catalog_servicetemplate_duration_ck",
        lambda: ServiceTemplate.objects.create(
            slug="cut", name="Cut", suggested_duration_minutes=0
        ),
    )


def test_implicit_joins_enforce_unique_pairs_and_foreign_keys():
    category = BusinessCategory.objects.create(slug="grooming", name="Grooming")
    profession = Profession.objects.create(slug="stylist", name="Stylist")
    template = ServiceTemplate.objects.create(slug="style", name="Style")
    for owner, field, target in (
        (category, "professions", profession),
        (template, "business_categories", category),
        (template, "professions", profession),
    ):
        relation = getattr(owner, field)
        relation.add(target, target)
        assert list(relation.all()) == [target]
        source_key = f"{relation.source_field_name}_id"
        target_key = f"{relation.target_field_name}_id"
        rows = relation.through.objects
        with pytest.raises(IntegrityError) as violation, transaction.atomic():
            rows.create(**{source_key: owner.pk, target_key: target.pk})
        assert violation.value.__cause__.sqlstate == "23505"
        check_constraint(
            None,
            partial(rows.create, **{source_key: owner.pk, target_key: -(2**62)}),
            deferred=True,
        )


def test_catalog_localization_filtering_activation_and_ordering(django_assert_num_queries):
    category = BusinessCategory.objects.create(slug="grooming", name="Grooming", name_fa="آرایشگاه")
    hidden_category = BusinessCategory.objects.create(slug="hidden", name="Hidden", is_active=False)
    profession = Profession.objects.create(slug="stylist", name="Stylist")
    hidden_profession = Profession.objects.create(slug="inactive", name="Hidden", is_active=False)
    category.professions.add(hidden_profession)
    hidden_category.professions.add(profession)
    template = ServiceTemplate.objects.create(
        slug="grooming-cut",
        name="Grooming Cut",
        name_fa="کوتاهی مو",
        sort_order=10,
        description="English description",
        description_fa="توضیح فارسی",
        suggested_duration_minutes=25,
    )
    template.business_categories.add(category, hidden_category)
    template.professions.add(profession, hidden_profession)
    category_only = ServiceTemplate.objects.create(
        slug="basic-set", name="Basic Set", sort_order=10
    )
    category_only.business_categories.add(category)
    profession_only = ServiceTemplate.objects.create(
        slug="extra-work", name="Extra Work", sort_order=10
    )
    profession_only.professions.add(profession)
    ServiceTemplate.objects.create(slug="retired", name="Retired", is_active=False)
    newer = ServiceTemplate.objects.create(slug="first", name="Z name", sort_order=0)
    client = Client(enforce_csrf_checks=True)

    categories = reverse("catalog_api:business-categories")
    professions = reverse("catalog_api:professions")
    templates = reverse("catalog_api:service-templates")
    assert client.get(categories, {"lang": "fa"}).json()[0]["display_name"] == "آرایشگاه"
    assert client.get(professions, {"lang": "fa"}).json()[0]["display_name"] == "Stylist"
    assert client.get(professions, {"business_category": category.slug}).json() == []
    assert client.get(professions, {"business_category": hidden_category.slug}).json() == []
    with django_assert_num_queries(1):
        result = client.get(
            templates, {"business_category": category.slug, "profession": profession.slug}
        )
    assert result.status_code == 200
    assert result.json() == [
        {
            "slug": template.slug,
            "name": template.name,
            "display_name": template.name,
            "display_description": template.description,
            "suggested_duration_minutes": 25,
        }
    ]
    localized = client.get(templates, {"search": "کوتاهی", "lang": "fa"}).json()
    assert [(item["display_name"], item["display_description"]) for item in localized] == [
        ("کوتاهی مو", "توضیح فارسی")
    ]
    assert [item["slug"] for item in client.get(templates).json()] == [
        item.slug for item in (newer, category_only, profession_only, template)
    ]
    for filters in (
        {"business_category": hidden_category.slug},
        {"profession": hidden_profession.slug},
        {"business_category": "unknown"},
        {"profession": "unknown"},
    ):
        assert client.get(templates, filters).json() == []
    assert client.get(templates, {"search": "GROOMING"}).json()[0]["slug"] == template.slug
    template.is_active = False
    template.save(update_fields=["is_active"])
    assert (
        BusinessCategory.objects.get(pk=category.pk)
        .service_templates.filter(pk=template.pk)
        .exists()
    )
    assert client.get(templates, {"search": "grooming"}).json() == []


@pytest.mark.parametrize(
    ("model", "endpoint"),
    [
        (BusinessCategory, "business-categories"),
        (Profession, "professions"),
        (ServiceTemplate, "service-templates"),
    ],
)
def test_catalog_admin_creates_edits_and_retires_only_with_permissions(model, endpoint):
    name = model._meta.model_name
    add = reverse(f"admin:catalog_{name}_add")
    user = User.objects.create(username="catalog-editor", is_staff=True)
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    user.user_permissions.add(*Permission.objects.filter(content_type__app_label="catalog"))
    assert client.get(add).status_code == 302
    owner = User.objects.create_superuser(
        username="catalog-owner", password="Synthetic-Only-Password"
    )
    client.force_login(owner)
    with override_settings(SITE_OWNER_USER_ID=owner.pk):
        check_catalog_editor(client, model, endpoint, add, name)


def check_catalog_editor(client, model, endpoint, add, name):
    assert client.get(add).status_code == 200
    token = client.cookies[settings.CSRF_COOKIE_NAME].value
    profession = Profession.objects.create(slug="test-advisor", name="Advisor")
    category = BusinessCategory.objects.create(
        slug="test-fallback-category", name="Example category"
    )
    values = {
        "slug": "manual-entry",
        "name": " Cafe\u0301 ",
        "sort_order": 7,
        "is_active": "on",
        "_save": "Save",
    }
    if model is not Profession:
        values["professions"] = [profession.pk]
    if model is ServiceTemplate:
        values.update(business_categories=[category.pk], suggested_duration_minutes=30)
    assert client.post(add, values).status_code == 403
    response = client.post(add, values, HTTP_X_CSRFTOKEN=token)
    assert response.status_code == 302, (
        response.context and response.context["adminform"].form.errors
    )
    item = model.objects.get(slug="manual-entry")
    assert item.name == "Café"
    url = reverse(f"catalog_api:{endpoint}")
    assert Client().get(url, {"search": "Café", "lang": "fa"}).json()[0]["display_name"] == "Café"
    change = reverse(f"admin:catalog_{name}_change", args=[item.pk])
    values.update(slug="forged-new-slug", is_active="", name="Updated copy")
    assert client.post(change, values, HTTP_X_CSRFTOKEN=token).status_code == 302
    item.refresh_from_db()
    assert (item.slug, item.name, item.is_active) == ("manual-entry", "Updated copy", False)
    if model is not Profession:
        assert list(item.professions.all()) == [profession]
    if model is ServiceTemplate:
        assert list(item.business_categories.all()) == [category]
        assert item.suggested_duration_minutes == 30
    assert Client().get(url, {"search": "Updated copy"}).json() == []
    assert client.post(url, HTTP_X_CSRFTOKEN=token).status_code == 405
    assert client.get(reverse(f"admin:catalog_{name}_delete", args=[item.pk])).status_code == 403
    changelist = reverse(f"admin:catalog_{name}_changelist")
    client.post(
        changelist,
        {"action": "delete_selected", "_selected_action": item.pk, "post": "yes"},
        HTTP_X_CSRFTOKEN=token,
    )
    assert model.objects.filter(pk=item.pk).exists()


def test_bundled_seed_preserves_ids_links_activation_and_manual_records():
    output = StringIO()
    call_command("seed_catalog", stdout=output)
    assert "service_templates: 108 created, 0 unchanged" in output.getvalue()
    assert (
        BusinessCategory.objects.count(),
        Profession.objects.count(),
        ServiceTemplate.objects.count(),
    ) == (9, 67, 108)
    for model, field, count in (
        (BusinessCategory, "professions", 74),
        (ServiceTemplate, "business_categories", 118),
        (ServiceTemplate, "professions", 327),
    ):
        assert model._meta.get_field(field).remote_field.through.objects.count() == count
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    template = ServiceTemplate.objects.get(slug="mens-haircut")
    template.is_active = False
    template.save(update_fields=["is_active"])
    manual = Profession.objects.create(slug="manual", name="Manual addition")
    template.professions.add(manual)
    output = StringIO()
    call_command("seed_catalog", stdout=output)
    assert "service_templates: 0 created, 108 unchanged" in output.getvalue()
    assert "service_templates.professions: 0 links created" in output.getvalue()
    assert "0 catalog conflicts" in output.getvalue()
    template.refresh_from_db()
    assert not template.is_active and template.professions.filter(pk=manual.pk).exists()


def test_seed_conflicts_preserve_curated_names_and_roll_back_every_model():
    category = BusinessCategory.objects.create(slug="mens-barbershop", name="Curated name")
    alternate_slug = ServiceTemplate.objects.create(slug="curated-men-cut", name="men's haircut")
    stderr = StringIO()
    with pytest.raises(CommandError, match="No changes were committed"):
        call_command("seed_catalog", stdout=StringIO(), stderr=stderr)
    assert "mens-barbershop: differing fields" in stderr.getvalue()
    assert "mens-barbershop: missing professions links" in stderr.getvalue()
    assert "mens-haircut: canonical name belongs to another slug" in stderr.getvalue()
    assert list(BusinessCategory.objects.all()) == [category]
    assert list(ServiceTemplate.objects.all()) == [alternate_slug]
    assert not Profession.objects.exists()
