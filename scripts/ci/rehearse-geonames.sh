#!/usr/bin/env bash
set -euo pipefail
if [[ "${GITHUB_ACTIONS:-}" != true || "${RUNNER_KIND:-}" != github-hosted ||
      "${SERVICEFLOW_ENV:-}" != test || -e .env || -L .env ]]; then
  echo "The GeoNames rehearsal requires an isolated GitHub-hosted test job." >&2
  exit 1
fi
source_dir=$(mktemp -d "$RUNNER_TEMP/geonames.XXXXXX")
export GEO_REHEARSAL_DIR="$source_dir"
python scripts/ci/geonames-rehearsal.py resources "$source_dir"
pids=()
for file in countryInfo.txt admin1CodesASCII.txt allCountries.zip alternateNamesV2.zip; do
  curl --proto '=https' --fail --silent --show-error --retry 2 --connect-timeout 15 \
    --max-time 600 --max-filesize 1073741824 --dump-header "$source_dir/$file.headers" \
    --output "$source_dir/$file" "https://download.geonames.org/export/dump/$file" &
  pids+=("$!")
done
for pid in "${pids[@]}"; do wait "$pid"; done
python scripts/ci/geonames-rehearsal.py manifest "$source_dir"

# Provisioning writes the disposable role credentials to GITHUB_ENV for later steps.
bash scripts/ci/provision-postgres.sh postgresql
printf 'GEO_REHEARSAL_DIR=%s\n' "$source_dir" >> "$GITHUB_ENV"
