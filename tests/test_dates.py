"""Booking ahead: the parking lot and the dentist answer for a named day, a booking is for a day, and a past or
unknown day is refused with a reason. Offline, no model; the parking server runs on a clock the tests set."""

from __future__ import annotations

import sqlite3
import threading
from datetime import date, datetime, timedelta

import httpx
import pytest

import business_data as data
from trazo_demo import dentist, parking
from scenario_server import make_server
from tests.conftest import open_day

T0 = 1_800_000_000.0  # the server's now: a fixed instant, so "today" and the weekday are known
TODAY = date.fromtimestamp(T0)


def day(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


@pytest.fixture
def server(monkeypatch):
    srv = make_server(0, slow_seconds=2.0, hold_seconds=300.0, clock=lambda: T0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("LOOM_DEMO_BACKEND", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setenv("LOOM_DEMO_TIMEOUT", "5")
    yield srv
    srv.shutdown()
    srv.server_close()


def refused(call, status: int) -> str:
    with pytest.raises(httpx.HTTPStatusError) as err:
        call()
    assert err.value.response.status_code == status
    return err.value.response.json()["error"]


# ---- parking ----

def test_a_hold_for_a_future_day_books_that_day_only(server):
    ahead = day(3)
    space = parking.list_spaces(date=ahead)["spaces"][0]
    held = parking.hold_spot(space=space, date=ahead)
    assert (held["space"], held["date"], held["today"]) == (space, ahead, TODAY.isoformat())
    assert held["weekday"] == data.WEEKDAYS[(TODAY + timedelta(days=3)).weekday()]
    assert space not in parking.list_spaces(date=ahead)["spaces"]  # held that day
    assert space in parking.list_spaces()["spaces"]                 # free today
    booked = parking.confirm_booking(held["hold_id"])
    assert (booked["space"], booked["date"]) == (space, ahead)
    with data.open_db("parking") as db:
        row = db.execute("SELECT day, source FROM bookings WHERE id = ?", (int(booked["booking_id"][5:]),)).fetchone()
    assert (row["day"], row["source"]) == (ahead, "bot")


def test_a_space_booked_for_a_day_is_not_listed_that_day_and_is_the_days_around_it(server):
    ahead = day(2)
    held = parking.hold_spot(date=ahead)
    parking.confirm_booking(held["hold_id"])
    assert held["space"] not in parking.list_spaces(date=ahead)["spaces"]
    assert held["space"] in parking.list_spaces(date=day(1))["spaces"]
    assert held["space"] in parking.list_spaces(date=day(3))["spaces"]
    refused(lambda: parking.hold_spot(space=held["space"], date=ahead), 409)
    assert parking.hold_spot(space=held["space"], date=day(3))["date"] == day(3)


def test_a_past_date_is_refused_with_its_reason(server):
    why = refused(lambda: parking.list_spaces(date=day(-1)), 422)
    assert "in the past" in why and TODAY.isoformat() in why
    refused(lambda: parking.hold_spot(date=day(-1)), 422)


def test_an_unknown_or_too_far_date_is_refused(server):
    assert "unknown date" in refused(lambda: parking.list_spaces(date="el día del juicio"), 422)
    assert "days ahead" in refused(lambda: parking.list_spaces(date=day(data.HORIZON_DAYS + 1)), 422)
    assert parking.list_spaces(date=day(data.HORIZON_DAYS))["date"] == day(data.HORIZON_DAYS)


def test_day_words_are_resolved_against_the_servers_today(server):
    assert parking.list_spaces()["date"] == TODAY.isoformat()
    assert parking.list_spaces(date="mañana")["date"] == day(1)
    friday = parking.list_spaces(date="el viernes")
    assert friday["weekday"] == "viernes"
    assert TODAY.isoformat() <= friday["date"] <= day(6)


def test_the_dashboard_shows_the_day_asked_for(server):
    ahead = day(4)
    held = parking.hold_spot(date=ahead)
    parking.confirm_booking(held["hold_id"])
    url = f"http://127.0.0.1:{server.server_port}/dashboard/parking"
    seen = httpx.get(url, params={"date": ahead}).json()
    assert seen["date"] == ahead
    assert next(s for s in seen["spaces"] if s["space"] == held["space"])["state"] == "booked"
    assert any(b["space"] == held["space"] and b["day"] == ahead for b in seen["bookings"])
    today = httpx.get(url).json()
    assert next(s for s in today["spaces"] if s["space"] == held["space"])["state"] == "free"
    assert [d["date"] for d in today["days"]] == [day(i) for i in range(7)]


# ---- dentist ----

def test_dentist_lists_one_day_and_books_ahead():
    ahead = open_day()
    listed = dentist.list_appointments(ahead)
    assert listed["date"] == ahead and listed["closed"] is False
    assert listed["slots"] and all(slot.startswith(ahead) for slot in listed["slots"])
    later = (date.fromisoformat(ahead) + timedelta(days=14))
    later += timedelta(days=1 if later.weekday() == 6 else 0)
    far = dentist.list_appointments(later.isoformat())  # past the seeded week: every time is open
    assert len(far["slots"]) == (data.DENTIST_CLOSE - data.DENTIST_OPEN) // data.DENTIST_GRID
    assert dentist.book_appointment(far["slots"][0], "Ana")["slot"] == far["slots"][0]


def test_dentist_refuses_a_past_day_and_says_sunday_is_closed():
    with pytest.raises(ValueError, match="in the past"):
        dentist.list_appointments((date.today() - timedelta(days=1)).isoformat())
    sunday = dentist.list_appointments("domingo")
    assert sunday["closed"] is True and sunday["slots"] == [] and sunday["weekday"] == "domingo"


def test_dentist_reads_the_iso_spelling_of_a_slot():
    slot = dentist.list_appointments(open_day())["slots"][0]
    booked = dentist.book_appointment(slot.replace(" ", "T") + ":00", "Ben")
    assert booked["slot"] == slot


# ---- the data layer ----

@pytest.mark.parametrize("word,offset", [
    (None, 0), ("hoy", 0), ("mañana", 1), ("Pasado mañana", 2), ("tomorrow", 1),
])
def test_relative_words(word, offset):
    today = date(2026, 12, 2)  # a Wednesday
    assert data.resolve_day(word, today) == today + timedelta(days=offset)


@pytest.mark.parametrize("word,expected", [
    ("miércoles", "2026-12-02"), ("miercoles", "2026-12-02"), ("viernes", "2026-12-04"), ("el viernes", "2026-12-04"),
    ("próximo lunes", "2026-12-07"), ("Friday", "2026-12-04"), ("2026-12-25", "2026-12-25"),
])
def test_weekdays_count_today_and_dates_pass_through(word, expected):
    assert data.resolve_day(word, date(2026, 12, 2)).isoformat() == expected


def test_an_old_database_is_reseeded_with_the_current_schema(data_dir):
    data_dir.mkdir(parents=True, exist_ok=True)
    old = sqlite3.connect(data.db_path("parking"))  # schema 1: holds had no day, meta no schema key
    old.executescript("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                      "INSERT INTO meta VALUES ('seeded_at', '2026-11-30T10:00:00');"
                      "CREATE TABLE holds (id INTEGER PRIMARY KEY, space TEXT, expires_at REAL);")
    old.close()
    with data.open_db("parking") as db:
        assert db.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()["value"] == data.SCHEMA_VERSION
        assert "day" in {row["name"] for row in db.execute("PRAGMA table_info(holds)")}
