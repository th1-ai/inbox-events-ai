#!/usr/bin/env python3
"""tools/run.py - Inbox Events AI's main loop: intake -> proposal draft -> review queue.

    python3 tools/run.py --once
    python3 tools/run.py --watch
    python3 tools/run.py --once --dry-run
    python3 tools/run.py --once --limit 5
    python3 tools/run.py --once --provider mock

One pass: pick the intake mode (router handoff or own mailboxes), skip anything already seen,
and turn each event enquiry into a priced proposal draft in the review queue. The agent never
sends on its own: see workflows/80-review.md and docs/safety.md.

`--dry-run` computes and prints, and writes nothing: no item, no proposal, no file, no claim,
no heartbeat, no quote number. The only trace is a `runs` row flagged dry_run.

Exit codes: 0 ok, 3 waiting on an `interactive` answer (see the message), 1 a real error.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.adapters.base import AdapterError  # noqa: E402
from core.config import ConfigError  # noqa: E402
from core.llm import LLMError, LLMPendingInteractive  # noqa: E402
from core.log import Run, get_logger, summary_line  # noqa: E402
from core.review import WriteBlocked  # noqa: E402
from core.store import Store, StoreError  # noqa: E402
from tools import handoff, intake, pipeline  # noqa: E402
from tools.agent_config import load_checked  # noqa: E402
from tools.catalog import CatalogError  # noqa: E402

log = get_logger("run")


def _existing_result(item) -> tuple[str, str]:
    """The done-file outcome for an email we already handled."""
    if item.review_status == "needs_human":
        return "needs_human", "already handled: waiting for a person"
    if item.review_status in ("skipped", "rejected", "stale"):
        return "skipped", f"already handled: {item.review_status}"
    return "drafted", f"already handled: {item.review_status}"


def gather(settings, store, mode: str, limit: int, stats: dict) -> list:
    """The inbound emails for this pass, already deduplicated against the store."""
    if mode == "handoff":
        files = handoff.list_claimed() + handoff.claim_next(limit=limit)
        out = []
        for h in files:
            inbound = intake.from_handoff(h)
            item = store.get_by_external("email", inbound.dedup_key)
            if item is not None and item.review_status != "new":
                outcome, summary = _existing_result(item)
                handoff.finish(h, {"outcome": outcome, "item_id": item.id,
                                   "review_status": item.review_status, "summary": summary})
                stats["skipped"] += 1
                continue
            out.append(inbound)
        return out
    inbounds = intake.fetch_inbound(settings, limit=limit)
    seen = store.already_processed("email", [i.dedup_key for i in inbounds])
    stats["skipped"] += sum(1 for i in inbounds if i.dedup_key in seen)
    return [i for i in inbounds if i.dedup_key not in seen]


def one_pass(settings, store, *, limit: int, provider: str | None) -> tuple[int, dict]:
    stats = {"processed": 0, "drafted": 0, "needs_human": 0, "sent": 0, "skipped": 0,
             "returned": 0}
    handoff.bind(settings)
    with Run("main", settings, store) as run:
        mode = handoff.resolve_intake(settings)
        stats["intake_mode"] = mode
        if settings.dry_run:
            run.stats["dry_run"] = True
        handoff.write_heartbeat()
        handoff.prune_claims()
        knowledge = pipeline.load_knowledge(settings)
        if knowledge.calendar.source == "missing":
            log.warn("no data/imports/space_calendar.csv: availability will not be checked")
        for inbound in gather(settings, store, mode, limit, stats):
            try:
                outcome = pipeline.process(settings, store, inbound, knowledge=knowledge,
                                           provider=provider)
            except LLMPendingInteractive as exc:
                run.stats = dict(stats)
                print(str(exc))
                return 3, stats
            if outcome.status == "duplicate":
                stats["skipped"] += 1
                continue
            stats["processed"] += 1
            if outcome.status in ("drafted", "needs_human"):
                stats["drafted"] += 1
                if outcome.status == "needs_human":
                    stats["needs_human"] += 1
            else:
                stats[outcome.status if outcome.status in stats else "skipped"] += 1
            if settings.dry_run:
                print(f"dry run: would queue {outcome.status}: {outcome.summary}")
        reaped = [] if settings.dry_run else store.reap_stuck_sending()
        if reaped:
            log.warn("reaped stuck sends", count=len(reaped))
        run.stats = dict(stats)
    return 0, stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--once", action="store_true", help="run a single pass (default)")
    group.add_argument("--watch", action="store_true", help="keep running on the configured interval")
    parser.add_argument("--dry-run", action="store_true",
                        help="compute everything, write nothing, even in live mode")
    parser.add_argument("--limit", type=int, default=20, help="max emails per mailbox per pass")
    parser.add_argument("--provider", default=None, help="override llm.provider for this run")
    parser.add_argument("--poll-seconds", type=int, default=None,
                        help="override the --watch interval (default: agent.yaml poll_seconds)")
    args = parser.parse_args(argv)
    try:
        settings = load_checked(provider=args.provider, dry_run=args.dry_run)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    store = Store(settings)
    try:
        if args.watch:
            wait = args.poll_seconds or int(settings.agent_get("poll_seconds", 300))
            while True:
                code, stats = one_pass(settings, store, limit=args.limit, provider=args.provider)
                print(summary_line(stats, settings.mode))
                if code != 0:
                    return code
                time.sleep(wait)
        code, stats = one_pass(settings, store, limit=args.limit, provider=args.provider)
        print(summary_line(stats, settings.mode))
        return code
    except (handoff.HandoffError, CatalogError, ConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except AdapterError as exc:
        print(f"integration error: {exc}", file=sys.stderr)
        print("Run `make doctor` to see what is missing and how to fix it.", file=sys.stderr)
        return 1
    except (LLMError, StoreError, WriteBlocked) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
