"""A fake bookings backend for the trazo demo, with a scenario switch.

Run: ``python scenario_server.py [--port 8765]``. Stdlib only.

    GET  /slots            -> {"slots": ["2026-12-01 10:00", ...]}
    POST /bookings         {"slot", "name"} -> 201 {"id", "slot", "name"}
    GET  /bookings/{id}    -> the booking, or 404
    DELETE /bookings/{id}  -> {"id", "cancelled": true}, or 404
    GET/POST /scenario     {"scenario": "<name>"} -> {"scenario", "scenarios"}
    POST /reset            -> back to `normal`, fresh booking slots, and all three demo databases re-seeded

    The parking lot (the parking bot's backend, the same scenario switch). Its spaces, holds and bookings live in
    the parking database (`business_data.py`), so they survive a restart:
    GET  /parking/spaces?date=D          -> {"date", "weekday", "today", "spaces": [free that day]}
    POST /parking/holds {"space"?, "date"?} -> 201 {"hold_id", "space", "date", "weekday", "expires_at"};
                                            409 if the space (or every space) is taken that day
    POST /parking/holds/{id}/confirm     -> 201 {"booking_id", "space", "hold_id", "date", "weekday"}; 404 unknown,
                                            409 expired or already confirmed
    DELETE /parking/bookings/{id}        -> {"booking_id", "cancelled": true}, or 404

    A day D is 'YYYY-MM-DD', or a word the server resolves against its own today: hoy, mañana, pasado mañana, or a
    weekday (the next one, counting today); no date is today. A past day, one more than 90 days ahead, or an unknown
    word is a 422 that says why. A space is free on D when no unexpired hold is for D and no confirmed booking
    overlaps D from now on (a bot booking covers its whole day; an open-ended one covers every day after its start).

    Read-only views of the business data for the page's dashboard. They read the databases as they are and ignore
    the scenario (a failing backend is the bot's problem, not the operator's view). Times are local, "YYYY-MM-DD HH:MM":
    GET  /dashboard/parking?date=D  -> {"now", "date", "days", "counts", "spaces", "holds", "bookings", "upcoming"}
    GET  /dashboard/dentist?date=D  -> {"now", "date", "days", "counts", "dentists", "bookings", "upcoming"}
    GET  /dashboard/barbershop?date=D -> the dentist view's shape, with "barbers" (and per appointment
                                         "customer", "barber", "barber_id")
    (D as above, default today: `spaces`/`bookings` are that day's, `days` the next seven with their counts.)

The scenario is what the demo flips mid-conversation to show a failing backend reaching the
customer as failed. CORS is open to the page's origin(s) (`--allow-origin`, default Loom's own
`http://127.0.0.1:8000` and `http://localhost:8000`).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

import business_data

SCENARIOS = (
    "normal",
    "fully_booked",  # no slots; a booking is refused (409)
    "slow",  # every answer sleeps past Loom's 30 s handler bound
    "server_error",  # every call is a 500
    "malformed",  # replies that break the capabilities' `returns` schemas
    "says_ok_stores_nothing",  # POST /bookings answers 201 with an id a read-back never finds
    "almost_full",  # the lot has one free space; the rest are taken by others
    "lot_full",  # the lot has no free space; a hold is refused (409)
)
DEFAULT_SLOTS = ("2026-12-01 10:00", "2026-12-01 14:00", "2026-12-02 09:30", "2026-12-02 16:00")
DEFAULT_SLOW_SECONDS = 35.0
DEFAULT_HOLD_SECONDS = 300.0  # five minutes
DEFAULT_ORIGINS = ("http://127.0.0.1:8000", "http://localhost:8000")

# A space is free on a day when no unexpired, unconfirmed hold is for that day and no confirmed booking overlaps the
# day's window, which starts at the later of the day's midnight and now (a booking that already ended is no obstacle).
FREE_SPACES = """
    SELECT s.space FROM spaces s
    WHERE NOT EXISTS (SELECT 1 FROM holds h WHERE h.space = s.space AND h.day = :day
                      AND h.confirmed_booking_id IS NULL AND h.expires_at > :now)
      AND NOT EXISTS (SELECT 1 FROM bookings b WHERE b.space = s.space AND b.status = 'confirmed'
                      AND b.starts_at < :until AND (b.ends_at IS NULL OR b.ends_at > :since))
    ORDER BY s.space
"""


class BadDay(ValueError):
    """A day the server will not answer for: unknown, past or too far ahead (a 422)."""


def _today(now: float) -> date:
    return datetime.fromtimestamp(now).date()


def _resolve(raw: Any, now: float) -> date:
    """The day a request names (None is today), or BadDay saying why it is refused."""
    if raw is not None and not isinstance(raw, str):
        raise BadDay(f"date must be a string, got {raw!r}")
    today = _today(now)
    try:
        day = business_data.resolve_day(raw, today)
        business_data.check_day(day, today)
    except ValueError as exc:
        raise BadDay(str(exc)) from None
    return day


def _window(day: date, now: float) -> dict[str, float]:
    """The part of `day` still ahead at `now`, as epoch seconds (`since`, `until`)."""
    midnight = datetime.combine(day, datetime.min.time())
    return {"since": max(midnight.timestamp(), now), "until": (midnight + timedelta(days=1)).timestamp()}


def _ref_number(ref: str, prefix: str) -> int:
    """The number in 'hold-7' or 'park-7'; -1 when the reference has another shape (it matches no row)."""
    digits = ref[len(prefix):] if ref.startswith(prefix) else ""
    return int(digits) if digits.isdigit() else -1


class State:
    def __init__(
        self,
        slow_seconds: float = DEFAULT_SLOW_SECONDS,
        hold_seconds: float = DEFAULT_HOLD_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.lock = threading.Lock()
        self.slow_seconds = slow_seconds
        self.hold_seconds = hold_seconds
        self.clock = clock  # tests move it to expire holds
        self._reset_booking_bot()
        business_data.ensure("parking")  # a restart keeps the lot's data: only a missing database is seeded

    def _reset_booking_bot(self) -> None:
        self.scenario = "normal"
        self.slots = list(DEFAULT_SLOTS)
        self.bookings: dict[str, dict[str, Any]] = {}
        self.next_id = 1

    def reset(self) -> None:
        self._reset_booking_bot()
        for business in business_data.BUSINESSES:
            business_data.reseed(business)

    # --- the parking lot, in the parking database ---

    def free_spaces(self, now: float, day: date | None = None) -> list[str]:
        day = day or _today(now)
        with business_data.open_db("parking") as db:
            return [row["space"] for row in db.execute(FREE_SPACES, {"day": day.isoformat(), "now": now, **_window(day, now)})]

    def _space_exists(self, space: str) -> bool:
        with business_data.open_db("parking") as db:
            return db.execute("SELECT 1 FROM spaces WHERE space = ?", (space,)).fetchone() is not None

    def park_spaces(self, raw_day: Any, now: float) -> tuple[int, dict[str, Any]]:
        try:
            day = _resolve(raw_day, now)
        except BadDay as exc:
            return 422, {"error": str(exc)}
        return 200, {**business_data.day_view(day, _today(now)), "spaces": self.free_spaces(now, day)}

    def park_hold(self, space: Any, raw_day: Any, now: float) -> tuple[int, dict[str, Any]]:
        try:
            day = _resolve(raw_day, now)
        except BadDay as exc:
            return 422, {"error": str(exc)}
        free = self.free_spaces(now, day)
        if space is None:
            if not free:
                return 409, {"error": f"the lot is full on {day.isoformat()}"}
            space = free[0]
        elif not isinstance(space, str) or not self._space_exists(space):
            return 404, {"error": f"no such space {space!r}"}
        elif space not in free:
            return 409, {"error": f"space {space} is not free on {day.isoformat()}"}
        expires = now + self.hold_seconds
        with business_data.open_db("parking") as db, business_data.transaction(db):
            hold_id = db.execute(
                "INSERT INTO holds (space, day, expires_at, created_at) VALUES (?, ?, ?, ?)",
                (space, day.isoformat(), expires, now),
            ).lastrowid
        return 201, {"hold_id": f"hold-{hold_id}", "space": space, **business_data.day_view(day, _today(now)),
                     "expires_at": _iso(expires)}

    def park_confirm(self, hold_ref: str, now: float) -> tuple[int, dict[str, Any]]:
        with business_data.open_db("parking") as db, business_data.transaction(db):
            hold = db.execute("SELECT * FROM holds WHERE id = ?", (_ref_number(hold_ref, "hold-"),)).fetchone()
            if hold is None:
                return 404, {"error": f"no hold {hold_ref!r}"}
            if hold["confirmed_booking_id"] is not None:
                return 409, {"error": f"hold {hold_ref} is already confirmed"}
            if now >= hold["expires_at"]:
                return 409, {"error": f"hold {hold_ref} has expired"}
            day = date.fromisoformat(hold["day"])
            window = _window(day, now)  # a day's booking: from the day's start (or now, today) to its end
            booking_id = db.execute(
                "INSERT INTO bookings (space, customer_id, hold_id, day, source, status, starts_at, ends_at, created_at) "
                "VALUES (?, NULL, ?, ?, 'bot', 'confirmed', ?, ?, ?)",
                (hold["space"], hold["id"], hold["day"], window["since"], window["until"], now),
            ).lastrowid
            db.execute("UPDATE holds SET confirmed_booking_id = ? WHERE id = ?", (booking_id, hold["id"]))
        return 201, {"booking_id": f"park-{booking_id}", "space": hold["space"], "hold_id": f"hold-{hold['id']}",
                     **business_data.day_view(day, _today(now))}

    def park_cancel(self, booking_ref: str) -> tuple[int, dict[str, Any]]:
        with business_data.open_db("parking") as db, business_data.transaction(db):
            cursor = db.execute(
                "UPDATE bookings SET status = 'cancelled' WHERE id = ? AND status = 'confirmed' AND source != 'other'",
                (_ref_number(booking_ref, "park-"),),
            )
            if cursor.rowcount == 0:
                return 404, {"error": f"no parking booking {booking_ref!r}"}
        return 200, {"booking_id": booking_ref, "cancelled": True}

    def apply_lot_scenario(self, scenario: str, now: float) -> None:
        """Take free spaces for others to match the lot scenario; live holds and bookings are left alone."""
        keep_free = {"almost_full": 1, "lot_full": 0}.get(scenario)
        if keep_free is None:
            return
        free = self.free_spaces(now)
        taking = free[: max(0, len(free) - keep_free)]
        with business_data.open_db("parking") as db, business_data.transaction(db):
            db.executemany(  # open-ended: the lot stays this full on every later day too
                "INSERT INTO bookings (space, customer_id, hold_id, day, source, status, starts_at, ends_at, created_at) "
                "VALUES (?, NULL, NULL, ?, 'other', 'confirmed', ?, NULL, ?)",
                [(space, _today(now).isoformat(), now, now) for space in taking],
            )


def _local(seconds: float) -> str:
    return datetime.fromtimestamp(seconds).strftime("%Y-%m-%d %H:%M")


def parking_dashboard(now: float, day: date | None = None) -> dict[str, Any]:
    """Every space with its state on `day` (free, held or booked), the live holds of every day, the confirmed bookings
    that touch `day` and the ones after it, and the next seven days with how many spaces are free on each."""
    today = _today(now)
    day = day or today
    window = _window(day, now)
    with business_data.open_db("parking") as db:
        holds = db.execute(
            "SELECT * FROM holds WHERE confirmed_booking_id IS NULL AND expires_at > ? ORDER BY day, expires_at", (now,)
        ).fetchall()
        held = {h["space"]: h for h in holds if h["day"] == day.isoformat()}
        bookings = db.execute(
            """SELECT b.*, c.name, c.plate FROM bookings b LEFT JOIN customers c ON c.id = b.customer_id
               WHERE b.status = 'confirmed' AND (b.ends_at IS NULL OR b.ends_at > ?) ORDER BY b.starts_at, b.space""",
            (datetime.combine(day, datetime.min.time()).timestamp(),),
        ).fetchall()
        blocking = {b["space"]: b for b in bookings
                    if b["starts_at"] < window["until"] and (b["ends_at"] is None or b["ends_at"] > window["since"])}
        spaces = []
        for row in db.execute("SELECT * FROM spaces ORDER BY space"):
            space = {"space": row["space"], "section": row["section"], "covered": bool(row["covered"]), "state": "free"}
            if row["space"] in blocking:
                b = blocking[row["space"]]
                space.update(state="booked", booking_id=f"park-{b['id']}", source=b["source"],
                             until=None if b["ends_at"] is None else _local(b["ends_at"]))
            elif row["space"] in held:
                h = held[row["space"]]
                space.update(state="held", hold_id=f"hold-{h['id']}", expires_at=_local(h["expires_at"]),
                             expires_in=round(h["expires_at"] - now))
            spaces.append(space)
        days = []
        for offset in range(7):
            d = today + timedelta(days=offset)
            free = db.execute(f"SELECT COUNT(*) AS n FROM ({FREE_SPACES})", {"day": d.isoformat(), "now": now, **_window(d, now)})
            days.append({**business_data.day_view(d, today), "free": free.fetchone()["n"]})

    def booking(b: sqlite3.Row) -> dict[str, Any]:
        return {
            "booking_id": f"park-{b['id']}", "space": b["space"], "day": b["day"], "source": b["source"],
            "name": b["name"], "plate": b["plate"], "starts_at": _local(b["starts_at"]),
            "ends_at": None if b["ends_at"] is None else _local(b["ends_at"]),
            "now": b["starts_at"] <= now and (b["ends_at"] is None or b["ends_at"] > now),
        }

    day_end = window["until"]
    on_day = [booking(b) for b in bookings if b["starts_at"] < day_end and b["source"] != "other"]
    upcoming = [booking(b) for b in bookings if b["starts_at"] >= day_end]
    states = [s["state"] for s in spaces]
    return {
        "now": _local(now),
        **business_data.day_view(day, today),
        "days": days,
        "counts": {"spaces": len(spaces), "free": states.count("free"), "held": states.count("held"),
                   "booked": states.count("booked"), "bookings": len(on_day), "upcoming": len(upcoming)},
        "spaces": spaces,
        "holds": [{"hold_id": f"hold-{h['id']}", "space": h["space"], "day": h["day"],
                   "expires_at": _local(h["expires_at"]), "expires_in": round(h["expires_at"] - now)} for h in holds],
        "bookings": on_day,
        "upcoming": upcoming,
    }


def dentist_dashboard(now: float, day: date | None = None, limit: int = 40) -> dict[str, Any]:
    """The dentists, booked appointments per day for the week, `day`'s appointments and the next ones from now."""
    moment = datetime.fromtimestamp(now)
    today = moment.date()
    day = day or today
    week_start = business_data.to_minute(datetime.combine(today, datetime.min.time()))
    day_start = business_data.to_minute(datetime.combine(day, datetime.min.time()))
    now_min = business_data.to_minute(moment)
    with business_data.open_db("dentist") as db:
        dentists = [dict(row) for row in db.execute("SELECT id, name, specialty FROM dentists ORDER BY id")]
        rows = db.execute(
            """SELECT a.*, d.name AS dentist, s.name AS service, s.price_mxn FROM appointments a
               JOIN dentists d ON d.id = a.dentist_id JOIN services s ON s.code = a.service_code
               WHERE a.status = 'booked' AND a.start_min >= ? ORDER BY a.start_min, a.dentist_id""",
            (min(week_start, day_start),),
        ).fetchall()

    def appointment(a: sqlite3.Row) -> dict[str, Any]:
        start = business_data.from_minute(a["start_min"])
        return {
            "appointment_id": f"A{a['id']}", "start": start.strftime("%Y-%m-%d %H:%M"),
            "minutes": a["duration_min"], "patient": a["patient_name"], "dentist": a["dentist"],
            "dentist_id": a["dentist_id"], "service": a["service"], "price_mxn": a["price_mxn"], "source": a["source"],
        }

    days = []
    for offset in range(7):
        d = today + timedelta(days=offset)
        lo = business_data.to_minute(datetime.combine(d, datetime.min.time()))
        days.append({**business_data.day_view(d, today),
                     "booked": sum(1 for a in rows if lo <= a["start_min"] < lo + 1440)})
    week_end = week_start + 7 * 1440
    on_day = [appointment(a) for a in rows if day_start <= a["start_min"] < day_start + 1440]
    upcoming = [appointment(a) for a in rows if a["start_min"] >= now_min][:limit]
    return {
        "now": moment.strftime("%Y-%m-%d %H:%M"),
        **business_data.day_view(day, today),
        "days": days,
        "counts": {"day": len(on_day), "day_left": sum(1 for a in on_day if a["start"] >= moment.strftime("%Y-%m-%d %H:%M")),
                   "week": sum(1 for a in rows if week_start <= a["start_min"] < week_end),
                   "bot": sum(1 for a in rows if a["source"] == "bot"), "dentists": len(dentists)},
        "dentists": dentists,
        "bookings": on_day,
        "upcoming": upcoming,
    }


def barbershop_dashboard(now: float, day: date | None = None, limit: int = 40) -> dict[str, Any]:
    """The barbers, booked appointments per day for the week, `day`'s appointments and the next ones from now."""
    moment = datetime.fromtimestamp(now)
    today = moment.date()
    day = day or today
    week_start = business_data.to_minute(datetime.combine(today, datetime.min.time()))
    day_start = business_data.to_minute(datetime.combine(day, datetime.min.time()))
    now_min = business_data.to_minute(moment)
    with business_data.open_db("barbershop") as db:
        barbers = [dict(row) for row in db.execute("SELECT id, name, since_year FROM barbers ORDER BY id")]
        rows = db.execute(
            """SELECT a.*, b.name AS barber, c.name AS customer, s.name AS service, s.price_mxn FROM appointments a
               JOIN barbers b ON b.id = a.barber_id JOIN customers c ON c.id = a.customer_id
               JOIN services s ON s.code = a.service_code
               WHERE a.status = 'booked' AND a.start_min >= ? ORDER BY a.start_min, a.barber_id""",
            (min(week_start, day_start),),
        ).fetchall()

    def bot(a: sqlite3.Row) -> bool:
        return a["customer_id"] > business_data.SEEDED_BARBER_CUSTOMERS

    def appointment(a: sqlite3.Row) -> dict[str, Any]:
        return {
            "appointment_id": f"B{a['id']}",
            "start": business_data.from_minute(a["start_min"]).strftime("%Y-%m-%d %H:%M"),
            "minutes": a["duration_min"], "customer": a["customer"], "barber": a["barber"], "barber_id": a["barber_id"],
            "service": a["service"], "price_mxn": a["price_mxn"], "source": "bot" if bot(a) else "seed",
        }

    days = []
    for offset in range(7):
        d = today + timedelta(days=offset)
        lo = business_data.to_minute(datetime.combine(d, datetime.min.time()))
        days.append({**business_data.day_view(d, today),
                     "booked": sum(1 for a in rows if lo <= a["start_min"] < lo + 1440)})
    on_day = [appointment(a) for a in rows if day_start <= a["start_min"] < day_start + 1440]
    return {
        "now": moment.strftime("%Y-%m-%d %H:%M"),
        **business_data.day_view(day, today),
        "days": days,
        "counts": {"day": len(on_day), "day_left": sum(1 for a in on_day if a["start"] >= moment.strftime("%Y-%m-%d %H:%M")),
                   "week": sum(1 for a in rows if week_start <= a["start_min"] < week_start + 7 * 1440),
                   "bot": sum(1 for a in rows if bot(a)), "barbers": len(barbers)},
        "barbers": barbers,
        "bookings": on_day,
        "upcoming": [appointment(a) for a in rows if a["start_min"] >= now_min][:limit],
    }


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, tz=timezone.utc).isoformat(timespec="seconds")


def make_server(
    port: int = 8765, *, host: str = "127.0.0.1", slow_seconds: float = DEFAULT_SLOW_SECONDS,
    origins: tuple[str, ...] = DEFAULT_ORIGINS, hold_seconds: float = DEFAULT_HOLD_SECONDS,
    clock: Callable[[], float] = time.time,
) -> ThreadingHTTPServer:
    """A server on `port` (0 picks a free one); `server.state` is its State."""
    state = State(slow_seconds, hold_seconds, clock)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # quiet; the demo reads Loom's audit
            pass

        def _send(self, status: int, body: Any) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            origin = self.headers.get("Origin")
            if origin in origins:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            try:
                parsed = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return {}
            return parsed if isinstance(parsed, dict) else {}

        def _query(self) -> dict[str, str]:
            return {k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()}

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            origin = self.headers.get("Origin")
            if origin in origins:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _route(self, method: str) -> None:
            path = self.path.split("?")[0].rstrip("/") or "/"
            if path == "/scenario":
                if method == "POST":
                    name = self._body().get("scenario")
                    if name not in SCENARIOS:
                        return self._send(422, {"error": f"unknown scenario {name!r}", "scenarios": list(SCENARIOS)})
                    with state.lock:
                        state.scenario = name
                        state.apply_lot_scenario(name, state.clock())
                return self._send(200, {"scenario": state.scenario, "scenarios": list(SCENARIOS)})
            if path == "/reset" and method == "POST":
                with state.lock:
                    state.reset()
                return self._send(200, {"scenario": state.scenario})
            views = {"/dashboard/parking": parking_dashboard, "/dashboard/dentist": dentist_dashboard,
                     "/dashboard/barbershop": barbershop_dashboard}
            if path in views and method == "GET":
                with state.lock:
                    now = state.clock()
                    raw = self._query().get("date")
                    try:  # the operator may look back as well as ahead, so only the word is checked here
                        day = None if raw is None else business_data.resolve_day(raw, _today(now))
                    except ValueError as exc:
                        return self._send(422, {"error": str(exc)})
                    return self._send(200, views[path](now, day))
            scenario = state.scenario
            if scenario == "slow":
                time.sleep(state.slow_seconds)
            if scenario == "server_error":
                return self._send(500, {"error": "internal error"})
            with state.lock:
                self._backend(method, path, scenario)

        def _parking(self, method: str, path: str) -> bool:
            """Answer the parking routes; False if `path` is not one of them."""
            now = state.clock()
            if path == "/parking/spaces" and method == "GET":
                self._send(*state.park_spaces(self._query().get("date"), now))
                return True
            if path == "/parking/holds" and method == "POST":
                body = self._body()
                self._send(*state.park_hold(body.get("space"), body.get("date"), now))
                return True
            if path.startswith("/parking/holds/") and path.endswith("/confirm") and method == "POST":
                self._send(*state.park_confirm(path.removeprefix("/parking/holds/").removesuffix("/confirm"), now))
                return True
            if path.startswith("/parking/bookings/") and method == "DELETE":
                self._send(*state.park_cancel(path.removeprefix("/parking/bookings/")))
                return True
            return False

        def _backend(self, method: str, path: str, scenario: str) -> None:
            if path.startswith("/parking/") and self._parking(method, path):
                return
            if path == "/slots" and method == "GET":
                if scenario == "malformed":
                    return self._send(200, {"slots": "none left, sorry"})
                return self._send(200, {"slots": [] if scenario == "fully_booked" else list(state.slots)})
            if path == "/bookings" and method == "POST":
                body = self._body()
                slot, name = body.get("slot"), body.get("name")
                if scenario == "fully_booked" or slot not in state.slots:
                    return self._send(409, {"error": "fully booked" if scenario == "fully_booked" else "slot not available"})
                booking = {"id": f"bk-{state.next_id}", "slot": slot, "name": name}
                state.next_id += 1
                state.slots.remove(slot)
                if scenario != "says_ok_stores_nothing":
                    state.bookings[booking["id"]] = booking
                return self._send(201, booking)
            if path.startswith("/bookings/"):
                booking_id = path.removeprefix("/bookings/")
                booking = state.bookings.get(booking_id)
                if booking is None:
                    return self._send(404, {"error": f"no booking {booking_id!r}"})
                if method == "GET":
                    # malformed: the stored slot comes back as a number, which the `returns` schema refuses
                    return self._send(200, {**booking, "slot": 42} if scenario == "malformed" else booking)
                if method == "DELETE":
                    del state.bookings[booking_id]
                    state.slots.append(booking["slot"])
                    state.slots.sort()
                    return self._send(200, {"id": booking_id, "cancelled": "yes" if scenario == "malformed" else True})
            self._send(404, {"error": "not found"})

        def do_GET(self) -> None:
            self._route("GET")

        def do_POST(self) -> None:
            self._route("POST")

        def do_DELETE(self) -> None:
            self._route("DELETE")

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.state = state  # type: ignore[attr-defined]
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--allow-origin", action="append", default=None, metavar="ORIGIN")
    parser.add_argument("--hold-seconds", type=float, default=DEFAULT_HOLD_SECONDS)
    args = parser.parse_args()
    origins = tuple(args.allow_origin) if args.allow_origin else DEFAULT_ORIGINS
    server = make_server(args.port, origins=origins, hold_seconds=args.hold_seconds)
    print(f"scenario server on http://127.0.0.1:{args.port} (scenario: normal)", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
