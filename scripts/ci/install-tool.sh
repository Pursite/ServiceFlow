#!/usr/bin/env bash
set -euo pipefail

case "${1:-}" in
  actionlint)
    url=https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_linux_amd64.tar.gz
    sha=8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8
    ;;
  gitleaks)
    url=https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_linux_x64.tar.gz
    sha=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb
    ;;
  *) echo "Expected actionlint or gitleaks." >&2; exit 2 ;;
esac

tools="${RUNNER_TEMP:?use a dedicated temporary directory}/ci-tools"
mkdir -p "$tools"
archive=$(mktemp "$tools/archive.XXXXXX")
trap 'rm -f "$archive"' EXIT
curl --fail --silent --show-error --location --max-time 60 --retry 2 "$url" --output "$archive"
printf '%s  %s\n' "$sha" "$archive" | sha256sum --check --status
tar -xzf "$archive" -C "$tools" -- "$1"
