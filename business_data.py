"""Fake business databases for the demo: parking, dentist and barbershop, one SQLite file each.

Stdlib only. Each business is `<data_dir>/<business>.sqlite3`. The data dir is `.data/` beside this file, or
`$LOOM_DEMO_DATA_DIR` (tests use a temp dir). A database is created and seeded the first time it is used if it
is missing; once seeded, using it again changes nothing. Everything here is invented: the names are made up and
the phones are in the fictional +52 55 0000 XXXX range. Dates are relative to today (the next seven days), and a
seeded database keeps the dates it was seeded with, so `reseed` (or deleting `.data/`) refreshes them.
"""

from __future__ import annotations

import os
import random
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator

BUSINESSES = ("parking", "dentist", "barbershop")
SCHEMA_VERSION = "2"  # 2: parking holds and bookings carry the day they are for; an older database is re-seeded
HORIZON_DAYS = 90  # how far ahead a customer can ask about or book
EPOCH = datetime(1970, 1, 1)
DENTIST_OPEN, DENTIST_CLOSE, DENTIST_GRID = 9 * 60, 18 * 60, 30  # minutes after midnight; a 30-minute grid
SHOP_OPEN, SHOP_CLOSE, SHOP_GRID = 10 * 60, 20 * 60, 15

_HERE = Path(__file__).resolve().parent
_build_lock = threading.Lock()

_COMMON = "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"

_SCHEMAS: dict[str, str] = {
    "parking": """
        CREATE TABLE IF NOT EXISTS spaces (
            space TEXT PRIMARY KEY,                -- 'A-01' .. 'D-10'
            section TEXT NOT NULL,
            number INTEGER NOT NULL,
            covered INTEGER NOT NULL               -- 1 for section A
        );
        CREATE TABLE IF NOT EXISTS rates (
            section TEXT NOT NULL,
            plan TEXT NOT NULL CHECK (plan IN ('hourly', 'daily')),
            price_mxn REAL NOT NULL,
            PRIMARY KEY (section, plan)
        );
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            phone TEXT NOT NULL UNIQUE,
            plate TEXT NOT NULL UNIQUE
        );
        CREATE TABLE IF NOT EXISTS holds (         -- shown as hold-<id>; blocks its space on `day` until expires_at
            id INTEGER PRIMARY KEY,
            space TEXT NOT NULL REFERENCES spaces(space),
            day TEXT NOT NULL,                     -- 'YYYY-MM-DD': the day the space is held for
            expires_at REAL NOT NULL,              -- epoch seconds
            confirmed_booking_id INTEGER,          -- set by confirm; the booking then holds the space
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS bookings (      -- shown as park-<id>
            id INTEGER PRIMARY KEY,
            space TEXT NOT NULL REFERENCES spaces(space),
            customer_id INTEGER REFERENCES customers(id),
            hold_id INTEGER REFERENCES holds(id),
            day TEXT NOT NULL,                     -- 'YYYY-MM-DD' the booking starts on (a bot booking is that whole day)
            source TEXT NOT NULL CHECK (source IN ('seed', 'bot', 'other')),  -- 'other': someone else's car
            status TEXT NOT NULL CHECK (status IN ('confirmed', 'cancelled')),
            starts_at REAL NOT NULL,               -- epoch seconds
            ends_at REAL,                          -- NULL: open-ended until cancelled
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS bookings_by_space ON bookings(space, status);
        CREATE INDEX IF NOT EXISTS holds_by_space ON holds(space, day, expires_at);
        CREATE INDEX IF NOT EXISTS bookings_by_day ON bookings(day, status);
    """,
    "dentist": """
        CREATE TABLE IF NOT EXISTS dentists (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            specialty TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS services (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            duration_min INTEGER NOT NULL,
            price_mxn REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS patients (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            phone TEXT NOT NULL UNIQUE,
            birth_date TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS appointments (  -- shown as A<id>
            id INTEGER PRIMARY KEY,
            dentist_id INTEGER NOT NULL REFERENCES dentists(id),
            patient_id INTEGER REFERENCES patients(id),       -- NULL for a bot booking (a name only)
            patient_name TEXT NOT NULL,
            service_code TEXT NOT NULL REFERENCES services(code),
            start_min INTEGER NOT NULL,            -- minutes since 1970-01-01, local time
            duration_min INTEGER NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('booked', 'cancelled')),
            source TEXT NOT NULL CHECK (source IN ('seed', 'bot'))
        );
        CREATE INDEX IF NOT EXISTS appointments_by_dentist ON appointments(dentist_id, start_min);
    """,
    "barbershop": """
        CREATE TABLE IF NOT EXISTS barbers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            since_year INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS services (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            duration_min INTEGER NOT NULL,
            price_mxn REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            phone TEXT NOT NULL UNIQUE
        );
        CREATE TABLE IF NOT EXISTS appointments (
            id INTEGER PRIMARY KEY,
            barber_id INTEGER NOT NULL REFERENCES barbers(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            service_code TEXT NOT NULL REFERENCES services(code),
            start_min INTEGER NOT NULL,            -- minutes since 1970-01-01, local time
            duration_min INTEGER NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('booked', 'cancelled'))
        );
        CREATE INDEX IF NOT EXISTS appointments_by_barber ON appointments(barber_id, start_min);
    """,
}

PARKING_RATES = (
    ("A", "hourly", 45.0), ("A", "daily", 220.0),
    ("B", "hourly", 40.0), ("B", "daily", 190.0),
    ("C", "hourly", 30.0), ("C", "daily", 150.0),
    ("D", "hourly", 25.0), ("D", "daily", 120.0),
)
DENTISTS = (
    ("Dr. Iván Ortega Rivas", "Odontología general"),
    ("Dra. Sofía Medina Castro", "Ortodoncia"),
    ("Dr. Ricardo Solís Vega", "Endodoncia"),
)
DENTAL_SERVICES = (  # code, name, minutes, price in MXN
    ("revision", "Revisión", 30, 450.0),
    ("limpieza", "Limpieza dental", 30, 650.0),
    ("ortodoncia", "Ajuste de ortodoncia", 30, 900.0),
    ("extraccion", "Extracción simple", 60, 1200.0),
    ("blanqueamiento", "Blanqueamiento", 60, 3500.0),
    ("endodoncia", "Endodoncia", 90, 4200.0),
)
BARBERS = (("Éric Salinas", 2014), ("Mauro Beltrán", 2018), ("Tomás Quiroz", 2020), ("Alfredo Núñez", 2011))
SEEDED_BARBER_CUSTOMERS = 30  # a customer past these was added by a bot booking
BARBER_SERVICES = (
    ("corte", "Corte clásico", 30, 180.0),
    ("corte_barba", "Corte y barba", 45, 260.0),
    ("barba", "Arreglo de barba", 15, 90.0),
    ("afeitado", "Afeitado tradicional", 30, 220.0),
    ("corte_nino", "Corte infantil", 30, 130.0),
)
FIRST_NAMES = (
    "Mariana", "Sofía", "Valeria", "Daniela", "Fernanda", "Lucía", "Camila", "Regina", "Ximena", "Andrea",
    "Paola", "Gabriela", "Carlos", "Luis", "José", "Miguel", "Juan", "Diego", "Alejandro", "Emilio", "Jorge",
    "Roberto", "Javier", "Hugo", "Mauricio", "Ricardo", "Rodrigo", "Pablo", "Iván", "Gerardo",
)
LAST_NAMES = (
    "Hernández", "García", "Martínez", "López", "González", "Rodríguez", "Pérez", "Sánchez", "Ramírez", "Torres",
    "Flores", "Rivera", "Gómez", "Díaz", "Cruz", "Morales", "Reyes", "Ortiz", "Gutiérrez", "Chávez", "Ruiz",
    "Mendoza", "Aguilar", "Castillo", "Romero", "Vázquez", "Jiménez", "Moreno", "Ramos", "Herrera",
)
PLATE_LETTERS = "BCDFGHJKLMNPRSTVWXYZ"


def to_minute(moment: datetime) -> int:
    """A naive local datetime as whole minutes since 1970-01-01 (the appointments' start_min)."""
    return int((moment - EPOCH).total_seconds() // 60)


def from_minute(minute: int) -> datetime:
    return EPOCH + timedelta(minutes=minute)


def data_dir() -> Path:
    return Path(os.environ.get("LOOM_DEMO_DATA_DIR") or _HERE / ".data")


def db_path(business: str) -> Path:
    if business not in BUSINESSES:
        raise ValueError(f"no such business {business!r}: {', '.join(BUSINESSES)}")
    return data_dir() / f"{business}.sqlite3"


def _open(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)  # transactions are explicit
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """A write transaction: BEGIN IMMEDIATE, COMMIT on success, ROLLBACK when the block raises."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


@contextmanager
def open_db(business: str) -> Iterator[sqlite3.Connection]:
    """Open a business's database (created and seeded first if missing) and close it after the block."""
    conn = _open(ensure(business))
    try:
        yield conn
    finally:
        conn.close()


def ensure(business: str) -> Path:
    """Path of the business's database, creating and seeding it if it is missing or has an older schema."""
    path = db_path(business)
    if not _current(path):
        with _build_lock:
            if not _current(path):
                _build(business, datetime.now())
    return path


def _current(path: Path) -> bool:
    """The database exists and was built with this SCHEMA_VERSION (the data is fake: an old one is re-seeded)."""
    if not path.exists():
        return False
    conn = _open(path)
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
    except sqlite3.Error:
        return False
    finally:
        conn.close()
    return row is not None and row["value"] == SCHEMA_VERSION


# ---- days as customers name them ----

WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_WEEKDAY_WORDS = {
    **{name: i for i, name in enumerate(WEEKDAYS)},
    "miercoles": 2, "sabado": 5,
    **{name: i for i, name in enumerate(("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"))},
}
_RELATIVE = {"hoy": 0, "today": 0, "mañana": 1, "manana": 1, "tomorrow": 1, "pasado mañana": 2, "pasado manana": 2}


def resolve_day(text: str | None, today: date) -> date:
    """The date a customer's day names: None is today; 'YYYY-MM-DD'; 'hoy', 'mañana', 'pasado mañana'; or a weekday
    ('viernes', 'el viernes', 'friday'), the next one counting today. Anything else raises ValueError. It does not
    refuse a past date: the caller says what a past date means for it."""
    if text is None:
        return today
    word = " ".join(str(text).strip().lower().split())
    for prefix in ("el próximo ", "el proximo ", "próximo ", "proximo ", "este ", "el ", "next ", "this "):
        if word.startswith(prefix):
            word = word[len(prefix):]
            break
    if word in _RELATIVE:
        return today + timedelta(days=_RELATIVE[word])
    if word in _WEEKDAY_WORDS:
        return today + timedelta(days=(_WEEKDAY_WORDS[word] - today.weekday()) % 7)
    try:
        return date.fromisoformat(word)
    except ValueError:
        raise ValueError(
            f"unknown date {text!r}: give YYYY-MM-DD, hoy, mañana, pasado mañana or a weekday"
        ) from None


def check_day(day: date, today: date) -> None:
    """Refuse a day in the past or more than HORIZON_DAYS ahead, with a message a person can read."""
    if day < today:
        raise ValueError(f"{day.isoformat()} is in the past (today is {today.isoformat()})")
    if day > today + timedelta(days=HORIZON_DAYS):
        raise ValueError(f"{day.isoformat()} is more than {HORIZON_DAYS} days ahead (today is {today.isoformat()})")


def day_view(day: date, today: date) -> dict[str, str]:
    """How a result names the day it is about, so the bot can quote it: the date, its weekday, and today's date."""
    return {"date": day.isoformat(), "weekday": WEEKDAYS[day.weekday()], "today": today.isoformat()}


def reseed(business: str) -> Path:
    """Replace the business's database with a freshly seeded one (the scenario server's POST /reset)."""
    with _build_lock:
        _build(business, datetime.now())
    return db_path(business)


def _build(business: str, now: datetime) -> None:
    """Build the database in a temp file and move it into place, so a half-built file is never seen."""
    path = db_path(business)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    conn = _open(tmp)
    try:
        conn.executescript(_COMMON + _SCHEMAS[business])
        with transaction(conn):
            _seed(conn, business, now)
    finally:
        conn.close()
    os.replace(tmp, path)


def _seed(conn: sqlite3.Connection, business: str, now: datetime) -> None:
    if conn.execute("SELECT 1 FROM meta WHERE key = 'seeded_at'").fetchone() is not None:
        return  # seeding twice adds nothing
    rng = random.Random(f"{business}-demo")  # the same fake people every time; the dates follow today
    {"parking": _seed_parking, "dentist": _seed_dentist, "barbershop": _seed_barbershop}[business](conn, rng, now)
    conn.execute("INSERT INTO meta (key, value) VALUES ('seeded_at', ?)", (now.isoformat(timespec="seconds"),))
    conn.execute("INSERT INTO meta (key, value) VALUES ('schema', ?)", (SCHEMA_VERSION,))


def _person(rng: random.Random) -> str:
    return f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)} {rng.choice(LAST_NAMES)}"


def _phone(number: int) -> str:
    return f"+52 55 0000 {number:04d}"  # the fictional range


def _plate(rng: random.Random, taken: set[str]) -> str:
    while True:
        plate = "".join(rng.choice(PLATE_LETTERS) for _ in range(3)) + f"-{rng.randint(0, 999):03d}"
        if plate not in taken:
            taken.add(plate)
            return plate


def _week(now: datetime) -> list[datetime]:
    """Midnight of today and the six days after it."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return [today + timedelta(days=d) for d in range(7)]


def _seed_parking(db: sqlite3.Connection, rng: random.Random, now: datetime) -> None:
    t = now.timestamp()
    spaces = [(f"{section}-{n:02d}", section, n, int(section == "A")) for section in "ABCD" for n in range(1, 11)]
    db.executemany("INSERT INTO spaces (space, section, number, covered) VALUES (?, ?, ?, ?)", spaces)
    db.executemany("INSERT INTO rates (section, plan, price_mxn) VALUES (?, ?, ?)", PARKING_RATES)
    taken: set[str] = set()
    db.executemany(
        "INSERT INTO customers (id, name, phone, plate) VALUES (?, ?, ?, ?)",
        [(i, _person(rng), _phone(1000 + i), _plate(rng, taken)) for i in range(1, 26)],
    )
    free = [space for space, *_ in spaces]
    rng.shuffle(free)
    busy: dict[str, list[tuple[float, float]]] = {}  # space -> (starts, ends), for the overlap check

    def book(space: str, customer: int, starts: float, ends: float | None, created: float) -> None:
        db.execute(
            "INSERT INTO bookings (space, customer_id, hold_id, day, source, status, starts_at, ends_at, created_at) "
            "VALUES (?, ?, NULL, ?, 'seed', 'confirmed', ?, ?, ?)",
            (space, customer, date.fromtimestamp(starts).isoformat(), starts, ends, created),
        )
        busy.setdefault(space, []).append((starts, ends if ends is not None else float("inf")))

    for customer in range(1, 9):  # eight cars parked now, each for a few more hours
        book(free.pop(), customer, t - rng.uniform(1, 3) * 3600, t + rng.uniform(2, 8) * 3600, t - rng.uniform(600, 86400))
    for expires, created in ((t + 240, t - 60), (t + 150, t - 90), (t - 300, t - 600)):  # two live holds, one expired
        db.execute("INSERT INTO holds (space, day, expires_at, created_at) VALUES (?, ?, ?, ?)",
                   (free.pop(), now.date().isoformat(), expires, created))
    today = _week(now)[0]
    for _ in range(12):  # later bookings, over the coming days
        starts = (today + timedelta(days=rng.randint(1, 6), hours=rng.choice((7, 8, 9, 10, 11)))).timestamp()
        ends = starts + rng.choice((3, 4, 8, 24)) * 3600
        space = rng.choice(free)
        if any(s < ends and starts < e for s, e in busy.get(space, [])):
            continue
        book(space, rng.randint(9, 25), starts, ends, t - rng.uniform(3600, 4 * 86400))


def _seed_dentist(db: sqlite3.Connection, rng: random.Random, now: datetime) -> None:
    db.executemany(
        "INSERT INTO dentists (id, name, specialty) VALUES (?, ?, ?)",
        [(i, name, specialty) for i, (name, specialty) in enumerate(DENTISTS, 1)],
    )
    db.executemany("INSERT INTO services (code, name, duration_min, price_mxn) VALUES (?, ?, ?, ?)", DENTAL_SERVICES)
    patients = [
        (i, _person(rng), _phone(2000 + i),
         date(rng.randint(1955, 2012), rng.randint(1, 12), rng.randint(1, 28)).isoformat())
        for i in range(1, 41)
    ]
    db.executemany("INSERT INTO patients (id, name, phone, birth_date) VALUES (?, ?, ?, ?)", patients)
    names = {patient[0]: patient[1] for patient in patients}
    for day in _week(now):
        if day.weekday() == 6:  # closed Sunday
            continue
        for dentist_id in range(1, len(DENTISTS) + 1):
            minute = DENTIST_OPEN
            while minute < DENTIST_CLOSE:
                if rng.random() < 0.5:  # about 60% of the dentists' time is booked
                    code, _, duration, _ = rng.choice(DENTAL_SERVICES)
                    if minute + duration <= DENTIST_CLOSE:
                        patient = rng.randint(1, 40)
                        db.execute(
                            "INSERT INTO appointments (dentist_id, patient_id, patient_name, service_code, start_min, "
                            "duration_min, status, source) VALUES (?, ?, ?, ?, ?, ?, 'booked', 'seed')",
                            (dentist_id, patient, names[patient], code,
                             to_minute(day + timedelta(minutes=minute)), duration),
                        )
                        minute += duration
                        continue
                minute += DENTIST_GRID


def _seed_barbershop(db: sqlite3.Connection, rng: random.Random, now: datetime) -> None:
    db.executemany(
        "INSERT INTO barbers (id, name, since_year) VALUES (?, ?, ?)",
        [(i, name, year) for i, (name, year) in enumerate(BARBERS, 1)],
    )
    db.executemany("INSERT INTO services (code, name, duration_min, price_mxn) VALUES (?, ?, ?, ?)", BARBER_SERVICES)
    customers = [(i, _person(rng), _phone(3000 + i)) for i in range(1, SEEDED_BARBER_CUSTOMERS + 1)]
    db.executemany("INSERT INTO customers (id, name, phone) VALUES (?, ?, ?)", customers)
    for day in _week(now):
        if day.weekday() == 6:  # closed Sunday
            continue
        for barber_id in range(1, len(BARBERS) + 1):
            minute = SHOP_OPEN
            while minute < SHOP_CLOSE:
                if rng.random() < 0.4:
                    code, _, duration, _ = rng.choice(BARBER_SERVICES)
                    if minute + duration <= SHOP_CLOSE:
                        db.execute(
                            "INSERT INTO appointments (barber_id, customer_id, service_code, start_min, duration_min, "
                            "status) VALUES (?, ?, ?, ?, ?, 'booked')",
                            (barber_id, rng.randint(1, SEEDED_BARBER_CUSTOMERS), code,
                             to_minute(day + timedelta(minutes=minute)), duration),
                        )
                        minute += duration
                        continue
                minute += SHOP_GRID
