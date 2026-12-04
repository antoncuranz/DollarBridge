#!/usr/bin/env bash
# Backend checks: run by .forgejo/workflows/backend-checks.yml and `make ci`.
# Needs uv. Pytest uses TEST_DATABASE_URL or starts PostgreSQL with testcontainers.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
cd "$(dirname "$0")/../backend"

step uv sync --locked
step uv run --locked ruff format --check .
step uv run --locked ruff check .
step uv run --locked mypy .
step uv run --locked pytest -q
