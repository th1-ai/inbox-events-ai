"""tools/proposal_store.py - the agent's own tables: proposals, proposal_lines, space_holds_proposed.

Created with `store.migrate()` beside the core tables. Every insert is `OR IGNORE` on a unique
key, so saving the same plan twice changes nothing.
"""

from __future__ import annotations

import json

from core.store import Store, utcnow
from tools.proposal_engine import Plan

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    quote_id TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, item_id TEXT,
    event_type TEXT, event_date TEXT, alt_dates_json TEXT, guests INTEGER, layout TEXT,
    spaces_json TEXT, season_band TEXT, total REAL, currency TEXT,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft','approved','sent','replied','accepted','declined','expired')),
    guest_email TEXT, guest_name TEXT, thread_id TEXT, message_id TEXT, sent_message_id TEXT,
    mailbox TEXT, doc_path TEXT, review_note TEXT, created_at TEXT, updated_at TEXT,
    PRIMARY KEY (quote_id, version)
);
CREATE TABLE IF NOT EXISTS proposal_lines (
    quote_id TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, seq INTEGER NOT NULL,
    kind TEXT NOT NULL, label TEXT, qty REAL, unit_price REAL, amount REAL, explain TEXT,
    PRIMARY KEY (quote_id, version, seq)
);
CREATE TABLE IF NOT EXISTS space_holds_proposed (
    quote_id TEXT NOT NULL, space_id TEXT NOT NULL, date TEXT NOT NULL, days INTEGER,
    hold_until TEXT, status TEXT NOT NULL DEFAULT 'proposed'
        CHECK (status IN ('proposed','applied','dropped')),
    created_at TEXT, PRIMARY KEY (quote_id, space_id, date)
);
"""


def ensure(store: Store) -> None:
    store.migrate(SCHEMA)


def save_proposal(store: Store, plan: Plan, *, item_id: str, inbound, doc_path: str,
                  version: int = 1) -> bool:
    """Insert the proposal, its lines and its proposed holds. Returns False when it already existed."""
    now = utcnow()
    cur = store.db.execute(
        "INSERT OR IGNORE INTO proposals (quote_id, version, item_id, event_type, event_date, "
        "alt_dates_json, guests, layout, spaces_json, season_band, total, currency, status, "
        "guest_email, guest_name, thread_id, message_id, mailbox, doc_path, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'draft',?,?,?,?,?,?,?,?)",
        (plan.quote_id, version, item_id, plan.event_type, plan.date, json.dumps(plan.alt_dates),
         plan.guests, plan.layout, json.dumps(plan.spaces), plan.season_band, plan.total,
         plan.currency, inbound.from_email, inbound.from_name, inbound.message_id_header,
         inbound.message_id_header, inbound.mailbox_address, doc_path, now, now))
    created = cur.rowcount == 1
    for seq, line in enumerate(plan.lines):
        store.db.execute(
            "INSERT OR IGNORE INTO proposal_lines (quote_id, version, seq, kind, label, qty, "
            "unit_price, amount, explain) VALUES (?,?,?,?,?,?,?,?,?)",
            (plan.quote_id, version, seq, line["kind"], line["label"], line["qty"],
             line["unit_price"], line["amount"], line.get("explain", "")))
    for hold in plan.holds:
        store.db.execute(
            "INSERT OR IGNORE INTO space_holds_proposed (quote_id, space_id, date, days, "
            "hold_until, status, created_at) VALUES (?,?,?,?,?,'proposed',?)",
            (plan.quote_id, hold["space_id"], hold["date"], hold["days"], hold["hold_until"], now))
    return created


def get(store: Store, quote_id: str) -> dict | None:
    row = store.db.execute("SELECT * FROM proposals WHERE quote_id=? ORDER BY version DESC",
                           (quote_id,)).fetchone()
    return dict(row) if row else None


def for_item(store: Store, item_id: str) -> dict | None:
    row = store.db.execute("SELECT * FROM proposals WHERE item_id=? ORDER BY version DESC",
                           (item_id,)).fetchone()
    return dict(row) if row else None


def lines(store: Store, quote_id: str, version: int = 1) -> list[dict]:
    rows = store.db.execute("SELECT * FROM proposal_lines WHERE quote_id=? AND version=? "
                            "ORDER BY seq", (quote_id, version)).fetchall()
    return [dict(r) for r in rows]


def holds(store: Store, quote_id: str) -> list[dict]:
    rows = store.db.execute("SELECT * FROM space_holds_proposed WHERE quote_id=?",
                            (quote_id,)).fetchall()
    return [dict(r) for r in rows]


def known_message_ids(store: Store) -> set[str]:
    """Message ids of enquiries we answered and of proposals we sent."""
    rows = store.db.execute("SELECT thread_id, message_id, sent_message_id FROM proposals").fetchall()
    return {str(v) for r in rows for v in r if v}


def find_for_reply(store: Store, subject: str, ids: list[str], from_email: str) -> dict | None:
    """The proposal a reply belongs to: quote tag, then message ids, then the sender's latest."""
    from tools.intake import QUOTE_TAG
    tag = QUOTE_TAG.search(subject or "")
    if tag and get(store, tag.group(0)):
        return get(store, tag.group(0))
    bare = {i.strip().strip("<>").lower() for i in ids if i.strip()}
    if bare:
        for row in store.db.execute(
                "SELECT * FROM proposals ORDER BY created_at DESC").fetchall():
            mine = {str(row[k]).strip("<>").lower() for k in ("thread_id", "message_id",
                                                              "sent_message_id") if row[k]}
            if mine & bare:
                return dict(row)
    row = store.db.execute(
        "SELECT * FROM proposals WHERE lower(guest_email)=? AND status NOT IN "
        "('declined','expired') ORDER BY created_at DESC", (from_email.lower(),)).fetchone()
    return dict(row) if row else None


def set_status(store: Store, quote_id: str, status: str, note: str | None = None) -> None:
    sql, params = "UPDATE proposals SET status=?, updated_at=?", [status, utcnow()]
    if note is not None:
        sql += ", review_note=?"
        params.append(note)
    store.db.execute(sql + " WHERE quote_id=?", [*params, quote_id])


def set_sent_message_id(store: Store, quote_id: str, message_id: str) -> None:
    store.db.execute("UPDATE proposals SET sent_message_id=?, updated_at=? WHERE quote_id=?",
                     (message_id, utcnow(), quote_id))


def drop_holds(store: Store, quote_id: str) -> None:
    store.db.execute("UPDATE space_holds_proposed SET status='dropped' WHERE quote_id=? "
                     "AND status='proposed'", (quote_id,))


def totals(store: Store) -> dict:
    rows = store.db.execute("SELECT status, COUNT(*) n, COALESCE(SUM(total),0) t FROM proposals "
                            "GROUP BY status").fetchall()
    return {r["status"]: {"count": r["n"], "total": r["t"]} for r in rows}
