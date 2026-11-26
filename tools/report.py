#!/usr/bin/env python3
"""tools/report.py - what Inbox Events AI did, and what it cost.

    make report
    python3 tools/report.py [--json]

Numbers come from the database in data/agent.db. Nothing here is estimated: a figure that
cannot be computed from the data is shown as "n/a" with the reason.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import ConfigError, load_settings  # noqa: E402
from core.store import Store, StoreError  # noqa: E402
from tools import proposal_store  # noqa: E402
from tools.proposal_engine import fmt_money  # noqa: E402


def _ts(value: str):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        try:
            from email.utils import parsedate_to_datetime
            return parsedate_to_datetime(str(value))
        except (TypeError, ValueError):
            return None


def collect(settings, store) -> dict:
    proposal_store.ensure(store)
    counts = store.counts()
    items = store.list_items(kind="email", limit=100000)
    drafted = [i for i in items if i.draft]
    needs_human = [i for i in drafted if (i.draft or {}).get("gates")]
    decided = counts.get("approved", 0) + counts.get("edited", 0) + counts.get("sent", 0)
    edited = len(store.list_learnings(limit=100000))
    gaps = []
    for i in drafted:
        got, made = _ts((i.payload or {}).get("received_at", "")), _ts(i.created_at)
        if got and made:
            try:
                gaps.append((made - got).total_seconds() / 60)
            except TypeError:  # naive and aware timestamps cannot be subtracted
                continue
    gaps = [g for g in gaps if g >= 0]
    return {
        "mode": settings.mode, "emails_seen": len(items), "drafted": len(drafted),
        "needs_a_person": len(needs_human), "by_status": counts,
        "proposals": proposal_store.totals(store), "currency": settings.hotel.currency,
        "reviewed": decided, "edited_or_rejected": edited,
        "within_the_hour": (sum(1 for g in gaps if g <= 60), len(gaps)) if gaps else None,
        "sample_data": any(i.is_sample for i in items), "usage": store.usage_totals()}


def render(data: dict) -> str:
    cur = data["currency"]
    out = [f"Inbox Events AI report (mode: {data['mode']})", "-" * 52]
    if data["sample_data"]:
        out.append("SAMPLE DATA: some items come from the shipped fixtures, not from your mailbox.")
    out.append(f"Emails seen:           {data['emails_seen']}")
    out.append(f"Proposal drafts:       {data['drafted']}")
    share = f"{data['needs_a_person']} of {data['drafted']}" if data["drafted"] else "n/a"
    out.append(f"Flagged for a person:  {share}")
    out.append(f"Reviewed so far:       {data['reviewed']}  (edits and rejections recorded: "
               f"{data['edited_or_rejected']})")
    if data["within_the_hour"]:
        a, b = data["within_the_hour"]
        out.append(f"Drafted within 1 hour: {a} of {b}")
    else:
        out.append("Drafted within 1 hour: n/a (needs received_at and a real mailbox)")
    out.append("")
    out.append("Proposals by status")
    if data["proposals"]:
        for status, row in sorted(data["proposals"].items()):
            out.append(f"  {status:<10} {row['count']:>3}   {fmt_money(row['total'], cur)}")
    else:
        out.append("  none yet")
    u = data["usage"]
    out.append("")
    out.append(f"Model calls: {u['calls']}, tokens in/out: {u['input_tokens']}/{u['output_tokens']}, "
               f"cost: ${u['cost_usd']:.2f}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="print the numbers as JSON")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        store = Store(settings)
    except (ConfigError, StoreError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        data = collect(settings, store)
    finally:
        store.close()
    print(json.dumps(data, indent=2, default=str) if args.json else render(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
