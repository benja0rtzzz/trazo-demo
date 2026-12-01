"""The bundle loads on Loom with goal 12, which supports a goal-less bundle."""

from __future__ import annotations

from pathlib import Path

from loom.config import load_bundle
from loom.contracts.bundle import ApprovalMode

BUNDLE = Path(__file__).resolve().parent.parent / "bundle.yaml"


def test_bundle_loads_chat_only_with_cancel_held():
    bundle = load_bundle(str(BUNDLE))
    assert bundle.goal is None
    approvals = {c.method: c.approval for c in bundle.capabilities}
    assert approvals == {"list_slots": ApprovalMode.auto, "book": ApprovalMode.auto, "cancel": ApprovalMode.human}
    assert all(c.returns and c.handler for c in bundle.capabilities)
    assert bundle.inference.provider == "openrouter"
    assert bundle.limits.max_calls == 200


def test_every_handler_resolves():
    import importlib

    for c in load_bundle(str(BUNDLE)).capabilities:
        module, _, attr = c.handler.partition(":")
        assert callable(getattr(importlib.import_module(module), attr))
