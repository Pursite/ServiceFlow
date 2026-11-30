"""Bounded customer-facing projection shared by Django and DRF."""

import json
from functools import cache
from pathlib import Path

from django.db.models import OuterRef, Subquery
from django.templatetags.static import static
from django.urls import reverse
from django.utils.text import Truncator

from .demo_ids import DEMO_IDS
from .models import BusinessImage, MediaState
from .publication import publishable_tenants


def showcase_rows():
    cover = BusinessImage.objects.filter(
        tenant_id=OuterRef("pk"),
        is_cover=True,
        media_object__tenant_id=OuterRef("pk"),
        media_object__state=MediaState.ATTACHED,
    ).order_by("pk")
    return (
        publishable_tenants()
        .select_related("category", "location__city")
        .annotate(
            cover_id=Subquery(cover.values("pk")[:1]),
            cover_width=Subquery(cover.values("media_object__width")[:1]),
            cover_height=Subquery(cover.values("media_object__height")[:1]),
        )
        .order_by("-created_at", "-pk")
    )


@cache
def demo_display():
    rows = json.loads(
        (Path(__file__).parent / "data" / "demo_tenants.json").read_text(encoding="utf-8")
    )
    return {row["key"]: (row["name_fa"], row["description_fa"]) for row in rows}


def card(tenant, language):
    city = tenant.location.city
    demo = DEMO_IDS.get(tenant.pk)
    cover_url = None
    demo_cover_srcset = None
    width = height = None
    if demo:
        cover_url = static(f"serviceflow/landing/v2/{demo}.webp")
        width, height = 720, 480
        demo_cover_srcset = ", ".join(
            (
                f"{static(f'serviceflow/landing/v2/{demo}-360.webp')} 360w",
                f"{cover_url} 720w",
                f"{static(f'serviceflow/landing/v2/{demo}-1200.webp')} 1200w",
            )
        )
    elif tenant.cover_id:
        cover_url = reverse("tenants:public_image", args=(tenant.pk, tenant.cover_id))
        width, height = tenant.cover_width, tenant.cover_height
    name, description = (
        demo_display()[demo] if demo and language == "fa" else (tenant.name, tenant.description)
    )
    return {
        "id": tenant.pk,
        "name": name,
        "category": (tenant.category.name_fa if language == "fa" else "") or tenant.category.name,
        "city": (city.name_fa if language == "fa" else city.name_en) or city.name,
        "description": Truncator(" ".join(description.split())).chars(180),
        "cover_url": cover_url,
        "cover_width": width,
        "cover_height": height,
        "is_demo": bool(demo),
        "demo_cover_srcset": demo_cover_srcset,
    }
