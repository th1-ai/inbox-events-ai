"""tools/pipeline.py - one email in, one queued proposal draft out.

gate -> extract -> space fit -> date check -> season -> price -> slots -> document -> reply ->
gates -> persist. Shared by tools/run.py (the real loop) and tools/demo.py, so both walk the
same code path.

Deterministic decisioning, LLM for language: the model classifies (gate), reads (extract) and
writes the cover email (reply). Everything else, and every decision about a person, is a rule.

Stages are cached in the item payload under keys that start with `_` (`_gate`, `_extract`,
`_plan`). With the `interactive` provider a later call can pend after an earlier one resolved,
and the retry resumes at the pending stage. The quote number is taken once, when the plan is
built, and cached with it, so a retry never burns a second one.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from core.config import Settings, repo_root
from core.llm import LLMSchemaError, complete
from core.log import get_logger
from core.store import Item, Store
from core.templates import build_prompt
from tools import catalog, handoff, intake, proposal_engine as eng, proposal_store

log = get_logger("pipeline")
REPLY_INTENTS = ("quote_reply", "thread_reply")
INTENT_EVENT = {"wedding": "event_wedding", "meeting": "event_meeting",
                "conference": "event_meeting", "private": "event_other"}


def _schema(name: str) -> dict:
    return json.loads((Path(__file__).resolve().parent.parent / "prompts" / "schemas"
                       / f"{name}.json").read_text(encoding="utf-8"))


def today(settings: Settings) -> dt.date:
    """`AGENT_TODAY` (YYYY-MM-DD) when set, else the date in the hotel's time zone."""
    override = os.environ.get("AGENT_TODAY", "").strip()
    if override:
        return dt.date.fromisoformat(override)
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo(settings.hotel.timezone)).date()
    except Exception:  # unknown zone name
        return dt.date.today()


@dataclass
class Knowledge:
    spaces: list
    seasons: dict
    menus: list
    extras: list
    terms: eng.Terms
    slots: dict
    calendar: catalog.CalendarLoad


def load_knowledge(settings: Settings) -> Knowledge:
    """Read the price list and the calendar once per pass. Raises CatalogError with the fix."""
    return Knowledge(catalog.load_spaces(), catalog.load_seasons(), catalog.load_menus(),
                     catalog.load_extras(), catalog.load_terms(), catalog.load_slots(),
                     catalog.load_calendar(settings))


@dataclass
class Outcome:
    """What happened to one email. `status` is one of the keys run.py counts."""

    status: str                      # drafted | needs_human | skipped | returned | duplicate | preview
    summary: str = ""
    quote_id: str = ""
    reasons: list = field(default_factory=list)
    item: Item | None = None


class Work:
    """The item plus its stage caches. On --dry-run nothing is written: caches live in memory."""

    def __init__(self, settings: Settings, store: Store, inbound: intake.Inbound) -> None:
        self.settings, self.store, self.inbound = settings, store, inbound
        self.dry = bool(settings.dry_run)
        existing = store.get_by_external("email", inbound.dedup_key)
        if self.dry:
            self.item = existing
            self.mem = dict(existing.payload) if existing else dict(inbound.payload())
        else:
            self.item = store.upsert_item("email", inbound.dedup_key, kind="email",
                                          payload=inbound.payload())
            self.mem = None

    @property
    def status(self) -> str:
        return self.item.review_status if self.item else "new"

    def cached(self, key: str):
        payload = self.mem if self.dry else (self.item.payload or {})
        return payload.get(key)

    def cache(self, key: str, value) -> None:
        if self.dry:
            self.mem[key] = value
        else:
            self.item = self.store.set_fields(
                self.item.id, payload={**(self.item.payload or {}), key: value}) or self.item

    def set(self, **fields) -> None:
        if not self.dry:
            self.item = self.store.set_fields(self.item.id, **fields) or self.item

    def move(self, status: str, **detail) -> None:
        if not self.dry:
            self.item = self.store.transition(self.item.id, status, actor="agent", detail=detail)


def _inbound_item(inbound: intake.Inbound, settings: Settings) -> dict:
    """What the prompts see of the email. No headers, no attachment bytes."""
    return {"from": inbound.from_email, "from_name": inbound.from_name, "subject": inbound.subject,
            "body": inbound.body_text, "received_at": inbound.received_at,
            "language": inbound.language, "today": today(settings).isoformat(),
            "attachments": [a.get("filename", "") for a in inbound.attachments]}


def _finish_handoff(inbound: intake.Inbound, outcome: str, work: Work, summary: str,
                    quote_id: str = "") -> None:
    if inbound.origin != "handoff" or inbound.handoff is None:
        return
    item = work.item
    handoff.finish(inbound.handoff, {
        "outcome": outcome, "item_id": item.id if item else "",
        "review_status": item.review_status if item else "", "summary": summary,
        "quote_id": quote_id})


def _skip(work: Work, reason: str, *, intent: str = "", returned: bool = False) -> Outcome:
    """Close an email we will not draft for. The reason is logged and kept on the item."""
    log.info(f"skipped: {reason}", dedup_key=work.inbound.dedup_key, origin=work.inbound.origin)
    work.set(error=reason[:300], **({"intent": intent} if intent else {}))
    work.move("skipped", reason=reason)
    if returned and work.inbound.handoff is not None:
        handoff.return_to_router(work.inbound.handoff, reason)
    elif work.inbound.origin == "handoff":
        _finish_handoff(work.inbound, "skipped", work, reason)
    return Outcome("returned" if returned else "skipped", reason, item=work.item)


# --------------------------------------------------------------------------
# LLM stages
# --------------------------------------------------------------------------
def run_gate(work: Work, provider: str | None) -> dict:
    """Standalone mode only: is this email an events enquiry? Cached as `_gate`."""
    cached = work.cached("_gate")
    if cached:
        return cached
    prompt = build_prompt("gate", settings=work.settings,
                          item=_inbound_item(work.inbound, work.settings),
                          fixture_id=work.inbound.fixture_id())
    result = complete("gate", prompt, _schema("gate"), settings=work.settings, provider=provider,
                      store=None if work.dry else work.store,
                      item_id=work.item.id if work.item else None,
                      fixture_id=work.inbound.fixture_id())
    data = result.data or {}
    work.cache("_gate", data)
    return data


def run_extract(work: Work, provider: str | None) -> dict:
    cached = work.cached("_extract")
    if cached:
        return cached
    prompt = build_prompt("extract", settings=work.settings,
                          item=_inbound_item(work.inbound, work.settings),
                          fixture_id=work.inbound.fixture_id())
    result = complete("extract", prompt, _schema("extract"), settings=work.settings,
                      provider=provider, store=None if work.dry else work.store,
                      item_id=work.item.id if work.item else None,
                      fixture_id=work.inbound.fixture_id())
    data = result.data or {}
    work.cache("_extract", data)
    return data


def run_reply(work: Work, context: dict, provider: str | None) -> dict:
    """The cover email. `context` is the plan summary (new enquiry) or the proposal (a reply)."""
    item = {**_inbound_item(work.inbound, work.settings), **context}
    prompt = build_prompt("reply", settings=work.settings, item=item,
                          fixture_id=work.inbound.fixture_id())
    result = complete("reply", prompt, _schema("reply"), settings=work.settings,
                      provider=provider, store=None if work.dry else work.store,
                      item_id=work.item.id if work.item else None,
                      fixture_id=work.inbound.fixture_id())
    return result.data or {}


# --------------------------------------------------------------------------
# the plan: steps 3 to 7, all deterministic
# --------------------------------------------------------------------------
def _alt_note(plan: eng.Plan, seasons: dict, default: str) -> str:
    if not plan.alt_dates:
        return ""
    bands = {eng.season_band(d, seasons, default) for d in plan.alt_dates}
    if bands == {plan.season_band}:
        return "Prices on these dates are the same as on the date you asked for."
    return ("Prices on some of these dates are in a different season. "
            "Our events team will confirm the price for the date you choose.")


def build_plan(settings: Settings, store: Store, ex: dict, k: Knowledge, work: Work) -> eng.Plan:
    cfg = settings.agent_get("events", {}) or {}
    day0 = today(settings)
    etype = ex["event_type"]
    guests = int(ex.get("guests") or 0)
    ndays = max(int(ex.get("days") or 1), 1)
    layout = ex.get("layout") or eng.default_layout(etype, guests, cfg.get("default_layout", {}))
    chosen, others, notes = eng.choose_spaces(k.spaces, layout, guests, ex.get("spaces_wanted"),
                                              int(ex.get("space_count") or 1))
    if guests <= 0:
        chosen, others = [], []
    cal = k.calendar.entries
    start = str(ex.get("date") or "")[:10]
    if start and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start):
        start = ""  # the model gave no usable date: treat it as missing, never crash the pass
    if not start and re.fullmatch(r"\d{4}-\d{2}.*", str(ex.get("month") or "")):
        cands = eng.month_candidates(str(ex["month"]), str(ex.get("weekday") or ""), day0)
        free = [c for c in cands if cal is not None and not eng.blocked_entries(
            chosen, eng.event_days(c.isoformat(), ndays), cal, day0)]
        pick = (free or cands or [None])[0]
        start = pick.isoformat() if pick else ""
    status, blocked, alts = eng.date_status(chosen, start, ndays, cal, day0) if chosen \
        else ("no_space", [], [])
    band = eng.season_band(start or None, k.seasons, cfg.get("default_band", "high"))
    menus, unmatched = eng.select_menus(k.menus, ex.get("menus"), etype)
    extras, unpriced = eng.select_extras(k.extras, ex.get("extras"))
    days = eng.event_days(start, ndays) if start else ndays
    lines = eng.build_lines(event_type=etype, guests=guests, days=days, chosen=chosen, band=band,
                            menus=menus, extras=extras, terms=k.terms,
                            tax_rate=float(cfg.get("tax_rate", 0) or 0),
                            currency=settings.hotel.currency) if chosen else []
    total = eng.total_of(lines)
    eng.assert_invariant(lines, total)
    hold_days = int(cfg.get("hold_days", k.terms.hold_days) or 7)
    holds = [{"space_id": s.space_id, "space": s.name, "date": start, "days": ndays,
              "hold_until": (day0 + dt.timedelta(days=hold_days)).isoformat()}
             for s in chosen] if status == "free" else []
    seq = store.next_sequence("quote", dry_run=settings.dry_run)
    plan = eng.Plan(
        quote_id=f"Q-EVT-{day0:%Y%m%d}-{seq:04d}", event_type=etype, date=start, days=ndays,
        guests=guests, layout=layout,
        spaces=[{"space_id": s.space_id, "name": s.name, "capacity": s.capacity(layout),
                 "headroom": s.capacity(layout) - guests} for s in chosen],
        other_spaces=[{"space_id": s.space_id, "name": s.name, "capacity": s.capacity(layout)}
                      for s in others],
        space_notes=notes, date_status=status, blocked=blocked, alt_dates=alts,
        season_band=band, lines=[eng.asdict(l) for l in lines], total=total,
        currency=settings.hotel.currency, unpriced_extras=unpriced, unmatched_menus=unmatched,
        menu_notes=[{"name": m.name, "notes": m.notes} for m in menus],
        site_visits=eng.site_visit_slots(k.slots, day0, int(cfg.get("site_visit_count", 3)),
                                         int(cfg.get("site_visit_min_days_ahead", 2)))
        if cfg.get("offer_site_visit", True) else [],
        holds=holds, terms_text=k.terms.text, deposit_percent=k.terms.deposit_percent,
        minimum_spend=float((k.terms.minimum_spend or {}).get(etype, 0) or 0),
        valid_until=(day0 + dt.timedelta(days=int(cfg.get("quote_valid_days", 14)))).isoformat())
    plan.alt_note = _alt_note(plan, k.seasons, cfg.get("default_band", "high"))
    if plan.date_status == "blocked":
        log.info("date taken: " + "; ".join(f"{b['space']} {b['status']} on {b['date']}"
                                            for b in blocked))
        log.info("offered alternates: " + (", ".join(alts) or "none")
                 + " (same weekday, all spaces free)")
    return plan


def plan_context(plan: eng.Plan) -> dict:
    """The part of the plan the cover email is allowed to use."""
    return {"kind": "proposal", "quote_id": plan.quote_id, "event_type": plan.event_type,
            "date": plan.date, "date_status": plan.date_status, "alt_dates": plan.alt_dates,
            "blocked": plan.blocked, "guests": plan.guests, "layout": plan.layout,
            "spaces": [s["name"] for s in plan.spaces], "total": plan.total,
            "currency": plan.currency, "menu_notes": plan.menu_notes,
            "unpriced_extras": plan.unpriced_extras, "site_visits": plan.site_visits,
            "valid_until": plan.valid_until}


# --------------------------------------------------------------------------
# gates: plain rules, never a model decision
# --------------------------------------------------------------------------
def discount_asked(ex: dict, body: str, settings: Settings) -> bool:
    words = [str(w).lower() for w in settings.agent_get("events.discount_keywords", []) or []]
    return bool(ex.get("discount_request")) or any(w in (body or "").lower() for w in words)


def gate_reasons(settings: Settings, ex: dict, inbound: intake.Inbound, *,
                 plan: eng.Plan | None, draft: dict, route_reasons: list[str],
                 needs_person: bool) -> list[str]:
    """Every reason a person must look before this goes anywhere. Empty list = pending_review."""
    cfg = settings.agent_get("events", {}) or {}
    out: list[str] = []
    if needs_person:
        out += [f"router: {r}" for r in route_reasons] or ["router: needs a person"]
    if float(ex.get("confidence", 0) or 0) < float(cfg.get("min_confidence", 0.8)):
        out.append(f"extraction confidence {float(ex.get('confidence', 0)):.2f} is under "
                   f"{float(cfg.get('min_confidence', 0.8)):.2f}")
    if discount_asked(ex, inbound.body_text, settings):
        out.append("the guest asks for a discount: only the events team can answer")
    if ex.get("wants_to_proceed"):
        out.append("the guest wants to go ahead: the events team confirms the date")
    if ex.get("change_request"):
        out.append("the guest changes the details: the events team re-quotes")
    lang = (ex.get("language") or inbound.language or settings.hotel.default_language).lower()
    if lang not in settings.hotel.languages:
        out.append(f"guest wrote in {lang}, not in hotel.languages")
    if plan is not None:
        gmax = int(cfg.get("max_auto_guests", 250))
        if plan.guests > gmax:
            out.append(f"{plan.guests} guests is over the limit of {gmax}")
        if plan.guests <= 0:
            out.append("no guest count in the email")
        elif not plan.spaces:
            out.append(f"{plan.guests} {plan.layout} guests: no space holds that")
        if plan.date_status == "blocked":
            out.append("date taken: check before sending")
        elif plan.date_status == "unverified":
            out.append("availability not checked: no space calendar found")
        elif plan.date_status == "no_date":
            out.append("no date or month in the email: season band assumed")
        if plan.unpriced_extras:
            out.append("extras not on the price list: " + ", ".join(plan.unpriced_extras))
        budget = float(ex.get("budget") or 0)
        if budget and plan.total and budget < plan.total * (1 - float(cfg.get("budget_gap_pct", 20)) / 100):
            out.append(f"budget {eng.fmt_money(budget, plan.currency)} is more than "
                       f"{float(cfg.get('budget_gap_pct', 20)):g} percent under the total "
                       f"{eng.fmt_money(plan.total, plan.currency)}")
        stray = eng.check_amounts(draft.get("body", ""), plan)
        if stray:
            out.append("the email mentions an amount that is not in the proposal: "
                       + ", ".join(eng.fmt_money(a, plan.currency) for a in stray))
    if draft.get("needs_human"):
        out += [f"drafting: {r}" for r in draft.get("reasons") or []] or ["drafting: model asked for a person"]
    seen: set[str] = set()
    return [r for r in out if not (r in seen or seen.add(r))]


# --------------------------------------------------------------------------
# files and drafts
# --------------------------------------------------------------------------
def doc_relpath(quote_id: str) -> str:
    return f"data/exports/proposals/{quote_id}.md"


def ensure_tag(subject: str, quote_id: str) -> str:
    """Every quote subject carries `[<quote_id>]`, so a reply is matched even without References."""
    subject = (subject or "").strip() or "Your event proposal"
    return subject if quote_id in subject else f"{subject} [{quote_id}]"


def write_holds_csv(plan: eng.Plan) -> None:
    """Append the proposed holds for a person to apply. The agent never edits the calendar."""
    if not plan.holds:
        return
    path = repo_root() / "data" / "exports" / "space_holds.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    known: set[str] = set()
    if path.exists():
        with path.open(encoding="utf-8", newline="") as fh:
            known = {r["quote_id"] for r in csv.DictReader(fh)}
    if plan.quote_id in known:
        return
    fresh = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        if fresh:
            w.writerow(["quote_id", "space_id", "space", "date", "days", "hold_until", "status"])
        for h in plan.holds:
            w.writerow([plan.quote_id, h["space_id"], h["space"], h["date"], h["days"],
                        h["hold_until"], "proposed"])


def _attachments(settings: Settings, plan: eng.Plan | None) -> list[str]:
    files = [doc_relpath(plan.quote_id)] if plan else []
    for rel in settings.agent_get("events.attachments", []) or []:
        if (repo_root() / str(rel)).exists():
            files.append(str(rel))
    return files


def _draft(inbound: intake.Inbound, reply: dict, quote_id: str, reasons: list[str],
           attachments: list[str]) -> dict:
    subject = reply.get("subject") or f"Re: {inbound.subject}"
    return {"subject": ensure_tag(subject, quote_id) if quote_id else subject,
            "body": reply.get("body", ""), "to": inbound.from_email,
            "in_reply_to": inbound.message_id_header, "mailbox": inbound.mailbox_name,
            "quote_id": quote_id, "attachments": attachments, "gates": reasons,
            "needs_human": bool(reasons)}


def _conclude(work: Work, *, intent: str, confidence: float, draft: dict, reasons: list[str],
              summary: str, quote_id: str) -> Outcome:
    """Store the draft, move the item to its review status and close the handoff file."""
    status = "needs_human" if reasons else "pending_review"
    work.set(intent=intent, confidence=confidence, draft=draft)
    work.move(status, reasons=reasons[:8])
    log.info(f"{status}: {summary}", reasons=" | ".join(reasons) or None)
    _finish_handoff(work.inbound, "needs_human" if reasons else "drafted", work, summary, quote_id)
    return Outcome("needs_human" if reasons else "drafted", summary, quote_id, reasons, work.item)


def _error_outcome(work: Work, message: str) -> Outcome:
    """A model answer that does not fit its schema: never guess, queue it for a person."""
    reasons = [f"model answer did not fit the schema: {message.splitlines()[0][:160]}"]
    draft = _draft(work.inbound, {"subject": f"Re: {work.inbound.subject}", "body": ""}, "",
                   reasons, [])
    work.set(error=message[:500])
    return _conclude(work, intent="", confidence=0.0, draft=draft, reasons=reasons,
                     summary="needs a person: model answer did not fit the schema", quote_id="")


# --------------------------------------------------------------------------
# replies in a proposal thread
# --------------------------------------------------------------------------
def _answer(work: Work, ex: dict, intent: str, confidence: float, needs_person: bool,
            route_reasons: list[str], provider: str | None) -> Outcome:
    s, inbound = work.settings, work.inbound
    prop = proposal_store.find_for_reply(work.store, inbound.subject, inbound.known_ids(),
                                         inbound.from_email)
    base = gate_reasons(s, ex, inbound, plan=None, draft={}, route_reasons=route_reasons,
                        needs_person=needs_person)
    if prop is None:
        reasons = base + ["reply to a proposal we cannot find"]
        draft = _draft(inbound, {"subject": f"Re: {inbound.subject}", "body": ""}, "", reasons, [])
        return _conclude(work, intent=intent, confidence=confidence, draft=draft, reasons=reasons,
                         summary="reply in a thread we have no proposal for", quote_id="")
    source = work.store.get_item(prop["item_id"])
    plan = eng.Plan.from_dict((source.payload or {}).get("_plan") or {}) if source else eng.Plan()
    ctx = {**plan_context(plan), "kind": "answer", "questions": ex.get("questions") or []}
    reply = run_reply(work, ctx, provider)
    reasons = list(base)
    if reply.get("needs_human"):
        reasons += [f"drafting: {r}" for r in reply.get("reasons") or []] or \
            ["drafting: model asked for a person"]
    stray = eng.check_amounts(reply.get("body", ""), plan)
    if stray:
        reasons.append("the email mentions an amount that is not in the proposal: "
                       + ", ".join(eng.fmt_money(a, plan.currency) for a in stray))
    reasons = list(dict.fromkeys(reasons))
    draft = _draft(inbound, reply, plan.quote_id, reasons, [])
    if not work.dry:
        proposal_store.set_status(work.store, plan.quote_id, "replied")
        handoff.update_quote(plan.quote_id, status="replied")
    return _conclude(work, intent=intent, confidence=confidence, draft=draft, reasons=reasons,
                     summary=f"answer in the {plan.quote_id} thread", quote_id=plan.quote_id)


# --------------------------------------------------------------------------
# a new enquiry
# --------------------------------------------------------------------------
def _proposal(work: Work, ex: dict, intent: str, confidence: float, needs_person: bool,
              route_reasons: list[str], k: Knowledge, provider: str | None) -> Outcome:
    s, inbound = work.settings, work.inbound
    cached = work.cached("_plan")
    if cached:
        plan = eng.Plan.from_dict(cached)
    else:
        plan = build_plan(s, work.store, ex, k, work)
        work.cache("_plan", plan.to_dict())      # the quote number is now reserved with the plan
    doc = eng.render_proposal(plan, hotel_name=s.hotel.name, guest_name=inbound.from_name,
                              today=today(s))
    reply = run_reply(work, plan_context(plan), provider)
    reasons = gate_reasons(s, ex, inbound, plan=plan, draft=reply, route_reasons=route_reasons,
                           needs_person=needs_person)
    draft = _draft(inbound, reply, plan.quote_id, reasons, _attachments(s, plan))
    if not work.dry:
        path = repo_root() / doc_relpath(plan.quote_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(doc, encoding="utf-8")
        proposal_store.save_proposal(work.store, plan, item_id=work.item.id, inbound=inbound,
                                     doc_path=doc_relpath(plan.quote_id))
        write_holds_csv(plan)
    where = ", ".join(sp["name"] for sp in plan.spaces) or "no space fits"
    when = eng.nice_date(plan.date) if plan.date else "no date"
    summary = f"{plan.quote_id}: {where}, {plan.guests} {plan.layout}, {when} " \
              f"({plan.date_status}), total {eng.fmt_money(plan.total, plan.currency)}"
    return _conclude(work, intent=intent, confidence=confidence, draft=draft, reasons=reasons,
                     summary=summary, quote_id=plan.quote_id)


# --------------------------------------------------------------------------
# the entry point
# --------------------------------------------------------------------------
def process(settings: Settings, store: Store, inbound: intake.Inbound, *,
            knowledge: Knowledge | None = None, provider: str | None = None) -> Outcome:
    """Run one email through the whole pipeline. Idempotent: a handled email is `duplicate`.

    `LLMPendingInteractive` (a parked prompt) is not caught here: run.py reports it and exits 3.
    """
    proposal_store.ensure(store)
    work = Work(settings, store, inbound)
    if work.status != "new":
        return Outcome("duplicate", "already processed", item=work.item)
    try:
        return _run(work, knowledge, provider)
    except LLMSchemaError as exc:
        return _error_outcome(work, str(exc))


def _run(work: Work, knowledge: Knowledge | None, provider: str | None) -> Outcome:
    s, inbound = work.settings, work.inbound
    gate_min = float(s.agent_get("intake.gate_confidence", 0.8))
    if inbound.origin == "imap":
        reason = intake.prefilter(inbound, s, proposal_store.known_message_ids(work.store))
        if reason:
            return _skip(work, f"prefilter: {reason}", intent="ignore")
        owner = handoff.claim_owner(inbound.dedup_key)
        if owner and owner != handoff.SLUG:
            return _skip(work, f"claimed by {owner}")
        gate = run_gate(work, provider)
        intent = str(gate.get("intent", "other"))
        confidence = float(gate.get("confidence", 0) or 0)
        if not gate.get("is_mine") or intent not in intake.INTENTS or confidence < gate_min:
            return _skip(work, f"gate: not an events enquiry ({intent}, confidence "
                               f"{confidence:.2f}): " + "; ".join(gate.get("reasons") or []),
                         intent=intent)
        if not handoff.claim_email(inbound.dedup_key, handoff.SLUG, ""):
            return _skip(work, f"claimed by {handoff.claim_owner(inbound.dedup_key)}")
        intake.save_files(inbound, s)
        needs_person, route_reasons = bool(gate.get("needs_person")), list(gate.get("reasons") or [])
    else:
        route = inbound.route or {}
        intent = str(route.get("intent", ""))
        if intent not in intake.INTENTS:
            return _skip(work, f"intent '{intent}' is not an events intent", returned=True)
        confidence = float(route.get("confidence", 0) or 0)
        needs_person, route_reasons = bool(route.get("needs_person")), list(route.get("reasons") or [])
    ex = run_extract(work, provider)
    if ex.get("event_type") == "none" and intent not in intake.INTENTS[3:]:
        return _skip(work, "extract: not an event enquiry", intent=intent,
                     returned=inbound.origin == "handoff")
    if intent in intake.INTENTS[3:]:
        return _answer(work, ex, intent, confidence, needs_person, route_reasons, provider)
    k = knowledge or load_knowledge(s)
    return _proposal(work, ex, intent, confidence, needs_person, route_reasons, k, provider)
