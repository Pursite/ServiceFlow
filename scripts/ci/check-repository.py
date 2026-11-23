"""Validate repository policy and gate the resolved Python dependency audit."""

import argparse
import json
import re
import subprocess
import tempfile
import tomllib
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml

MARKDOWN_LINK = re.compile(r"\]\(([^\s)]+)\)")
ACTION_SHA = re.compile(r"[^@]+@[0-9a-f]{40}\Z")
LOCAL_ACTION = re.compile(r"\./\.github/actions/[-a-z0-9]+\Z")
CREDENTIAL_FIELD = re.compile(r"(?:PASSWORD|SECRET|_KEY(?:S)?|TOKEN)$")


def git_paths(*args):
    raw = subprocess.check_output(["git", "ls-files", "-z", *args])
    return [Path(path.decode()) for path in raw.split(b"\0") if path]


def protected_path(path):
    name = path.name
    return (
        any(part in {".local", ".venv", ".idea"} for part in path.parts)
        or (name.startswith(".env") and not name.endswith(".example"))
        or path.suffix in {".pem", ".key", ".p12", ".sqlite3", ".dump"}
        or name in {"id_rsa", "id_ed25519"}
    )


def action_uses(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "uses":
                yield child
            else:
                yield from action_uses(child)
    elif isinstance(value, list):
        for child in value:
            yield from action_uses(child)


def heading_ids(file):
    seen = {}
    for line in file.read_text(encoding="utf-8").splitlines():
        if match := re.match(r"^#{1,6}\s+(.+?)\s*#*\s*$", line):
            slug = re.sub(r"[^\w\- ]", "", match[1].lower()).replace(" ", "-")
            count = seen.get(slug, 0)
            seen[slug] = count + 1
            yield f"{slug}-{count}" if count else slug


def check_repository():
    errors = [f"Forbidden tracked path: {path}" for path in git_paths() if protected_path(path)]
    env_example = Path(".env.example")
    for line in env_example.read_text(encoding="utf-8").splitlines():
        name, equals, value = line.partition("=")
        if equals and not name.startswith("#") and CREDENTIAL_FIELD.search(name) and value:
            errors.append(f"Credential field must be empty in .env.example: {name}")

    workflows = Path(".github/workflows").glob("*.y*ml")
    actions = Path(".github/actions").glob("*/action.y*ml")
    for file in sorted([*workflows, *actions]):
        for use in action_uses(yaml.safe_load(file.read_text(encoding="utf-8"))):
            if not isinstance(use, str) or not (
                ACTION_SHA.fullmatch(use) or LOCAL_ACTION.fullmatch(use)
            ):
                errors.append(f"{file}: action requires a full commit SHA or reviewed local path")

    root = Path.cwd().resolve()
    for file in set(git_paths("--cached", "--others", "--exclude-standard")):
        if file.suffix.lower() != ".md" or not file.is_file():
            continue
        contents = file.read_text(encoding="utf-8")
        for link in MARKDOWN_LINK.findall(contents):
            href = urlsplit(link)
            if href.scheme or href.netloc:
                continue
            destination = (
                (file.parent / unquote(href.path)).resolve() if href.path else file.resolve()
            )
            if not destination.is_relative_to(root) or not destination.exists():
                errors.append(f"{file}: broken local link {link}")
            elif href.fragment and destination.suffix.lower() == ".md":
                if unquote(href.fragment) not in heading_ids(destination):
                    errors.append(f"{file}: broken heading link {link}")
    if errors:
        raise SystemExit("\n".join(sorted(set(errors))))
    print("Tracked paths, action pins, example credentials and documentation links verified.")


def advisory_exceptions():
    today = datetime.now(UTC).date()
    document = Path("docs/engineering/security-exceptions.toml").read_text(encoding="utf-8")
    exceptions = set()
    for entry in tomllib.loads(document).get("advisory", []):
        expiry = entry.get("expires")
        required_fields = ("id", "package", "version", "owner", "reason")
        valid_fields = all(
            isinstance(entry.get(key), str) and entry[key].strip() for key in required_fields
        )
        if not valid_fields or type(expiry) is not date or expiry <= today:
            raise SystemExit("Invalid or expired advisory exception.")
        exceptions.add((entry["package"].lower(), entry["version"], entry["id"]))
    return exceptions


def audit():
    exceptions = advisory_exceptions()
    failed = False
    with tempfile.TemporaryDirectory() as scratch:
        for lock in ("requirements.txt", "requirements-dev.txt", "requirements-ci.txt"):
            report = Path(scratch) / "audit.json"
            report.unlink(missing_ok=True)
            result = subprocess.run(
                [
                    "pip-audit",
                    "--strict",
                    "--disable-pip",
                    "--require-hashes",
                    "--progress-spinner",
                    "off",
                    "--format",
                    "json",
                    "-r",
                    lock,
                    "-o",
                    str(report),
                ],
                check=False,
            )
            if result.returncode not in (0, 1) or not report.exists():
                raise SystemExit(f"Advisory scan could not complete for {lock}.")
            dependencies = json.loads(report.read_text(encoding="utf-8"))["dependencies"]
            if not dependencies:
                raise SystemExit(f"Advisory scan returned no dependencies for {lock}.")
            for item in dependencies:
                if "skip_reason" in item:
                    print(f"{lock}: advisory data unavailable for {item['name']}")
                    failed = True
                    continue
                for advisory in item["vulns"]:
                    key = (item["name"].lower(), item["version"], advisory["id"])
                    if key not in exceptions:
                        print(f"{lock}: {item['name']} {item['version']} has {advisory['id']}")
                        failed = True
            print(f"{lock}: reviewed {len(dependencies)} dependency records.")
    return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", action="store_true")
    if parser.parse_args().audit:
        return audit()
    check_repository()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
