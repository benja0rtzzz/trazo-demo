"""The parking-lot bot's capability handlers: each calls the scenario server's parking routes (the lot's
owner: holds, expiry and fullness are decided there) and returns its result, or raises so Loom records the
action as failed.

Loom calls a handler as `handler(**params)` in a worker thread and bounds it at 30 s (`handler_timeout`).
The httpx timeout is `LOOM_DEMO_TIMEOUT` (45 s by default), the same setting the booking handlers use. A
hold is tentative: `hold_spot` says when it expires, and `confirm_booking` refuses one that has.

A booking is for one day. `date` is 'YYYY-MM-DD' or a day word (hoy, mañana, pasado mañana, a weekday): the server
resolves it against its own today, because the model is never told today's date, and every result says which date
it is about (`date`, `weekday`, `today`), so the bot can quote it. A past or unknown date is refused (422).
"""

from __future__ import annotations

import os
from typing import Any

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:8765"
DEFAULT_TIMEOUT = 45.0


def _client() -> httpx.Client:
    return httpx.Client(
        base_url=os.environ.get("LOOM_DEMO_BACKEND", DEFAULT_BASE_URL),
        timeout=float(os.environ.get("LOOM_DEMO_TIMEOUT", DEFAULT_TIMEOUT)),
    )


DAY = ("date", "weekday", "today")


def list_spaces(date: str | None = None) -> dict[str, Any]:
    with _client() as client:
        response = client.get("/parking/spaces", params={} if date is None else {"date": date})
        response.raise_for_status()
        listed = response.json()
    return {**{k: listed[k] for k in DAY}, "spaces": listed["spaces"]}


def hold_spot(space: str | None = None, date: str | None = None) -> dict[str, Any]:
    body = {k: v for k, v in (("space", space), ("date", date)) if v is not None}
    with _client() as client:
        response = client.post("/parking/holds", json=body)
        response.raise_for_status()
        held = response.json()
    return {"hold_id": held["hold_id"], "space": held["space"], **{k: held[k] for k in DAY},
            "expires_at": held["expires_at"]}


def confirm_booking(hold_id: str) -> dict[str, Any]:
    with _client() as client:
        response = client.post(f"/parking/holds/{hold_id}/confirm")
        response.raise_for_status()
        booked = response.json()
    return {"booking_id": booked["booking_id"], "space": booked["space"], **{k: booked[k] for k in DAY}}


def cancel_reservation(booking_id: str) -> dict[str, Any]:
    with _client() as client:
        response = client.delete(f"/parking/bookings/{booking_id}")
        response.raise_for_status()
        body = response.json()
    return {"booking_id": body["booking_id"], "cancelled": body["cancelled"]}
