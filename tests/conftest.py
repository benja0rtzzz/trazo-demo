"""Every test runs against its own temp data dir, never the repo's .data/ (business_data reads the env var per call)."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    path = tmp_path / "data"
    monkeypatch.setenv("LOOM_DEMO_DATA_DIR", str(path))
    return path


def open_day() -> str:
    """The first working day after today ('YYYY-MM-DD'): the dentist is closed on Sunday."""
    from datetime import date, timedelta

    day = date.today() + timedelta(days=1)
    return (day + timedelta(days=1 if day.weekday() == 6 else 0)).isoformat()
