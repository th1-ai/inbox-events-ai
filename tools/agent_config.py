"""tools/agent_config.py - check config/agent.yaml before any tool does real work.

Guest-facing sends are locked to `draft` in the Inbox Engine pack (contract 12.9). A hotel
that sets `send` gets one readable line, not a surprise. Every tool loads its settings with
`load_checked()` so the rule holds on every path.
"""

from __future__ import annotations

from core.config import ConfigError, Settings, load_settings


def mailboxes(settings: Settings) -> list[dict]:
    """The mailboxes this agent reads: `{name, address, env_prefix}`."""
    raw = settings.agent_get("mailboxes", []) or []
    out = []
    for i, box in enumerate(raw):
        if not isinstance(box, dict):
            continue
        out.append({"name": str(box.get("name") or f"mailbox{i + 1}"),
                    "address": str(box.get("address") or "").strip(),
                    "env_prefix": str(box.get("env_prefix") or "")})
    return out


def own_addresses(settings: Settings) -> set[str]:
    """Every address that is the hotel's own: mailboxes, the hotel email, the mail adapter address."""
    found = {m["address"].lower() for m in mailboxes(settings) if m["address"]}
    for value in (settings.hotel.email, settings.systems.email.get("mailbox", "")):
        if value:
            found.add(str(value).lower())
    return found


def problems(settings: Settings) -> list[str]:
    """Every config problem, each as one readable line with the fix."""
    out: list[str] = []
    autonomy = settings.agent_get("autonomy", {}) or {}
    for action, value in autonomy.items():
        if str(value).lower() != "draft":
            out.append(f"autonomy.{action} is '{value}': in this pack every email to a guest is "
                       "locked to draft. Set it to draft in config/agent.yaml.")
    if "send_email" not in settings.review.require_approval_for:
        out.append("review.require_approval_for does not list send_email: nothing may reach a "
                   "guest without a person's OK. Add send_email back in config/hotel.yaml.")
    if str(settings.agent_get("intake.mode", "auto")) not in ("auto", "handoff", "imap"):
        out.append("intake.mode must be auto, handoff or imap (config/agent.yaml).")
    try:
        gate = float(settings.agent_get("intake.gate_confidence", 0.8))
        if not 0 <= gate <= 1:
            raise ValueError
    except (TypeError, ValueError):
        out.append("intake.gate_confidence must be a number from 0 to 1 (config/agent.yaml).")
    if not mailboxes(settings):
        out.append("mailboxes: lists no mailbox. Add one with name, address and env_prefix "
                   "(config/agent.yaml).")
    for box in mailboxes(settings):
        if "@" not in box["address"]:
            out.append(f"mailboxes: '{box['name']}' has no valid address (config/agent.yaml).")
    return out


def load_checked(**kwargs) -> Settings:
    """`load_settings()` plus validation. Raises ConfigError with the first problem."""
    settings = load_settings(**kwargs)
    found = problems(settings)
    if found:
        raise ConfigError(found[0])
    return settings
