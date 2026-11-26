"""tools/intake.py - turn a mailbox message or a handoff file into one `Inbound`.

Both ways of getting an email end in the same object, with the same `dedup_key`, so the
store creates the same item either way. This module also holds the shared prefilter (12.8):
auto mail, our own mail and newsletters never reach a model.

Mail is read through the core adapters only (`ImapEmail.for_mailbox` for several
mailboxes). Fetching is read only: nothing is marked read, moved or deleted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.adapters import get_email
from core.adapters.base import KEPT_HEADERS, save_attachments
from core.config import Settings, repo_root
from core.i18n import detect_language
from tools import handoff
from tools.agent_config import mailboxes, own_addresses

QUOTE_TAG = re.compile(r"Q-EVT-\d{8}-\d{4}")
AUTO_SUBJECT = re.compile(
    r"^(auto(matic)?[ -]?reply|out of office|undeliverable|delivery status notification|"
    r"mail delivery failed)", re.I)
INTENTS = ("event_wedding", "event_meeting", "event_other", "quote_reply", "thread_reply")


@dataclass
class Inbound:
    """One email, whichever way it arrived."""

    dedup_key: str
    origin: str                          # imap | handoff
    mailbox_name: str
    mailbox_address: str
    message_id_header: str = ""
    thread_id: str = ""
    in_reply_to: str = ""
    references: str = ""
    from_email: str = ""
    from_name: str = ""
    to: list = field(default_factory=list)
    cc: list = field(default_factory=list)
    subject: str = ""
    body_text: str = ""
    received_at: str = ""
    language: str = ""
    auto_submitted: bool = False
    headers: dict = field(default_factory=dict)
    attachments: list = field(default_factory=list)   # metadata rows, no bytes
    route: dict | None = None                          # handoff only
    handoff: Any = None                                # handoff only
    raw_attachments: list = field(default_factory=list)  # imap only: Attachment objects with bytes

    def payload(self) -> dict:
        """The item payload. Identical for both origins (attachment paths aside)."""
        return {"dedup_key": self.dedup_key, "from": self.from_email, "from_name": self.from_name,
                "to": list(self.to), "cc": list(self.cc), "subject": self.subject,
                "body": self.body_text, "received_at": self.received_at,
                "message_id": self.message_id_header, "thread_id": self.thread_id,
                "in_reply_to": self.in_reply_to, "references": self.references,
                "mailbox": self.mailbox_name, "mailbox_address": self.mailbox_address,
                "language": self.language, "auto_submitted": self.auto_submitted,
                "attachments": list(self.attachments), "origin": self.origin,
                "handoff_id": self.handoff.handoff_id if self.handoff is not None else ""}

    def known_ids(self) -> list[str]:
        """Message ids this email points back to: In-Reply-To first, then References."""
        ids = [self.in_reply_to] + str(self.references).split()
        return [i for i in ids if i.strip()]

    def fixture_id(self) -> str:
        """The id the mock provider uses to find canned answers: the dedup key."""
        return self.dedup_key


# --------------------------------------------------------------------------
# building an Inbound
# --------------------------------------------------------------------------
def _headers(msg: Any) -> dict:
    raw = (getattr(msg, "extra", None) or {}).get("headers") or {}
    lowered = {str(k).lower(): str(v or "") for k, v in raw.items()}
    return {name: lowered.get(name.lower(), "") for name in KEPT_HEADERS}


def _is_auto(value: str) -> bool:
    return value.strip().lower() not in ("", "no")


def from_message(msg: Any, mailbox: dict, settings: Settings) -> Inbound:
    """Build an Inbound from a core `EmailMessage` fetched from `mailbox`."""
    headers = _headers(msg)
    extra = getattr(msg, "extra", None) or {}
    language = str(extra.get("language") or "") or detect_language(
        msg.body_text or "", settings=settings).lang
    meta = [a.to_dict() for a in (msg.attachments or [])] or \
        [dict(a) for a in extra.get("attachments") or []]
    return Inbound(
        dedup_key=handoff.dedup_key(msg, mailbox["address"]), origin="imap",
        mailbox_name=mailbox["name"], mailbox_address=mailbox["address"],
        message_id_header=msg.message_id_header, thread_id=msg.thread_id,
        in_reply_to=msg.in_reply_to or headers["In-Reply-To"],
        references=msg.references or headers["References"], from_email=msg.from_email,
        from_name=msg.from_name, to=list(msg.to), cc=list(msg.cc), subject=msg.subject,
        body_text=msg.body_text, received_at=msg.received_at, language=language,
        auto_submitted=_is_auto(headers["Auto-Submitted"]), headers=headers,
        attachments=meta, raw_attachments=list(msg.attachments or []))


def from_handoff(h: "handoff.Handoff") -> Inbound:
    """Build an Inbound from a handoff file. `body_text` is already redacted by the router."""
    e, box = h.email, h.mailbox
    return Inbound(
        dedup_key=h.dedup_key or handoff.dedup_key(e, box.get("address", "")), origin="handoff",
        mailbox_name=str(box.get("name", "")), mailbox_address=str(box.get("address", "")),
        message_id_header=str(e.get("message_id_header", "")), thread_id=str(e.get("thread_id", "")),
        in_reply_to=str(e.get("in_reply_to", "")), references=str(e.get("references", "")),
        from_email=str(e.get("from_email", "")), from_name=str(e.get("from_name", "")),
        to=list(e.get("to") or []), cc=list(e.get("cc") or []), subject=str(e.get("subject", "")),
        body_text=str(e.get("body_text", "")), received_at=str(e.get("received_at", "")),
        language=str(e.get("language", "")), auto_submitted=bool(e.get("auto_submitted", False)),
        attachments=[dict(a) for a in e.get("attachments") or []], route=h.route, handoff=h)


# --------------------------------------------------------------------------
# reading mail (imap mode)
# --------------------------------------------------------------------------
def adapter_for(settings: Settings, mailbox: dict):
    """The mail adapter for one mailbox. IMAP gets its own credentials per `env_prefix`."""
    if settings.systems.email.adapter == "imap":
        from core.adapters.email_imap import ImapEmail
        return ImapEmail.for_mailbox(settings, env_prefix=mailbox["env_prefix"],
                                     name=mailbox["name"], address=mailbox["address"])
    return get_email(settings)


def _match_mailbox(msg: Any, boxes: list[dict]) -> dict:
    """Mock and Gmail adapters return one stream: pick the mailbox the email was sent to."""
    named = str((getattr(msg, "extra", None) or {}).get("mailbox") or "").lower()
    for box in boxes:
        if named and named in (box["name"].lower(), box["address"].lower()):
            return box
    recipients = {a.lower() for a in list(msg.to) + list(msg.cc)}
    for box in boxes:
        if box["address"].lower() in recipients:
            return box
    return boxes[0]


def fetch_inbound(settings: Settings, limit: int = 20) -> list[Inbound]:
    """Unread mail from every configured mailbox, newest limit per mailbox. Read only."""
    boxes = mailboxes(settings)
    out: list[Inbound] = []
    if settings.systems.email.adapter == "imap":
        for box in boxes:
            for msg in adapter_for(settings, box).fetch_unread(limit=limit):
                out.append(from_message(msg, box, settings))
        return out
    for msg in adapter_for(settings, boxes[0]).fetch_unread(limit=limit):
        out.append(from_message(msg, _match_mailbox(msg, boxes), settings))
    return out


def save_files(inbound: Inbound, settings: Settings) -> None:
    """Save attachment bytes under `data/attachments/<dedup_key>/` and fill `path` in the metadata."""
    if settings.dry_run or not inbound.raw_attachments:
        return
    root = repo_root()
    saved = save_attachments(inbound.raw_attachments,
                             root / "data" / "attachments" / inbound.dedup_key, relative_to=root)
    inbound.attachments = [a.to_dict() for a in saved]
    inbound.raw_attachments = []


# --------------------------------------------------------------------------
# the prefilter (12.8)
# --------------------------------------------------------------------------
def _domain(address: str) -> str:
    return address.rsplit("@", 1)[-1].lower().strip()


def thread_match(inbound: Inbound, known_ids: set[str] | None = None) -> bool:
    """True when the email belongs to a thread we wrote: a quote tag, a known id or a thread file."""
    if QUOTE_TAG.search(inbound.subject):
        return True
    ids = inbound.known_ids()
    bare = {i.strip().strip("<>").lower() for i in ids}
    if known_ids and bare & {k.strip().strip("<>").lower() for k in known_ids}:
        return True
    return handoff.find_thread(ids) is not None


def prefilter(inbound: Inbound, settings: Settings, known_ids: set[str] | None = None) -> str:
    """Return a reason to ignore the email, or '' to keep it. Runs before any model call."""
    h = inbound.headers
    ota = {d.lower() for d in (settings.agent_get("ota.sender_domains", []) or [])}
    machine = (inbound.auto_submitted or bool(h.get("X-Autoreply")) or bool(h.get("X-Autorespond"))
               or h.get("Precedence", "").strip().lower() in ("bulk", "junk", "list")
               or bool(AUTO_SUBJECT.search(inbound.subject.strip())))
    if machine and _domain(inbound.from_email) not in ota:
        return "auto mail (auto-reply, bounce or bulk)"
    if inbound.from_email.lower() in own_addresses(settings):
        return "our own mail"
    if h.get("List-Unsubscribe") and not thread_match(inbound, known_ids):
        return "newsletter"
    return ""
