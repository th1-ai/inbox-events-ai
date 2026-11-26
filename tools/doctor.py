#!/usr/bin/env python3
"""tools/doctor.py - is Inbox Events AI configured and reachable right now?

    make doctor
    python3 tools/doctor.py

Runs the generic core.doctor checks (python, deps, config, .env, hotel identity, mode, llm
provider, adapters, store, knowledge) plus the checks that matter to this agent: the config
rules, the intake mode, the handoff folder, every mailbox, the price list, the space calendar
and the prompt files. Exits 0 when nothing failed, 1 when a FAIL line needs fixing. A config
error is shown as a FAIL row, never as a traceback.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import ConfigError, Settings, load_settings  # noqa: E402
from core.doctor import FAIL, PASS, WARN, Check, print_table, run_checks  # noqa: E402
from tools import catalog, handoff  # noqa: E402
from tools.agent_config import mailboxes, problems  # noqa: E402

KNOWLEDGE = ("spaces.csv", "event-seasons.yaml", "event-menus.yaml", "event-extras.yaml",
             "event-terms.md", "site-visit-slots.yaml")


def check_rules(settings: Settings) -> Check:
    found = problems(settings)
    if found:
        return Check("agent config", FAIL, found[0], "Fix config/agent.yaml (or hotel.yaml).")
    return Check("agent config", PASS, "autonomy locked to draft, send_email needs approval")


def check_intake(settings: Settings) -> list[Check]:
    handoff.bind(settings)
    try:
        mode, reason = handoff.describe_intake(settings)
    except handoff.HandoffError as exc:
        return [Check("intake", FAIL, str(exc), "Set intake.mode to auto, handoff or imap.")]
    out = [Check("intake", PASS, f"{mode} ({reason})")]
    ready = handoff.folder_ready(settings)
    where = handoff.root_path(settings)
    if ready:
        out.append(Check("handoff folder", PASS, f"{where} (contract {handoff.CONTRACT})"))
    elif str(settings.agent_get("intake.mode", "auto")) == "handoff":
        out.append(Check("handoff folder", FAIL, f"{settings.agent_get('handoff.dir')} not found",
                         "Run inbox-router-ai setup, or set intake.mode: imap."))
    else:
        out.append(Check("handoff folder", WARN, "none (fine: the agent reads its own mail)",
                         "Only needed when you run inbox-router-ai."))
    return out


def check_mailboxes(settings: Settings) -> list[Check]:
    out = []
    for box in mailboxes(settings):
        if settings.systems.email.adapter != "imap":
            out.append(Check(f"mailbox {box['name']}", WARN,
                             f"{box['address']} (adapter {settings.systems.email.adapter}: sample mail)",
                             "Set systems.email.adapter: imap in config/hotel.yaml for real mail."))
            continue
        var = f"{box['env_prefix']}EMAIL_PASSWORD"
        if os.environ.get(var):
            out.append(Check(f"mailbox {box['name']}", PASS, f"{box['address']} ({var} set)"))
        else:
            out.append(Check(f"mailbox {box['name']}", FAIL, f"{box['address']}: {var} is empty",
                             f"Put the mailbox app password in .env as {var}."))
    return out


def check_price_list(settings: Settings) -> list[Check]:
    out = []
    for name in KNOWLEDGE:
        status = catalog.knowledge_status(name)
        if status == "real":
            out.append(Check(f"knowledge/{name}", PASS, "your file"))
        elif status == "example":
            out.append(Check(f"knowledge/{name}", WARN, "using the shipped example numbers",
                             f"Copy knowledge/{name.rsplit('.', 1)[0]}.example.{name.rsplit('.', 1)[1]} "
                             f"to knowledge/{name} and edit it."))
        else:
            out.append(Check(f"knowledge/{name}", FAIL, "missing",
                             "Restore the .example file from git."))
    try:
        spaces = catalog.load_spaces()
        catalog.load_menus(), catalog.load_extras(), catalog.load_terms(), catalog.load_seasons()
        out.append(Check("price list", PASS, f"{len(spaces)} spaces, files readable"))
    except catalog.CatalogError as exc:
        out.append(Check("price list", FAIL, str(exc)[:200], "Fix the file named in the message."))
    return out


def check_calendar(settings: Settings) -> Check:
    path = catalog.calendar_path()
    try:
        load = catalog.load_calendar(settings)
    except (OSError, catalog.CatalogError) as exc:
        return Check("space calendar", FAIL, f"{path.name}: {exc}", "Check the CSV columns.")
    if load.source == "real":
        return Check("space calendar", PASS, f"data/imports/space_calendar.csv, "
                                              f"{len(load.entries or {})} rows")
    if load.source == "sample":
        return Check("space calendar", WARN, "the shipped sample calendar",
                     "Export your calendar to data/imports/space_calendar.csv.")
    return Check("space calendar", WARN, "data/imports/space_calendar.csv not found: "
                 "no date will be called free",
                 "Export your calendar there (columns in knowledge/README.md).")


def check_prompts(settings: Settings) -> Check:
    names = ["prompts/gate.md", "prompts/extract.md", "prompts/reply.md", "prompts/schemas/gate.json",
             "prompts/schemas/extract.json", "prompts/schemas/reply.json"]
    missing = [n for n in names if not (REPO_ROOT / n).is_file()]
    if missing:
        return Check("prompts", FAIL, f"missing {', '.join(missing)}", "Restore them from git.")
    return Check("prompts", PASS, "gate, extract and reply prompts + schemas present")


def main() -> int:
    title = "Inbox Events AI - doctor"
    try:
        settings = load_settings()
    except ConfigError as exc:
        checks = run_checks(None) + [Check("config", FAIL, str(exc),
                                           "Fix config/hotel.yaml or config/agent.yaml.")]
        return print_table(checks, title=title)
    extras = [check_rules, check_intake, check_mailboxes, check_price_list, check_calendar,
              check_prompts]
    return print_table(run_checks(settings, extra=extras), title=title)


if __name__ == "__main__":
    raise SystemExit(main())
