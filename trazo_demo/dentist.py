"""The dentist bot's capability handlers, over the dentist database (`.data/dentist.sqlite3`, seeded by business_data).

Loom calls a handler as `handler(**params)` in a worker thread. A handler that cannot do its job raises, and Loom
records that action as failed, so an appointment is never reported unless it was booked.

A time is listed while at least one of the three dentists is free at it. Offered times: Mon-Sat, 09:00-18:00, on the
half hour, from now to 90 days ahead (the seed fills the coming week; later weeks are open). `list_appointments` lists
one day: `date` is 'YYYY-MM-DD' or a day word (hoy, mañana, pasado mañana, a weekday), resolved here against today
because the model is never told today's date; no date is today. Its result says which date it is about (`date`,
`weekday`, `today`, and `closed` on a Sunday). A past or unknown date raises ValueError, so Loom records it failed.
A booking takes the first free dentist, for the default 30-minute revision.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import date, datetime, timedelta
from typing import Any

from business_data import (
    DENTIST_CLOSE, DENTIST_GRID, DENTIST_OPEN, HORIZON_DAYS, check_day, day_view, open_db, resolve_day, to_minute,
    transaction,
)

SLOT_FORMAT = "%Y-%m-%d %H:%M"  # the slot strings the bot shows and books
DEFAULT_SERVICE = "revision"
DEFAULT_MINUTES = 30
_lock = threading.Lock()  # a booking checks for a free dentist and inserts: one step at a time


def _offered(start: datetime, now: datetime) -> bool:
    minute = start.hour * 60 + start.minute
    return (
        start.weekday() != 6  # closed Sunday
        and DENTIST_OPEN <= minute < DENTIST_CLOSE
        and minute % DENTIST_GRID == 0
        and start >= now
        and start.date() <= now.date() + timedelta(days=HORIZON_DAYS)
    )


def _candidates(day: date, now: datetime) -> list[datetime]:
    midnight = datetime.combine(day, datetime.min.time())
    starts = (midnight + timedelta(minutes=minute) for minute in range(DENTIST_OPEN, DENTIST_CLOSE, DENTIST_GRID))
    return [start for start in starts if _offered(start, now)]


def _parse_slot(slot: str) -> datetime:
    """A slot as list_appointments writes it, 'YYYY-MM-DD HH:MM'; the ISO spelling a model may send instead
    ('YYYY-MM-DDTHH:MM' or with ':00' seconds) names the same time and is read too. Anything else raises ValueError."""
    try:
        return datetime.strptime(slot, SLOT_FORMAT)
    except ValueError:
        start = datetime.fromisoformat(slot)  # raises ValueError for anything else
        if start.tzinfo is not None or start.second or start.microsecond:
            raise ValueError(f"{slot!r} is not a slot: write it as list_appointments does, 'YYYY-MM-DD HH:MM'") from None
        return start


def _free_dentist(conn: sqlite3.Connection, start: datetime) -> int | None:
    """The first dentist with no booking overlapping a default visit at `start`, or None."""
    begin = to_minute(start)
    row = conn.execute(
        """SELECT d.id FROM dentists d
           WHERE NOT EXISTS (SELECT 1 FROM appointments a
                             WHERE a.dentist_id = d.id AND a.status = 'booked'
                               AND a.start_min < :end AND :begin < a.start_min + a.duration_min)
           ORDER BY d.id LIMIT 1""",
        {"begin": begin, "end": begin + DEFAULT_MINUTES},
    ).fetchone()
    return None if row is None else row["id"]


def list_appointments(date: str | None = None) -> dict[str, Any]:
    now = datetime.now()
    day = resolve_day(date, now.date())
    check_day(day, now.date())
    with open_db("dentist") as conn:
        slots = [start.strftime(SLOT_FORMAT) for start in _candidates(day, now) if _free_dentist(conn, start) is not None]
    return {**day_view(day, now.date()), "closed": day.weekday() == 6, "slots": slots}


def book_appointment(slot: str, name: str) -> dict[str, Any]:
    start = _parse_slot(slot)  # a malformed slot raises ValueError
    now = datetime.now()
    with _lock, open_db("dentist") as conn, transaction(conn):
        dentist_id = _free_dentist(conn, start) if _offered(start, now) else None
        if dentist_id is None:
            raise ValueError(f"{slot} is not a free time")
        number = conn.execute(
            "INSERT INTO appointments (dentist_id, patient_id, patient_name, service_code, start_min, duration_min, "
            "status, source) VALUES (?, NULL, ?, ?, ?, ?, 'booked', 'bot')",
            (dentist_id, name, DEFAULT_SERVICE, to_minute(start), DEFAULT_MINUTES),
        ).lastrowid
    return {"appointment_id": f"A{number}", "slot": start.strftime(SLOT_FORMAT), "name": name}


def cancel_appointment(appointment_id: str) -> dict[str, Any]:
    digits = appointment_id[1:] if appointment_id[:1] == "A" else ""
    number = int(digits) if digits.isdigit() else -1
    with _lock, open_db("dentist") as conn, transaction(conn):
        cursor = conn.execute(
            "UPDATE appointments SET status = 'cancelled' WHERE id = ? AND status = 'booked'", (number,)
        )
        if cursor.rowcount == 0:
            raise ValueError(f"no such appointment: {appointment_id}")
    return {"appointment_id": appointment_id, "cancelled": True}
