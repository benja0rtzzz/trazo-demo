#!/usr/bin/env bash
# ./run.sh starts the fake backend (:8765, no page), one Loom API per business (parking :8001, dentist :8002,
# barbershop :8003), each with its own store and token, and the proxy that serves the page (:8000). Parking and
# barbershop read vault://demo/openrouter, the dentist reads vault://demo/anthropic, from Loom's secret store in this
# folder. Loom comes from ../loom (pyproject.toml).
set -euo pipefail
cd "$(dirname "$0")"
[ $# -eq 0 ] || { echo "./run.sh takes no arguments: it starts all three businesses" >&2; exit 2; }
names=$(uv run python -m loom.secrets list demo) || { echo "could not read the secret names (see above)" >&2; exit 2; }
missing=0
for name in openrouter anthropic; do
  grep -qx "$name" <<<"$names" || {
    echo "missing model key: run  uv run python -m loom.secrets set vault://demo/$name  , paste the key and press Ctrl-D" >&2
    missing=1; }
done
[ "$missing" = 0 ] || exit 2
[ "${RUN_SH_DRY:-}" = 1 ] && { echo "would start parking, dentist and barbershop"; exit 0; }  # starts nothing
uv run python scenario_server.py &
pids=$!
trap 'kill $pids 2>/dev/null || true' EXIT INT TERM

fragment=""
for entry in parking:8001:Ana dentist:8002:Ben barbershop:8003:Carla; do
  IFS=: read -r business port customer <<<"$entry"
  bundle="bundles/$business.yaml"
  uv run python -m loom.core "$bundle"   # creates the store once; asks no model (the bot has no goal)
  uv run python close_chats.py "$bundle" "$customer"   # each start, the page's chat begins empty
  # A fresh token for the page each start: the old one is revoked, the new one rides in the URL fragment.
  uv run python -m loom.api.tokens revoke "$bundle" demo-page >/dev/null 2>&1 || true
  token=$(uv run python -m loom.api.tokens issue "$bundle" demo-page --kind human)
  uv run python -m loom.api "$bundle" --port "$port" &
  api=$!
  pids="$pids $api"
  until curl -s -o /dev/null "http://127.0.0.1:$port/health"; do
    kill -0 "$api" 2>/dev/null || { echo "the $business API did not start" >&2; exit 1; }
    sleep 0.5
  done
  fragment="$fragment${fragment:+&}$business=$token"
done

uv run python proxy.py --port 8000 parking=8001 dentist=8002 barbershop=8003 &
proxy=$!
pids="$pids $proxy"
until curl -s -o /dev/null http://127.0.0.1:8000/viewer/; do
  kill -0 "$proxy" 2>/dev/null || { echo "the page's proxy did not start" >&2; exit 1; }
  sleep 0.5
done
echo
echo "Ready. :8765 and :8001-:8003 have no page. Open this address in your browser:"
echo "http://127.0.0.1:8000/viewer/?v=$(date +%s)#$fragment"   # a new address each start: no browser serves a stale page
wait
