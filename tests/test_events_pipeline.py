"""The full loop on the bundled fixtures with provider=mock: gate, extract, plan, reply, gates."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from core.config import ConfigError, repo_root  # noqa: E402
from core.llm import LLMPendingInteractive  # noqa: E402
from tools import pipeline, proposal_store  # noqa: E402
from tools.agent_config import load_checked, problems  # noqa: E402
from tools.run import one_pass  # noqa: E402

from events_helpers import emails, make_settings, make_store, process  # noqa: E402


def _run_all(tmp_path, monkeypatch, **agent):
    settings = make_settings(monkeypatch, **agent)
    store = make_store(tmp_path, settings)
    out = {}
    for key, inbound in sorted(emails(settings).items()):
        out[key] = process(settings, store, inbound)
    return settings, store, out


def test_every_fixture_lands_where_the_spec_says(tmp_path, monkeypatch):
    _, store, out = _run_all(tmp_path, monkeypatch)
    assert {k: v.status for k, v in out.items()} == {
        "evt-01-wedding-taken-date": "needs_human", "evt-02-meeting-two-rooms": "drafted",
        "evt-03-gala-300": "needs_human", "evt-04-dinner-question": "drafted",
        "evt-05-out-of-office": "skipped", "evt-06-room-booking": "skipped"}
    assert store.counts() == {"needs_human": 2, "pending_review": 2, "skipped": 2}


def test_blocked_date_still_drafts_but_flags_and_says_so_first(tmp_path, monkeypatch):
    settings, store, out = _run_all(tmp_path, monkeypatch)
    item = out["evt-01-wedding-taken-date"].item
    assert "date taken: check before sending" in item.draft["gates"]
    plan = pipeline.eng.Plan.from_dict(item.payload["_plan"])
    assert plan.date_status == "blocked" and plan.alt_dates == ["2027-05-29", "2027-06-05"]
    body = item.draft["body"]
    assert body.index("already taken") < body.index("The attached proposal")   # bad news first
    doc = (repo_root() / item.draft["attachments"][0]).read_text(encoding="utf-8")
    assert doc.index("Your date is taken") < doc.index("## Spaces and layout")
    assert item.draft["subject"].endswith(f"[{plan.quote_id}]")


def test_clean_meeting_proposal_prices_from_the_price_list(tmp_path, monkeypatch):
    _, store, out = _run_all(tmp_path, monkeypatch)
    item = out["evt-02-meeting-two-rooms"].item
    plan = pipeline.eng.Plan.from_dict(item.payload["_plan"])
    assert plan.date_status == "free" and plan.season_band == "low"
    assert [s["space_id"] for s in plan.spaces] == ["library", "terrace"]
    assert plan.total == 6332.0 and not item.draft["gates"] and len(plan.site_visits) == 3
    assert round(sum(l["amount"] for l in plan.lines), 2) == plan.total
    assert item.review_status == "pending_review"


def test_large_event_goes_to_a_person_with_the_reasons(tmp_path, monkeypatch):
    _, store, out = _run_all(tmp_path, monkeypatch)
    item = out["evt-03-gala-300"].item
    assert item.review_status == "needs_human"
    assert "300 guests is over the limit of 250" in item.draft["gates"]
    assert "300 banquet guests: no space holds that" in item.draft["gates"]
    assert item.draft["body"]          # a suggested reply is still drafted


def test_250_guest_ceiling_is_configurable(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch, events__max_auto_guests=100)
    store = make_store(tmp_path, settings)
    item = process(settings, store, emails(settings)["evt-01-wedding-taken-date"]).item
    assert "120 guests is over the limit of 100" in item.draft["gates"]


def test_hold_is_only_proposed_and_the_calendar_file_is_untouched(tmp_path, monkeypatch):
    settings, store, out = _run_all(tmp_path, monkeypatch)
    cal = repo_root() / "fixtures" / "hotel" / "space_calendar.csv"
    before = hashlib.sha256(cal.read_bytes()).hexdigest()
    qid = out["evt-02-meeting-two-rooms"].quote_id
    holds = proposal_store.holds(store, qid)
    assert {h["space_id"] for h in holds} == {"library", "terrace"}
    assert all(h["status"] == "proposed" and h["hold_until"] == "2027-01-18" for h in holds)
    assert proposal_store.holds(store, out["evt-01-wedding-taken-date"].quote_id) == []   # date taken
    csv_text = (repo_root() / "data" / "exports" / "space_holds.csv").read_text()
    assert qid in csv_text and csv_text.count("\n") == 3
    assert hashlib.sha256(cal.read_bytes()).hexdigest() == before
    assert not (repo_root() / "data" / "imports" / "space_calendar.csv").exists()


def test_dietary_question_is_answered_from_the_menu_notes(tmp_path, monkeypatch):
    _, store, out = _run_all(tmp_path, monkeypatch)
    item = out["evt-04-dinner-question"].item
    assert out["evt-04-dinner-question"].quote_id == out["evt-01-wedding-taken-date"].quote_id
    assert "separate gluten-free plate" in item.draft["body"] and item.review_status == "pending_review"
    assert proposal_store.get(store, out["evt-04-dinner-question"].quote_id)["status"] == "replied"


def test_without_a_calendar_no_date_is_called_free(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch)
    settings.systems.email.adapter = "mock"
    monkeypatch.setattr("tools.catalog.load_calendar",
                        lambda s: pipeline.catalog.CalendarLoad(None, "missing"))
    store = make_store(tmp_path, settings)
    item = process(settings, store, emails(settings)["evt-02-meeting-two-rooms"]).item
    assert "availability not checked: no space calendar found" in item.draft["gates"]
    assert item.review_status == "needs_human"


def test_amount_not_in_the_proposal_is_flagged(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch)
    store = make_store(tmp_path, settings)
    real = pipeline.run_reply
    monkeypatch.setattr(pipeline, "run_reply", lambda w, c, p: {
        **real(w, c, p), "body": "We can do it for $4,999.00 this week."})
    item = process(settings, store, emails(settings)["evt-02-meeting-two-rooms"]).item
    assert any("not in the proposal" in g and "$4,999.00" in g for g in item.draft["gates"])


def test_discount_ask_and_budget_gap_go_to_a_person(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch)
    store = make_store(tmp_path, settings)
    real = pipeline.run_extract
    monkeypatch.setattr(pipeline, "run_extract", lambda w, p: {
        **real(w, p), "discount_request": True, "budget": 10000})
    item = process(settings, store, emails(settings)["evt-01-wedding-taken-date"]).item
    gates = " | ".join(item.draft["gates"])
    assert "asks for a discount" in gates and "more than 20 percent under the total" in gates


def test_shadow_mode_never_sends_and_a_rerun_does_not_reprocess(tmp_path, monkeypatch):
    settings, store, _ = _run_all(tmp_path, monkeypatch)
    assert store.counts().get("sent", 0) == 0 and not (repo_root() / "data/exports/sent_email.jsonl").exists()
    before = len(store.list_items())
    again = {k: process(settings, store, v).status for k, v in emails(settings).items()}
    assert set(again.values()) == {"duplicate"} and len(store.list_items()) == before


def test_dry_run_writes_no_business_rows_no_files_no_sequence(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch)
    settings.dry_run = True
    store = make_store(tmp_path, settings)
    code, stats = one_pass(settings, store, limit=50, provider="mock")
    assert code == 0 and stats["drafted"] == 4
    assert store.list_items() == []
    assert store.db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 0
    assert store.next_sequence("quote", dry_run=True) == 1
    assert not (repo_root() / "data" / "exports" / "proposals").exists()
    assert not (repo_root() / "data" / "exports" / "space_holds.csv").exists()


def test_retry_after_the_reply_pended_keeps_the_same_quote_number(tmp_path, monkeypatch):
    settings = make_settings(monkeypatch)
    store = make_store(tmp_path, settings)
    inbound = emails(settings)["evt-02-meeting-two-rooms"]
    real = pipeline.run_reply
    calls = {"n": 0}

    def pending(work, ctx, provider):
        calls["n"] += 1
        if calls["n"] == 1:
            raise LLMPendingInteractive("p1", tmp_path / "p.md", None, tmp_path / "a.json")
        return real(work, ctx, provider)

    monkeypatch.setattr(pipeline, "run_reply", pending)
    with pytest.raises(LLMPendingInteractive):
        process(settings, store, inbound)
    parked = store.get_by_external("email", inbound.dedup_key)
    assert parked.review_status == "new" and parked.draft is None and parked.payload["_plan"]
    first_id = parked.payload["_plan"]["quote_id"]
    assert store.next_sequence("quote", dry_run=True) == 2           # one number reserved
    out = process(settings, store, inbound)
    assert out.quote_id == first_id and out.status == "drafted"
    assert store.next_sequence("quote", dry_run=True) == 2           # not burned twice
    assert store.db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 1


def test_guest_facing_send_is_refused_at_start_up(monkeypatch):
    settings = make_settings(monkeypatch, autonomy__reply_to_guest="send")
    assert "locked to draft" in problems(settings)[0]
    monkeypatch.setattr("tools.agent_config.load_settings", lambda **kw: settings)
    with pytest.raises(ConfigError) as exc:
        load_checked()
    assert "\n" not in str(exc.value)


def test_send_email_must_stay_on_the_approval_list(monkeypatch):
    settings = make_settings(monkeypatch)
    settings.review.require_approval_for = ["payment"]
    assert any("send_email" in p for p in problems(settings))
