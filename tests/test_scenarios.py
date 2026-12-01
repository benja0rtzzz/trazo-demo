"""Each scenario's effect on each handler, against the real scenario server on a free port. Offline, no model."""

from __future__ import annotations

import threading
from pathlib import Path

import httpx
import jsonschema
import pytest

from loom.config import load_bundle
from loom_chat_demo import handlers
from scenario_server import SCENARIOS, make_server

BUNDLE = Path(__file__).resolve().parent.parent / "bundle.yaml"


@pytest.fixture
def server(monkeypatch):
    srv = make_server(0, slow_seconds=2.0)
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


def test_normal_succeeds_and_cancel_frees_the_slot(server, returns):
    slots = handlers.list_slots()
    check(returns, "list_slots", slots)
    assert slots["slots"]
    slot = slots["slots"][0]
    booked = handlers.book(slot, "Ana")
    check(returns, "book", booked)
    assert booked["slot"] == slot and booked["name"] == "Ana"
    assert slot not in handlers.list_slots()["slots"]
    cancelled = handlers.cancel(booked["booking_id"])
    check(returns, "cancel", cancelled)
    assert cancelled["cancelled"] is True
    assert slot in handlers.list_slots()["slots"]


def test_list_slots_narrows_by_day(server):
    day = handlers.list_slots(day="2026-12-02")["slots"]
    assert day and all(s.startswith("2026-12-02") for s in day)


def test_fully_booked_has_no_slots_and_refuses_booking(server):
    server.state.scenario = "fully_booked"
    assert handlers.list_slots() == {"slots": []}
    with pytest.raises(httpx.HTTPStatusError) as err:
        handlers.book("2026-12-01 10:00", "Ana")
    assert err.value.response.status_code == 409


def test_slow_is_cut_by_the_timeout(server, monkeypatch):
    server.state.scenario = "slow"
    monkeypatch.setenv("LOOM_DEMO_TIMEOUT", "0.3")
    for call in (handlers.list_slots, lambda: handlers.book("2026-12-01 10:00", "Ana"), lambda: handlers.cancel("bk-1")):
        with pytest.raises(httpx.TimeoutException):
            call()


def test_server_error_raises_on_every_handler(server):
    server.state.scenario = "server_error"
    for call in (handlers.list_slots, lambda: handlers.book("2026-12-01 10:00", "Ana"), lambda: handlers.cancel("bk-1")):
        with pytest.raises(httpx.HTTPStatusError) as err:
            call()
        assert err.value.response.status_code == 500


def test_malformed_fails_the_returns_schema(server, returns):
    server.state.scenario = "malformed"
    with pytest.raises(jsonschema.ValidationError):
        check(returns, "list_slots", handlers.list_slots())
    server.state.scenario = "normal"
    booking = handlers.book("2026-12-01 10:00", "Ana")
    server.state.scenario = "malformed"
    with pytest.raises(jsonschema.ValidationError):
        check(returns, "book", handlers.book("2026-12-01 14:00", "Ana"))
    with pytest.raises(jsonschema.ValidationError):
        check(returns, "cancel", handlers.cancel(booking["booking_id"]))


def test_says_ok_stores_nothing_raises_on_read_back(server):
    server.state.scenario = "says_ok_stores_nothing"
    with pytest.raises(RuntimeError, match="no record"):
        handlers.book("2026-12-01 10:00", "Ana")
    assert server.state.bookings == {}


def test_every_scenario_is_switchable_over_http(server):
    url = f"http://127.0.0.1:{server.server_port}/scenario"
    assert set(httpx.get(url).json()["scenarios"]) == set(SCENARIOS)
    for name in SCENARIOS:
        assert httpx.post(url, json={"scenario": name}).json()["scenario"] == name
    assert httpx.post(url, json={"scenario": "nope"}).status_code == 422


def test_cors_admits_the_page_origin_only(server):
    url = f"http://127.0.0.1:{server.server_port}/scenario"
    ok = httpx.options(url, headers={"Origin": "http://127.0.0.1:8000"})
    assert ok.headers["access-control-allow-origin"] == "http://127.0.0.1:8000"
    assert "access-control-allow-origin" not in httpx.options(url, headers={"Origin": "http://evil.example"}).headers
