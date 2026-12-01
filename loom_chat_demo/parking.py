"""The parking-lot bot's capability handlers, over in-memory state (a demo, not a parking system).

Loom calls a handler as `handler(**params)` in a worker thread. A handler that cannot do its job raises, and
Loom records that action as failed, so a reservation is never reported unless it was made.
"""

from __future__ import annotations

import itertools
import threading
from typing import Any

_lock = threading.Lock()
_ids = itertools.count(1)
_spaces: dict[str, str | None] = {f"P{n}": None for n in range(1, 5)}  # space -> reservation_id or None
_reservations: dict[str, dict[str, str]] = {}  # reservation_id -> {"space", "name"}


def list_spaces() -> dict[str, Any]:
    with _lock:
        return {"spaces": [space for space, holder in _spaces.items() if holder is None]}


def reserve(space: str, name: str) -> dict[str, Any]:
    with _lock:
        if space not in _spaces:
            raise ValueError(f"no such space: {space}")
        if _spaces[space] is not None:
            raise ValueError(f"space {space} is already reserved")
        reservation_id = f"R{next(_ids)}"
        _spaces[space] = reservation_id
        _reservations[reservation_id] = {"space": space, "name": name}
    return {"reservation_id": reservation_id, "space": space, "name": name}


def cancel_reservation(reservation_id: str) -> dict[str, Any]:
    with _lock:
        booked = _reservations.pop(reservation_id, None)
        if booked is None:
            raise ValueError(f"no such reservation: {reservation_id}")
        _spaces[booked["space"]] = None
    return {"reservation_id": reservation_id, "cancelled": True}
