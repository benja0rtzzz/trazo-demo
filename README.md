# trazo demo

Three customers chat at once with a booking assistant (a remote model through Loom's chat API). A
scenario server stands in for the bookings backend; flip its scenario and watch a failing backend reach
the customer as failed, every action land in the audit panel, and a held action (`cancel`) be approved or
rejected from the page, its outcome arriving in that customer's chat.

This repo is a consumer of Loom: it holds a bundle, three handlers, a fake backend and one static page. Two more
service bots sit beside it as bundles: `bundles/parking.yaml` (a parking-lot bot that holds a space for five minutes,
then confirms it; the scenario server owns the lot) and `bundles/dentist.yaml` (a dentist-appointment bot, handlers
in-memory in `trazo_demo/`). Check one
with `uv run --offline python -m loom.config bundles/parking.yaml` (Loom as in Setup). Where this goes next is in
[DIRECTION.md](DIRECTION.md), a suggestion only.

## Setup

1. `uv sync`. It installs Loom from its GitHub `main`, at the commit `uv.lock` pins; `uv lock --upgrade-package loom`
   moves it to Loom's newest `main`.
2. Store your OpenRouter key once in Loom's secret store in this folder (`.loom/`, git-ignored):
   `uv run python -m loom.secrets set vault://demo/openrouter`, then paste the key and press Ctrl-D. Every bot reads it
   as `vault://demo/openrouter`; the key is read by Loom, never by this repo.

## Run

One command per bot: `./run.sh parking` (or `./run.sh dentist`, or `./run.sh` for the booking bot). It starts the fake
backend, the store, a token and Loom's API with the page, then prints the page's address last, on its own line
(`http://127.0.0.1:8000/viewer/#token=...`): open that one. `:8765` is the fake backend and has no page. Each start
issues the page a fresh token as the caller `demo-page`; the token rides in the URL fragment, which the browser never
sends to a server. Stop with Ctrl-C.

The page has two views. **Datos** shows the business data the bots work on, read-only and refreshed every 5 s, as
counts and tables: the parking lot's spaces (free, held, occupied), active holds with their time left, today's and later
bookings; the dentist's appointments per day, each dentist's day and the next appointments. A row of the next seven days
(free spaces or appointments under each) picks the day every table and count shows; today by default. It reads
`GET :8765/dashboard/parking?date=YYYY-MM-DD` and `GET :8765/dashboard/dentist?date=...`, which ignore the scenario. **Demo de chat** is the
three chats, the held actions (Approve / Reject) and the audit. Each customer's example lines are quick-send buttons, the only way to send a scripted line;
nothing is sent until one is clicked. A failed action shows a short outcome in the chat (e.g. `hold_spot falló: el
lugar ya está apartado u ocupado (409)`); the full error is in the audit. Each `./run.sh` start closes Ana's, Ben's and
Carla's open `web` conversations (`close_chats.py`, through Loom's storage interface, since Loom has no endpoint to
close one), so the chats begin empty; a reload within one run resumes them without showing earlier turns. Dark
palette, orange only for state, Geist and Geist Mono; the brand "trazo" is set in Inter Tight (all Google Fonts). The chat columns fill the window below the scenario bar. Under the chats, one line names the model, read from Loom's `GET /definition` (`inference.model`), and its list
price from a small table in the page keyed by model id (OpenRouter's list price; a model not in the table shows its
name only). There is no running cost: Loom records no per-call cost yet.

Or by hand, three terminals in this folder:

    uv run python scenario_server.py                       # the fake backend, :8765
    uv run python -m loom.core bundle.yaml                 # once: creates the store (no model call)
    uv run python -m loom.api.tokens issue bundle.yaml demo-page --kind human   # prints the page's token once
    uv run python -m loom.api bundle.yaml --viewer web     # Loom's API and the page, :8000
    # then open http://127.0.0.1:8000/viewer/#token=<the token>

## Scenarios (buttons on the page's chat demo, or `POST :8765/scenario {"scenario": "..."}`)

| scenario | the backend | what the customer sees |
|---|---|---|
| `normal` | works | slots listed, booking confirmed with its recorded outcome |
| `fully_booked` | no slots, booking refused (409) | the booking `failed` |
| `slow` | answers after 35 s | Loom cuts the handler at 30 s: `failed (timeout)` |
| `server_error` | 500 | `failed (handler_error)` |
| `malformed` | replies break the capability's `returns` | `failed (invalid_result)` |
| `says_ok_stores_nothing` | 201 with an id it never stores | `book` reads it back, finds nothing: `failed` |
| `almost_full` | the parking lot keeps one free space; a hold on it is still possible | a parking hold on the last space works, the next is refused (409) |
| `lot_full` | the parking lot has no free space; live holds still confirm | a parking hold is `failed`; a spot held earlier can still be confirmed |

`cancel` always waits in "Held for a person"; Approve or Reject there, and the result appears in that
customer's chat as an update. Reset the backend: `curl -X POST localhost:8765/reset`.

## Business data

The parking, dentist and barbershop businesses each keep their data in SQLite, in `.data/<business>.sqlite3` (git
ignores it; `LOOM_DEMO_DATA_DIR` moves it). A missing database is created and seeded on first use, and the parking
lot's holds and bookings survive a restart. All of it is fake: invented names and phones in the fictional
+52 55 0000 XXXX range, with dates relative to today. To start fresh, delete `.data/`, or `curl -X POST
localhost:8765/reset` to re-seed all three. The barbershop has data only; no bot uses it yet.

## Booking ahead

Both bots answer for a named day and book ahead, up to 90 days. Parking: `list_spaces(date)` lists the spaces free that
day, and `hold_spot(space, date)` holds one for that day; `confirm_booking` books the whole day, so the space is not
free that day and is free the days around it. Dentist: `list_appointments(date)` lists that day's open times (none on
Sunday, `closed: true`). `date` is optional (today) and takes `YYYY-MM-DD` or the customer's own word: hoy, mañana,
pasado mañana, or a weekday, which means the next one counting today (on a Wednesday, "miércoles" is today and
"viernes" is in two days). Loom does not tell the model today's date, so the day is resolved where the clock is, in the
backend (`GET :8765/parking/spaces?date=viernes`) and in the dentist's handler, and every result carries `date`,
`weekday` and `today`; the bundles tell the model to pass the customer's word and to name the date the result gives. A
past day, one more than 90 days ahead or a word it cannot read is refused: 422 from the backend with the reason (e.g.
`2026-11-30 is in the past (today is 2026-12-02)`), a `ValueError` from the dentist's handler. The parking database
stores each hold's and booking's `day`; a database from before this (no `schema` 2 in `meta`) is re-seeded on first use.

## Tests

    uv run pytest -q

Offline, no model. They need Loom with goal 12 landed (the bundle has no `goal`).

## Notes

- Every call the page makes to Loom goes through `api()` in `web/index.html`, which sends the page's token; the live
  audit stream sends it as the WebSocket subprotocol. An approval is recorded as the caller `demo-page`.
- Handlers' httpx timeout is 45 s (`LOOM_DEMO_TIMEOUT`), above Loom's 30 s handler bound, so `slow` is cut by Loom.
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
