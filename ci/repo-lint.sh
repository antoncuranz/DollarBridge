#!/usr/bin/env bash
# Local equivalent of .forgejo/workflows/lint.yml. Needs jactionlint, hadolint and uv.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
cd "$(dirname "$0")/.."

hadolint_all() {
  local file status=0
  while IFS= read -r file; do
    echo "$file"
    hadolint --failure-threshold warning "$file" || status=1
  done < <(git ls-files '*Dockerfile*')
  return $status
}

actions_files=(.forgejo/workflows/*.yml .forgejo/actions/*/action.yml)
step jactionlint --config-file .forgejo/jactionlint.yml "${actions_files[@]}"
step uvx zizmor==1.32.0 --offline --config .forgejo/zizmor.yml --min-severity medium "${actions_files[@]}"
step hadolint_all
