"""The booking assistant's capability handlers: each calls the scenario server (a stand-in bookings
backend) and returns its result, or raises so Loom records the action as failed.

Loom calls a handler as `handler(**params)` in a worker thread and bounds it at 30 s
(`handler_timeout`). The httpx timeout here is 45 s by default, above that bound, so a `slow` backend is
cut by Loom's bound, which is the point of that scenario; tests set `LOOM_DEMO_TIMEOUT` low instead.
`book` reads the booking back after posting it and raises if it is missing, so a backend that says OK and
stores nothing is a recorded failure, never a confirmation.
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


def list_slots(day: str | None = None) -> dict[str, Any]:
    with _client() as client:
        response = client.get("/slots")
        response.raise_for_status()
        result = response.json()
    if day is not None and isinstance(result.get("slots"), list):
        result = {**result, "slots": [s for s in result["slots"] if str(s).startswith(day)]}
    return result


def book(slot: str, name: str) -> dict[str, Any]:
    with _client() as client:
        posted = client.post("/bookings", json={"slot": slot, "name": name})
        posted.raise_for_status()
        booking_id = posted.json()["id"]
        read_back = client.get(f"/bookings/{booking_id}")
        if read_back.status_code == 404:
            raise RuntimeError(f"the backend accepted booking {booking_id} but has no record of it")
        read_back.raise_for_status()
        stored = read_back.json()
    return {"booking_id": stored["id"], "slot": stored["slot"], "name": stored["name"]}


def cancel(booking_id: str) -> dict[str, Any]:
    with _client() as client:
        response = client.delete(f"/bookings/{booking_id}")
        response.raise_for_status()
        body = response.json()
    return {"booking_id": body["id"], "cancelled": body["cancelled"]}
