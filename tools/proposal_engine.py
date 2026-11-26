"""tools/proposal_engine.py - the deterministic part of a proposal. No I/O, no model.

Space fit, date check, nearest free dates, season band, price lines, the quote
invariant, site-visit slots and the proposal document. Everything here is a pure
function over plain data so it can be tested line by line. Loading the data from
knowledge/ and data/imports/ happens in tools/catalog.py.

Every number a guest sees comes from here, with an `explain` text per line.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

LAYOUTS = ("theater", "classroom", "banquet", "cocktail", "boardroom", "ushape")
EVENT_TYPES = ("wedding", "meeting", "conference", "private")
#: Same weekday, nearest first. Kept from the wedding agent.
ALT_DATE_STEPS = (-7, 7, -14, 14, -21, 21)
CURRENCY_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£"}


class QuoteInvariantError(AssertionError):
    """The total is not the sum of the lines. Never shown to a guest."""


# --------------------------------------------------------------------------
# data classes
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Space:
    space_id: str
    name: str
    caps: dict
    hire_low: float
    hire_high: float
    uplift_wedding_saturday: float = 0.0

    def capacity(self, layout: str) -> int:
        return int(self.caps.get(layout, 0) or 0)

    def hire(self, band: str) -> float:
        return self.hire_high if band == "high" else self.hire_low


@dataclass(frozen=True)
class CalEntry:
    status: str            # booked | held | free
    label: str = ""
    hold_until: str = ""   # YYYY-MM-DD, optional


@dataclass(frozen=True)
class Menu:
    menu_id: str
    kind: str
    name: str
    price_low: float
    price_high: float
    min_guests: int = 0
    per_day: bool = False
    default_for: tuple = ()
    notes: str = ""

    def price(self, band: str) -> float:
        return self.price_high if band == "high" else self.price_low


@dataclass(frozen=True)
class Extra:
    extra_id: str
    name: str
    pricing: str           # flat | per_day | per_person
    price: float
    keywords: tuple = ()


@dataclass
class Terms:
    minimum_spend: dict = field(default_factory=dict)
    deposit_percent: float = 0.0
    hold_days: int = 7
    text: str = ""


@dataclass
class Line:
    kind: str              # venue | uplift | menu | extra | min_spend | tax
    label: str
    qty: float
    unit_price: float
    amount: float
    explain: str = ""


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def _d(value: Any) -> Decimal:
    return Decimal(str(value))


def money_round(value: Any) -> float:
    """Round half up to cents, so 0.125 is 0.13 on every machine."""
    return float(_d(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def fmt_money(amount: float, currency: str) -> str:
    """`$1,250.00` for USD, EUR and GBP; `NOK 1,250.00` for any other code."""
    text = f"{abs(amount):,.2f}"
    sign = "-" if amount < 0 else ""
    symbol = CURRENCY_SYMBOLS.get(currency.upper())
    return f"{sign}{symbol}{text}" if symbol else f"{sign}{currency.upper()} {text}"


def parse_day(value: str) -> dt.date:
    return dt.date.fromisoformat(str(value)[:10])


def nice_date(day: dt.date | str) -> str:
    d = parse_day(day) if isinstance(day, str) else day
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B %Y')}"


def event_days(start: str, days: int) -> list[dt.date]:
    first = parse_day(start)
    return [first + dt.timedelta(days=i) for i in range(max(1, int(days or 1)))]


# --------------------------------------------------------------------------
# step 3: space fit
# --------------------------------------------------------------------------
def default_layout(event_type: str, guests: int, cfg: dict | None = None) -> str:
    """Banquet for weddings and private events; theater above the threshold, else boardroom."""
    cfg = cfg or {}
    if event_type in cfg and cfg[event_type] in LAYOUTS:
        return cfg[event_type]
    if event_type in ("wedding", "private"):
        return "banquet"
    return "theater" if guests > int(cfg.get("large_threshold", 30)) else "boardroom"


def fitting_spaces(spaces: list[Space], layout: str, guests: int) -> list[Space]:
    """Spaces whose capacity for `layout` holds `guests`, tightest fit first."""
    fits = [s for s in spaces if s.capacity(layout) >= max(guests, 1)]
    return sorted(fits, key=lambda s: (s.capacity(layout), s.hire_low, s.space_id))


def _match_space(spaces: list[Space], text: str) -> Space | None:
    needle = re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()
    if not needle:
        return None
    for s in spaces:
        if needle in (s.space_id.lower(), re.sub(r"[^a-z0-9]+", " ", s.name.lower()).strip()):
            return s
    for s in spaces:
        name = re.sub(r"[^a-z0-9]+", " ", s.name.lower())
        if needle in name or s.space_id.lower() in needle:
            return s
    return None


def choose_spaces(spaces: list[Space], layout: str, guests: int, wanted: list[str] | None = None,
                  count: int = 1) -> tuple[list[Space], list[Space], list[str]]:
    """Return (chosen, other_options, notes).

    Named spaces that fit are used first. The rest is filled from the tightest fit.
    A named space that does not fit is left out and explained in `notes`.
    """
    notes: list[str] = []
    fits = fitting_spaces(spaces, layout, guests)
    chosen: list[Space] = []
    for name in wanted or []:
        space = _match_space(spaces, name)
        if space is None:
            notes.append(f"'{name}' is not one of our spaces")
        elif space in fits:
            if space not in chosen:
                chosen.append(space)
        else:
            notes.append(f"{space.name} holds {space.capacity(layout)} in {layout} layout, "
                         f"not {guests}")
    for space in fits:
        if len(chosen) >= max(int(count or 1), 1):
            break
        if space not in chosen:
            chosen.append(space)
    others = [s for s in fits if s not in chosen]
    return chosen, others, notes


# --------------------------------------------------------------------------
# step 4: date check and nearest free dates
# --------------------------------------------------------------------------
def space_status(calendar: dict, space_id: str, day: dt.date, today: dt.date) -> str:
    """booked | held | free. A lapsed hold is free. A missing row is free."""
    entry = calendar.get((day.isoformat(), space_id))
    if entry is None or entry.status == "free":
        return "free"
    if entry.status == "held" and entry.hold_until:
        try:
            if parse_day(entry.hold_until) < today:
                return "free"
        except ValueError:
            pass
    return entry.status if entry.status in ("booked", "held") else "booked"


def blocked_entries(chosen: list[Space], days: list[dt.date], calendar: dict,
                    today: dt.date) -> list[dict]:
    out = []
    for day in days:
        for space in chosen:
            status = space_status(calendar, space.space_id, day, today)
            if status != "free":
                out.append({"date": day.isoformat(), "space_id": space.space_id,
                            "space": space.name, "status": status})
    return out


def alternate_dates(start: str, ndays: int, chosen: list[Space], calendar: dict,
                    today: dt.date, count: int = 2) -> list[str]:
    """First `count` future start dates (same weekday) where every space is free on every day.

    Probed in ALT_DATE_STEPS order, returned sorted ascending.
    """
    first = parse_day(start)
    found: list[dt.date] = []
    for step in ALT_DATE_STEPS:
        cand = first + dt.timedelta(days=step)
        if cand <= today:
            continue
        if not blocked_entries(chosen, event_days(cand.isoformat(), ndays), calendar, today):
            found.append(cand)
        if len(found) == count:
            break
    return [d.isoformat() for d in sorted(found)]


def month_candidates(month: str, weekday: str, today: dt.date) -> list[dt.date]:
    """Future dates in `month` (YYYY-MM) that fall on `weekday`. All days if no weekday."""
    try:
        year, mon = (int(x) for x in month[:7].split("-"))
    except ValueError:
        return []
    names = [d.lower() for d in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                                 "Saturday", "Sunday")]
    wanted = names.index(weekday.lower()) if weekday and weekday.lower() in names else None
    out = []
    day = dt.date(year, mon, 1)
    while day.month == mon:
        if day > today and (wanted is None or day.weekday() == wanted):
            out.append(day)
        day += dt.timedelta(days=1)
    return out


def date_status(chosen: list[Space], start: str, ndays: int, calendar: dict | None,
                today: dt.date) -> tuple[str, list[dict], list[str]]:
    """(status, blocked, alternates). status: free | blocked | unverified | no_date."""
    if not start:
        return "no_date", [], []
    if calendar is None:
        return "unverified", [], []
    blocked = blocked_entries(chosen, event_days(start, ndays), calendar, today)
    if not blocked:
        return "free", [], []
    return "blocked", blocked, alternate_dates(start, ndays, chosen, calendar, today)


# --------------------------------------------------------------------------
# step 5: season band
# --------------------------------------------------------------------------
def season_band(day: str | dt.date | None, seasons: dict, default: str = "high") -> str:
    """`low` or `high` for the month of `day`. `seasons` has months.low, months.high, default_band."""
    fallback = str(seasons.get("default_band") or default)
    if not day:
        return default if default in ("low", "high") else fallback
    month = (parse_day(day) if isinstance(day, str) else day).month
    months = seasons.get("months") or {}
    for band in ("low", "high"):
        if month in [int(m) for m in months.get(band) or []]:
            return band
    return fallback if fallback in ("low", "high") else "high"


# --------------------------------------------------------------------------
# step 6: menus, extras and price lines
# --------------------------------------------------------------------------
_YES = {"yes", "y", "true", "please", "include", "included", "wanted", "default"}


def select_menus(menus: list[Menu], requested: dict | None, event_type: str
                 ) -> tuple[list[Menu], list[str]]:
    """Menus the guest named, plus the defaults for the event type. Returns (menus, unmatched)."""
    chosen: list[Menu] = []
    unmatched: list[str] = []
    for kind, value in (requested or {}).items():
        text = str(value or "").strip().lower()
        if not text:
            continue
        pool = [m for m in menus if m.kind == kind]
        pick = next((m for m in pool if text in (m.menu_id.lower(), m.name.lower())), None)
        pick = pick or next((m for m in pool if text in m.name.lower()
                             or m.menu_id.lower() in text), None)
        if pick is None and text in _YES | {kind}:
            pick = pool[0] if pool else None
        if pick is None:
            unmatched.append(f"{kind}: {value}")
        elif pick not in chosen:
            chosen.append(pick)
    covered = {m.kind for m in chosen}
    for menu in menus:
        if menu.kind not in covered and event_type in menu.default_for:
            chosen.append(menu)
            covered.add(menu.kind)
    return chosen, unmatched


def select_extras(extras: list[Extra], requested: list[str] | None
                  ) -> tuple[list[Extra], list[str]]:
    """Match each requested extra to the price list. Returns (matched, unpriced)."""
    matched: list[Extra] = []
    unpriced: list[str] = []
    for raw in requested or []:
        text = str(raw).strip().lower()
        if not text:
            continue
        hit = next((e for e in extras if text in (e.extra_id.lower(), e.name.lower())), None)
        if hit is None:
            for e in extras:
                if any(re.search(rf"(?<![a-z]){re.escape(k.lower())}(?![a-z])", text)
                       for k in e.keywords):
                    hit = e
                    break
        if hit is None:
            unpriced.append(str(raw))
        elif hit not in matched:
            matched.append(hit)
    return matched, unpriced


def build_lines(*, event_type: str, guests: int, days: list[dt.date] | int, chosen: list[Space],
                band: str, menus: list[Menu], extras: list[Extra], terms: Terms,
                tax_rate: float = 0.0, currency: str = "USD") -> list[Line]:
    """Every price line, in order: venue, uplift, menus, extras, minimum spend, tax."""
    day_list = days if isinstance(days, list) else []
    ndays = len(day_list) if day_list else int(days or 1)
    lines: list[Line] = []
    for space in chosen:
        unit = space.hire(band)
        lines.append(Line("venue", f"Hire: {space.name}", ndays, unit, money_round(unit * ndays),
                          f"{band} season hire {fmt_money(unit, currency)} per day x {ndays} day(s)"))
    if event_type == "wedding":
        for space in chosen:
            if not space.uplift_wedding_saturday:
                continue
            saturdays = sum(1 for d in day_list if d.weekday() == 5)
            if saturdays:
                unit = space.uplift_wedding_saturday
                lines.append(Line("uplift", f"Saturday wedding uplift: {space.name}", saturdays, unit,
                                  money_round(unit * saturdays),
                                  f"wedding on {saturdays} Saturday(s), uplift "
                                  f"{fmt_money(unit, currency)} each"))
    for menu in menus:
        billed = max(guests, menu.min_guests)
        qty = billed * (ndays if menu.per_day else 1)
        unit = menu.price(band)
        why = f"{band} season {fmt_money(unit, currency)} per person x {billed} guests"
        if menu.per_day:
            why += f" x {ndays} day(s)"
        if guests < menu.min_guests:
            why += f" (minimum {menu.min_guests} guests)"
        lines.append(Line("menu", menu.name, qty, unit, money_round(unit * qty), why))
    for extra in extras:
        qty = {"flat": 1, "per_day": ndays, "per_person": guests}.get(extra.pricing, 1)
        why = {"flat": "once per event", "per_day": f"per day x {ndays} day(s)",
               "per_person": f"per person x {guests}"}.get(extra.pricing, "once per event")
        lines.append(Line("extra", extra.name, qty, extra.price, money_round(extra.price * qty),
                          f"{fmt_money(extra.price, currency)} {why}"))
    subtotal = sum(_d(l.amount) for l in lines)
    minimum = float((terms.minimum_spend or {}).get(event_type, 0) or 0)
    if minimum and subtotal < _d(minimum):
        gap = money_round(_d(minimum) - subtotal)
        lines.append(Line("min_spend", "Minimum spend top-up", 1, gap, gap,
                          f"minimum spend for a {event_type} is {fmt_money(minimum, currency)}; "
                          f"the lines above come to {fmt_money(float(subtotal), currency)}"))
        subtotal = _d(minimum)
    if tax_rate:
        tax = money_round(subtotal * _d(tax_rate))
        lines.append(Line("tax", f"Tax ({float(tax_rate) * 100:g} percent)", 1, tax, tax,
                          f"{float(tax_rate) * 100:g} percent of {fmt_money(float(subtotal), currency)}"))
    return lines


def total_of(lines: list[Line]) -> float:
    return money_round(sum(_d(l.amount) for l in lines))


def assert_invariant(lines: list[Line], total: float) -> None:
    """The quote invariant: total equals the sum of the lines, and each line is qty x unit."""
    if money_round(sum(_d(l.amount) for l in lines)) != money_round(total):
        raise QuoteInvariantError(f"total {total} is not the sum of the lines")
    for l in lines:
        if l.kind not in ("min_spend", "tax") and money_round(_d(l.qty) * _d(l.unit_price)) \
                != money_round(l.amount):
            raise QuoteInvariantError(f"line '{l.label}': {l.qty} x {l.unit_price} != {l.amount}")


# --------------------------------------------------------------------------
# step 7: site visit slots
# --------------------------------------------------------------------------
def site_visit_slots(rules: dict | None, today: dt.date, count: int = 3,
                     min_days_ahead: int = 2, horizon_days: int = 60) -> list[str]:
    """The next `count` free slots, at least `min_days_ahead` after today, as `YYYY-MM-DD HH:MM`."""
    rules = rules or {}
    booked = {str(b)[:16] for b in rules.get("booked") or []}
    names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    by_day: dict[int, list[str]] = {}
    for entry in rules.get("slots") or []:
        wd = str(entry.get("weekday", "")).lower()
        if wd in names:
            by_day.setdefault(names.index(wd), []).extend(str(t) for t in entry.get("times") or [])
    out: list[str] = []
    day = today + dt.timedelta(days=int(min_days_ahead))
    for _ in range(horizon_days):
        for t in sorted(by_day.get(day.weekday(), [])):
            slot = f"{day.isoformat()} {t}"
            if slot not in booked:
                out.append(slot)
                if len(out) == count:
                    return out
        day += dt.timedelta(days=1)
    return out


# --------------------------------------------------------------------------
# the plan (one serialisable object) and the amount check
# --------------------------------------------------------------------------
@dataclass
class Plan:
    quote_id: str = ""
    event_type: str = ""
    date: str = ""
    days: int = 1
    guests: int = 0
    layout: str = ""
    spaces: list = field(default_factory=list)       # [{space_id, name, capacity, headroom}]
    other_spaces: list = field(default_factory=list)  # [{space_id, name, capacity}]
    space_notes: list = field(default_factory=list)
    date_status: str = "no_date"          # free | blocked | unverified | no_date | no_space
    blocked: list = field(default_factory=list)
    alt_dates: list = field(default_factory=list)
    alt_note: str = ""
    season_band: str = "high"
    lines: list = field(default_factory=list)         # list of Line dicts
    total: float = 0.0
    currency: str = "USD"
    unpriced_extras: list = field(default_factory=list)
    unmatched_menus: list = field(default_factory=list)
    menu_notes: list = field(default_factory=list)    # [{name, notes}]
    site_visits: list = field(default_factory=list)
    holds: list = field(default_factory=list)         # [{space_id, space, date, days, hold_until}]
    terms_text: str = ""
    deposit_percent: float = 0.0
    minimum_spend: float = 0.0
    valid_until: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Plan":
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def line_objects(self) -> list[Line]:
        return [Line(**l) for l in self.lines]


_AMOUNT = re.compile(r"(?:[$€£]\s?|\b[A-Z]{3}\s)(\d[\d,]*(?:\.\d{1,2})?)")


def amounts_in_text(text: str) -> list[float]:
    """Money amounts in a text: a currency symbol or a 3-letter code, then a number."""
    out = []
    for raw in _AMOUNT.findall(text or ""):
        try:
            out.append(float(raw.replace(",", "")))
        except ValueError:
            continue
    return out


def allowed_amounts(plan: Plan) -> set[float]:
    """Every amount the proposal itself shows: lines, unit prices, total, deposit."""
    allowed: set[float] = {money_round(plan.total)}
    for l in plan.lines:
        allowed.add(money_round(l["amount"]))
        allowed.add(money_round(l["unit_price"]))
    if plan.deposit_percent:
        allowed.add(money_round(_d(plan.total) * _d(plan.deposit_percent) / Decimal(100)))
    if plan.minimum_spend:
        allowed.add(money_round(plan.minimum_spend))
    return allowed


def check_amounts(body: str, plan: Plan, extra_allowed: set[float] | None = None) -> list[float]:
    """Amounts in the email body that are not in the proposal. Empty list means all good."""
    allowed = allowed_amounts(plan) | {money_round(x) for x in (extra_allowed or set())}
    return [a for a in amounts_in_text(body) if money_round(a) not in allowed]


# --------------------------------------------------------------------------
# step 8: the proposal document
# --------------------------------------------------------------------------
def render_proposal(plan: Plan, *, hotel_name: str, guest_name: str = "",
                    today: dt.date | None = None, extras_text: str = "") -> str:
    """The proposal as markdown. Bad news first: a taken date comes before everything else."""
    cur = plan.currency
    out: list[str] = [f"# Proposal {plan.quote_id}", "",
                      f"{hotel_name}" + (f" for {guest_name}" if guest_name else "")
                      + (f", prepared {today.isoformat()}" if today else ""), ""]
    out += ["## Your date", ""]
    names = " and ".join(s["name"] for s in plan.spaces) or "the space you asked for"
    if plan.date_status == "blocked":
        what = "; ".join(f"{b['space']} is {b['status']} on {nice_date(b['date'])}"
                         for b in plan.blocked)
        out += [f"**Your date is taken.** {what}.", ""]
        if plan.alt_dates:
            out += ["Free on the same weekday, for the same spaces:", ""]
            out += [f"- {nice_date(d)}" for d in plan.alt_dates]
            if plan.alt_note:
                out += ["", plan.alt_note]
        else:
            out += ["We found no free date within three weeks either side. Our events team will "
                    "suggest others."]
        out += ["", "The prices below are for the date you asked for."]
    elif plan.date_status == "free":
        out += [f"{nice_date(plan.date)}: {names} {'is' if len(plan.spaces) == 1 else 'are'} free "
                f"for {plan.days} day(s). This is not a hold. Our events team confirms a date in writing."]
    elif plan.date_status == "unverified":
        out += [f"You asked for {nice_date(plan.date)}. Our events team will confirm that the "
                "space is free before anything is agreed."]
    elif plan.date_status == "no_space":
        out += ["Our events team will check the date once we know which space suits your event."]
    else:
        out += ["We do not have a date yet. Tell us your preferred dates and we will check them."]
    out += ["", "## Spaces and layout", ""]
    if plan.spaces:
        out += ["| Space | Layout | Capacity | Your guests | Headroom |", "|---|---|---|---|---|"]
        for s in plan.spaces:
            out.append(f"| {s['name']} | {plan.layout} | {s['capacity']} | {plan.guests} | "
                       f"{s['headroom']} |")
        if plan.other_spaces:
            out += ["", "Also large enough: " + ", ".join(
                f"{s['name']} ({s['capacity']})" for s in plan.other_spaces) + "."]
    else:
        out += [f"No single space holds {plan.guests} guests in {plan.layout or 'the asked'} layout."]
    for note in plan.space_notes:
        out.append(f"- Note: {note}")
    out += ["", "## Menus", ""]
    menu_lines = [l for l in plan.lines if l["kind"] == "menu"]
    out += [f"- {l['label']}: {fmt_money(l['unit_price'], cur)} per person" for l in menu_lines] \
        or ["- No menu chosen yet."]
    for m in plan.menu_notes:
        if m.get("notes"):
            out.append(f"  - {m['name']}: {m['notes']}")
    extra_lines = [l for l in plan.lines if l["kind"] == "extra"]
    out += ["", "## Extras", ""]
    out += [f"- {l['label']}" for l in extra_lines] or ["- None chosen."]
    for name in plan.unpriced_extras:
        out.append(f"- {name}: to be quoted by our events team (not on our price list)")
    out += ["", f"## Price ({plan.season_band} season)", "",
            "| Item | Qty | Unit | Amount |", "|---|---|---|---|"]
    for l in plan.lines:
        qty = f"{l['qty']:g}"
        out.append(f"| {l['label']} | {qty} | {fmt_money(l['unit_price'], cur)} | "
                   f"{fmt_money(l['amount'], cur)} |")
    out += [f"| **Total** | | | **{fmt_money(plan.total, cur)}** |", ""]
    out += ["## Terms", ""]
    if plan.deposit_percent:
        out.append(f"- Deposit: {plan.deposit_percent:g} percent, "
                   f"{fmt_money(money_round(_d(plan.total) * _d(plan.deposit_percent) / 100), cur)}, "
                   "confirms the date.")
    if plan.minimum_spend:
        out.append(f"- Minimum spend: {fmt_money(plan.minimum_spend, cur)}.")
    if plan.terms_text:
        out += ["", plan.terms_text.strip()]
    if plan.valid_until:
        out += ["", f"This proposal is valid until {nice_date(plan.valid_until)}."]
    if plan.site_visits:
        out += ["", "## Visit us", "", "We can show you the spaces at:", ""]
        out += [f"- {nice_date(s[:10])} at {s[11:]}" for s in plan.site_visits]
    if extras_text:
        out += ["", extras_text]
    return "\n".join(out).rstrip() + "\n"
