#!/usr/bin/env python3
"""tools/handoff.py - the shared handoff folder, contract `inbox-handoff/1`.

The same module, with the same public functions, ships in all nine Inbox Engine
repos. Change it in all nine or in none.

    python3 tools/handoff.py status        # which intake mode would run now, and why
    python3 tools/handoff.py init          # create the folder layout (the router normally does)

Public functions (keyword `settings=` is optional; call `bind(settings)` once instead):

    dedup_key(msg, mailbox_address)        resolve_intake(settings)
    write_heartbeat(code)                  claim_email(dedup_key, owner, handoff_id)
    claim_next(code)                       finish(handoff, result)
    return_to_router(handoff, reason)      register_thread(message_id, agent, item_id, quote_id)
    write_quote(quote)                     read_quotes(status="open")
    update_quote(quote_id, **fields)

Rules kept everywhere: every write goes to `tmp/` first and is moved with `os.replace`;
a claim is created with `O_EXCL`; a file with another `contract` value is left alone;
`--dry-run` (settings.dry_run) writes nothing at all.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import load_settings, repo_root  # noqa: E402
from core.log import get_logger  # noqa: E402

CONTRACT = "inbox-handoff/1"
CODE = "events"
SLUG = "inbox-events-ai"
AGENT_VERSION = "0.1.0"
DEFAULTS = {"dir": "../inbox-handoff", "router_stale_minutes": 15, "agent_stale_minutes": 60,
            "claim_timeout_minutes": 30, "ttl_hours": 4, "max_hops": 2, "retention_days": 30}

log = get_logger("handoff")
_ctx: dict[str, Any] = {"settings": None}


class HandoffError(RuntimeError):
    """The handoff folder cannot be used. The message is one readable line."""


# --------------------------------------------------------------------------
# the `result` object (spec 12.5). This block is byte-identical in all 9 repos.
# --------------------------------------------------------------------------
RESULT_KEYS = ("outcome", "by", "item_id", "review_status", "summary", "quote_id", "at")
OUTCOMES = ("drafted", "sent", "needs_human", "skipped", "failed")


def normalize_result(result: dict | None, by: str, at: str) -> dict:
    """Every key of spec 12.5 present; `item_id` is the core.store id as a string ("" = none).

    Unknown extra keys are kept. `at` is the time of this result.
    """
    out = {"outcome": "drafted", "by": by, "item_id": "", "review_status": "",
           "summary": "", "quote_id": "", **dict(result or {})}
    out["by"] = str(out.get("by") or by)
    out["item_id"] = "" if out.get("item_id") is None else str(out["item_id"])
    out["review_status"] = str(out.get("review_status") or "")
    out["summary"] = str(out.get("summary") or "")
    out["quote_id"] = str(out.get("quote_id") or "")
    out["at"] = at
    return out


def returned_result(reason: str, by: str, at: str) -> dict:
    """The `result` of a returned file: outcome `skipped`, the reason in `summary`."""
    return normalize_result({"outcome": "skipped", "review_status": "skipped",
                             "summary": reason[:300]}, by, at)


def forced_dir(settings: Any) -> str:
    """`INBOX_HANDOFF_DIR` from the environment wins over `handoff.dir`; ignored in `make demo`."""
    if getattr(settings, "demo", False):
        return ""
    return os.environ.get("INBOX_HANDOFF_DIR", "").strip()


# --------------------------------------------------------------------------
# settings and paths
# --------------------------------------------------------------------------
def bind(settings: Any) -> None:
    """Remember the settings so later calls need no `settings=` argument."""
    _ctx["settings"] = settings


def _settings(settings: Any = None) -> Any:
    return settings or _ctx["settings"] or load_settings()


def config(settings: Any = None) -> dict:
    raw = _settings(settings).agent_get("handoff", {}) or {}
    return {**DEFAULTS, **{k: v for k, v in raw.items() if v is not None}}


def root_path(settings: Any = None) -> Path:
    """The handoff folder. A relative `handoff.dir` starts at the repo root."""
    p = Path(forced_dir(_settings(settings)) or str(config(settings)["dir"])).expanduser()
    return (p if p.is_absolute() else repo_root() / p).resolve()


def folder_ready(settings: Any = None) -> bool:
    """True when `<dir>/CONTRACT` exists and reads `inbox-handoff/1`."""
    try:
        return (root_path(settings) / "CONTRACT").read_text(encoding="utf-8").strip() == CONTRACT
    except OSError:
        return False


def _require_folder(settings: Any = None) -> Path:
    if not folder_ready(settings):
        raise HandoffError(f"handoff folder {config(settings)['dir']} not found: "
                           "run inbox-router-ai setup or set intake.mode: imap")
    return root_path(settings)


def _dry(settings: Any = None) -> bool:
    return bool(getattr(_settings(settings), "dry_run", False))


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_ts(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _local_date(settings: Any = None) -> str:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(_settings(settings).hotel.timezone)).strftime("%Y-%m-%d")
    except Exception:  # unknown zone name: fall back to UTC
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _atomic_write(root: Path, target: Path, obj: dict) -> None:
    """Write `tmp/<name>.<pid>.tmp`, flush, fsync, then `os.replace` into place."""
    tmp_dir = root / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / f"{target.name}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, target)


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# --------------------------------------------------------------------------
# keys (12.4)
# --------------------------------------------------------------------------
def _get(msg: Any, name: str) -> str:
    value = msg.get(name, "") if isinstance(msg, dict) else getattr(msg, name, "")
    return str(value or "")


def _bare_id(message_id: str) -> str:
    return str(message_id or "").strip().lstrip("<").rstrip(">").strip().lower()


def dedup_key(msg: Any, mailbox_address: str) -> str:
    """First 16 hex of sha256(mailbox + newline + message id), or the fallback without a Message-ID."""
    mid = _bare_id(_get(msg, "message_id_header"))
    if mid:
        raw = f"{str(mailbox_address).lower()}\n{mid}"
    else:
        raw = (f"{_get(msg, 'from_email').lower()}\n{_get(msg, 'subject')}\n"
               f"{_get(msg, 'received_at')}\n{_get(msg, 'body_text')[:500]}")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def thread_key(message_id: str) -> str:
    return hashlib.sha256(_bare_id(message_id).encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------
# intake choice (12.1)
# --------------------------------------------------------------------------
def describe_intake(settings: Any = None) -> tuple[str, str]:
    """(mode, reason) for this pass. `auto` picks handoff only while the router is alive."""
    s = _settings(settings)
    mode = str(s.agent_get("intake.mode", "auto") or "auto")
    if mode in ("handoff", "imap"):
        return mode, f"intake.mode is {mode}"
    if mode != "auto":
        raise HandoffError(f"intake.mode must be auto, handoff or imap (got '{mode}')")
    if not folder_ready(s):
        return "imap", "no handoff folder"
    beat = _read_json(root_path(s) / "router.heartbeat.json") or {}
    at = parse_ts(beat.get("at", ""))
    if at is None:
        return "imap", "router has no heartbeat"
    age = (datetime.now(timezone.utc) - at).total_seconds() / 60
    if -1 <= age <= float(config(s)["router_stale_minutes"]):    # a clock a minute ahead is fine
        return "handoff", f"router seen {max(int(age), 0)} min ago"
    if age < 0:
        return "imap", "router heartbeat is dated in the future"
    return "imap", f"router last seen {int(age)} min ago (stale)"


def resolve_intake(settings: Any = None) -> str:
    """`"handoff"` or `"imap"`. The reason is logged every pass."""
    mode, reason = describe_intake(settings)
    log.info(f"intake: {mode} ({reason})")
    return mode


# --------------------------------------------------------------------------
# heartbeat (12.6)
# --------------------------------------------------------------------------
def write_heartbeat(code: str = CODE) -> bool:
    """Rewrite `agents/<code>.heartbeat.json`. Skipped on --dry-run or when no folder exists yet."""
    s = _settings()
    if _dry(s) or not folder_ready(s):
        return False
    root = root_path(s)
    _atomic_write(root, root / "agents" / f"{code}.heartbeat.json",
                  {"at": now_iso(), "slug": SLUG, "version": AGENT_VERSION, "mode": s.mode})
    return True


# --------------------------------------------------------------------------
# claims (12.7)
# --------------------------------------------------------------------------
def claim_owner(dedup: str) -> str:
    """The owner of an existing claim, or ''. An unreadable claim file counts as owned by 'unknown'."""
    if not folder_ready():
        return ""
    path = root_path() / "claims" / f"{dedup}.json"
    if not path.exists():
        return ""
    return str((_read_json(path) or {}).get("owner") or "unknown")


def claim_email(dedup: str, owner: str = SLUG, handoff_id: str = "") -> bool:
    """Take the claim for one email. True when we own it, False when another agent does.

    Standalone agents call this only after their gate has resolved. With no handoff folder
    there is nobody to coordinate with, so the answer is True and nothing is written.
    """
    s = _settings()
    if not folder_ready(s):
        return True
    current = claim_owner(dedup)
    if current:
        return current == owner
    if _dry(s):
        return True
    path = root_path(s) / "claims" / f"{dedup}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return claim_owner(dedup) == owner
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"dedup_key": dedup, "owner": owner, "handoff_id": handoff_id,
                   "at": now_iso()}, fh)
        fh.flush()
        os.fsync(fh.fileno())
    return True


def prune_claims() -> int:
    """Delete claims older than `retention_days`. Not on --dry-run."""
    s = _settings()
    if _dry(s) or not folder_ready(s):
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(days=int(config(s)["retention_days"]))
    removed = 0
    for path in (root_path(s) / "claims").glob("*.json"):
        if datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) < cutoff:
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
    return removed


# --------------------------------------------------------------------------
# the handoff file (12.5, 12.6)
# --------------------------------------------------------------------------
@dataclass
class Handoff:
    """One handoff file. `peek` is True for a --dry-run read: nothing was claimed."""

    path: Path
    data: dict
    peek: bool = False
    code: str = CODE

    @property
    def handoff_id(self) -> str:
        return str(self.data.get("handoff_id", ""))

    @property
    def dedup_key(self) -> str:
        return str(self.data.get("dedup_key", ""))

    @property
    def route(self) -> dict:
        return self.data.get("route") or {}

    @property
    def email(self) -> dict:
        return self.data.get("email") or {}

    @property
    def mailbox(self) -> dict:
        return self.data.get("mailbox") or {}


def _history(data: dict, status: str, note: str) -> None:
    data["status"] = status
    data["updated_at"] = now_iso()
    data.setdefault("history", []).append({"at": data["updated_at"], "by": SLUG,
                                           "status": status, "note": note})


def claim_next(code: str = CODE, limit: int | None = None) -> list[Handoff]:
    """Claim queued files for `code` by renaming them into `claimed/<code>/`.

    A file that another process renamed first is skipped silently. A file with another
    `contract` value, or one past its `expires_at`, is left untouched (the router owns it).
    On --dry-run the files are read and returned with `peek=True`; nothing moves.
    """
    s = _settings()
    root = _require_folder(s)
    out: list[Handoff] = []
    paths = sorted((root / "queue" / code).glob("*.json"))
    loaded = [(p, _read_json(p)) for p in paths]
    loaded.sort(key=lambda pd: str((pd[1] or {}).get("created_at", "")))
    for path, data in loaded:
        if limit is not None and len(out) >= limit:
            break
        if data is None:
            log.warn("unreadable handoff file left alone", file=path.name)
            continue
        if data.get("contract") != CONTRACT:
            log.warn(f"handoff file {path.name} has contract {data.get('contract')!r}, "
                     f"expected {CONTRACT}: left untouched")
            continue
        expires = parse_ts(data.get("expires_at", ""))
        if expires and expires < datetime.now(timezone.utc):
            continue
        if _dry(s):
            out.append(Handoff(path, data, peek=True, code=code))
            continue
        dest = root / "claimed" / code / path.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.rename(path, dest)
        except FileNotFoundError:
            continue
        _history(data, "claimed", f"claimed by {SLUG}")
        _atomic_write(root, dest, data)
        out.append(Handoff(dest, data, code=code))
    return out


def list_claimed(code: str = CODE) -> list[Handoff]:
    """Files this agent claimed earlier and has not finished (a parked prompt, a crash).

    The next pass picks them up first. The router requeues a claimed file only after
    `claim_timeout_minutes`, and the unique `dedup_key` makes a double run harmless.
    """
    s = _settings()
    if not folder_ready(s):
        return []
    out = []
    for path in sorted((root_path(s) / "claimed" / code).glob("*.json")):
        data = _read_json(path)
        if data and data.get("contract") == CONTRACT:
            out.append(Handoff(path, data, peek=_dry(s), code=code))
    return out


def find_done(handoff_id: str, code: str = CODE) -> Path | None:
    """The done file for a handoff id, in any date folder."""
    if not folder_ready():
        return None
    hits = sorted((root_path() / "done" / code).glob(f"*/{handoff_id}.json"))
    return hits[-1] if hits else None


def load_done(handoff_id: str, code: str = CODE) -> Handoff | None:
    path = find_done(handoff_id, code)
    data = _read_json(path) if path else None
    return Handoff(path, data, code=code) if path and data else None


def finish(handoff: Handoff, result: dict) -> Path | None:
    """Write the done file (or rewrite it after a later review decision) and drop the claimed copy."""
    s = _settings()
    if _dry(s) or handoff.peek:
        return None
    root = root_path(s)
    data = handoff.data
    result = normalize_result(result, SLUG, now_iso())
    data["result"] = result
    _history(data, "done", f"{result['outcome']}: {result['summary']}"[:200])
    target = find_done(handoff.handoff_id, handoff.code) or (
        root / "done" / handoff.code / _local_date(s) / f"{handoff.handoff_id}.json")
    _atomic_write(root, target, data)
    claimed = root / "claimed" / handoff.code / f"{handoff.handoff_id}.json"
    if claimed != target and claimed.exists():
        try:
            claimed.unlink()
        except OSError:
            pass
    handoff.path = target
    return target


def return_to_router(handoff: Handoff, reason: str) -> Path | None:
    """Hand a file back: not ours, or we cannot do it. The router re-routes or sends it to a person."""
    s = _settings()
    if _dry(s) or handoff.peek:
        return None
    root = root_path(s)
    data = handoff.data
    data["result"] = returned_result(reason, SLUG, now_iso())
    _history(data, "returned", reason[:200])
    target = root / "returned" / f"{handoff.handoff_id}.json"
    _atomic_write(root, target, data)
    claimed = root / "claimed" / handoff.code / f"{handoff.handoff_id}.json"
    if claimed.exists():
        try:
            claimed.unlink()
        except OSError:
            pass
    handoff.path = target
    return target


# --------------------------------------------------------------------------
# threads and quotes (12.7)
# --------------------------------------------------------------------------
def register_thread(message_id: str, agent: str, item_id: str, quote_id: str = "") -> Path | None:
    """Record a Message-ID we really sent, so the router can send replies in that thread back to us."""
    s = _settings()
    if _dry(s) or not folder_ready(s) or not _bare_id(message_id):
        return None
    root = root_path(s)
    target = root / "threads" / f"{thread_key(message_id)}.json"
    _atomic_write(root, target, {"message_id": message_id, "agent": agent, "item_id": item_id,
                                 "quote_id": quote_id, "at": now_iso()})
    return target


def find_thread(message_ids: list[str]) -> dict | None:
    """The thread record for the first known Message-ID in the list, or None."""
    if not folder_ready():
        return None
    for mid in message_ids:
        if not _bare_id(mid):
            continue
        data = _read_json(root_path() / "threads" / f"{thread_key(mid)}.json")
        if data:
            return data
    return None


def _quote_path(quote_id: str) -> Path:
    return root_path() / "quotes" / f"{quote_id}.json"


def write_quote(quote: dict) -> Path | None:
    """Write `quotes/<quote_id>.json`. Skipped on --dry-run or when there is no handoff folder."""
    s = _settings()
    if _dry(s) or not folder_ready(s) or not quote.get("quote_id"):
        return None
    data = {"contract": CONTRACT, "status": "open", "shadow": False, "chases": [],
            "closed_reason": "", **quote, "updated_at": now_iso()}
    _atomic_write(root_path(s), _quote_path(str(quote["quote_id"])), data)
    return _quote_path(str(quote["quote_id"]))


def read_quotes(status: str | None = "open") -> list[dict]:
    """All quote files with this status. `status=None` returns every quote."""
    if not folder_ready():
        return []
    out = []
    for path in sorted((root_path() / "quotes").glob("*.json")):
        data = _read_json(path)
        if data and data.get("contract") == CONTRACT and (status in (None, "all")
                                                         or data.get("status") == status):
            out.append(data)
    return out


def update_quote(quote_id: str, **fields: Any) -> dict | None:
    """Merge fields into an existing quote file. Unknown keys written by other agents are kept."""
    s = _settings()
    if _dry(s) or not folder_ready(s):
        return None
    data = _read_json(_quote_path(quote_id))
    if data is None:
        return None
    data.update(fields)
    data["updated_at"] = now_iso()
    _atomic_write(root_path(s), _quote_path(quote_id), data)
    return data


# --------------------------------------------------------------------------
# folder layout and CLI
# --------------------------------------------------------------------------
LAYOUT_DIRS = ("agents", "tmp", "claims", "threads", "queue", "claimed", "done", "returned",
               "human", "quotes", "attachments")


def init_folder(root: Path) -> None:
    """Create the layout and the CONTRACT file. The router normally does this."""
    root.mkdir(parents=True, exist_ok=True)
    for name in LAYOUT_DIRS:
        (root / name).mkdir(exist_ok=True)
    (root / "CONTRACT").write_text(CONTRACT + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="show the intake mode this pass would use, and why")
    sub.add_parser("init", help="create the folder layout (normally the router does this)")
    args = parser.parse_args(argv)
    settings = load_settings()
    bind(settings)
    if args.command == "init":
        init_folder(root_path(settings))
        print(f"created {root_path(settings)}")
        return 0
    mode, reason = describe_intake(settings)
    print(f"folder:  {root_path(settings)} ({'ready' if folder_ready(settings) else 'not found'})")
    print(f"intake:  {mode} ({reason})")
    if folder_ready(settings):
        for name in ("queue", "claimed", "returned", "quotes"):
            pattern = f"{name}/{CODE}/*.json" if name in ("queue", "claimed") else f"{name}/*.json"
            print(f"{name:<9}{len(list(root_path(settings).glob(pattern)))} file(s)")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except HandoffError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
