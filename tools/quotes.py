"""tools/quotes.py - what happens to a proposal after a person decides.

Keeps three records in step with the review queue: the `proposals` row, the quote file the
follow-up agent reads (`quotes/<quote_id>.json`, contract 12.7) and the handoff done file.
Used by tools/review.py. None of it sends anything.
"""

from __future__ import annotations

import datetime as dt

from core.config import Settings
from core.store import Item, Store
from tools import handoff, proposal_engine as eng, proposal_store


def _plan(store: Store, quote_id: str) -> eng.Plan | None:
    prop = proposal_store.get(store, quote_id)
    source = store.get_item(prop["item_id"]) if prop else None
    data = (source.payload or {}).get("_plan") if source else None
    return eng.Plan.from_dict(data) if data else None


def _iso(value: dt.datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def quote_record(store: Store, item: Item, *, shadow: bool, sent_message_id: str = "") -> dict | None:
    """The quote file for an approved or sent draft. None when the item carries no quote."""
    draft = item.draft or {}
    plan = _plan(store, draft.get("quote_id", ""))
    if plan is None:
        return None
    payload = item.payload or {}
    now = dt.datetime.now(dt.timezone.utc)
    start = dt.date.fromisoformat(plan.date) if plan.date else None
    spaces = ", ".join(s["name"] for s in plan.spaces)
    return {"quote_id": plan.quote_id, "agent": handoff.CODE, "status": "open", "shadow": shadow,
            "guest_email": payload.get("from", ""), "guest_name": payload.get("from_name", ""),
            "language": payload.get("language", ""), "mailbox_address": payload.get("mailbox_address", ""),
            "thread_id": payload.get("message_id", ""), "sent_message_id": sent_message_id,
            "subject": draft.get("subject", ""), "sent_at": _iso(now),
            "valid_until": f"{plan.valid_until}T23:59:59Z" if plan.valid_until else "",
            "check_in": plan.date,
            "check_out": (start + dt.timedelta(days=plan.days)).isoformat() if start else "",
            "total": plan.total, "currency": plan.currency,
            "summary": f"{plan.event_type}, {plan.guests} guests, {spaces or 'no space'}",
            "chases": [], "closed_reason": ""}


def _update_done(store: Store, item: Item, **fields) -> None:
    hid = (item.payload or {}).get("handoff_id", "")
    h = handoff.load_done(hid) if hid else None
    if h is None:
        return
    result = dict(h.data.get("result") or {})
    result.update(fields)
    result["review_status"] = item.review_status
    handoff.finish(h, result)


def on_approved(settings: Settings, store: Store, item: Item) -> str:
    """After approve or edit. Returns a one-line note for the person."""
    draft = item.draft or {}
    qid = draft.get("quote_id", "")
    note = ""
    if qid:
        proposal_store.set_status(store, qid, "approved")
        if settings.mode == "shadow":
            rec = quote_record(store, item, shadow=True)
            written = handoff.write_quote(rec) if rec else None
            note = (f"quote file {qid} written with shadow: true" if written
                    else "no handoff folder: the quote stays in the database only")
    _update_done(store, item)
    return note


def on_rejected(store: Store, item: Item, reason: str) -> None:
    qid = (item.draft or {}).get("quote_id", "")
    if qid:
        proposal_store.set_status(store, qid, "draft", note=f"rejected: {reason}" if reason else "rejected")
        proposal_store.drop_holds(store, qid)
        handoff.update_quote(qid, status="closed", closed_reason=reason or "draft rejected")
    _update_done(store, item, outcome="skipped")


def on_sent(settings: Settings, store: Store, item: Item, message_id: str) -> None:
    """After a live send: quote file with sent_at, thread record, proposal status, done file."""
    draft = item.draft or {}
    qid = draft.get("quote_id", "")
    if qid:
        proposal_store.set_status(store, qid, "sent")
        proposal_store.set_sent_message_id(store, qid, message_id or "")
        rec = quote_record(store, item, shadow=False, sent_message_id=message_id or "")
        if rec:
            handoff.write_quote(rec)
    if message_id:
        handoff.register_thread(message_id, handoff.CODE, item.id, qid)
    _update_done(store, item, outcome="sent")


def on_stale(store: Store, item_ids: list[str]) -> int:
    """Go-live: shadow-era quote files are closed so the follow-up agent does not chase them."""
    closed = 0
    for iid in item_ids:
        item = store.get_item(iid)
        qid = ((item.draft or {}).get("quote_id", "") if item else "")
        if qid:
            proposal_store.drop_holds(store, qid)
            if handoff.update_quote(qid, status="closed",
                                    closed_reason="go-live: shadow-era draft was never sent"):
                closed += 1
    return closed
