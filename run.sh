#!/usr/bin/env bash
# Starts the scenario server (8765) and Loom's API with this bundle and the page (8000).
# Needs OPENROUTER_API_KEY in this shell, and ../loom on main with goal 12 landed.
set -euo pipefail
cd "$(dirname "$0")"
: "${OPENROUTER_API_KEY:?set OPENROUTER_API_KEY in this shell first}"
uv run python scenario_server.py &
scenario=$!
trap 'kill $scenario 2>/dev/null || true' EXIT INT TERM
uv run python -m loom.core bundle.yaml   # creates the store once; asks no model (the bundle has no goal)
# A fresh token for the page each start: the old one is revoked, the new one rides in the URL fragment.
uv run python -m loom.api.tokens revoke bundle.yaml demo-page >/dev/null 2>&1 || true
token=$(uv run python -m loom.api.tokens issue bundle.yaml demo-page --kind human)
echo "open http://127.0.0.1:8000/viewer/#token=$token"
uv run python -m loom.api bundle.yaml --viewer web
