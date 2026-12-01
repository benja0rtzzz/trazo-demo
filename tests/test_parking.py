"""The parking bot's hold-then-confirm flow against the real scenario server, with a clock the tests move.
Offline, no model."""

from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path

import httpx
import jsonschema
import pytest

from loom.config import load_bundle
from trazo_demo import parking
from scenario_server import make_server

BUNDLE = Path(__file__).resolve().parent.parent / "bundles" / "parking.yaml"
T0 = 1_800_000_000.0  # a fixed epoch the fake clock starts from


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def server(monkeypatch, clock):
    srv = make_server(0, slow_seconds=2.0, hold_seconds=300.0, clock=clock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("LOOM_DEMO_BACKEND", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setenv("LOOM_DEMO_TIMEOUT", "5")
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture(scope="module")
def returns():
    return {c.method: c.returns for c in load_bundle(str(BUNDLE)).capabilities}


def check(returns, method, result):
    jsonschema.Draft202012Validator(returns[method]).validate(result)


def refused(call, status):
    with pytest.raises(httpx.HTTPStatusError) as err:
        call()
    assert err.value.response.status_code == status


def test_hold_then_confirm_books_the_space(server, returns):
    held = parking.hold_spot()
    check(returns, "hold_spot", held)
    assert held["space"] not in parking.list_spaces()["spaces"]
    booked = parking.confirm_booking(held["hold_id"])
    check(returns, "confirm_booking", booked)
    assert booked["space"] == held["space"]
    assert booked["space"] not in parking.list_spaces()["spaces"]
    cancelled = parking.cancel_reservation(booked["booking_id"])
    check(returns, "cancel_reservation", cancelled)
    assert cancelled == {"booking_id": booked["booking_id"], "cancelled": True}
    assert booked["space"] in parking.list_spaces()["spaces"]


def test_hold_expires_after_five_minutes_by_default(monkeypatch, clock):
    srv = make_server(0, clock=clock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("LOOM_DEMO_BACKEND", f"http://127.0.0.1:{srv.server_port}")
    try:
        held = parking.hold_spot()
        expires = datetime.fromisoformat(held["expires_at"]).timestamp()
        assert expires == pytest.approx(T0 + 300)
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_live_hold_is_not_listed_and_an_expired_one_frees_its_space(server, clock):
    space = parking.list_spaces()["spaces"][1]
    held = parking.hold_spot(space=space)
    assert space not in parking.list_spaces()["spaces"]
    clock.now = T0 + 299
    assert space not in parking.list_spaces()["spaces"]
    clock.now = T0 + 300
    assert space in parking.list_spaces()["spaces"]
    # the hold is still on record, and confirm refuses it as expired
    refused(lambda: parking.confirm_booking(held["hold_id"]), 409)


def test_confirm_of_an_expired_hold_is_refused(server, clock):
    held = parking.hold_spot()
    clock.now = T0 + 301
    refused(lambda: parking.confirm_booking(held["hold_id"]), 409)
    assert held["space"] in parking.list_spaces()["spaces"]


def test_confirm_of_an_unknown_hold_is_refused(server):
    refused(lambda: parking.confirm_booking("hold-999"), 404)


def test_a_hold_can_be_confirmed_only_once(server):
    held = parking.hold_spot()
    parking.confirm_booking(held["hold_id"])
    refused(lambda: parking.confirm_booking(held["hold_id"]), 409)


def test_a_space_under_a_live_hold_cannot_be_held_again(server):
    space = parking.list_spaces()["spaces"][0]
    held = parking.hold_spot(space=space)
    refused(lambda: parking.hold_spot(space=space), 409)
    assert held["space"] == space


def test_unknown_space_is_refused(server):
    refused(lambda: parking.hold_spot(space="P99"), 404)


def test_full_lot_refuses_a_hold(server):
    server.state.scenario = "lot_full"
    server.state.apply_lot_scenario("lot_full", server.state.clock())
    assert parking.list_spaces()["spaces"] == []
    refused(lambda: parking.hold_spot(), 409)


def test_almost_full_leaves_one_space_and_a_live_hold_survives_the_switch_to_full(server):
    url = f"http://127.0.0.1:{server.server_port}/scenario"
    first = parking.hold_spot(space=parking.list_spaces()["spaces"][0])  # the customer's hold, while there is room
    httpx.post(url, json={"scenario": "almost_full"})
    left = parking.list_spaces()["spaces"]
    assert len(left) == 1 and first["space"] not in left  # others took the rest; the live hold stays
    last = parking.hold_spot()
    assert last["space"] == left[0]
    refused(lambda: parking.hold_spot(), 409)  # nothing free for a new customer
    # a spot taken mid-conversation: the lot goes full, but both live holds still confirm
    httpx.post(url, json={"scenario": "lot_full"})
    assert parking.list_spaces()["spaces"] == []
    assert parking.confirm_booking(first["hold_id"])["space"] == first["space"]
    assert parking.confirm_booking(last["hold_id"])["space"] == last["space"]


def test_reset_reseeds_the_lot_and_drops_holds_made_before_it(server):
    before = parking.list_spaces()["spaces"]
    held = parking.hold_spot(space=before[0])
    server.state.scenario = "lot_full"
    server.state.apply_lot_scenario("lot_full", server.state.clock())
    httpx.post(f"http://127.0.0.1:{server.server_port}/reset")
    assert parking.list_spaces()["spaces"] == before  # the lot is back as seeded
    # the hold was in the old database; the fresh seed has no such hold
    with pytest.raises(httpx.HTTPStatusError) as err:
        parking.confirm_booking(held["hold_id"])
    assert err.value.response.status_code == 404


def test_a_hold_survives_a_server_restart(monkeypatch, clock):
    first = make_server(0, clock=clock)
    threading.Thread(target=first.serve_forever, daemon=True).start()
    monkeypatch.setenv("LOOM_DEMO_BACKEND", f"http://127.0.0.1:{first.server_port}")
    space = parking.list_spaces()["spaces"][0]
    held = parking.hold_spot(space=space)
    first.shutdown()
    first.server_close()
    second = make_server(0, clock=clock)  # a new process on the same data dir
    threading.Thread(target=second.serve_forever, daemon=True).start()
    monkeypatch.setenv("LOOM_DEMO_BACKEND", f"http://127.0.0.1:{second.server_port}")
    try:
        assert space not in parking.list_spaces()["spaces"]
        assert parking.confirm_booking(held["hold_id"])["space"] == space
    finally:
        second.shutdown()
        second.server_close()


def test_slow_is_cut_by_the_timeout(server, monkeypatch):
    server.state.scenario = "slow"
    monkeypatch.setenv("LOOM_DEMO_TIMEOUT", "0.3")
    for call in (parking.list_spaces, parking.hold_spot, lambda: parking.confirm_booking("hold-1"),
                 lambda: parking.cancel_reservation("park-1")):
        with pytest.raises(httpx.TimeoutException):
            call()


def test_server_error_raises_on_every_handler(server):
    server.state.scenario = "server_error"
    for call in (parking.list_spaces, parking.hold_spot, lambda: parking.confirm_booking("hold-1"),
                 lambda: parking.cancel_reservation("park-1")):
        refused(call, 500)


def test_cancel_of_an_unknown_booking_is_refused(server):
    refused(lambda: parking.cancel_reservation("park-999"), 404)
