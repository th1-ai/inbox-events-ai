"""Review decisions keep the proposal row, the quote file and the done file in step."""

from __future__ import annotations

import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from core.config import repo_root  # noqa: E402
from core.store import StoreError  # noqa: E402
from tools import doctor, handoff, proposal_store, report, review  # noqa: E402
from tools.run import one_pass  # noqa: E402

from events_helpers import make_folder, make_settings, make_store  # noqa: E402


def _queue(tmp_path, monkeypatch, mode="shadow"):
    settings = make_settings(monkeypatch, intake__mode="auto")
    settings.mode = mode
    folder = make_folder(tmp_path, settings)
    store = make_store(tmp_path, settings)
    proposal_store.ensure(store)
    one_pass(settings, store, limit=50, provider="mock")
    items = {(i.draft or {}).get("quote_id"): i for i in store.list_items()}
    return settings, store, folder, items


def _meeting(items, store):
    return next(i for i in items.values() if i.review_status == "pending_review"
                and i.draft["subject"].startswith("Your proposal for meeting"))


def test_approve_in_shadow_is_recorded_not_sent_and_writes_a_shadow_quote(tmp_path, monkeypatch):
    settings, store, folder, items = _queue(tmp_path, monkeypatch)
    item = _meeting(items, store)
    review.cmd_approve(settings, store, Namespace(id=item.id[:10], note=""))
    assert store.get_item(item.id).review_status == "approved"
    qid = item.draft["quote_id"]
    quote = json.loads((folder / "quotes" / f"{qid}.json").read_text())
    assert quote["shadow"] is True and quote["status"] == "open" and quote["agent"] == "events"
    assert quote["total"] == 6332.0 and quote["currency"] == "USD" and quote["sent_at"]
    assert quote["guest_email"] == "jonas.reyes@example.com" and quote["subject"].endswith(f"[{qid}]")
    assert proposal_store.get(store, qid)["status"] == "approved"
    done = json.loads(handoff.find_done(f"ho_{item.external_id}_1").read_text())
    assert done["result"]["review_status"] == "approved"
    rc = review.cmd_send(settings, store, Namespace(limit=5))                 # shadow blocks the send
    assert rc == 1 and store.get_item(item.id).review_status == "approved"
    assert not (repo_root() / "data" / "exports" / "sent_email.jsonl").exists()


def test_a_draft_with_no_text_cannot_be_approved_until_edited(tmp_path, monkeypatch):
    settings, store, folder, items = _queue(tmp_path, monkeypatch)
    empty = store.list_items()[0]
    store.set_fields(empty.id, draft={**(empty.draft or {}), "body": ""})
    with pytest.raises(StoreError):
        review.cmd_approve(settings, store, Namespace(id=empty.id, note=""))
    body = tmp_path / "body.txt"
    body.write_text("Hello, a person wrote this.")
    review.cmd_edit(settings, store, Namespace(id=empty.id, body_file=str(body), subject=None, note="x"))
    assert store.get_item(empty.id).review_status == "edited"
    assert store.list_learnings()


def test_reject_drops_the_proposed_holds_and_closes_the_quote(tmp_path, monkeypatch):
    settings, store, folder, items = _queue(tmp_path, monkeypatch)
    item = _meeting(items, store)
    qid = item.draft["quote_id"]
    review.cmd_approve(settings, store, Namespace(id=item.id, note=""))      # shadow quote file exists
    store.transition(item.id, "stale", "human")                              # a person changes their mind
    review.cmd_reject(settings, store, Namespace(id=item.id, reason="wrong rooms"))
    assert {h["status"] for h in proposal_store.holds(store, qid)} == {"dropped"}
    assert json.loads((folder / "quotes" / f"{qid}.json").read_text())["status"] == "closed"
    assert proposal_store.get(store, qid)["review_note"] == "rejected: wrong rooms"


def test_stale_closes_shadow_quotes_so_nobody_chases_them(tmp_path, monkeypatch):
    settings, store, folder, items = _queue(tmp_path, monkeypatch)
    item = _meeting(items, store)
    review.cmd_approve(settings, store, Namespace(id=item.id, note=""))
    review.cmd_stale(store, Namespace())
    qid = item.draft["quote_id"]
    assert store.get_item(item.id).review_status == "stale"
    quote = json.loads((folder / "quotes" / f"{qid}.json").read_text())
    assert quote["status"] == "closed" and "go-live" in quote["closed_reason"]


def test_live_send_goes_out_threaded_and_writes_quote_thread_and_done(tmp_path, monkeypatch):
    settings, store, folder, items = _queue(tmp_path, monkeypatch, mode="live")
    item = _meeting(items, store)
    qid = item.draft["quote_id"]
    review.cmd_approve(settings, store, Namespace(id=item.id, note=""))
    assert not (folder / "quotes" / f"{qid}.json").exists()                 # live: written after the send
    assert review.cmd_send(settings, store, Namespace(limit=5)) == 0
    sent = [json.loads(l) for l in (repo_root() / "data/exports/sent_email.jsonl").read_text().splitlines()]
    assert len(sent) == 1 and sent[0]["to"] == ["jonas.reyes@example.com"]
    assert sent[0]["in_reply_to"] == "<evt-02-meeting-two-rooms@mail.example.com>"
    assert sent[0]["attachments"][0].endswith(f"{qid}.md") and "The Events Team" in sent[0]["body"]
    quote = json.loads((folder / "quotes" / f"{qid}.json").read_text())
    assert quote["shadow"] is False and quote["sent_message_id"].startswith("mock-")
    assert handoff.find_thread([quote["sent_message_id"]])["quote_id"] == qid
    assert proposal_store.get(store, qid)["status"] == "sent"
    assert json.loads(handoff.find_done(f"ho_{item.external_id}_1").read_text())["result"]["outcome"] == "sent"


def test_close_quote_and_the_report_and_doctor_rows(tmp_path, monkeypatch, capsys):
    settings, store, folder, items = _queue(tmp_path, monkeypatch)
    item = _meeting(items, store)
    review.cmd_approve(settings, store, Namespace(id=item.id, note=""))
    qid = item.draft["quote_id"]
    assert review.cmd_close_quote(Namespace(quote_id=qid, reason="booked elsewhere")) == 0
    assert handoff.read_quotes("closed")[0]["closed_reason"] == "booked elsewhere"
    data = report.collect(settings, store)
    assert data["drafted"] == 4 and data["needs_a_person"] == 2 and "approved" in data["proposals"]
    assert "Flagged for a person:  2 of 4" in report.render(data)
    rows = {c.name: c for c in doctor.check_intake(settings)}
    assert rows["intake"].detail.startswith("handoff") and rows["handoff folder"].status == "PASS"
    assert doctor.check_calendar(settings).status == "WARN"                 # the shipped sample calendar
