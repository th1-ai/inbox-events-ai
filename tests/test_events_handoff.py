"""The handoff contract inbox-handoff/1 (tools/handoff.py) and the two intake modes."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from tools import handoff, intake, pipeline  # noqa: E402
from tools.run import one_pass  # noqa: E402

from events_helpers import beat, emails, make_folder, make_settings, make_store, process  # noqa: E402


def test_dedup_key_is_the_documented_hash():
    msg = {"message_id_header": "<A1B2@Mail.Example.com>"}
    want = hashlib.sha256(b"events@example.com\na1b2@mail.example.com").hexdigest()[:16]
    assert handoff.dedup_key(msg, "Events@Example.com") == want
    nomid = {"from_email": "A@Example.com", "subject": "Hi", "received_at": "t", "body_text": "x" * 600}
    raw = f"a@example.com\nHi\nt\n{'x' * 500}"
    assert handoff.dedup_key(nomid, "events@example.com") == hashlib.sha256(raw.encode()).hexdigest()[:16]
    assert handoff.thread_key("<A1B2@mail.example.com>") == \
        hashlib.sha256(b"a1b2@mail.example.com").hexdigest()[:16]


def test_auto_intake_uses_the_router_only_while_its_heartbeat_is_fresh(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch)
    assert handoff.resolve_intake(settings) == "imap"                      # no folder at all
    folder = make_folder(tmp_path, settings, fresh_heartbeat=False)
    assert handoff.describe_intake(settings)[0] == "imap"                  # heartbeat from 2027: stale
    beat(folder)
    assert handoff.resolve_intake(settings) == "handoff"
    beat(folder, datetime.now(timezone.utc) - timedelta(minutes=16))
    assert handoff.describe_intake(settings) == ("imap", "router last seen 16 min ago (stale)")
    (folder / "CONTRACT").write_text("inbox-handoff/2\n")
    beat(folder)
    assert handoff.describe_intake(settings)[1] == "no handoff folder"     # wrong contract = not ready


def test_handoff_mode_without_the_folder_says_exactly_what_to_do(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch, intake__mode="handoff")
    with pytest.raises(handoff.HandoffError) as exc:
        handoff.claim_next()
    assert str(exc.value) == ("handoff folder ../inbox-handoff not found: run inbox-router-ai "
                              "setup or set intake.mode: imap")


def test_claim_next_renames_into_claimed_and_leaves_foreign_contracts_alone(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch)
    folder = make_folder(tmp_path, settings)
    queue = sorted((folder / "queue" / "events").glob("*.json"))
    other = json.loads(queue[0].read_text())
    other["contract"] = "inbox-handoff/9"
    queue[0].write_text(json.dumps(other))
    got = handoff.claim_next()
    assert len(got) == 3 and all(h.path.parent == folder / "claimed" / "events" for h in got)
    assert queue[0].exists() and not queue[1].exists()                      # foreign file untouched
    assert got[0].data["status"] == "claimed" and got[0].data["history"][-1]["by"] == "inbox-events-ai"
    assert handoff.claim_next() == []                                       # nothing left to take


def test_claim_is_exclusive_and_a_standalone_claim_is_skipped_by_the_owner_check(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch)
    folder = make_folder(tmp_path, settings)
    assert handoff.claim_email("abc", "inbox-router-ai", "ho_abc_1") is True
    assert handoff.claim_email("abc", "inbox-enquiry-ai") is False
    assert handoff.claim_email("abc", "inbox-router-ai") is True            # the owner may ask again
    assert handoff.claim_owner("abc") == "inbox-router-ai"
    assert json.loads((folder / "claims" / "abc.json").read_text())["handoff_id"] == "ho_abc_1"
    inbound = emails(settings)["evt-02-meeting-two-rooms"]
    handoff.claim_email(inbound.dedup_key, "inbox-enquiry-ai")
    store = make_store(tmp_path, settings)
    out = process(settings, store, inbound)
    assert out.status == "skipped" and "claimed by inbox-enquiry-ai" in out.summary
    assert not list((folder / "claims").glob("*events*"))


def test_finish_and_return_write_the_documented_files_atomically(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch)
    folder = make_folder(tmp_path, settings)
    first, second = handoff.claim_next(limit=2)
    done = handoff.finish(first, {"outcome": "drafted", "item_id": "i1", "review_status": "pending_review",
                                  "summary": "Quoted", "quote_id": "Q-EVT-20270111-0001"})
    assert done.parent.parent == folder / "done" / "events" and done.name == f"{first.handoff_id}.json"
    data = json.loads(done.read_text())
    assert data["status"] == "done" and data["result"]["by"] == "inbox-events-ai"
    assert data["result"]["outcome"] == "drafted" and not (folder / "claimed/events" / done.name).exists()
    again = handoff.load_done(first.handoff_id)                              # a later review decision
    handoff.finish(again, {**again.data["result"], "review_status": "approved"})
    assert json.loads(done.read_text())["result"]["review_status"] == "approved"
    assert len(list((folder / "done" / "events").glob("*/*.json"))) == 1     # rewritten in place
    handoff.return_to_router(second, "not an events enquiry")
    back = json.loads((folder / "returned" / f"{second.handoff_id}.json").read_text())
    assert back["status"] == "returned" and back["result"]["outcome"] == "skipped"
    assert not list((folder / "tmp").glob("*"))                              # nothing left staged


def test_dry_run_touches_nothing_in_the_folder(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch)
    settings.dry_run = True
    folder = make_folder(tmp_path, settings)
    snapshot = sorted(str(p.relative_to(folder)) for p in folder.rglob("*"))
    peeked = handoff.claim_next()
    assert len(peeked) == 4 and all(h.peek for h in peeked)
    assert handoff.write_heartbeat() is False
    assert handoff.claim_email("zzz", "inbox-events-ai") is True
    assert handoff.finish(peeked[0], {"outcome": "drafted"}) is None
    assert handoff.write_quote({"quote_id": "Q-EVT-1"}) is None
    assert sorted(str(p.relative_to(folder)) for p in folder.rglob("*")) == snapshot


def test_heartbeat_and_thread_and_quote_files(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch)
    folder = make_folder(tmp_path, settings)
    assert handoff.write_heartbeat()
    beat_file = json.loads((folder / "agents" / "events.heartbeat.json").read_text())
    assert beat_file["slug"] == "inbox-events-ai" and beat_file["mode"] == "shadow" and beat_file["at"]
    path = handoff.register_thread("<sent-1@mail.example.com>", "events", "item1", "Q-EVT-20270111-0001")
    assert path.name == f"{handoff.thread_key('<sent-1@mail.example.com>')}.json"
    assert handoff.find_thread(["<nope@x>", "<SENT-1@mail.example.com>"])["quote_id"] == "Q-EVT-20270111-0001"
    handoff.write_quote({"quote_id": "Q-EVT-20270111-0001", "agent": "events", "shadow": True,
                         "total": 100.0, "other_agent_key": "kept"})
    assert [q["quote_id"] for q in handoff.read_quotes()] == ["Q-EVT-20270111-0001"]
    handoff.update_quote("Q-EVT-20270111-0001", status="closed", closed_reason="x")
    assert handoff.read_quotes() == [] and handoff.read_quotes("closed")[0]["other_agent_key"] == "kept"


def test_the_same_email_gives_the_same_item_by_imap_and_by_handoff(tmp_path, monkeypatch):
    # standalone, own mailbox
    s1 = make_settings(monkeypatch, intake__mode="imap")
    st1 = make_store(tmp_path, s1, "imap.db")
    imap = {k: process(s1, st1, v) for k, v in emails(s1).items() if k in
            ("evt-01-wedding-taken-date", "evt-02-meeting-two-rooms", "evt-03-gala-300", "evt-04-dinner-question")}
    # fed by the router
    s2 = make_settings(monkeypatch, intake__mode="auto")
    folder = make_folder(tmp_path, s2)
    st2 = make_store(tmp_path, s2, "handoff.db")
    code, stats = one_pass(s2, st2, limit=50, provider="mock")
    assert code == 0 and stats["intake_mode"] == "handoff" and stats["drafted"] == 4
    for key, out in imap.items():
        other = st2.get_by_external("email", out.item.external_id)       # same dedup_key
        assert other is not None, key
        a, b = out.item.payload, other.payload
        for field in ("dedup_key", "from", "subject", "body", "message_id", "in_reply_to", "references",
                      "mailbox_address", "received_at", "language"):
            assert a[field] == b[field], (key, field)
        assert [x["filename"] for x in a["attachments"]] == [x["filename"] for x in b["attachments"]]
        assert out.item.review_status == other.review_status
        assert out.item.draft["gates"] == other.draft["gates"]
        assert pipeline.eng.Plan.from_dict(a.get("_plan") or {}).total == \
            pipeline.eng.Plan.from_dict(b.get("_plan") or {}).total
    assert out.item.source == "email" and out.item.external_id == out.item.payload["dedup_key"]
    done = list((folder / "done" / "events").glob("*/*.json"))
    assert len(done) == 4 and all(json.loads(p.read_text())["result"]["by"] == "inbox-events-ai" for p in done)
    assert not list((folder / "queue" / "events").glob("*.json"))


def test_a_double_feed_cannot_make_a_second_item(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch, intake__mode="auto")
    folder = make_folder(tmp_path, settings)
    store = make_store(tmp_path, settings)
    one_pass(settings, store, limit=50, provider="mock")
    for p in (REPO_ROOT / "fixtures" / "handoff" / "queue" / "events").glob("*.json"):   # the router sends them again
        (folder / "queue" / "events" / p.name).write_text(p.read_text())
    before = len(store.list_items())
    code, stats = one_pass(settings, store, limit=50, provider="mock")
    assert len(store.list_items()) == before and stats["skipped"] == 4 and stats["processed"] == 0
    assert len(list((folder / "done" / "events").glob("*/*.json"))) == 4


def test_an_intent_that_is_not_ours_is_returned_to_the_router(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch, intake__mode="handoff")
    folder = make_folder(tmp_path, settings)
    for p in (folder / "queue" / "events").glob("*.json"):
        data = json.loads(p.read_text())
        data["route"]["intent"] = "rate_availability"
        p.write_text(json.dumps(data))
    store = make_store(tmp_path, settings)
    code, stats = one_pass(settings, store, limit=50, provider="mock")
    assert stats["returned"] == 4 and stats["drafted"] == 0
    assert len(list((folder / "returned").glob("*.json"))) == 4
