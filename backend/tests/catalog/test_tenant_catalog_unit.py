from types import SimpleNamespace
from uuid import uuid4

import pytest
from apps.catalog.api.offering_serializers import CreateCustom, CreateTemplate, OverrideTerms
from apps.catalog.api.offerings import public_provider
from apps.catalog.models import Profession, ServiceKind
from apps.catalog.money import parse_price
from apps.catalog.tenant_selectors import display_text


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        ("0", 0),
        ("۰", 0),
        ("۷۵۰۰۰", 75000),
        ("١٢٥٠", 1250),
        ("999999999", 999999999),
    ],
)
def test_exact_whole_toman_amount(amount, expected):
    assert parse_price(amount) == expected


@pytest.mark.parametrize(
    "amount",
    [
        0,
        False,
        "01",
        "1,25",
        "0.0",
        "1e3",
        "Infinity",
        "1 ",
        "-0",
        "1000000000",
        "1\n",
    ],
)
def test_money_rejects_inexact_or_noncanonical_input(amount):
    with pytest.raises(ValueError):
        parse_price(amount)


def test_creation_canonical_fields_and_owner_override_shape():
    fields = {"price_unit": "TOMAN", "price_tomans": "0", "duration_minutes": 35}
    custom = CreateCustom(data={**fields, "name": "  Cafe\u0301 facial  "})
    assert custom.is_valid(), custom.errors
    assert custom.validated_data["name"] == "Café facial"
    assert custom.validated_data["buffer_after_minutes"] == 0
    assert not custom.validated_data["is_active"]
    assert not CreateCustom(data={**fields, "name": "  "}).is_valid()
    assert not CreateTemplate(
        data={
            **fields,
            "template_slug": "beard-trim",
            "name_override": "  ",
        }
    ).is_valid()
    template = CreateTemplate(
        data={**fields, "template_slug": "beard-trim", "name_fa_override": ""}
    )
    assert template.is_valid(), template.errors
    assert template.validated_data["name_fa_override"] == ""
    for changed in (
        {"duration_minutes": "20"},
        {"duration_minutes": True},
        {"duration_minutes": 721},
        {"price_tomans": 12, "price_unit": "TOMAN"},
        {"price_tomans": "12"},
        {"price_unit": "TOMAN"},
        {"price_tomans": "12", "price_unit": "IRR"},
        {"price_amount": "12.00"},
        {"buffer_before_minutes": 5},
        {"is_active": True},
        {"service_id": str(uuid4())},
    ):
        assert not OverrideTerms(data=changed).is_valid()
    assert OverrideTerms(data={"price_tomans": "۰", "price_unit": "TOMAN"}).is_valid()
    assert not OverrideTerms(data={}).is_valid()


def test_display_overrides_distinguish_inherit_fallback_and_suppression():
    base = SimpleNamespace(
        name="Haircut", name_fa="کوتاهی مو", description="Cut", description_fa="اصلاح"
    )
    row = SimpleNamespace(
        service=base,
        definition_kind=ServiceKind.TEMPLATE,
        name_override="My haircut",
        name_fa_override="",
        description_override=None,
        description_fa_override="",
    )
    assert display_text(row, "en") == ("My haircut", "Cut")
    assert display_text(row, "fa") == ("My haircut", "")
    row.name_fa_override = row.description_fa_override = None
    assert display_text(row, "fa") == ("کوتاهی مو", "اصلاح")
    row.definition_kind = ServiceKind.CUSTOM
    base.name_fa = base.description_fa = ""
    assert display_text(row, "fa") == ("Haircut", "Cut")


def test_provider_name_falls_back_without_reading_account_fields():
    profile = SimpleNamespace(pk=uuid4(), display_name=" ", biography="", public_professions=[])
    assert (
        public_provider(profile, "en")["display_name"] == f"Service provider {profile.pk.hex[:8]}"
    )
    assert public_provider(profile, "fa")["display_name"].endswith(profile.pk.hex[:8])
    assert public_provider(profile, "en")["professions"] == []
    assert public_provider(profile, "fa")["professions"] == []


@pytest.mark.parametrize(("lang", "barber_name"), [("en", "Barber"), ("fa", "آرایشگر")])
def test_public_provider_localizes_catalog_professions(lang, barber_name):
    profile = SimpleNamespace(
        pk=uuid4(),
        display_name="Test provider",
        biography="",
        public_professions=[
            Profession(slug="barber", name="Barber", name_fa="آرایشگر"),
            Profession(slug="stylist", name="Stylist"),
        ],
    )

    assert public_provider(profile, lang)["professions"] == [
        {"slug": "barber", "display_name": barber_name},
        {"slug": "stylist", "display_name": "Stylist"},
    ]
