"""Maps `connector:` names in config/sources.yaml to connector classes."""
from __future__ import annotations

import importlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import yaml

from core import CONFIG_DIR
from core.models import SourceConfig

CONNECTORS = {
    "worldbank": "connectors.tier1_worldbank:WorldBankConnector",
    "rss": "connectors.tier1_rss:RSSConnector",
    "ted": "connectors.tier1_gov_apis:TEDConnector",
    "contracts_finder": "connectors.tier1_gov_apis:ContractsFinderConnector",
    "grants_gov": "connectors.tier1_gov_apis:GrantsGovConnector",
    "ungm": "connectors.tier2_ungm:UNGMConnector",
    "egp": "connectors.tier2_egp:EGPConnector",
    "undp": "connectors.tier3_undp:UNDPConnector",
    "reliefweb": "connectors.tier1_reliefweb:ReliefWebConnector",
    "html": "connectors.tier3_html_generic:HTMLGenericConnector",
    "playwright": "connectors.tier4_playwright:PlaywrightConnector",
}
TIER_NUM = {"tier1_api": "1", "tier1_rss": "1", "tier2_xhr": "2", "tier3_html": "3", "tier4_playwright": "4"}


CADENCE_DAYS = {"daily": 1, "weekly": 7, "monthly": 30}


def load_meta(path: Optional[Path] = None) -> dict:
    p = Path(path) if path else CONFIG_DIR / "source_meta.yaml"
    if not p.is_file():
        return {}
    with p.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_sources(path: Optional[Path] = None, meta_path: Optional[Path] = None,
                 include_candidates: bool = True) -> list[SourceConfig]:
    """sources.yaml (audit output) + the priority/cadence overlay from source_meta.yaml.
    Candidates from the overlay are appended with action 'candidate' (never run unless named with --source)."""
    p = Path(path) if path else CONFIG_DIR / "sources.yaml"
    with p.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    meta = load_meta(meta_path) if (meta_path or not path) else {}
    defaults = meta.get("defaults") or {}
    per = meta.get("sources") or {}
    out = []
    for s in data.get("sources", []):
        merged = {**{k: v for k, v in defaults.items() if k in ("priority", "cadence")}, **s, **(per.get(s.get("id")) or {})}
        out.append(SourceConfig(**merged))
    if not path:  # your own links from the dashboard (config/my_sources.yaml)
        from core import my_sources

        known = {s.id for s in out}
        out.extend(SourceConfig(**d) for d in my_sources.to_source_dicts() if d["id"] not in known)
    if include_candidates:
        known = {s.id for s in out}
        for c in meta.get("candidates") or []:
            if c.get("id") not in known:
                out.append(SourceConfig(**{**c, "action": "candidate"}))
    return out


def is_due(src: SourceConfig, last_success: Optional[str], now: Optional[datetime] = None) -> bool:
    """Due when it never succeeded or its last success is older than its cadence (2 h slack for daily runs)."""
    if not last_success:
        return True
    now = now or datetime.now(timezone.utc)
    try:
        last = datetime.fromisoformat(last_success)
    except ValueError:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return now - last >= timedelta(days=CADENCE_DAYS.get(src.cadence, 7)) - timedelta(hours=2)


def get_connector_class(name: str):
    if name not in CONNECTORS:
        raise KeyError(f"Unknown connector {name!r}. Use one of: {', '.join(CONNECTORS)}")
    mod, cls = CONNECTORS[name].split(":")
    from connectors.postprocess import with_postprocess  # deadlines, Individual/Firm tag, relevance

    return with_postprocess(getattr(importlib.import_module(mod), cls))


def select_sources(sources: list[SourceConfig], tier: str = "all", source_id: Optional[str] = None,
                   include_jobs: bool = False, include_playwright: bool = False) -> list[SourceConfig]:
    out = []
    for s in sources:
        if not s.connector or s.action not in ("keep", "separate_job", "candidate"):
            continue
        if source_id:
            if s.id == source_id:
                out.append(s)
            continue
        if s.action == "candidate":
            continue
        if s.type == "job":
            if not include_jobs:
                continue
        elif not s.enabled:
            continue
        num = TIER_NUM.get(s.tier or "", "")
        if tier != "all" and num != str(tier):
            continue
        if num == "4" and not (include_playwright or str(tier) == "4"):
            continue
        out.append(s)
    return out
