import json
from io import StringIO

import pytest
from apps.accounts.models import User
from apps.catalog.models import BusinessCategory, Profession, ServiceTemplate
from apps.catalog.seed_data import DATASET, InvalidDataset, read_dataset
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import OperationalError
from django.test import Client, RequestFactory
from django.urls import reverse
from drf_spectacular.generators import SchemaGenerator

API = "/api/v1/catalog/"


@pytest.mark.parametrize("model", [BusinessCategory, Profession, ServiceTemplate])
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("slug", "Upper-case"),
        ("slug", "bad--slug"),
        ("slug", "a" * 81),
        ("name", " \u2003 "),
        ("name_fa", "two\u2028lines"),
        ("description", "tab\tinside"),
        ("sort_order", -1),
    ],
)
def test_model_field_validation(model, field, value):
    fields = {"slug": "valid-entry", "name": "Valid entry", field: value}
    with pytest.raises(ValidationError) as error:
        model(**fields).full_clean(validate_unique=False, validate_constraints=False)
    assert field in error.value.message_dict


@pytest.mark.parametrize("value", [0, -1, 2**31, "invalid"])
def test_invalid_template_duration(value):
    template = ServiceTemplate(slug="haircut", name="Haircut", suggested_duration_minutes=value)
    with pytest.raises(ValidationError) as error:
        template.full_clean(validate_unique=False, validate_constraints=False)
    assert "suggested_duration_minutes" in error.value.message_dict


def test_validate_only_checks_bundled_coverage_without_a_database():
    output = StringIO()
    call_command("seed_catalog", "--validate-only", stdout=output)
    assert set(output.getvalue().splitlines()) == {
        "business_categories: 9 records",
        "professions: 67 records",
        "service_templates: 108 records",
        "service_templates.business_categories: 118 links",
        "service_templates.professions: 327 links",
        "business_categories.professions: 74 links",
    }
    data = read_dataset(DATASET)
    templates = data[ServiceTemplate]
    assert templates["hair-wash"].links["business_categories"] == (
        "mens-barbershop",
        "womens-beauty-salon",
    )
    assert templates["haircut-and-beard-trim"].values["suggested_duration_minutes"] == 45
    assert data[BusinessCategory]["other-personal-services"].links["professions"] == ()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"unexpected": True}, "unexpected record fields"),
        ({"slug": "wrong_slug"}, "Invalid fields: slug"),
        ({"is_active": False}, "Expected active status"),
        ({"sort_order": True}, "integer sort order"),
        ({"name_fa": "  "}, "Persian name is required"),
        ({"suggested_duration_minutes": False}, "Expected an integer"),
        ({"suggested_duration_minutes": 0}, "Invalid fields: suggested_duration_minutes"),
        ({"professions": []}, "Supply at least one link"),
        ({"professions": ["barber", "barber"]}, "Duplicate links"),
        ({"professions": ["missing"]}, "unknown links in professions"),
    ],
)
def test_seed_rejects_invalid_records(tmp_path, change, message):
    document = json.loads(DATASET.read_text(encoding="utf-8"))
    document["service_templates"][0].update(change)
    path = tmp_path / "starter.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(InvalidDataset, match=message):
        read_dataset(path)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("{", "malformed"),
        ('{"data":1,"data":2}', "Duplicate JSON key"),
        ('{"data":' + "1" * 5000 + "}", "malformed"),
    ],
)
def test_seed_rejects_malformed_or_duplicate_json_keys(tmp_path, payload, message):
    path = tmp_path / "starter.json"
    path.write_text(payload, encoding="utf-8")
    with pytest.raises(InvalidDataset, match=message):
        read_dataset(path)


@pytest.mark.parametrize("field", ["slug", "name"])
def test_seed_rejects_duplicate_templates(tmp_path, field):
    document = json.loads(DATASET.read_text(encoding="utf-8"))
    templates = document["service_templates"]
    templates[1][field] = templates[0][field]
    if field == "name":
        templates[1][field] = templates[1][field].upper()
    path = tmp_path / "starter.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(InvalidDataset, match="Duplicate"):
        read_dataset(path)


@pytest.mark.parametrize(
    ("query", "field", "code"),
    [
        ("?lang=fr", "lang", "invalid_choice"),
        ("?search=%01", "search", "invalid"),
        ("?search=" + "a" * 101, "search", "max_length"),
        (
            "?business_category=two&business_category=two",
            "business_category",
            "duplicate_parameter",
        ),
        ("?profession=", "profession", "invalid"),
        ("?profession=Foo", "profession", "invalid"),
        ("?profession=%20barber", "profession", "invalid"),
        ("?format=xml", "non_field_errors", "unknown_field"),
        ("?page=1", "non_field_errors", "unknown_field"),
    ],
)
def test_catalog_validates_query_before_database_use(query, field, code):
    response = Client().get(API + "service-templates/" + query)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "validation_error"
    assert response.json()["error"]["fields"][field][0]["code"] == code
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("route", ["business-categories", "professions", "service-templates"])
@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_public_catalog_rejects_write_methods(route, method):
    response = getattr(Client(enforce_csrf_checks=True), method)(API + route + "/")
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "method_not_allowed"


def test_catalog_rejects_unsupported_media_negotiation():
    response = Client().get(API + "professions/", HTTP_ACCEPT="text/html")
    assert response.status_code == 406
    assert response.json()["error"]["code"] == "not_acceptable"


def test_catalog_database_error_is_generic(monkeypatch):
    def unavailable(**kwargs):
        raise OperationalError("Internal SQL or connection details")

    monkeypatch.setattr("apps.catalog.selectors.professions", unavailable)
    response = Client().get(API + "professions/")
    assert response.status_code == 503
    assert response.json() == {
        "error": {"code": "catalog_unavailable", "message": "Catalog data is unavailable."}
    }


def test_catalog_normalizes_search_and_localizes_fields_independently(monkeypatch):
    template = ServiceTemplate(
        slug="haircut", name="Haircut", name_fa="کوتاهی مو", description="A description"
    )

    def select(**filters):
        assert filters == {"search": "café"}
        return [template]

    monkeypatch.setattr("apps.catalog.selectors.service_templates", select)
    url = API + "service-templates/"
    response = Client().get(url, {"lang": "fa", "search": " cafe\u0301 "})
    assert response.status_code == 200
    assert response.json() == [
        {
            "slug": "haircut",
            "name": "Haircut",
            "display_name": "کوتاهی مو",
            "display_description": "A description",
            "suggested_duration_minutes": None,
        }
    ]
    assert Client().head(url, {"search": "café"}).status_code == 200
    assert "GET" in Client().options(url).headers["Allow"]


@pytest.mark.parametrize("model", [BusinessCategory, Profession, ServiceTemplate])
def test_catalog_admin_normalizes_form_text_and_excludes_slug_when_editing(model):
    request = RequestFactory().get("/admin/")
    request.user = User(is_staff=True, is_superuser=True)
    model_admin = admin.site.get_model_admin(model)
    add_form = model_admin.get_form(request)
    assert "slug" in add_form.base_fields
    assert add_form.base_fields["name"].clean(" Cafe\u0301 ") == "Café"
    assert (
        add_form.base_fields["description"].clean(" Cafe\u0301\r\nNext line ") == "Café\nNext line"
    )
    record = model(pk=1, slug="sample", name="Sample")
    assert "slug" not in model_admin.get_form(request, record, change=True).base_fields
    assert not model_admin.has_delete_permission(request, record)


def test_catalog_openapi_documents_public_list_operations():
    schema = SchemaGenerator().get_schema(public=True)
    for view, parameters in (
        ("business-categories", {"lang", "search"}),
        ("professions", {"lang", "search", "business_category", "medical_discipline"}),
        ("service-templates", {"lang", "search", "business_category", "profession"}),
    ):
        path = reverse(f"catalog_api:{view}")
        assert set(schema["paths"][path]) == {"get"}
        operation = schema["paths"][path]["get"]
        assert operation.get("security", []) in ([], [{}])
        assert {parameter["name"] for parameter in operation["parameters"]} == parameters
        assert set(operation["responses"]) == {"200", "400", "406", "503"}
        assert (
            operation["responses"]["200"]["content"]["application/json"]["schema"]["type"]
            == "array"
        )
    duration = schema["components"]["schemas"]["ServiceTemplateResponse"]["properties"][
        "suggested_duration_minutes"
    ]
    assert duration == {"type": "integer", "nullable": True, "minimum": 1}
