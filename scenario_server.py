"""A fake bookings backend for the Loom chat demo, with a scenario switch.

Run: ``python scenario_server.py [--port 8765]``. Stdlib only.

    GET  /slots            -> {"slots": ["2026-12-01 10:00", ...]}
    POST /bookings         {"slot", "name"} -> 201 {"id", "slot", "name"}
    GET  /bookings/{id}    -> the booking, or 404
    DELETE /bookings/{id}  -> {"id", "cancelled": true}, or 404
    GET/POST /scenario     {"scenario": "<name>"} -> {"scenario", "scenarios"}
    POST /reset            -> back to `normal` with fresh slots and no bookings

The scenario is what the demo flips mid-conversation to show a failing backend reaching the
customer as failed. CORS is open to the page's origin(s) (`--allow-origin`, default Loom's own
`http://127.0.0.1:8000` and `http://localhost:8000`).
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

SCENARIOS = (
    "normal",
    "fully_booked",  # no slots; a booking is refused (409)
    "slow",  # every answer sleeps past Loom's 30 s handler bound
    "server_error",  # every call is a 500
    "malformed",  # replies that break the capabilities' `returns` schemas
    "says_ok_stores_nothing",  # POST /bookings answers 201 with an id a read-back never finds
)
DEFAULT_SLOTS = ("2026-12-01 10:00", "2026-12-01 14:00", "2026-12-02 09:30", "2026-12-02 16:00")
DEFAULT_SLOW_SECONDS = 35.0
DEFAULT_ORIGINS = ("http://127.0.0.1:8000", "http://localhost:8000")


class State:
    def __init__(self, slow_seconds: float = DEFAULT_SLOW_SECONDS) -> None:
        self.lock = threading.Lock()
        self.slow_seconds = slow_seconds
        self.reset()

    def reset(self) -> None:
        self.scenario = "normal"
        self.slots = list(DEFAULT_SLOTS)
        self.bookings: dict[str, dict[str, Any]] = {}
        self.next_id = 1


def make_server(
    port: int = 8765, *, host: str = "127.0.0.1", slow_seconds: float = DEFAULT_SLOW_SECONDS,
    origins: tuple[str, ...] = DEFAULT_ORIGINS,
) -> ThreadingHTTPServer:
    """A server on `port` (0 picks a free one); `server.state` is its State."""
    state = State(slow_seconds)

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
                    state.scenario = name
                return self._send(200, {"scenario": state.scenario, "scenarios": list(SCENARIOS)})
            if path == "/reset" and method == "POST":
                with state.lock:
                    state.reset()
                return self._send(200, {"scenario": state.scenario})
            scenario = state.scenario
            if scenario == "slow":
                time.sleep(state.slow_seconds)
            if scenario == "server_error":
                return self._send(500, {"error": "internal error"})
            with state.lock:
                self._backend(method, path, scenario)

        def _backend(self, method: str, path: str, scenario: str) -> None:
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
    args = parser.parse_args()
    origins = tuple(args.allow_origin) if args.allow_origin else DEFAULT_ORIGINS
    server = make_server(args.port, origins=origins)
    print(f"scenario server on http://127.0.0.1:{args.port} (scenario: normal)", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
