"""Verify the exact main revision and build a deterministic source candidate."""

import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

REPOSITORY = "Pursite/ServiceFlow"
OWNER = "Pursite"
VERSION = re.compile(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def api(endpoint):
    return json.loads(subprocess.check_output(["gh", "api", f"repos/{REPOSITORY}/{endpoint}"]))


def verify_source(version, source, ref):
    if os.environ.get("GITHUB_REPOSITORY") != REPOSITORY or ref != "refs/heads/main":
        raise SystemExit("Release candidates require dispatch from ServiceFlow main.")
    if (
        os.environ.get("GITHUB_ACTOR") != OWNER
        or os.environ.get("GITHUB_TRIGGERING_ACTOR") != OWNER
    ):
        raise SystemExit("The repository owner must dispatch or rerun a release candidate.")
    if not VERSION.fullmatch(version) or not SHA.fullmatch(source):
        raise SystemExit("Use a vMAJOR.MINOR.PATCH version and a full source SHA.")
    if git("rev-parse", "HEAD") != source or api("branches/main")["commit"]["sha"] != source:
        raise SystemExit("The checkout and current main must both match the dispatched SHA.")
    metadata = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    if version != "v" + metadata["project"]["version"]:
        raise SystemExit("The requested release version does not match pyproject.toml.")
    for ref_info in api(f"git/matching-refs/tags/{version}"):
        if ref_info["ref"] == f"refs/tags/{version}":
            git_ref = git("rev-parse", f"refs/tags/{version}")
            if (
                git_ref != ref_info["object"]["sha"]
                or git("rev-parse", git_ref + "^{commit}") != source
            ):
                raise SystemExit("The existing version tag does not point to the verified source.")

    runs = api(f"actions/workflows/ci.yml/runs?branch=main&event=push&head_sha={source}")[
        "workflow_runs"
    ]
    matching = [
        run
        for run in runs
        if run["head_sha"] == source
        and run["head_branch"] == "main"
        and run["event"] == "push"
        and (run.get("head_repository") or {}).get("full_name") == REPOSITORY
    ]
    if not matching:
        raise SystemExit("No push-to-main CI run exists for the dispatched commit.")
    run = max(matching, key=lambda item: item["run_number"])
    if run["status"] != "completed" or run["conclusion"] != "success":
        raise SystemExit("The latest matching push CI run must have succeeded.")
    gates = api(f"actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs")["jobs"]
    if sum(job["name"] == "CI required" and job["conclusion"] == "success" for job in gates) != 1:
        raise SystemExit("The verified CI attempt did not pass its required gate.")
    return run


def archive(output, source, version):
    with tempfile.TemporaryFile() as tar:
        subprocess.run(
            ["git", "archive", "--format=tar", f"--prefix=serviceflow-{version}/", source],
            stdout=tar,
            check=True,
        )
        tar.seek(0)
        with (
            output.open("wb") as stream,
            gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as zipped,
        ):
            shutil.copyfileobj(tar, zipped)
    with output.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    version = os.environ.get("RELEASE_VERSION", "")
    source = os.environ.get("GITHUB_SHA", "")
    run = verify_source(version, source, os.environ.get("GITHUB_REF"))
    output = Path(os.environ["RUNNER_TEMP"]) / "serviceflow-release"
    output.mkdir()
    filename = f"serviceflow-{version}-{source[:12]}.tar.gz"
    digest = archive(output / filename, source, version)
    with tempfile.TemporaryDirectory() as scratch:
        if digest != archive(Path(scratch) / filename, source, version):
            raise SystemExit("The source archive failed the reproducibility check.")
    (output / "SHA256SUMS").write_text(f"{digest}  {filename}\n", encoding="utf-8")
    manifest = {
        "version": version,
        "source_commit": source,
        "artifact": filename,
        "sha256": digest,
        "ci_run_id": run["id"],
        "ci_run_attempt": run["run_attempt"],
        "ci_run_url": run["html_url"],
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    notes = git("log", "--first-parent", "-20", "--format=%h %s", source)
    (output / "release-notes.md").write_text(
        f"# Draft release notes for {version}\n\nSource: {source}\n\n"
        f"Review and summarize these recent main commits before publication.\n\n{notes}\n",
        encoding="utf-8",
    )
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
        summary.write(f"Prepared {version} from `{source}`\n\nSHA-256 `{digest}`\n")


if __name__ == "__main__":
    main()
