"""The parking and dentist bundles load on Loom with goal 12, and the dentist handlers run once. Offline, no model.
The parking handlers need the scenario server, so they are tested in test_parking.py."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from tests.conftest import open_day

from loom.config import load_bundle
from loom.contracts.bundle import ApprovalMode

BUNDLES = Path(__file__).resolve().parent.parent / "bundles"


@pytest.mark.parametrize("name", ["parking", "dentist"])
def test_bundle_loads_chat_only_with_cancel_held(name):
    bundle = load_bundle(str(BUNDLES / f"{name}.yaml"))
    assert bundle.goal is None
    approvals = {c.method: c.approval for c in bundle.capabilities}
    assert approvals == {
        "parking": {"list_spaces": ApprovalMode.auto, "hold_spot": ApprovalMode.auto,
                    "confirm_booking": ApprovalMode.auto, "cancel_reservation": ApprovalMode.human},
        "dentist": {"list_appointments": ApprovalMode.auto, "book_appointment": ApprovalMode.auto,
                    "cancel_appointment": ApprovalMode.human},
    }[name]
    assert all(c.returns and c.handler for c in bundle.capabilities)
    assert bundle.inference.provider == "openrouter"


@pytest.mark.parametrize("name", ["parking", "dentist"])
def test_every_handler_resolves(name):
    for c in load_bundle(str(BUNDLES / f"{name}.yaml")).capabilities:
        module, _, attr = c.handler.partition(":")
        assert callable(getattr(importlib.import_module(module), attr))


def test_dentist_handlers_run_once():
    from trazo_demo import dentist

    day = open_day()  # a working day ahead, so the test does not depend on the hour it runs
    slot = dentist.list_appointments(day)["slots"][0]
    # a time stays listed while any of the three dentists is free, so book until it is gone
    booked = []
    while slot in dentist.list_appointments(day)["slots"]:
        booked.append(dentist.book_appointment(slot=slot, name="Ana"))
    assert 1 <= len(booked) <= 3
    assert booked[0]["slot"] == slot and booked[0]["name"] == "Ana"
    with pytest.raises(ValueError):
        dentist.book_appointment(slot=slot, name="Ana")
    cancelled = dentist.cancel_appointment(appointment_id=booked[0]["appointment_id"])
    assert cancelled == {"appointment_id": booked[0]["appointment_id"], "cancelled": True}
    assert slot in dentist.list_appointments(day)["slots"]
    for extra in booked[1:]:
        dentist.cancel_appointment(appointment_id=extra["appointment_id"])
