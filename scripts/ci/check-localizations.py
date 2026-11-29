"""Compile the Persian Django catalog and verify extraction and generated copy."""

import gettext
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
MESSAGES = Path("locale/fa/LC_MESSAGES")
SOURCE = BACKEND / MESSAGES


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def main():
    for tool in ("msgfmt", "msgcmp", "xgettext", "msgmerge", "msguniq"):
        if not shutil.which(tool):
            raise SystemExit("Install GNU gettext to verify translations.")

    run("msgfmt", "--check", "-o", SOURCE / "django.mo", SOURCE / "django.po")
    with TemporaryDirectory() as directory:
        source = Path(directory)
        for folder in ("apps", "config", "templates"):
            shutil.copytree(BACKEND / folder, source / folder)
        (source / MESSAGES).mkdir(parents=True)
        run(
            sys.executable,
            "-m",
            "django",
            "makemessages",
            "-l",
            "fa",
            "--no-location",
            "--no-wrap",
            "--keep-pot",
            "--ignore=*/migrations/*",
            cwd=source,
        )
        run("msgcmp", SOURCE / "django.po", source / "locale/django.pot")
    with (SOURCE / "django.mo").open("rb") as compiled:
        if gettext.GNUTranslations(compiled).gettext("Language") == "Language":
            raise SystemExit("The compiled Persian catalog is unavailable.")
    run(sys.executable, ROOT / "scripts/ci/generate-api-messages.py", "--check")


if __name__ == "__main__":
    main()
