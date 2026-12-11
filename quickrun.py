"""Run one connector from the command line, no YAML needed. Good for trying a source or a setting.

    python -m connectors.quickrun --list                       # what can run
    python -m connectors.quickrun ungm                         # ready-made Bangladesh preset
    python -m connectors.quickrun ungm --set countries=[India] --set max_pages=2
    python -m connectors.quickrun worldbank --json wb.json     # also save the results
    python -m connectors.quickrun html https://example.org/tenders --set max_pages=5
    python -m connectors.quickrun html https://portal.example.org/tenders \
        --set login.url=https://portal.example.org/login --set login.verify=dummy
    python -m connectors.quickrun ted --detail                 # also run fetch_detail per notice
    python -m connectors.quickrun egp --only individual        # e-GP individual consultancies
    python -m connectors.quickrun --check config/sources.yaml  # which sources work, which are broken

Results are printed in two groups, Individual and Firm (plus Unknown when the source gives no clue).

`--set key=value` changes the source's `config`; values are read as YAML (numbers, [lists], true),
dotted keys make nested blocks (login.url=...). The same keys go under `config:` in sources.yaml.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
from dataclasses import asdict, is_dataclass

import yaml

from connectors.registry import CONNECTORS, get_connector_class

# Ready-made settings: the API connectors work with no arguments.
PRESETS: dict[str, dict] = {
    "worldbank": {"url": "https://projects.worldbank.org/en/projects-operations/procurement",
                  "tier": "tier1_api", "config": {"countries": ["Bangladesh"], "max_pages": 3}},
    "ted": {"url": "https://ted.europa.eu", "tier": "tier1_api", "config": {"lookback_days": 60}},
    "contracts_finder": {"url": "https://www.contractsfinder.service.gov.uk", "tier": "tier1_api",
                         "config": {"keyword_filter": ["Bangladesh", "South Asia"], "max_pages": 3}},
    "grants_gov": {"url": "https://www.grants.gov", "tier": "tier1_api", "config": {"keywords": ["Bangladesh"]}},
    "ungm": {"url": "https://www.ungm.org/Public/Notice", "tier": "tier2_xhr",
             "config": {"countries": ["Bangladesh"], "max_pages": 10}},
    "egp": {"url": "https://www.eprocure.gov.bd/resources/common/AllTenders.jsp?h=t", "tier": "tier2_xhr",
            "config": {"natures": ["consulting"]}},
    "undp": {"url": "https://procurement-notices.undp.org/", "tier": "tier3_html", "config": {"countries": ["BGD"]}},
    "reliefweb": {"url": "https://reliefweb.int/jobs", "tier": "tier1_api",
                  "config": {"countries": ["Bangladesh"], "types": ["Consultancy"]}},
    "rss": {"tier": "tier1_rss", "config": {}},
    "html": {"tier": "tier3_html", "config": {}},
    "playwright": {"tier": "tier4_playwright", "config": {}},
}
NEEDS_URL = {"rss", "html", "playwright"}


def set_key(cfg: dict, dotted: str, raw: str) -> None:
    *parents, last = dotted.split(".")
    for p in parents:
        cfg = cfg.setdefault(p, {})
    cfg[last] = yaml.safe_load(raw) if raw != "" else ""


def build_source(name: str, url: str | None, sets: list[str]):
    from core.models import SourceConfig

    preset = PRESETS.get(name, {})
    cfg = json.loads(json.dumps(preset.get("config", {})))  # deep copy
    for item in sets:
        if "=" not in item:
            raise SystemExit(f"--set needs key=value, got {item!r}")
        set_key(cfg, *item.split("=", 1))
    fields = {"id": f"quick_{name}", "name": f"Quick run: {name}", "connector": name,
              "url": url or preset.get("url", ""), "tier": preset.get("tier"), "config": cfg,
              "type": "tender", "action": "keep", "enabled": True}
    try:
        return SourceConfig(**fields)
    except Exception as exc:  # the real SourceConfig may need more fields
        raise SystemExit(f"Could not build a SourceConfig ({exc}). Add the missing field to build_source().")


def as_dict(n) -> dict:
    if is_dataclass(n):
        d = asdict(n)
    elif hasattr(n, "model_dump"):
        d = n.model_dump()
    else:
        d = dict(vars(n))
    d["bidder_type"] = getattr(n, "bidder_type", None) or d.get("bidder_type") or "unknown"
    return d


async def run(name: str, url: str | None, sets: list[str], detail: bool) -> list[dict]:
    connector = get_connector_class(name)(build_source(name, url, sets))
    try:
        notices = await connector.fetch_list()
        if detail:
            notices = [await connector.fetch_detail(n) for n in notices]
    finally:
        session = getattr(connector, "session", None)
        if session is not None and hasattr(session, "aclose"):
            await session.aclose()
        elif session is not None and hasattr(session, "close"):
            res = session.close()
            if asyncio.iscoroutine(res):
                await res
    if not notices and getattr(connector, "empty_hint", None):
        print(f"Hint: {connector.empty_hint}", file=sys.stderr)
    return [as_dict(n) for n in notices]


def print_table(rows: list[dict]) -> None:
    for group in ("individual", "firm", "unknown"):
        part = [r for r in rows if (r.get("bidder_type") or "unknown") == group]
        if not part:
            continue
        print(f"\n=== {group.upper()} ({len(part)}) " + "=" * 50)
        for r in sorted(part, key=lambda r: r.get("deadline") or "9999"):
            title = (r.get("tender_name") or "")[:70]
            print(f"{(r.get('deadline') or '-'):<10}  {(r.get('org_name') or '')[:22]:<22}  {title}")
            print(f"{'':<10}  {r.get('source_url')}")
    with_dl = sum(1 for r in rows if r.get("deadline"))
    print(f"\n{len(rows)} notice(s), {with_dl} with a deadline")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m connectors.quickrun", description=__doc__.split("\n")[0])
    ap.add_argument("connector", nargs="?", help=f"one of: {', '.join(CONNECTORS)}")
    ap.add_argument("url", nargs="?", help="page or feed URL (needed for rss, html, playwright)")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="config setting (repeatable)")
    ap.add_argument("--detail", action="store_true", help="also fetch each notice's detail")
    ap.add_argument("--json", metavar="FILE", help="save results as JSON")
    ap.add_argument("--csv", metavar="FILE", help="save results as CSV")
    ap.add_argument("--list", action="store_true", help="show connectors and their presets")
    ap.add_argument("--only", choices=["individual", "firm", "unknown"], help="keep one group only")
    ap.add_argument("--check", metavar="SOURCES_YAML", help="test every source in a sources.yaml and report")
    a = ap.parse_args(argv)

    if a.check:
        from connectors.health import main as check_main

        check_main(a.check, a.csv)
        return

    if a.list or not a.connector:
        for name in CONNECTORS:
            p = PRESETS.get(name, {})
            need = "  <url> required" if name in NEEDS_URL else ""
            print(f"{name:<17} {json.dumps(p.get('config', {}))}{need}")
        return
    if a.connector not in CONNECTORS:
        raise SystemExit(f"Unknown connector {a.connector!r}. Run with --list to see the choices.")
    if a.connector in NEEDS_URL and not a.url:
        raise SystemExit(f"{a.connector} needs a URL: python -m connectors.quickrun {a.connector} https://...")

    rows = asyncio.run(run(a.connector, a.url, a.set, a.detail))
    if a.only:
        rows = [r for r in rows if (r.get("bidder_type") or "unknown") == a.only]
    print_table(rows)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, indent=2, default=str)
        print(f"Saved {a.json}")
    if a.csv:
        cols = ["bidder_type", "deadline", "published_date", "org_name", "tender_name", "ref_id", "source_url", "detail"]
        with open(a.csv, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows({**r, "detail": (r.get("detail") or "")[:500]} for r in rows)
        print(f"Saved {a.csv}")


if __name__ == "__main__":
    main()
