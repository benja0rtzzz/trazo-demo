# trazo demo

Three customers chat at once, each with a different business's booking agent (a remote model through Loom's chat
API). Each business is its own bundle, Loom API process, store and token; every action lands in one audit panel, and a
held cancellation can be approved or rejected from the page, its outcome arriving in that customer's chat.

| customer | business | bundle | provider / model | secret |
|---|---|---|---|---|
| Ana | parking lot | `bundles/parking.yaml` | OpenRouter, `anthropic/claude-haiku-5.5` | `vault://demo/openrouter` |
| Ben | dentist | `bundles/dentist.yaml` | Anthropic, `claude-haiku-5-5`, prompt cache on | `vault://demo/anthropic` |
| Carla | barbershop | `bundles/barbershop.yaml` | OpenRouter, `anthropic/claude-haiku-5.5` | `vault://demo/openrouter` |

This repo is a consumer of Loom: bundles, handlers (`trazo_demo/`), a fake backend, a small proxy and one static page.
Check a bundle with `uv run --offline python -m loom.config bundles/parking.yaml`. `bundle.yaml`, an earlier booking
assistant, stays with its handlers and tests; the page does not serve it. Where this goes next is in
[DIRECTION.md](DIRECTION.md), a suggestion only.

## Setup

1. `uv sync`. It installs Loom from its GitHub `main`, at the commit `uv.lock` pins; `uv lock --upgrade-package loom`
   moves it to Loom's newest `main`. Loom's repository is private: git on this computer needs access to it.
2. Store both keys once in Loom's secret store in this folder (`.loom/`, git-ignored): run
   `uv run python -m loom.secrets set vault://demo/openrouter` and `uv run python -m loom.secrets set vault://demo/anthropic`,
   pasting each key and pressing Ctrl-D. Loom reads the keys, never this repo.

## Run

`./run.sh` checks both secrets, starts the fake backend (:8765), one Loom API per business (:8001 parking, :8002
dentist, :8003 barbershop) and `proxy.py` (:8000), then prints the page's address last, on its own line: open that one.
The proxy serves `web/index.html` and forwards `/api/<business>/...`, the audit stream included, to that business's
API. Each start issues the page a fresh token per business as the caller `demo-page`; the three ride in the URL
fragment, which the browser never sends to a server, and each opens only its own business. Stop with Ctrl-C.

The page has two views. **Datos** shows the business data the bots work on, read-only and refreshed every 5 s, as
counts and tables: the parking lot's spaces (free, held, occupied), active holds with their time left, today's and later
bookings; the dentist's and the barbershop's appointments per day, each person's day and the next appointments. A row of the next seven days
(free spaces or appointments under each) picks the day every table and count shows; today by default. It reads
`GET :8765/dashboard/{parking,dentist,barbershop}?date=YYYY-MM-DD`. **Demo de chat** is the
three chats, each headed by its business, provider and model, then the held actions (Approve / Reject) and the audit.
Each customer's example lines are quick-send buttons; nothing is sent until one is clicked or a message typed. A failed
action shows a short outcome in the chat; the full error is in the audit. Each `./run.sh` start closes the three open
`web` conversations (`close_chats.py`, through Loom's storage interface, since Loom has no endpoint to close one); a
reload within one run resumes them without showing earlier turns. Dark palette, orange only for state, Geist and Geist
Mono; the brand "trazo" is set in Inter Tight (all Google Fonts).

### Tokens and price

Under each chat: the tokens that conversation spent (`conversation_usage`, from Loom) and their price, computed in the
page from the list-price table in `web/index.html` (`LIST_PRICES`, keyed by model id, USD per million):

| model id | input | output | cache write | cache read |
|---|---|---|---|---|
| `anthropic/claude-haiku-5.5` (OpenRouter) | 0.10 | 0.50 | not listed | not listed |
| `claude-haiku-5-5` (Anthropic) | 0.10 | 0.50 | 0.125 | 0.01 |

`input_tokens` is the whole prompt, so with cache counts the page prices (input − read − write) at the input price and
reads and writes at theirs (at the input price where none is listed); without them all input is input. Reasoning is
already inside output. A model not in the table shows tokens only. A turn's own tokens appear under its reply; they come
with the turn's response, so a reload drops them (the conversation total stays).

## Business data

The parking, dentist and barbershop businesses each keep their data in SQLite, in `.data/<business>.sqlite3` (git
ignores it; `LOOM_DEMO_DATA_DIR` moves it). A missing database is created and seeded on first use, and the parking
lot's holds and bookings survive a restart. All of it is fake: invented names and phones in the fictional
+52 55 0000 XXXX range, with dates relative to today. To start fresh, delete `.data/`, or `curl -X POST
localhost:8765/reset` to re-seed all three.

## Booking ahead

All three bots answer for a named day and book ahead, up to 90 days. Parking: `list_spaces(date)` lists the spaces free that
day, and `hold_spot(space, date)` holds one for that day; `confirm_booking` books the whole day, so the space is not
free that day and is free the days around it. Dentist: `list_appointments(date)` lists that day's open times (none on
Sunday, `closed: true`); the barbershop's does the same (`trazo_demo/barbershop.py`: 10:00–20:00, a 30-minute cut). `date` is optional (today) and takes `YYYY-MM-DD` or the customer's own word: hoy, mañana,
pasado mañana, or a weekday, which means the next one counting today (on a Wednesday, "miércoles" is today and
"viernes" is in two days). Loom does not tell the model today's date, so the day is resolved where the clock is, in the
backend (`GET :8765/parking/spaces?date=viernes`) and in the dentist's handler, and every result carries `date`,
`weekday` and `today`; the bundles tell the model to pass the customer's word and to name the date the result gives. A
past day, one more than 90 days ahead or a word it cannot read is refused: 422 from the backend with the reason (e.g.
`2026-11-30 is in the past (today is 2026-12-02)`), a `ValueError` from the dentist's handler. The parking database
stores each hold's and booking's `day`; a database from before this (no `schema` 2 in `meta`) is re-seeded on first use.

## Tests

    uv run pytest -q

Offline, no model. They need the Loom this demo runs against (see Setup).

## Notes

- Every call the page makes to Loom goes through `api()` in `web/index.html`, which sends that business's token; each
  live audit stream sends it as the WebSocket subprotocol. An approval is recorded as the caller `demo-page`.
- Handlers' httpx timeout is 45 s (`LOOM_DEMO_TIMEOUT`), above Loom's 30 s handler bound.
- The store is `.loom/` in this folder (git-ignored); delete it to start fresh.

## Proposal: an operator dashboard (not built)

A second page for the business's staff, built after Loom's goal 12 gives a conversation a takeover state. It
reads and acts only through Loom's API, with a `human` token whose role names the operator.

- **Left, the inbox:** conversations by last message, each with a badge: *agent*, *waiting for a person* (the model
  proposed `request_human`), *taken over* (by whom), *action held*.
- **Middle, the transcript:** customer, agent and operator turns, with each action's recorded outcome inline. The
  message box works only after **Take over**, which silences the model for that conversation; **Hand back**
  returns it to the agent, which sees the operator's turns as part of the conversation.
- **Right, the customer:** their channel and identity, their records from the business database, and held actions
  with Approve and Reject, shown only to an operator whose role the capability's `approvers` names.

What Loom must provide first (goal 12): the takeover state, the `operator` turn role, take-over / hand-back /
operator-turn endpoints, `request_human`, and approver roles. Until then the dashboard can only be a static mock.

## Chores left

- [ ] A real messaging-app connector in place of the page.
- [ ] Name `customer` on the booking capabilities, so a handler only reaches its own customer's records (the page
  already opens each chat as its customer on the `web` channel).
- [ ] A scheduled cycle for a goal-less bundle's notifications (today `--launchd` refuses a bundle with no goal).
- [ ] Deploy beyond localhost.
- [ ] The operator dashboard above, once Loom's goal 12 has takeover.
