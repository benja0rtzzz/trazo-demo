"""The page's read-only dashboard views of the three business databases, over the real scenario server.
Offline, no model."""

from __future__ import annotations

import threading
import time

import httpx
import pytest

from trazo_demo import dentist
from scenario_server import make_server
from tests.conftest import open_day

ORIGIN = "http://127.0.0.1:8000"


class Clock:
    def __init__(self) -> None:
        self.now = time.time()  # the seed is dated from today, so the views start from the real clock

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def server(clock):
    srv = make_server(0, slow_seconds=2.0, hold_seconds=300.0, clock=clock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def url(server, path: str) -> str:
    return f"http://127.0.0.1:{server.server_port}{path}"


def view(server, business: str) -> dict:
    r = httpx.get(url(server, f"/dashboard/{business}"), headers={"Origin": ORIGIN})
    assert r.status_code == 200 and r.headers["Access-Control-Allow-Origin"] == ORIGIN
    return r.json()


def test_parking_view_counts_every_space_once(server):
    d = view(server, "parking")
    c = d["counts"]
    assert c["spaces"] == len(d["spaces"]) == 40
    assert c["free"] + c["held"] + c["booked"] == 40
    assert c["held"] == len(d["holds"]) == 2  # the seed's two live holds; its expired one is not counted
    assert c["booked"] == 8  # the eight cars parked now
    assert {s["state"] for s in d["spaces"]} == {"free", "held", "booked"}
    assert all(h["expires_in"] > 0 for h in d["holds"])
    assert c["bookings"] == len(d["bookings"]) and c["upcoming"] == len(d["upcoming"])


def test_a_hold_and_its_confirm_show_on_the_parking_view(server, clock):
    before = view(server, "parking")["counts"]
    hold = httpx.post(url(server, "/parking/holds"), json={}).json()
    after_hold = view(server, "parking")
    assert after_hold["counts"]["held"] == before["held"] + 1
    assert after_hold["counts"]["free"] == before["free"] - 1
    space = next(s for s in after_hold["spaces"] if s["space"] == hold["space"])
    assert space["state"] == "held" and space["hold_id"] == hold["hold_id"]

    booking = httpx.post(url(server, f"/parking/holds/{hold['hold_id']}/confirm")).json()
    after_confirm = view(server, "parking")
    space = next(s for s in after_confirm["spaces"] if s["space"] == hold["space"])
    assert space["state"] == "booked" and space["booking_id"] == booking["booking_id"] and space["source"] == "bot"
    assert any(b["booking_id"] == booking["booking_id"] and b["now"] for b in after_confirm["bookings"])
    assert after_confirm["counts"]["held"] == before["held"]


def test_an_expired_hold_leaves_the_parking_view(server, clock):
    clock.now += 301  # past the seed's holds (4 minutes at most)
    d = view(server, "parking")
    assert d["counts"]["held"] == 0 and d["holds"] == []


def test_dentist_view_lists_the_week_and_the_next_appointments(server):
    d = view(server, "dentist")
    assert [x["id"] for x in d["dentists"]] == [1, 2, 3]
    assert len(d["days"]) == 7
    assert sum(day["booked"] for day in d["days"]) == d["counts"]["week"] > 0
    assert all(day["booked"] == 0 for day in d["days"] if day["weekday"] == "domingo")  # closed Sunday
    assert {day["weekday"] for day in d["days"]} >= {"domingo"}
    starts = [a["start"] for a in d["upcoming"]]
    assert starts == sorted(starts) and all(s >= d["now"] for s in starts)
    assert len(d["upcoming"]) <= 40


def test_a_bot_booking_shows_on_the_dentist_view(server):
    slot = dentist.list_appointments(open_day())["slots"][0]
    booked = dentist.book_appointment(slot, "Ana")
    d = view(server, "dentist")
    assert d["counts"]["bot"] == 1
    assert any(a["appointment_id"] == booked["appointment_id"] and a["patient"] == "Ana" and a["source"] == "bot"
               for a in d["upcoming"] + d["bookings"])


def test_a_bot_booking_shows_on_the_barbershop_view(server):
    from trazo_demo import barbershop

    before = view(server, "barbershop")
    assert before["counts"]["bot"] == 0 and before["counts"]["barbers"] == len(before["barbers"]) == 4
    booked = barbershop.book_appointment(barbershop.list_appointments(open_day())["slots"][0], "Carla")
    d = httpx.get(url(server, f"/dashboard/barbershop?date={open_day()}")).json()
    assert d["counts"]["bot"] == 1
    assert any(a["appointment_id"] == booked["appointment_id"] and a["customer"] == "Carla" and a["source"] == "bot"
               for a in d["upcoming"] + d["bookings"])


@pytest.mark.parametrize("scenario", ["server_error", "lot_full"])
def test_the_views_read_the_data_whatever_the_scenario(server, scenario):
    httpx.post(url(server, "/scenario"), json={"scenario": scenario})
    d = view(server, "parking")
    assert d["counts"]["spaces"] == 40
    if scenario == "lot_full":
        assert d["counts"]["free"] == 0
    assert view(server, "dentist")["counts"]["dentists"] == 3


def test_the_views_are_read_only(server):
    assert httpx.post(url(server, "/dashboard/parking")).status_code == 404
