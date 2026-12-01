"""Close the demo customers' open conversations on one channel, so the page's next open starts fresh ones.

Run: ``python close_chats.py <bundle> [--channel web] <customer>...``. `run.sh` calls it on every start, before Loom's
API comes up, so the three chats begin empty: Loom resumes a customer's open conversation on
``POST /conversations`` and has no endpoint to close one. It goes through Loom's own storage interface
(`find_open_conversation`, `close_conversation`), the same calls Loom's idle sweep makes; a closed conversation keeps
its turns and audit, it is only never resumed. A customer with no open conversation is skipped.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone

from loom.config import load_bundle
from loom.storage import SqliteStorageBackend


def close_open(bundle_path: str, channel: str, customers: list[str], base_dir: str | None = None) -> list[str]:
    """Close each customer's open conversation on `channel`; the ids closed. `base_dir` is the store's folder (tests)."""
    storage = SqliteStorageBackend(load_bundle(bundle_path), base_dir=base_dir)
    now = datetime.now(timezone.utc)
    closed = []
    for customer in customers:
        conversation_id = storage.find_open_conversation(channel, customer)
        if conversation_id is not None:
            storage.close_conversation(conversation_id, now)
            closed.append(conversation_id)
    return closed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("bundle")
    parser.add_argument("customers", nargs="+")
    parser.add_argument("--channel", default="web")
    args = parser.parse_args()
    closed = close_open(args.bundle, args.channel, args.customers)
    print(f"closed {len(closed)} open conversation(s) on {args.channel}" if closed else "no open conversations")


if __name__ == "__main__":
    main()
