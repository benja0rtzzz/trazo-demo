# Loom chat demo

Three customers chat at once with a booking assistant (a remote model through Loom's chat API). A
scenario server stands in for the bookings backend; flip its scenario and watch a failing backend reach
the customer as failed, every action land in the audit panel, and a held action (`cancel`) be approved or
rejected from the page, its outcome arriving in that customer's chat.

This repo is a consumer of Loom: it holds a bundle, three handlers, a fake backend and one static page. Two more
service bots sit beside it as bundles: `bundles/parking.yaml` (a parking-lot reservation bot) and
`bundles/dentist.yaml` (a dentist-appointment bot), with their handlers in-memory in `loom_chat_demo/`. Check one
with `uv run --offline python -m loom.config bundles/parking.yaml` (Loom as in Setup). Where this goes next is in
[DIRECTION.md](DIRECTION.md), a suggestion only.

## Setup

1. Loom checked out beside this repo at `../loom`, on `main` with goal 12 landed: `git -C ../loom switch main`.
2. `uv sync`
3. In your shell: `export OPENROUTER_API_KEY=...` (the key is read by Loom, never by this repo).

## Run

One command: `./run.sh`, then open the address it prints (`http://127.0.0.1:8000/viewer/#token=...`). Each start
issues the page a fresh token as the caller `demo-page`; the token rides in the URL fragment, which the browser never
sends to a server.

Or by hand, three terminals in this folder:

    uv run python scenario_server.py                       # the fake backend, :8765
    uv run python -m loom.core bundle.yaml                 # once: creates the store (no model call)
    uv run python -m loom.api.tokens issue bundle.yaml demo-page --kind human   # prints the page's token once
    uv run python -m loom.api bundle.yaml --viewer web     # Loom's API and the page, :8000
    # then open http://127.0.0.1:8000/viewer/#token=<the token>

## Scenarios (buttons at the top of the page, or `POST :8765/scenario {"scenario": "..."}`)

| scenario | the backend | what the customer sees |
|---|---|---|
| `normal` | works | slots listed, booking confirmed with its recorded outcome |
| `fully_booked` | no slots, booking refused (409) | the booking `failed` |
| `slow` | answers after 35 s | Loom cuts the handler at 30 s: `failed (timeout)` |
| `server_error` | 500 | `failed (handler_error)` |
| `malformed` | replies break the capability's `returns` | `failed (invalid_result)` |
| `says_ok_stores_nothing` | 201 with an id it never stores | `book` reads it back, finds nothing: `failed` |

`cancel` always waits in "Held for a person"; Approve or Reject there, and the result appears in that
customer's chat as an update. Reset the backend: `curl -X POST localhost:8765/reset`.

## Tests

    uv run pytest -q

Offline, no model. They need Loom with goal 12 landed (the bundle has no `goal`).

## Notes

- Every call the page makes to Loom goes through `api()` in `web/index.html`, which sends the page's token; the live
  audit stream sends it as the WebSocket subprotocol. An approval is recorded as the caller `demo-page`.
- Handlers' httpx timeout is 45 s (`LOOM_DEMO_TIMEOUT`), above Loom's 30 s handler bound, so `slow` is cut by Loom.
- The store is `.loom/` in this folder (git-ignored); delete it to start fresh.

## Chores left

- [ ] Commit this repo (the goal 12 demo work is staged, not committed).
- [ ] Push Loom's goal 12 and point Setup at the pushed `main`, not a local `../loom`.
- [ ] A real messaging-app connector in place of the page.
- [ ] Identify the customer per turn (today a token names the calling app, not the customer).
- [ ] A scheduled cycle for a goal-less bundle's notifications (today `--launchd` refuses a bundle with no goal).
- [ ] Move the model key from the shell environment to Loom's secret store.
- [ ] Deploy beyond localhost.
