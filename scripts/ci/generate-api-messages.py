"""Export safe locale-specific API messages for React feedback and retries."""

import argparse
import gettext
import json
import sys
from pathlib import Path

import django
from django.conf import settings
from django.utils.translation import override

ROOT = Path(__file__).resolve().parents[2]
LOCALE = ROOT / "backend/locale"
DESTINATION = ROOT / "frontend/src/i18n/api-messages.json"


def render():
    sys.path.insert(0, str(ROOT / "backend"))
    settings.configure(USE_I18N=True, LANGUAGE_CODE="en", LOCALE_PATHS=[LOCALE])
    django.setup()

    from apps.common.api_messages import FIELD_MESSAGES, MESSAGES, VARIANTS, field_message

    if not gettext.find("django", LOCALE, languages=["fa"]):
        raise SystemExit("Compile the Persian gettext catalog before exporting API messages.")

    result = {}
    for language in ("en", "fa"):
        with override(language):
            result[language] = {
                "messages": {code: str(message) for code, message in MESSAGES.items()},
                "fields": {
                    key: field_message(*key.split(".", 1)) if "." in key else str(message)
                    for key, message in FIELD_MESSAGES.items()
                },
                "variants": {key: str(message) for key, message in VARIANTS.items()},
            }
    for category, entries in result["en"].items():
        for key, message in entries.items():
            if result["fa"][category][key] == message:
                raise SystemExit(f"Missing Persian API translation for {category}.{key}.")
    return json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    expected = render()
    if args.check:
        if not DESTINATION.exists() or DESTINATION.read_text(encoding="utf-8") != expected:
            raise SystemExit("Generated API translations are outdated.")
    else:
        DESTINATION.write_text(expected, encoding="utf-8")


if __name__ == "__main__":
    main()
