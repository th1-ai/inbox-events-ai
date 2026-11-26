#!/usr/bin/env python3
"""tools/demo.py - the whole loop on the bundled fixtures, zero credentials.

    make demo
    python3 tools/demo.py

Forces `llm.provider=mock`, `mode=shadow` and mock mail whatever config/hotel.yaml says, so it
works on a fresh clone with a blank .env. It runs the real loop (tools/run.py) twice:

  1. Standalone: the agent reads six sample emails itself (prefilter, gate, proposal).
  2. Router-fed: the same emails arrive as handoff files in a throwaway folder, and the
     agent must produce the same proposals.

It pretends today is the date in fixtures/hotel/context.json so the sample dates stay in the
future. It never sends: shadow mode, and the demo never calls send(). Its database is
data/demo/*.db, not data/agent.db.

The last line is the one every check reads:

    DEMO OK — 6 items processed, 4 drafted, 0 sent (shadow)
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import ConfigError, repo_root, sub_data_dir  # noqa: E402
from core.log import summary_line  # noqa: E402
from core.store import Store  # noqa: E402
from tools import handoff, proposal_store, run  # noqa: E402
from tools.agent_config import load_checked  # noqa: E402


def _pretend_today() -> None:
    if os.environ.get("AGENT_TODAY"):
        return
    ctx = repo_root() / "fixtures" / "hotel" / "context.json"
    if ctx.exists():
        os.environ["AGENT_TODAY"] = json.loads(ctx.read_text(encoding="utf-8"))["today"]


def _table(store: Store, title: str) -> None:
    print(f"\n{title}")
    items = sorted(store.list_items(kind="email", limit=50),
                   key=lambda i: ((i.payload or {}).get("received_at", ""), i.payload.get("subject", "")))
    for item in items:
        p = item.payload or {}
        qid = (item.draft or {}).get("quote_id") or "-"
        print(f"  {item.review_status:<15} {qid:<21} {p.get('subject', '')[:46]}")
        for reason in (item.draft or {}).get("gates") or []:
            print(f"  {'':<15} {'':<21}   flag: {reason[:70]}")
        if item.error:
            print(f"  {'':<15} {'':<21}   why skipped: {item.error[:80]}")


def _proposals(store: Store) -> list[tuple]:
    rows = store.db.execute("SELECT event_date, guests, total FROM proposals "
                            "ORDER BY event_date, guests").fetchall()
    return [tuple(r) for r in rows]


def main() -> int:
    try:
        settings = load_checked(demo=True)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    _pretend_today()
    demo_dir = sub_data_dir("demo")
    for old in demo_dir.glob("*.db*"):
        old.unlink()
    shutil.rmtree(demo_dir / "inbox-handoff", ignore_errors=True)
    print("Inbox Events AI demo: six sample emails from fixtures/inbound/, sample price list and calendar.")

    # 1. standalone: the agent reads its own mail
    settings.agent["intake"] = {**(settings.agent.get("intake") or {}), "mode": "imap"}
    settings.agent["handoff"] = {**(settings.agent.get("handoff") or {}),
                                 "dir": str(demo_dir / "no-router")}
    store = Store(settings, path=demo_dir / "demo.db")
    code, stats = run.one_pass(settings, store, limit=50, provider="mock")
    if code != 0:
        print("demo pass did not finish", file=sys.stderr)
        return 1
    _table(store, "1. Standalone (intake: imap)")
    first = _proposals(store)

    # 2. the same emails, fed by the router through a handoff folder
    folder = demo_dir / "inbox-handoff"
    shutil.copytree(repo_root() / "fixtures" / "handoff", folder)
    beat = folder / "router.heartbeat.json"
    beat.write_text(json.dumps({"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "pass_id": "demo", "mailboxes": ["events"]}), encoding="utf-8")
    settings.agent["intake"]["mode"] = "auto"
    settings.agent["handoff"]["dir"] = str(folder)
    other = Store(settings, path=demo_dir / "demo-handoff.db")
    code2, stats2 = run.one_pass(settings, other, limit=50, provider="mock")
    if code2 != 0:
        print("demo handoff pass did not finish", file=sys.stderr)
        return 1
    _table(other, f"2. Fed by the router (intake: {stats2.get('intake_mode')})")
    second = _proposals(other)
    done = list((folder / "done" / "events").glob("*/*.json"))
    heartbeat = (folder / "agents" / "events.heartbeat.json").exists()
    if first != second or len(done) != 4 or not heartbeat:
        print(f"DEMO FAILED: standalone {first} vs router-fed {second}; "
              f"{len(done)} done files; heartbeat {heartbeat}", file=sys.stderr)
        return 1
    print(f"\nSame emails, same proposals both ways ({len(first)} proposals, "
          f"{len(done)} done files written for the router).")
    docs = sorted((repo_root() / "data" / "exports" / "proposals").glob("Q-EVT-*.md"))
    print(f"Proposal documents: data/exports/proposals/ ({len(docs)} files). "
          "Proposed holds: data/exports/space_holds.csv (a person applies them).")
    flagged = sum(1 for i in store.list_items(kind="email", limit=50)
                  if i.review_status == "needs_human")
    print(f"{flagged} of {stats['drafted']} drafts need a person first "
          "(taken date, 300 guests, no space that fits). See docs/safety.md.")
    print("Nothing was sent: mode is shadow, and the demo never calls send().")
    print("Next: `make review` shows the queue, or read workflows/10-proposal.md.\n")
    print(f"DEMO OK — {summary_line(stats, settings.mode)}")
    store.close()
    other.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
