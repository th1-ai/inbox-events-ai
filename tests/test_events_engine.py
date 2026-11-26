"""Rules of the proposal engine (tools/proposal_engine.py): pure functions, no I/O."""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from tools import proposal_engine as eng  # noqa: E402
from tools.proposal_engine import CalEntry, Menu, Space, Terms  # noqa: E402

TODAY = dt.date(2027, 1, 11)
BALLROOM = Space("ballroom", "Marlow Ballroom",
                 {"theater": 260, "classroom": 140, "banquet": 160, "cocktail": 220,
                  "boardroom": 40, "ushape": 60}, 3000, 4500, 1500)
LIBRARY = Space("library", "The Library Room",
                {"theater": 30, "classroom": 20, "banquet": 24, "cocktail": 40,
                 "boardroom": 14, "ushape": 16}, 400, 600, 0)
SPACES = [BALLROOM, LIBRARY]
DINNER = Menu("dinner", "dinner", "Plated dinner", 85, 105, 30, False, ("wedding",))
SATURDAY = dt.date(2027, 6, 12)


def test_capacity_follows_the_layout_and_the_default_layout_rules():
    assert BALLROOM.capacity("banquet") == 160 and BALLROOM.capacity("classroom") == 140
    assert eng.default_layout("wedding", 80) == "banquet"
    assert eng.default_layout("meeting", 31) == "theater"
    assert eng.default_layout("meeting", 30) == "boardroom"
    assert [s.space_id for s in eng.fitting_spaces(SPACES, "classroom", 18)] == ["library", "ballroom"]
    assert eng.fitting_spaces(SPACES, "banquet", 200) == []


def test_named_space_that_is_too_small_is_explained_and_replaced():
    chosen, others, notes = eng.choose_spaces(SPACES, "banquet", 100, ["The Library Room"], 1)
    assert [s.space_id for s in chosen] == ["ballroom"]
    assert any("holds 24" in n for n in notes)
    assert others == []


def test_lapsed_hold_counts_as_free_and_an_active_hold_blocks():
    cal = {("2027-06-05", "ballroom"): CalEntry("held", "x", "2027-01-05"),
           ("2027-06-19", "ballroom"): CalEntry("held", "y", "2027-06-01"),
           ("2027-06-12", "ballroom"): CalEntry("booked", "z")}
    assert eng.space_status(cal, "ballroom", dt.date(2027, 6, 5), TODAY) == "free"
    assert eng.space_status(cal, "ballroom", dt.date(2027, 6, 19), TODAY) == "held"
    assert eng.space_status(cal, "ballroom", SATURDAY, TODAY) == "booked"
    assert eng.space_status(cal, "ballroom", dt.date(2027, 6, 26), TODAY) == "free"  # no row


def test_alternate_dates_are_nearest_first_future_only_and_all_spaces_free():
    cal = {("2027-06-12", "ballroom"): CalEntry("booked"),
           ("2027-06-19", "ballroom"): CalEntry("held", "", "2027-06-01"),
           ("2027-05-29", "library"): CalEntry("booked")}        # second space blocks 29 May
    alts = eng.alternate_dates("2027-06-12", 1, [BALLROOM, LIBRARY], cal, TODAY)
    assert alts == ["2027-06-05", "2027-06-26"]                  # sorted, 19 Jun held, 29 May blocked
    assert all(dt.date.fromisoformat(a).weekday() == 5 for a in alts)
    past = eng.alternate_dates("2027-01-16", 1, [BALLROOM], {}, TODAY)
    assert past == ["2027-01-23", "2027-01-30"]                  # 9 Jan is not in the future


def test_blocked_date_gives_status_blocked_and_unverified_without_a_calendar():
    cal = {("2027-06-12", "ballroom"): CalEntry("booked", "Private wedding")}
    status, blocked, alts = eng.date_status([BALLROOM], "2027-06-12", 1, cal, TODAY)
    assert status == "blocked" and blocked[0]["space"] == "Marlow Ballroom" and len(alts) == 2
    assert eng.date_status([BALLROOM], "2027-06-12", 1, None, TODAY)[0] == "unverified"
    assert eng.date_status([BALLROOM], "", 1, cal, TODAY)[0] == "no_date"


def test_uplift_only_on_wedding_saturdays_in_spaces_that_carry_it():
    terms = Terms()
    days = [SATURDAY]
    wed = eng.build_lines(event_type="wedding", guests=100, days=days, chosen=[BALLROOM, LIBRARY],
                          band="high", menus=[], extras=[], terms=terms)
    assert [l.kind for l in wed] == ["venue", "venue", "uplift"]
    assert wed[2].amount == 1500 and "Ballroom" in wed[2].label
    meeting = eng.build_lines(event_type="meeting", guests=20, days=days, chosen=[BALLROOM],
                              band="high", menus=[], extras=[], terms=terms)
    assert all(l.kind != "uplift" for l in meeting)
    weekday = eng.build_lines(event_type="wedding", guests=100, days=[dt.date(2027, 6, 11)],
                              chosen=[BALLROOM], band="high", menus=[], extras=[], terms=terms)
    assert all(l.kind != "uplift" for l in weekday)


def test_total_is_the_sum_of_the_lines_and_a_wrong_total_is_refused():
    lines = eng.build_lines(event_type="wedding", guests=120, days=[SATURDAY], chosen=[BALLROOM],
                            band="high", menus=[DINNER], extras=[], terms=Terms(), tax_rate=0.08)
    total = eng.total_of(lines)
    assert total == round(sum(l.amount for l in lines), 2)
    assert lines[-1].kind == "tax" and lines[-1].amount == round((4500 + 1500 + 105 * 120) * 0.08, 2)
    eng.assert_invariant(lines, total)
    with pytest.raises(eng.QuoteInvariantError):
        eng.assert_invariant(lines, total + 0.01)


def test_minimum_spend_adds_a_top_up_line_and_menu_minimum_guests_apply():
    terms = Terms(minimum_spend={"wedding": 20000})
    lines = eng.build_lines(event_type="wedding", guests=10, days=[dt.date(2027, 6, 11)],
                            chosen=[LIBRARY], band="high", menus=[DINNER], extras=[], terms=terms)
    menu = next(l for l in lines if l.kind == "menu")
    assert menu.qty == 30 and "minimum 30 guests" in menu.explain      # billed for the minimum
    top = lines[-1]
    assert top.kind == "min_spend" and eng.total_of(lines) == 20000
    assert top.amount == round(20000 - (600 + 105 * 30), 2)


def test_menus_extras_and_defaults_are_selected_from_the_price_list():
    menus = [DINNER, Menu("dd", "day_delegate", "Day delegate", 62, 74, 8, True, ("meeting",))]
    extras = [eng.Extra("av", "AV package", "per_day", 450, ("projector", "screen")),
              eng.Extra("fl", "Flowers", "flat", 900, ("flowers",))]
    chosen, unmatched = eng.select_menus(menus, {"dinner": "", "ceremony": "canapes"}, "wedding")
    assert [m.menu_id for m in chosen] == ["dinner"] and unmatched == ["ceremony: canapes"]
    assert [m.menu_id for m in eng.select_menus(menus, {}, "meeting")[0]] == ["dd"]
    got, unpriced = eng.select_extras(extras, ["a projector", "Flowers", "fireworks"])
    assert [e.extra_id for e in got] == ["av", "fl"] and unpriced == ["fireworks"]


def test_money_is_formatted_in_the_hotel_currency():
    assert eng.fmt_money(30920, "USD") == "$30,920.00"
    assert eng.fmt_money(1250.5, "GBP") == "£1,250.50"
    assert eng.fmt_money(1250.5, "NOK") == "NOK 1,250.50"
    plan = eng.Plan(quote_id="Q-EVT-20270111-0001", event_type="meeting", date="2027-03-16", days=1,
                    guests=10, layout="boardroom", currency="NOK", total=2200.0,
                    lines=[{"kind": "venue", "label": "Hire: Room", "qty": 1, "unit_price": 2200.0,
                            "amount": 2200.0, "explain": ""}], spaces=[
                        {"space_id": "r", "name": "Room", "capacity": 14, "headroom": 4}],
                    date_status="free")
    doc = eng.render_proposal(plan, hotel_name="Fjord Hotel", guest_name="Kari")
    assert "NOK 2,200.00" in doc and "$" not in doc


def test_amount_check_finds_numbers_that_are_not_in_the_proposal():
    plan = eng.Plan(total=6332.0, currency="USD", deposit_percent=30,
                    lines=[{"kind": "venue", "label": "x", "qty": 2, "unit_price": 400.0,
                            "amount": 800.0, "explain": ""}])
    assert eng.check_amounts("The total is $6,332.00 and the deposit $1,899.60.", plan) == []
    assert eng.check_amounts("We can do it for $5,000 instead.", plan) == [5000.0]
    assert eng.check_amounts("Doors open at 18:00 for 120 guests.", plan) == []


def test_site_visit_slots_start_two_days_out_and_skip_booked_ones():
    rules = {"slots": [{"weekday": "tuesday", "times": ["10:00", "14:00"]},
                       {"weekday": "thursday", "times": ["11:00"]}],
             "booked": ["2027-01-14 11:00"]}
    got = eng.site_visit_slots(rules, TODAY, 3, 2)
    assert got == ["2027-01-19 10:00", "2027-01-19 14:00", "2027-01-21 11:00"]
    assert all(dt.date.fromisoformat(g[:10]) >= TODAY + dt.timedelta(days=2) for g in got)


def test_season_band_by_month_and_default():
    seasons = {"default_band": "high", "months": {"low": [1, 2, 3], "high": [6]}}
    assert eng.season_band("2027-03-16", seasons) == "low"
    assert eng.season_band("2027-06-12", seasons) == "high"
    assert eng.season_band("2027-09-01", {"months": {"low": [1]}}, "low") == "low"  # month in neither list
    assert eng.season_band(None, seasons, "low") == "low"
