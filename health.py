"""Which sources work? Runs every enabled source in a sources.yaml once and says what is wrong.

    python -m connectors.quickrun --check config/sources.yaml [--csv health.csv]

Status per source:
  OK          notices found (count, how many have a deadline, individual / firm split)
  EMPTY       page opened but no notices: wrong link, list built by JavaScript, or nothing open
  BLOCKED     HTTP 401/403/429: the site refuses scripts -> try connector: playwright, or its RSS
  NOT_FOUND   HTTP 404/410: the link moved -> update url
  SERVER      HTTP 5xx: the site is down or overloaded -> retry later
  TIMEOUT     no answer in time -> raise timeout or use playwright
  SSL         certificate problem on the site -> report it; do not switch verification off
  DNS         the domain does not resolve -> the site is gone or the url is misspelt
  LOGIN       a login block failed -> check env vars and success_text
  ERROR       anything else (message shown)
"""
from __future__ import annotations

import asyncio
import csv
import re
from pathlib import Path

ADVICE = {
    "EMPTY": "open the link: is it the tender list? JS-built list -> connector: playwright; or use its RSS",
    "BLOCKED": "site refuses scripts: try connector: playwright, an RSS feed, or another page of the site",
    "NOT_FOUND": "page moved: find the current tender page and update url",
    "SERVER": "site error: retry later; disable if it stays down",
    "TIMEOUT": "slow site: set config.timeout_ms / use playwright, or retry later",
    "SSL": "the site's certificate is broken; tell the site owner, keep checking by hand",
    "DNS": "domain does not resolve: site gone or url misspelt",
    "LOGIN": "check the login env vars, field names and success_text",
}


def classify_error(exc: Exception) -> str:
    name, msg = type(exc).__name__, str(exc)
    code = getattr(getattr(exc, "response", None), "status_code", None) or getattr(exc, "status", None)
    if code is None:
        m = re.search(r"\b([45]\d\d)\b", msg)
        code = int(m.group(1)) if m and ("status" in msg.lower() or "http" in msg.lower()) else None
    if "LoginError" in name:
        return "LOGIN"
    if code in (401, 403, 429):
        return "BLOCKED"
    if code in (404, 410):
        return "NOT_FOUND"
    if code and 500 <= int(code) < 600:
        return "SERVER"
    low = f"{name} {msg}".lower()
    if "timeout" in low or "timed out" in low:
        return "TIMEOUT"
    if "ssl" in low or "certificate" in low:
        return "SSL"
    if "getaddrinfo" in low or "name or service" in low or "nodename" in low or "dns" in low:
        return "DNS"
    return "ERROR"


async def check_one(src, timeout: float) -> dict:
    from connectors.registry import get_connector_class

    row = {"id": src.id, "connector": src.connector, "url": src.url}
    conn = None
    try:
        conn = get_connector_class(src.connector)(src)
        notices = await asyncio.wait_for(conn.fetch_list(), timeout)
        kinds = [getattr(n, "bidder_type", None) or "unknown" for n in notices]
        row.update(status="OK" if notices else "EMPTY", notices=len(notices),
                   with_deadline=sum(1 for n in notices if n.deadline),
                   individual=kinds.count("individual"), firm=kinds.count("firm"),
                   note=(getattr(conn, "empty_hint", None) or ADVICE["EMPTY"]) if not notices else "")
    except asyncio.TimeoutError:
        row.update(status="TIMEOUT", note=ADVICE["TIMEOUT"])
    except Exception as exc:  # report, never stop the run
        status = classify_error(exc)
        row.update(status=status, note=f"{ADVICE.get(status, '')} [{type(exc).__name__}: {" ".join(str(exc).split())[:150]}]".strip())
    finally:
        session = getattr(conn, "session", None)
        close = getattr(session, "aclose", None) or getattr(session, "close", None)
        if close:
            try:
                res = close()
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass
    return row


async def check_all(path: str, timeout: float = 120, parallel: int = 6) -> list[dict]:
    from connectors.registry import load_sources

    sources = [s for s in load_sources(Path(path), include_candidates=False)
               if s.connector and s.action in ("keep", "separate_job") and (s.enabled or s.type == "job")]
    sem = asyncio.Semaphore(parallel)

    async def guarded(s):
        async with sem:
            return await check_one(s, timeout)

    return await asyncio.gather(*(guarded(s) for s in sources))


def main(path: str, csv_path: str | None = None) -> None:
    rows = asyncio.run(check_all(path))
    order = ["OK", "EMPTY", "BLOCKED", "NOT_FOUND", "SERVER", "TIMEOUT", "SSL", "DNS", "LOGIN", "ERROR"]
    rows.sort(key=lambda r: (order.index(r["status"]), r["id"]))
    for r in rows:
        extra = (f"{r['notices']} notices, {r['with_deadline']} with deadline, "
                 f"{r['individual']} individual / {r['firm']} firm") if r["status"] == "OK" else r.get("note", "")
        print(f"{r['status']:<9} {r['id'][:28]:<28} {extra}")
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in order}
    print("\n" + ", ".join(f"{k}: {v}" for k, v in counts.items() if v))
    if csv_path:
        cols = ["status", "id", "connector", "url", "notices", "with_deadline", "individual", "firm", "note"]
        with open(csv_path, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        print(f"Saved {csv_path}")
