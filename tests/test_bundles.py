"""The parking, dentist and barbershop bundles load on Loom with goal 12, and the dentist and barbershop handlers run once. Offline, no model.
The parking handlers need the scenario server, so they are tested in test_parking.py."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from tests.conftest import open_day

from loom.config import load_bundle
from loom.contracts.bundle import ApprovalMode

BUNDLES = Path(__file__).resolve().parent.parent / "bundles"


@pytest.mark.parametrize("name", ["parking", "dentist", "barbershop"])
def test_bundle_loads_chat_only_with_cancel_held(name):
    bundle = load_bundle(str(BUNDLES / f"{name}.yaml"))
    assert bundle.goal is None
    approvals = {c.method: c.approval for c in bundle.capabilities}
    assert approvals == {
        "parking": {"list_spaces": ApprovalMode.auto, "hold_spot": ApprovalMode.auto,
                    "confirm_booking": ApprovalMode.auto, "cancel_reservation": ApprovalMode.human},
        "dentist": {"list_appointments": ApprovalMode.auto, "book_appointment": ApprovalMode.auto,
                    "cancel_appointment": ApprovalMode.human},
        "barbershop": {"list_appointments": ApprovalMode.auto, "book_appointment": ApprovalMode.auto,
                       "cancel_appointment": ApprovalMode.human},
    }[name]
    assert all(c.returns and c.handler for c in bundle.capabilities)
    inference = bundle.inference
    expected = (("anthropic", "claude-haiku-5-5", True, "vault://demo/anthropic") if name == "dentist"
                else ("openrouter", "anthropic/claude-haiku-5.5", False, "vault://demo/openrouter"))
    assert (inference.provider, inference.model, inference.prompt_cache, inference.secret_ref) == expected


@pytest.mark.parametrize("name", ["parking", "dentist", "barbershop"])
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


@pytest.mark.parametrize("name", ["dentist", "barbershop"])
def test_appointment_handlers_match_their_returns(name):
    import jsonschema

    bundle = load_bundle(str(BUNDLES / f"{name}.yaml"))
    handlers = {c.method: (getattr(importlib.import_module(c.handler.partition(":")[0]), c.method), c.returns)
                for c in bundle.capabilities}

    def run(method, **params):
        call, returns = handlers[method]
        result = call(**params)
        jsonschema.validate(result, returns)
        return result

    slot = run("list_appointments", date=open_day())["slots"][0]
    booked = run("book_appointment", slot=slot, name="Carla")
    run("cancel_appointment", appointment_id=booked["appointment_id"])
    with pytest.raises(ValueError):
        run("cancel_appointment", appointment_id=booked["appointment_id"])


def test_barbershop_books_until_every_barber_is_taken():
    from trazo_demo import barbershop

    day = open_day()
    slot = barbershop.list_appointments(day)["slots"][0]
    booked = []
    while slot in barbershop.list_appointments(day)["slots"]:
        booked.append(barbershop.book_appointment(slot=slot, name="Carla"))
    assert 1 <= len(booked) <= 4
    with pytest.raises(ValueError):
        barbershop.book_appointment(slot=slot, name="Carla")
