from types import SimpleNamespace
from uuid import UUID
from xml.etree import ElementTree

import pytest
from apps.tenants.demo_ids import demo_id
from config.views import development_spa
from django.db import OperationalError


def listing():
    label = SimpleNamespace(name="Salon", name_fa="سالن")
    city = SimpleNamespace(name="Tehran", name_fa="تهران", name_en="Tehran")
    return SimpleNamespace(
        pk=UUID(int=3),
        name="<script>tenant text</script>",
        description="A studio",
        category=label,
        location=SimpleNamespace(city=city),
        cover_id=None,
    )


@pytest.mark.parametrize(("locale", "direction"), [("fa", "rtl"), ("en", "ltr")])
def test_ssr_cards_and_seo_use_configured_origin(client, settings, monkeypatch, locale, direction):
    settings.PUBLIC_SITE_ORIGIN = "https://service.example"
    settings.PUBLIC_INDEXING_ENABLED = True
    monkeypatch.setattr("config.views.showcase_rows", lambda: [listing()] * 7)
    client.cookies["serviceflow_language"] = "en" if locale == "fa" else "fa"
    response = client.get(f"/{locale}/")
    html = response.content.decode()
    assert response.status_code == 200
    assert response.headers["Content-Language"] == locale
    assert response.cookies["serviceflow_language"].value == locale
    assert "no-store" in response.headers["Cache-Control"]
    assert f'<html lang="{locale}" dir="{direction}">' in html
    assert f'rel="canonical" href="https://service.example/{locale}/"' in html
    assert 'hreflang="x-default" href="https://service.example/fa/"' in html
    assert (
        'property="og:image" content="https://service.example/static/serviceflow/landing/v2/hero-social.webp"'
        in html
    )
    assert html.count('class="hero-image"') == 1
    assert 'src="/static/serviceflow/landing/v2/hero-960.webp"' in html
    assert 'href="/static/serviceflow/landing/v2/landing.css"' in html
    assert 'id="how-it-works"' in html
    assert ("چگونه کار می‌کند" if locale == "fa" else "How it works") in html
    assert "hero-inset" not in html
    assert html.count("<article") == 6
    assert "&lt;script&gt;tenant text&lt;/script&gt;" in html
    assert 'href="/businesses/00000000-0000-0000-0000-000000000003/services"' in html
    assert 'name="robots"' not in html
    assert '<details class="language-selector">' in html
    for language, direction in (("fa", "rtl"), ("en", "ltr")):
        current = ' aria-current="page"' if language == locale else ""
        assert (
            f'<a href="/{language}/" hreflang="{language}" lang="{language}" dir="{direction}"{current}>'
            in html
        )


def test_only_demo_cards_offer_static_responsive_covers(client, monkeypatch):
    demo = listing()
    demo.pk = demo_id("olive")
    published = listing()
    published.cover_id = UUID(int=7)
    published.cover_width = 1100
    published.cover_height = 800
    monkeypatch.setattr("config.views.showcase_rows", lambda: [demo, published])

    html = client.get("/en/").content.decode()

    assert "/static/serviceflow/landing/v2/olive-360.webp 360w" in html
    assert "/static/serviceflow/landing/v2/olive-1200.webp 1200w" in html
    assert html.count("srcset=") == 2  # The hero and the demo cover.
    assert (
        'src="/api/v1/tenants/public/00000000-0000-0000-0000-000000000003/'
        'images/00000000-0000-0000-0000-000000000007/content/"' in html
    )
    assert 'width="1100" height="800"' in html


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
def test_direct_development_landing_hands_customer_links_to_vite(rf, settings, host):
    settings.TESTING = settings.PRODUCTION = False
    path = "/businesses/00000000-0000-0000-0000-000000000003/services"
    direct = rf.get(path, headers={"Host": f"{host}:8001"})
    response = development_spa(direct)
    assert response.status_code == 302
    assert response.headers["Location"] == f"http://{host}:5173{path}"
    assert "no-store" in response.headers["Cache-Control"]

    via_vite = rf.get(path, headers={"Host": f"{host}:5173"})
    assert development_spa(via_vite).status_code == 404

    settings.PRODUCTION = True
    assert development_spa(direct).status_code == 404


def test_indexing_and_unavailable_showcase(client, settings, monkeypatch):
    assert client.get("/sitemap.xml").status_code == 404
    assert b"Disallow: /" in client.get("/robots.txt").content
    settings.PUBLIC_SITE_ORIGIN = "https://service.example"
    settings.PUBLIC_INDEXING_ENABLED = True
    xml = ElementTree.fromstring(client.get("/sitemap.xml").content)
    assert [child[0].text for child in xml] == [
        "https://service.example/fa/",
        "https://service.example/en/",
    ]
    assert b"Sitemap: https://service.example/sitemap.xml" in client.get("/robots.txt").content

    def outage():
        raise OperationalError

    monkeypatch.setattr("config.views.showcase_rows", outage)
    response = client.get("/en/")
    assert response.status_code == 503
    assert b"temporarily unavailable" in response.content
    assert b"noindex" in response.content
    assert b'href="/login"' in response.content


def test_non_development_seed_refuses_before_connecting(settings):
    from django.core.management import call_command
    from django.core.management.base import CommandError

    settings.PRODUCTION = True
    settings.LANDING_DEMO_ENABLED = True
    with pytest.raises(CommandError, match="requires development"):
        call_command(
            "seed_demo_tenants",
            expect_host="127.0.0.1",
            expect_port=5433,
            expect_database="serviceflow",
            expect_role="armin",
            apply=True,
        )
