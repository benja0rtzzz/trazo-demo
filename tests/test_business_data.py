"""The three demo databases: created on first use in the data dir, seeded with plausible fake data, dated from
today, and seeding again adds nothing. Offline, no model."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

import business_data as data

TABLES = {
    "parking": {"spaces", "rates", "customers", "holds", "bookings", "meta"},
    "dentist": {"dentists", "services", "patients", "appointments", "meta"},
    "barbershop": {"barbers", "services", "customers", "appointments", "meta"},
}
# (min, max) row counts a plausible seed lands in
ROWS = {
    "parking": {"spaces": (40, 40), "rates": (8, 8), "customers": (25, 25), "holds": (3, 3), "bookings": (8, 40)},
    "dentist": {"dentists": (3, 3), "services": (6, 6), "patients": (40, 40), "appointments": (100, 400)},
    "barbershop": {"barbers": (4, 4), "services": (5, 5), "customers": (30, 30), "appointments": (100, 400)},
}


def _tables(conn) -> set[str]:
    return {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _counts(business: str) -> dict[str, int]:
    with data.open_db(business) as conn:
        return {
            table: conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"] for table in ROWS[business]
        }


@pytest.mark.parametrize("business", data.BUSINESSES)
def test_created_on_first_use_in_the_data_dir(business, data_dir):
    path = data.db_path(business)
    assert path == data_dir / f"{business}.sqlite3" and not path.exists()
    with data.open_db(business) as conn:
        assert _tables(conn) >= TABLES[business]
    assert path.exists()


@pytest.mark.parametrize("business", data.BUSINESSES)
def test_row_counts_are_plausible(business):
    for table, (low, high) in ROWS[business].items():
        count = _counts(business)[table]
        assert low <= count <= high, f"{business}.{table} has {count} rows"


def test_parking_lot_is_partly_taken_now_and_has_holds_on_record():
    with data.open_db("parking") as conn:
        now = datetime.now().timestamp()
        taken = conn.execute(
            "SELECT COUNT(*) AS n FROM bookings WHERE status = 'confirmed' AND starts_at <= ? "
            "AND (ends_at IS NULL OR ends_at > ?)", (now, now),
        ).fetchone()["n"]
        live = conn.execute("SELECT COUNT(*) AS n FROM holds WHERE expires_at > ?", (now - 3600,)).fetchone()["n"]
    assert 1 <= taken < 40
    assert live >= 1


def test_dentist_is_about_sixty_percent_booked_over_the_coming_week():
    with data.open_db("dentist") as conn:
        booked = conn.execute("SELECT COALESCE(SUM(duration_min), 0) AS m FROM appointments WHERE status = 'booked'").fetchone()["m"]
    capacity = 6 * 3 * (data.DENTIST_CLOSE - data.DENTIST_OPEN)  # six working days, three dentists
    assert 0.45 <= booked / capacity <= 0.75


@pytest.mark.parametrize("business,table,column", [
    ("dentist", "appointments", "start_min"),
    ("barbershop", "appointments", "start_min"),
])
def test_dates_are_the_coming_week(business, table, column):
    with data.open_db(business) as conn:
        low, high = conn.execute(f"SELECT MIN({column}), MAX({column}) FROM {table}").fetchone()
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    assert today - timedelta(days=1) <= data.from_minute(low)
    assert data.from_minute(high) < today + timedelta(days=7)


def test_phones_are_in_the_fictional_range():
    for business, table in (("parking", "customers"), ("dentist", "patients"), ("barbershop", "customers")):
        with data.open_db(business) as conn:
            phones = [row["phone"] for row in conn.execute(f"SELECT phone FROM {table}")]
        assert phones and all(phone.startswith("+52 55 0000 ") for phone in phones)


@pytest.mark.parametrize("business", data.BUSINESSES)
def test_seeding_again_does_not_duplicate(business):
    before = _counts(business)
    data.ensure(business)
    assert _counts(business) == before
    data.reseed(business)  # a fresh seed has the same shape, not double the rows
    assert _counts(business) == before


def test_data_dir_is_overridable(data_dir):
    assert data.data_dir() == data_dir
    assert data.db_path("parking").parent == data_dir
