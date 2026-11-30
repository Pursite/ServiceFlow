"""Reserved identifiers shared by local demo provisioning and publication."""

from uuid import UUID, uuid5

from django.conf import settings

DEMO_NAMESPACE = UUID("b4893fe4-eee6-4c85-9e3e-8bd0e518785d")


def demo_id(key):
    return uuid5(DEMO_NAMESPACE, key)


DEMO_IDS = {demo_id(key): key for key in ("olive", "verde", "bloom", "balance", "form", "sage")}


def demos_enabled():
    return not (settings.PRODUCTION or settings.TESTING) and settings.LANDING_DEMO_ENABLED
