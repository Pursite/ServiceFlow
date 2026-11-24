#!/usr/bin/env bash
set -euo pipefail
scratch=$(mktemp -d)
trap 'rm -r "$scratch"' EXIT
cp requirements.txt requirements-dev.txt requirements-ci.txt "$scratch/"
options=(--default-index https://pypi.org/simple --generate-hashes --python-version "$(cat .python-version)" --only-binary :all: --no-header --no-annotate --no-strip-extras)
uv pip compile "${options[@]}" pyproject.toml -o "$scratch/requirements.txt"
uv pip compile "${options[@]}" --extra dev --constraint "$scratch/requirements.txt" pyproject.toml -o "$scratch/requirements-dev.txt"
uv pip compile "${options[@]}" --group ci -o "$scratch/requirements-ci.txt"
for lockfile in requirements.txt requirements-dev.txt requirements-ci.txt; do
  diff -u "$lockfile" "$scratch/$lockfile"
done
