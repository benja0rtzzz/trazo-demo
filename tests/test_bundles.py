"""The parking and dentist bundles load on Loom with goal 12, and each handler runs once. Offline, no model."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from loom.config import load_bundle
from loom.contracts.bundle import ApprovalMode

BUNDLES = Path(__file__).resolve().parent.parent / "bundles"


@pytest.mark.parametrize("name", ["parking", "dentist"])
def test_bundle_loads_chat_only_with_cancel_held(name):
    bundle = load_bundle(str(BUNDLES / f"{name}.yaml"))
    assert bundle.goal is None
    approvals = {c.method: c.approval for c in bundle.capabilities}
    assert approvals == {
        "parking": {"list_spaces": ApprovalMode.auto, "reserve": ApprovalMode.auto,
                    "cancel_reservation": ApprovalMode.human},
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


def test_parking_handlers_run_once():
    from loom_chat_demo import parking

    free = parking.list_spaces()
    assert free["spaces"]
    booked = parking.reserve(space=free["spaces"][0], name="Ana")
    assert booked["name"] == "Ana"
    assert booked["space"] not in parking.list_spaces()["spaces"]
    cancelled = parking.cancel_reservation(reservation_id=booked["reservation_id"])
    assert cancelled == {"reservation_id": booked["reservation_id"], "cancelled": True}
    assert booked["space"] in parking.list_spaces()["spaces"]


def test_dentist_handlers_run_once():
    from loom_chat_demo import dentist

    slots = dentist.list_appointments()["slots"]
    assert slots
    booked = dentist.book_appointment(slot=slots[0], name="Ana")
    assert booked["slot"] == slots[0] and booked["name"] == "Ana"
    assert slots[0] not in dentist.list_appointments()["slots"]
    cancelled = dentist.cancel_appointment(appointment_id=booked["appointment_id"])
    assert cancelled == {"appointment_id": booked["appointment_id"], "cancelled": True}
    assert slots[0] in dentist.list_appointments()["slots"]
