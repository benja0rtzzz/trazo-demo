"""The dentist bot's capability handlers, over in-memory state (a demo, not a practice system).

Loom calls a handler as `handler(**params)` in a worker thread. A handler that cannot do its job raises, and
Loom records that action as failed, so an appointment is never reported unless it was booked.
"""

from __future__ import annotations

import itertools
import threading
from typing import Any

_lock = threading.Lock()
_ids = itertools.count(1)
_free: list[str] = ["2026-12-03 09:00", "2026-12-03 11:00", "2026-12-04 14:00"]
_booked: dict[str, dict[str, str]] = {}  # appointment_id -> {"slot", "name"}


def list_appointments(day: str | None = None) -> dict[str, Any]:
    with _lock:
        slots = [s for s in _free if day is None or s.startswith(day)]
    return {"slots": slots}


def book_appointment(slot: str, name: str) -> dict[str, Any]:
    with _lock:
        if slot not in _free:
            raise ValueError(f"{slot} is not a free time")
        _free.remove(slot)
        appointment_id = f"A{next(_ids)}"
        _booked[appointment_id] = {"slot": slot, "name": name}
    return {"appointment_id": appointment_id, "slot": slot, "name": name}


def cancel_appointment(appointment_id: str) -> dict[str, Any]:
    with _lock:
        appointment = _booked.pop(appointment_id, None)
        if appointment is None:
            raise ValueError(f"no such appointment: {appointment_id}")
        _free.append(appointment["slot"])
        _free.sort()
    return {"appointment_id": appointment_id, "cancelled": True}
