import importlib.util
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = "a" * 40
VERSION = "v" + tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts/ci" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def release(monkeypatch):
    tool = load_tool("prepare-release")
    monkeypatch.setenv("GITHUB_REPOSITORY", tool.REPOSITORY)
    monkeypatch.setenv("GITHUB_ACTOR", tool.OWNER)
    monkeypatch.setenv("GITHUB_TRIGGERING_ACTOR", tool.OWNER)
    monkeypatch.setattr(tool, "git", lambda *args: SOURCE)
    return tool


@pytest.mark.parametrize(
    ("event", "conclusion", "gate", "accepted"),
    [
        ("push", "success", "success", True),
        ("pull_request", "success", "success", False),
        ("push", "failure", "success", False),
        ("push", "success", "skipped", False),
    ],
)
def test_release_requires_push_ci_and_its_required_job(
    release, monkeypatch, event, conclusion, gate, accepted
):
    run = {
        "head_sha": SOURCE,
        "head_branch": "main",
        "event": event,
        "head_repository": {"full_name": release.REPOSITORY},
        "run_number": 1,
        "id": 2,
        "run_attempt": 1,
        "status": "completed",
        "conclusion": conclusion,
    }
    responses = {
        "branches/main": {"commit": {"sha": SOURCE}},
        f"git/matching-refs/tags/{VERSION}": [],
        f"actions/workflows/ci.yml/runs?branch=main&event=push&head_sha={SOURCE}": {
            "workflow_runs": [run]
        },
        "actions/runs/2/attempts/1/jobs": {"jobs": [{"name": "CI required", "conclusion": gate}]},
    }
    monkeypatch.setattr(release, "api", responses.__getitem__)
    if accepted:
        assert release.verify_source(VERSION, SOURCE, "refs/heads/main") == run
    else:
        with pytest.raises(SystemExit):
            release.verify_source(VERSION, SOURCE, "refs/heads/main")


def test_release_rejects_non_main_before_api_access(release, monkeypatch):
    def unexpected(_):
        pytest.fail("A branch other than main must fail before requesting CI results.")

    monkeypatch.setattr(release, "api", unexpected)
    with pytest.raises(SystemExit, match="dispatch from ServiceFlow main"):
        release.verify_source(VERSION, SOURCE, "refs/heads/feature")


def test_required_lane_fails_skips_even_when_pytest_succeeds(monkeypatch):
    tool = load_tool("run-tests")
    monkeypatch.setattr(tool.sys, "argv", ["run-tests.py", "unit"])
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    def pytest_run(arguments, *, check):
        Path(arguments[-1]).write_text(
            "<testsuite><testcase/><testcase><skipped/></testcase></testsuite>",
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(tool.subprocess, "run", pytest_run)
    assert tool.main() == 1


def test_ci_runner_refuses_postgresql_without_a_provisioned_container(monkeypatch):
    tool = load_tool("run-tests")
    monkeypatch.setattr(tool.sys, "argv", ["run-tests.py", "security"])
    monkeypatch.delenv("CI_POSTGRES_CONTAINER", raising=False)
    with pytest.raises(SystemExit, match="Infrastructure blocked"):
        tool.main()


def test_release_source_archive_is_reproducible(tmp_path):
    tool = load_tool("prepare-release")
    source = tool.git("rev-parse", "HEAD")
    first = tmp_path / "first.tar.gz"
    second = tmp_path / "second.tar.gz"
    assert tool.archive(first, source, VERSION) == tool.archive(second, source, VERSION)
    assert first.read_bytes() == second.read_bytes()


def test_policy_rejects_mutable_actions(monkeypatch, tmp_path):
    tool = load_tool("check-repository")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tool, "git_paths", lambda *args: [])
    (tmp_path / ".env.example").write_text("SECRET_KEY=\n", encoding="utf-8")
    workflows = tmp_path / ".github/workflows"
    workflows.mkdir(parents=True)
    (workflows / "test.yml").write_text(
        "jobs: {test: {steps: [{uses: actions/checkout@main}]}}", encoding="utf-8"
    )
    with pytest.raises(SystemExit, match="requires a full commit SHA"):
        tool.check_repository()
