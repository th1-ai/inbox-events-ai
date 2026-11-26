"""Shared helpers for the Inbox Events AI tests. Not a test module."""

from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import load_settings, repo_root  # noqa: E402
from core.store import Store  # noqa: E402
from tools import handoff, intake, pipeline  # noqa: E402

TODAY = "2027-01-11"


def make_settings(monkeypatch, **agent):
    """Mock provider, shadow mode, the shipped example config, the pretend date."""
    monkeypatch.setenv("AGENT_TODAY", TODAY)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    settings = load_settings(provider="mock", mode="shadow")
    for key, value in agent.items():
        node = settings.agent
        parts = key.split("__")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    handoff.bind(settings)
    return settings


def make_store(tmp_path, settings, name="t.db") -> Store:
    return Store(settings, path=tmp_path / name)


def emails(settings) -> dict:
    """The six sample emails, keyed by the id in their file name (evt-01-...)."""
    return {i.message_id_header.strip("<>").split("@")[0]: i
            for i in intake.fetch_inbound(settings, limit=50)}


def process(settings, store, inbound, provider="mock", knowledge=None):
    return pipeline.process(settings, store, inbound, provider=provider,
                            knowledge=knowledge or pipeline.load_knowledge(settings))


def make_folder(tmp_path, settings, *, fresh_heartbeat=True) -> Path:
    """A copy of fixtures/handoff in tmp_path, wired into the settings."""
    folder = tmp_path / "inbox-handoff"
    shutil.copytree(repo_root() / "fixtures" / "handoff", folder)
    if fresh_heartbeat:
        beat(folder)
    settings.agent["handoff"] = {**(settings.agent.get("handoff") or {}), "dir": str(folder)}
    return folder


def beat(folder: Path, when: datetime | None = None) -> None:
    at = (when or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (folder / "router.heartbeat.json").write_text(json.dumps({"at": at, "pass_id": "t", "mailboxes": []}))
