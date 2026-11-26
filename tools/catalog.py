"""tools/catalog.py - read the price list and the space calendar from disk.

The only module that opens knowledge/ and data/imports/. It returns the plain
dataclasses of tools/proposal_engine.py. A real file wins over its `.example.` twin,
so a fresh clone works and a hotel's own file always takes over.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - requirements.txt pins pyyaml
    yaml = None  # type: ignore[assignment]

from core.config import repo_root
from core.templates import split_frontmatter
from tools.proposal_engine import CalEntry, Extra, LAYOUTS, Menu, Space, Terms


class CatalogError(RuntimeError):
    """A knowledge file is missing or unreadable. The message says which and how to fix it."""


def find_knowledge(name: str) -> Path | None:
    """`knowledge/<name>`, else `knowledge/<stem>.example.<ext>`, else None."""
    base = repo_root() / "knowledge"
    real = base / name
    if real.exists():
        return real
    stem, dot, ext = name.rpartition(".")
    example = base / f"{stem}.example.{ext}"
    return example if example.exists() else None


def knowledge_status(name: str) -> str:
    """`real`, `example` or `missing`: used by make doctor."""
    path = find_knowledge(name)
    if path is None:
        return "missing"
    return "example" if ".example." in path.name else "real"


def _need(name: str) -> Path:
    path = find_knowledge(name)
    if path is None:
        raise CatalogError(f"knowledge/{name} is missing. Copy knowledge/{name.rsplit('.', 1)[0]}"
                           f".example.{name.rsplit('.', 1)[1]} to knowledge/{name} and edit it.")
    return path


def _yaml(name: str) -> dict:
    path = _need(name)
    if yaml is None:
        raise CatalogError("pyyaml is not installed. Run: make setup")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise CatalogError(f"{path.name} is not valid YAML ({str(exc).splitlines()[0]}). "
                           "Check the indentation: two spaces, no tabs.") from None
    if not isinstance(data, dict):
        raise CatalogError(f"{path.name} must be a YAML mapping at the top level")
    return data


def _num(row: dict, key: str, path: str) -> float:
    raw = str(row.get(key, "") or "0").replace(",", "").strip()
    try:
        return float(raw)
    except ValueError:
        raise CatalogError(f"{path}: column {key} has '{raw}', which is not a number") from None


def load_spaces() -> list[Space]:
    path = _need("spaces.csv")
    out: list[Space] = []
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            sid = str(row.get("space_id", "")).strip()
            if not sid:
                continue
            caps = {lay: int(_num(row, f"cap_{lay}", path.name)) for lay in LAYOUTS}
            out.append(Space(sid, str(row.get("name") or sid).strip(), caps,
                             _num(row, "hire_low", path.name), _num(row, "hire_high", path.name),
                             _num(row, "uplift_wedding_saturday", path.name)))
    if not out:
        raise CatalogError(f"{path.name} has no spaces. Add one row per space.")
    return out


def load_seasons() -> dict:
    return _yaml("event-seasons.yaml")


def load_menus() -> list[Menu]:
    out = []
    for m in _yaml("event-menus.yaml").get("menus") or []:
        out.append(Menu(str(m["id"]), str(m.get("kind", "")), str(m.get("name", m["id"])),
                        float(m.get("price_per_person_low", 0) or 0),
                        float(m.get("price_per_person_high", 0) or 0),
                        int(m.get("min_guests", 0) or 0), bool(m.get("per_day", False)),
                        tuple(m.get("default_for") or ()), str(m.get("notes", "") or "")))
    return out


def load_extras() -> list[Extra]:
    out = []
    for e in _yaml("event-extras.yaml").get("extras") or []:
        out.append(Extra(str(e["id"]), str(e.get("name", e["id"])), str(e.get("pricing", "flat")),
                         float(e.get("price", 0) or 0), tuple(str(k) for k in e.get("keywords") or ())))
    return out


def load_terms() -> Terms:
    path = _need("event-terms.md")
    meta, body = split_frontmatter(path.read_text(encoding="utf-8"))
    return Terms(minimum_spend=dict(meta.get("minimum_spend") or {}),
                 deposit_percent=float(meta.get("deposit_percent", 0) or 0),
                 hold_days=int(meta.get("hold_days", 7) or 7), text=body.strip())


def load_slots() -> dict:
    try:
        return _yaml("site-visit-slots.yaml")
    except CatalogError:
        return {}


def _read_calendar(path: Path) -> dict:
    out: dict = {}
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            day, sid = str(row.get("date", "")).strip()[:10], str(row.get("space_id", "")).strip()
            if not day or not sid:
                continue
            out[(day, sid)] = CalEntry(str(row.get("status", "booked")).strip().lower() or "booked",
                                       str(row.get("label", "") or "").strip(),
                                       str(row.get("hold_until", "") or "").strip()[:10])
    return out


def calendar_path() -> Path:
    return repo_root() / "data" / "imports" / "space_calendar.csv"


@dataclass
class CalendarLoad:
    entries: dict | None      # None = no calendar: availability is unverified
    source: str               # real | sample | missing


def load_calendar(settings) -> CalendarLoad:
    """`data/imports/space_calendar.csv`. In demo or mock-mail mode the shipped sample is used instead."""
    path = calendar_path()
    if path.exists():
        return CalendarLoad(_read_calendar(path), "real")
    sample = repo_root() / "fixtures" / "hotel" / "space_calendar.csv"
    use_sample = getattr(settings, "demo", False) or settings.systems.email.adapter == "mock"
    if use_sample and sample.exists():
        return CalendarLoad(_read_calendar(sample), "sample")
    return CalendarLoad(None, "missing")
