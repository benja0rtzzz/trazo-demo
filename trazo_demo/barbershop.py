"""The barbershop bot's capability handlers, over the barbershop database (`.data/barbershop.sqlite3`).

Loom calls a handler as `handler(**params)` in a worker thread. A handler that cannot do its job raises, and Loom
records that action as failed, so an appointment is never reported unless it was booked.

Offered times: Mon-Sat, 10:00-20:00, on the quarter hour, from now to 90 days ahead; a time is listed while at least
one of the four barbers is free for a classic cut from it. `date` is resolved here against today, as the dentist's is
(`trazo_demo/dentist.py`). A booking takes the first free barber, for the default classic cut, and stores the name as a
new customer: an id past `SEEDED_BARBER_CUSTOMERS` is what marks a bot booking (the table has no source column).
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import date, datetime, timedelta
from typing import Any

from business_data import (
    HORIZON_DAYS, SHOP_CLOSE, SHOP_GRID, SHOP_OPEN, check_day, day_view, open_db, resolve_day, to_minute, transaction,
)

SLOT_FORMAT = "%Y-%m-%d %H:%M"
DEFAULT_SERVICE = "corte"
DEFAULT_MINUTES = 30
_lock = threading.Lock()  # a booking checks for a free barber and inserts: one step at a time


def _offered(start: datetime, now: datetime) -> bool:
    minute = start.hour * 60 + start.minute
    return (
        start.weekday() != 6  # closed Sunday
        and SHOP_OPEN <= minute <= SHOP_CLOSE - DEFAULT_MINUTES
        and minute % SHOP_GRID == 0
        and start >= now
        and start.date() <= now.date() + timedelta(days=HORIZON_DAYS)
    )


def _candidates(day: date, now: datetime) -> list[datetime]:
    midnight = datetime.combine(day, datetime.min.time())
    starts = (midnight + timedelta(minutes=minute) for minute in range(SHOP_OPEN, SHOP_CLOSE, SHOP_GRID))
    return [start for start in starts if _offered(start, now)]


def _parse_slot(slot: str) -> datetime:
    try:
        return datetime.strptime(slot, SLOT_FORMAT)
    except ValueError:
        start = datetime.fromisoformat(slot)  # raises ValueError for anything else
        if start.tzinfo is not None or start.second or start.microsecond:
            raise ValueError(f"{slot!r} is not a slot: write it as list_appointments does, 'YYYY-MM-DD HH:MM'") from None
        return start


def _free_barber(conn: sqlite3.Connection, start: datetime) -> int | None:
    begin = to_minute(start)
    row = conn.execute(
        """SELECT b.id FROM barbers b
           WHERE NOT EXISTS (SELECT 1 FROM appointments a
                             WHERE a.barber_id = b.id AND a.status = 'booked'
                               AND a.start_min < :end AND :begin < a.start_min + a.duration_min)
           ORDER BY b.id LIMIT 1""",
        {"begin": begin, "end": begin + DEFAULT_MINUTES},
    ).fetchone()
    return None if row is None else row["id"]


def list_appointments(date: str | None = None) -> dict[str, Any]:
    now = datetime.now()
    day = resolve_day(date, now.date())
    check_day(day, now.date())
    with open_db("barbershop") as conn:
        slots = [start.strftime(SLOT_FORMAT) for start in _candidates(day, now) if _free_barber(conn, start) is not None]
    return {**day_view(day, now.date()), "closed": day.weekday() == 6, "slots": slots}


def book_appointment(slot: str, name: str) -> dict[str, Any]:
    start = _parse_slot(slot)
    now = datetime.now()
    with _lock, open_db("barbershop") as conn, transaction(conn):
        barber_id = _free_barber(conn, start) if _offered(start, now) else None
        if barber_id is None:
            raise ValueError(f"{slot} is not a free time")
        customer = conn.execute("SELECT MAX(id) + 1 AS n FROM customers").fetchone()["n"]
        conn.execute("INSERT INTO customers (id, name, phone) VALUES (?, ?, ?)",
                     (customer, name, f"+52 55 0000 {4000 + customer:04d}"))  # the fictional range
        number = conn.execute(
            "INSERT INTO appointments (barber_id, customer_id, service_code, start_min, duration_min, status) "
            "VALUES (?, ?, ?, ?, ?, 'booked')",
            (barber_id, customer, DEFAULT_SERVICE, to_minute(start), DEFAULT_MINUTES),
        ).lastrowid
    return {"appointment_id": f"B{number}", "slot": start.strftime(SLOT_FORMAT), "name": name}


def cancel_appointment(appointment_id: str) -> dict[str, Any]:
    digits = appointment_id[1:] if appointment_id[:1] == "B" else ""
    number = int(digits) if digits.isdigit() else -1
    with _lock, open_db("barbershop") as conn, transaction(conn):
        cursor = conn.execute(
            "UPDATE appointments SET status = 'cancelled' WHERE id = ? AND status = 'booked'", (number,)
        )
        if cursor.rowcount == 0:
            raise ValueError(f"no such appointment: {appointment_id}")
    return {"appointment_id": appointment_id, "cancelled": True}
