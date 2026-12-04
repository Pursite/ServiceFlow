"""Run one required lane and emit counts without copying test payloads to artifacts."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

LANES = {
    "unit": ("not postgresql and not redis", None),
    "redis": ("redis and not postgresql", None),
    "postgresql": (
        "postgresql and not (security_db or notifications_db or bookings_db or wallets_db or payments_db or tickets_db)",
        "serviceflow_test",
    ),
    "tickets": ("tickets_db", "serviceflow_test_tickets"),
    "payments": ("payments_db", "serviceflow_test_payments"),
    "wallets": ("wallets_db", "serviceflow_test_wallets"),
    "bookings": ("bookings_db", "serviceflow_test_bookings"),
    "security": ("security_db", "serviceflow_test_security"),
    "notifications": ("notifications_db", "serviceflow_test_notifications"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lane", choices=LANES)
    lane = parser.parse_args().lane
    selection, database = LANES[lane]
    if database and (
        os.environ.get("GITHUB_ACTIONS") != "true"
        or not os.environ.get("CI_POSTGRES_CONTAINER", "").startswith("serviceflow-ci-")
        or os.environ.get("TEST_DB_NAME") != database
    ):
        raise SystemExit(
            "Infrastructure blocked: PostgreSQL lanes require the provisioned CI database."
        )

    with tempfile.TemporaryDirectory() as scratch:
        report = Path(scratch) / "pytest.xml"
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "--strict-markers",
                "--tb=short",
                "--show-capture=no",
                "-o",
                "xfail_strict=true",
                "-m",
                selection,
                "--junitxml",
                str(report),
            ],
            check=False,
        )
        counts = dict.fromkeys(("passed", "failed", "setup_errors", "skipped", "blocked"), 0)
        if report.exists():
            for case in ET.parse(report).iter("testcase"):
                if case.find("error") is not None:
                    counts["setup_errors"] += 1
                elif case.find("failure") is not None:
                    counts["failed"] += 1
                elif case.find("skipped") is not None:
                    counts["skipped"] += 1
                else:
                    counts["passed"] += 1
        if not any(counts.values()):
            counts["blocked"] = 1
        summary = f"### Required test lane {lane}\n\n"
        summary += "\n".join(
            f"- {field.replace('_', ' ')}: {count}" for field, count in counts.items()
        )
        print(summary)
        if target := os.environ.get("GITHUB_STEP_SUMMARY"):
            with Path(target).open("a", encoding="utf-8") as stream:
                stream.write(summary + "\n")
        if target := os.environ.get("RUNNER_TEMP"):
            output = Path(target) / f"serviceflow-test-counts-{lane}.json"
            output.write_text(json.dumps({"lane": lane, **counts}), encoding="utf-8")
        return result.returncode or int(
            not counts["passed"]
            or any(counts[field] for field in ("failed", "setup_errors", "skipped", "blocked"))
        )


if __name__ == "__main__":
    sys.exit(main())
