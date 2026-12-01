"""run.sh's start-up step: the demo customers' open conversations are closed, so the page opens fresh ones.
Offline, no model; a store in a temp folder."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from loom.config import load_bundle
from loom.storage import SqliteStorageBackend

from close_chats import close_open

BUNDLE = str(Path(__file__).resolve().parent.parent / "bundles" / "parking.yaml")


def _store(tmp_path):
    storage = SqliteStorageBackend(load_bundle(BUNDLE), base_dir=str(tmp_path))
    storage.bootstrap(load_bundle(BUNDLE))
    return storage


def _open(storage, conversation_id, channel, customer):
    storage.open_conversation(conversation_id, opened_at=datetime.now(timezone.utc), opened_by="demo-page",
                              channel=channel, customer=customer)


def test_closes_the_named_customers_open_conversations_on_the_channel_only(tmp_path):
    storage = _store(tmp_path)
    _open(storage, "conv-ana", "web", "Ana")
    _open(storage, "conv-ben", "web", "Ben")
    _open(storage, "conv-dora", "web", "Dora")      # not named: left open
    _open(storage, "conv-ana-wa", "whatsapp", "Ana")  # another channel: left open
    closed = close_open(BUNDLE, "web", ["Ana", "Ben", "Carla"], base_dir=str(tmp_path))
    assert sorted(closed) == ["conv-ana", "conv-ben"]
    assert storage.find_open_conversation("web", "Ana") is None
    assert storage.find_open_conversation("web", "Ben") is None
    assert storage.find_open_conversation("web", "Dora") == "conv-dora"
    assert storage.find_open_conversation("whatsapp", "Ana") == "conv-ana-wa"


def test_nothing_open_closes_nothing(tmp_path):
    _store(tmp_path)
    assert close_open(BUNDLE, "web", ["Ana"], base_dir=str(tmp_path)) == []
