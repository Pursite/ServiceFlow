"""Select the ServiceFlow environment for the stable config.settings entry point."""

from functools import cache
from importlib import import_module

from .base import selected_environment

_mode = selected_environment()


@cache
def _settings_module():
    # Import on Django's settings discovery, so direct submodule imports also work.
    return import_module(f".{_mode}", __name__)


def __dir__():
    return sorted(set(globals()) | {name for name in vars(_settings_module()) if name.isupper()})


def __getattr__(name):
    if not name.isupper():
        raise AttributeError(name)
    return getattr(_settings_module(), name)
