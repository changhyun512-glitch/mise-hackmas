#!/usr/bin/env python3
"""Rehearsal / smoke-test for Mise's 60-second demo.

Runs completely offline in a temporary data directory with the MOCK GitHub
backend, so it doubles as an end-to-end check of every feature the demo
touches (seed -> add -> eat-first -> rescue -> cook -> sync -> restore).

    python3 scripts/demo_walkthrough.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_TMP = tempfile.TemporaryDirectory()
os.environ["MISE_DATA_DIR"] = _TMP.name
os.environ["SPRITES_GATEWAY_LIST_URL"] = "http://127.0.0.1:9/never"
os.environ.pop("MISE_GITHUB_GATEWAY_URL", None)
os.environ.pop("MISE_GITHUB_REPO", None)

from mise import agent, connectors, store  # noqa: E402


def step(mark: str, text: str) -> None:
    print(f"\n[{mark}] {text}")


def main() -> int:
    print("=" * 72)
    print("MISE — 60-second demo rehearsal (offline, MOCK connector)")
    print("=" * 72)

    step("0:00", "Seed a Seoul solo-chef December fridge")
    res = store.seed_sample()
    print(f"  → {res['items']} items loaded for {res['today']} (KST)")

    step("0:08", "Talk to Mise: add an item in plain Korean")
    print("  > " + agent.handle("계란 6개 냉장 +9d")["reply"])

    step("0:18", "Ask: what should I eat first?")
    print(agent.handle("먼저 먹어")["reply"])

    step("0:26", "Ask: what's for dinner tonight?")
    dinner = agent.handle("뭐 먹지")
    print(dinner["reply"])

    step("0:36", "Cook the top rescue recipe — reveals the sweater patch and leftovers")
    top = dinner["data"]["recipes"][0]["recipe"]
    cooked = store.cook_recipe(top["id"], leftover=True)
    print(f"  🍲 {cooked['recipe']['name']} cooked · consumed: {', '.join(cooked['consumed'])}")
    print(f"  🧶 sweater patch knitted: {cooked['patch']} (rescued={cooked['rescued']})")
    if cooked.get("leftover"):
        print(f"  🥡 leftover logged: {cooked['leftover']['name']} (use by {cooked['leftover']['expires']})")

    step("0:45", "Sync the ledger to GitHub through the Sprites connector (mock offline)")
    sync = connectors.sync_ledger()
    print(f"  mode={sync['mode']} ({sync['how']}) · repo={sync['repo']}")
    for f in sync["files"]:
        print(f"  {f['status']:<7} {f['path']}")
    issue = sync["issue"]
    print(f"  issue #{issue['number']} ({issue['action']}) — {issue['html_url']}")

    step("0:52", "Simulate a lost Sprite -> Restore everything from GitHub")
    store.reset_all()
    print(f"  local pantry after wipe: {len(store.load_pantry()['items'])} items")
    restored = connectors.restore_ledger()
    print(f"  restored: {restored['items']} items, {restored['shopping']} shopping entries")

    step("0:58", "Status line")
    print(agent.handle("상태")["reply"])

    print("\n" + "=" * 72)
    print("Rehearsal complete — all demo steps executed successfully.")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
