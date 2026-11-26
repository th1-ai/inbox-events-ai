#!/usr/bin/env python3
"""tools/review.py - work the review queue: list / show / approve / edit / reject / send.

    python3 tools/review.py list [--status needs_human] [--kind email]
    python3 tools/review.py show <id>
    python3 tools/review.py approve <id> [--note "..."]
    python3 tools/review.py edit <id> --body-file draft.txt [--subject "..."] [--note "..."]
    python3 tools/review.py reject <id> --reason "wrong room"
    python3 tools/review.py retry <id>          # re-queue a failed send
    python3 tools/review.py send                # send everything approved/edited (live mode)
    python3 tools/review.py stale               # go-live: clear the shadow-era queue
    python3 tools/review.py close-quote <quote_id> --reason "guest booked elsewhere"

Only this tool writes `approved` / `edited` / `rejected` (core/review.py). Nothing here bypasses
`mode: shadow`: an approval in shadow is recorded, and `send` is blocked until go-live.
Approve, edit and reject also keep the proposal row, the quote file and the handoff done file
in step (tools/quotes.py).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.adapters.base import AdapterError  # noqa: E402
from core.config import ConfigError, repo_root  # noqa: E402
from core.review import (WriteBlocked, approve, edit, list_queue, reject, retry,  # noqa: E402
                         show, stale_backlog)
from core.store import Store, StoreError  # noqa: E402
from tools import handoff, intake, proposal_store, quotes  # noqa: E402
from tools.agent_config import load_checked, mailboxes  # noqa: E402


def _line(item) -> None:
    p = item.payload or {}
    qid = (item.draft or {}).get("quote_id", "") or "-"
    sample = " [SAMPLE]" if item.is_sample else ""
    print(f"  {item.id[:10]}  {item.review_status:<14} {qid:<20} {item.intent or '-':<13} "
          f"{p.get('subject', '')[:44]}{sample}")


def _need_body(item) -> None:
    if not (item.draft or {}).get("body", "").strip():
        raise StoreError("this draft has no text yet: write it with `edit <id> --body-file FILE` first")


def cmd_list(store, args) -> int:
    items = list_queue(store, status=args.status, kind=args.kind, limit=args.limit)
    if not items:
        print("Nothing is waiting for you.")
        return 0
    print(f"{len(items)} item(s) waiting (id shown is the first 10 characters):\n")
    for item in items:
        _line(item)
    print("\nRun `python3 tools/review.py show <id>` for the draft, the price lines and the reasons.")
    return 0


def _resolve(store, short: str):
    """Accept the full id or any unique prefix."""
    item = store.get_item(short)
    if item is not None:
        return item
    rows = store.db.execute("SELECT id FROM items WHERE id LIKE ?", (short + "%",)).fetchall()
    if len(rows) == 1:
        return store.get_item(rows[0]["id"])
    raise StoreError(f"no unique item for '{short}'" if rows else f"no item {short}")


def cmd_show(store, args) -> int:
    item = _resolve(store, args.id)
    detail = show(store, item.id)
    qid = (item.draft or {}).get("quote_id", "")
    if qid:
        detail["proposal"] = proposal_store.get(store, qid)
        detail["price_lines"] = proposal_store.lines(store, qid)
        detail["proposed_holds"] = proposal_store.holds(store, qid)
        doc = repo_root() / (detail["proposal"] or {}).get("doc_path", "")
        detail["document"] = str(doc) if doc.is_file() else None
    print(json.dumps(detail, indent=2, ensure_ascii=False, default=str))
    return 0


def cmd_approve(settings, store, args) -> int:
    item = _resolve(store, args.id)
    _need_body(item)
    gates = (item.draft or {}).get("gates") or []
    if gates:
        print("Note: this draft was flagged. Reasons: " + "; ".join(gates))
    item = approve(store, item.id, note=args.note or "")
    note = quotes.on_approved(settings, store, item)
    print(f"approved {item.id[:10]} - in the send queue ({settings.mode} mode"
          + (": recorded, nothing is sent)" if settings.mode == "shadow" else ")"))
    if note:
        print(note)
    return 0


def cmd_edit(settings, store, args) -> int:
    item = _resolve(store, args.id)
    body = Path(args.body_file).read_text(encoding="utf-8")
    if not body.strip():
        raise StoreError(f"{args.body_file} is empty")
    draft = dict(item.draft or {})
    draft["body"] = body
    if args.subject:
        draft["subject"] = args.subject
    item = edit(store, item.id, draft, note=args.note or "")
    note = quotes.on_approved(settings, store, item)
    print(f"edited {item.id[:10]} - in the send queue")
    if note:
        print(note)
    return 0


def cmd_reject(settings, store, args) -> int:
    item = _resolve(store, args.id)
    item = reject(store, item.id, reason=args.reason or "")
    quotes.on_rejected(store, item, args.reason or "")
    print(f"rejected {item.id[:10]}")
    return 0


def cmd_retry(store, args) -> int:
    item = retry(store, _resolve(store, args.id).id)
    print(f"queued {item.id[:10]} for another send attempt")
    return 0


def _adapter(settings, mailbox_name: str):
    boxes = {m["name"]: m for m in mailboxes(settings)}
    box = boxes.get(mailbox_name) or next(iter(boxes.values()))
    return intake.adapter_for(settings, box)


def cmd_send(settings, store, args) -> int:
    claimed = store.claim_for_send(limit=args.limit)
    if not claimed:
        print("Nothing approved or edited is waiting to send.")
        return 0
    sent = failed = 0
    for item in claimed:
        draft = item.draft or {}
        files = [str(repo_root() / a) for a in draft.get("attachments") or []]
        try:
            result = _adapter(settings, draft.get("mailbox", "")).send(
                draft.get("to") or (item.payload or {}).get("from"), draft.get("subject", ""),
                draft.get("body", ""), reply_to_message_id=draft.get("in_reply_to") or None,
                attachments=files, item=item)
        except WriteBlocked as exc:
            store.transition(item.id, "approved", "agent", {"blocked": str(exc)[:200]})
            print(f"blocked {item.id[:10]} (approval kept): {exc}")
            failed += 1
            continue
        except Exception as exc:  # noqa: BLE001 - record and go on, never crash the batch
            store.mark_send_failed(item.id, str(exc))
            print(f"failed {item.id[:10]}: {exc}")
            failed += 1
            continue
        item = store.mark_sent(item.id, result.get("message_id"))
        quotes.on_sent(settings, store, item, str(result.get("message_id") or ""))
        print(f"sent {item.id[:10]}")
        sent += 1
    print(f"\n{sent} sent, {failed} failed or blocked.")
    return 0 if failed == 0 else 1


def cmd_stale(store, args) -> int:
    moved = stale_backlog(store)
    closed = quotes.on_stale(store, moved)
    print(f"marked {len(moved)} item(s) stale ({closed} shadow quote file(s) closed). "
          "Nothing from before go-live will be sent.")
    return 0


def cmd_close_quote(args) -> int:
    done = handoff.update_quote(args.quote_id, status="closed", closed_reason=args.reason or "closed by a person")
    if done is None:
        print(f"no quote file {args.quote_id} (no handoff folder, or already gone)", file=sys.stderr)
        return 1
    print(f"closed {args.quote_id}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("list", help="what is waiting for a human")
    p.add_argument("--status", default=None)
    p.add_argument("--kind", default=None)
    p.add_argument("--limit", type=int, default=50)
    sub.add_parser("show", help="full detail for one item").add_argument("id")
    p = sub.add_parser("approve", help="approve the draft unchanged")
    p.add_argument("id")
    p.add_argument("--note", default="")
    p = sub.add_parser("edit", help="rewrite the draft, then queue it")
    p.add_argument("id")
    p.add_argument("--body-file", required=True)
    p.add_argument("--subject", default=None)
    p.add_argument("--note", default="")
    p = sub.add_parser("reject", help="discard the draft")
    p.add_argument("id")
    p.add_argument("--reason", "--note", dest="reason", default="")
    sub.add_parser("retry", help="re-queue a failed send").add_argument("id")
    p = sub.add_parser("send", help="send everything approved or edited")
    p.add_argument("--limit", type=int, default=20)
    sub.add_parser("stale", help="go-live step: mark everything still un-sent as stale")
    p = sub.add_parser("close-quote", help="close a quote file so nobody chases it")
    p.add_argument("quote_id")
    p.add_argument("--reason", default="")
    args = parser.parse_args(argv)
    try:
        settings = load_checked()
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    handoff.bind(settings)
    store = Store(settings)
    proposal_store.ensure(store)
    try:
        if args.command == "list":
            return cmd_list(store, args)
        if args.command == "show":
            return cmd_show(store, args)
        if args.command == "approve":
            return cmd_approve(settings, store, args)
        if args.command == "edit":
            return cmd_edit(settings, store, args)
        if args.command == "reject":
            return cmd_reject(settings, store, args)
        if args.command == "retry":
            return cmd_retry(store, args)
        if args.command == "send":
            return cmd_send(settings, store, args)
        if args.command == "stale":
            return cmd_stale(store, args)
        return cmd_close_quote(args)
    except (StoreError, KeyError, AdapterError, OSError) as exc:
        print(f"cannot do that: {exc}", file=sys.stderr)
        return 1
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
