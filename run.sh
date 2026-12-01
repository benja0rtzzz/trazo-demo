#!/usr/bin/env bash
# ./run.sh [parking|dentist] — starts the fake backend (:8765, no page), Loom's API and the page (:8000) for one bot:
# no name is the booking bot (bundle.yaml), a name is bundles/<name>.yaml. Every bot reads one model key,
# vault://demo/openrouter, from Loom's secret store in this folder. Loom comes from its GitHub main (pyproject.toml).
set -euo pipefail
cd "$(dirname "$0")"
uv run python -m loom.secrets list demo 2>/dev/null | grep -qx openrouter || {
  echo "no model key: run  uv run python -m loom.secrets set vault://demo/openrouter  and paste your OpenRouter key" >&2; exit 2; }
bundle=bundle.yaml
if [ $# -gt 0 ]; then bundle="bundles/$1.yaml"; fi
[ -f "$bundle" ] || { echo "no bot named '${1:-}': try ./run.sh, ./run.sh parking or ./run.sh dentist" >&2; exit 2; }
[ "${RUN_SH_DRY:-}" = 1 ] && { echo "would start $bundle"; exit 0; }  # tests: checks the arguments and .env, starts nothing
uv run python scenario_server.py &
pids=$!
trap 'kill $pids 2>/dev/null || true' EXIT INT TERM
uv run python -m loom.core "$bundle"   # creates the store once; asks no model (the bot has no goal)
uv run python close_chats.py "$bundle" Ana Ben Carla   # each start, the page's three chats begin empty
# A fresh token for the page each start: the old one is revoked, the new one rides in the URL fragment.
uv run python -m loom.api.tokens revoke "$bundle" demo-page >/dev/null 2>&1 || true
token=$(uv run python -m loom.api.tokens issue "$bundle" demo-page --kind human)
uv run python -m loom.api "$bundle" --viewer web &
pids="$pids $!"
until curl -s -o /dev/null http://127.0.0.1:8000/health; do sleep 0.5; done
echo
echo "Ready ($bundle). :8765 is the fake backend and has no page. Open this address in your browser:"
echo "http://127.0.0.1:8000/viewer/?v=$(date +%s)#token=$token"   # a new address each start: no browser serves a stale page
wait
