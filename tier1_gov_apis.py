"""Tier 1: official public government APIs (all verified live 2026-12-02).

* EU TED Search API v3   POST https://api.ted.europa.eu/v3/notices/search
* UK Contracts Finder    GET  https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search
* USA Grants.gov         POST https://api.grants.gov/v1/api/search2

Pagination (checked live 2026-12-11): TED `page` (1-based, limit <= 250, stops at totalNoticeCount);
Contracts Finder follows `links.next`; Grants.gov `startRecordNum` (stops at hitCount).
Every connector takes `max_pages` in its config.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from core.base_connector import BaseConnector
from core.models import RawNotice
from core.normalizer import clean_text, normalize_date


def _lang(value, pref=("eng", "ENG", "en")):
    """TED returns multilingual dicts {lang: str|list}."""
    if isinstance(value, dict):
        for p in pref:
            if p in value:
                return _lang(value[p])
        return _lang(next(iter(value.values()), ""))
    if isinstance(value, list):
        return _lang(value[0]) if value else ""
    return value or ""


class TEDConnector(BaseConnector):
    tier = "tier1_api"
    API = "https://api.ted.europa.eu/v3/notices/search"
    FIELDS = ["publication-number", "notice-title", "buyer-name", "publication-date",
              "deadline-receipt-tender-date-lot", "place-of-performance"]

    async def fetch_list(self) -> list[RawNotice]:
        cfg = self.source.config
        since = (date.today() - timedelta(days=int(cfg.get("lookback_days", 60)))).strftime("%Y%m%d")
        limit = min(int(cfg.get("limit", 100)), 250)  # API maximum per page is 250
        out, seen = [], set()
        for q in cfg.get("queries", ["place-of-performance=BGD AND publication-date>={since}"]):
            notices = []
            for page in range(1, int(cfg.get("max_pages", 10)) + 1):
                body = {"query": q.format(since=since), "fields": self.FIELDS, "limit": limit, "page": page}
                data = (await self.post(self.API, json=body)).json()
                batch = data.get("notices", [])
                notices += batch
                if len(batch) < limit or page * limit >= int(data.get("totalNoticeCount") or 0):
                    break
            for n in notices:
                pub = n.get("publication-number")
                if not pub or pub in seen:
                    continue
                seen.add(pub)
                title = clean_text(_lang(n.get("notice-title"))) or f"TED notice {pub}"
                places = n.get("place-of-performance") or []
                out.append(RawNotice(
                    source_id=self.source.id,
                    org_name=clean_text(_lang(n.get("buyer-name"))) or "EU / TED",
                    tender_name=title,
                    ref_id=pub,
                    source_url=f"https://ted.europa.eu/en/notice/-/detail/{pub}",
                    published_date=normalize_date(_lang(n.get("publication-date"))),
                    deadline=normalize_date(_lang(n.get("deadline-receipt-tender-date-lot"))),
                    detail=f"{title}. Place of performance: {', '.join(map(str, places))}",
                ))
        return out

    async def fetch_detail(self, notice: RawNotice) -> RawNotice:
        return notice  # TED detail pages are JS-rendered; title + metadata used for scoring


class ContractsFinderConnector(BaseConnector):
    tier = "tier1_api"
    API = "https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search"
    timeout = 60

    async def fetch_list(self) -> list[RawNotice]:
        cfg = self.source.config
        since = (date.today() - timedelta(days=int(cfg.get("lookback_days", 14)))).strftime("%Y-%m-%dT00:00:00Z")
        kw = [k.lower() for k in cfg.get("keyword_filter", [])]
        kw_re = re.compile("|".join(r"\b" + re.escape(k) + r"\b" for k in kw), re.I) if kw else None
        params = {"stages": "tender", "limit": int(cfg.get("limit", 100)), "publishedFrom": since}
        url, pages, out = self.API, 0, []
        today = date.today().isoformat()
        while url and pages < int(cfg.get("max_pages", 5)):
            resp = await self.get(url, params=params if pages == 0 else None)
            data = resp.json()
            for rel in data.get("releases", []):
                t = rel.get("tender") or {}
                title, desc = t.get("title") or "", t.get("description") or ""
                if kw_re and not kw_re.search(f"{title} {desc}"):
                    continue
                deadline = normalize_date((t.get("tenderPeriod") or {}).get("endDate"))
                if deadline and deadline < today:
                    continue
                ocid = rel.get("ocid") or ""
                guid = ocid.split("-", 2)[-1] if ocid.startswith("ocds-") else ""
                link = f"https://www.contractsfinder.service.gov.uk/Notice/{guid}" if guid else self.source.url
                out.append(RawNotice(
                    source_id=self.source.id,
                    org_name=(rel.get("buyer") or {}).get("name") or "UK Government",
                    tender_name=clean_text(title),
                    ref_id=ocid or rel.get("id"),
                    source_url=link,
                    published_date=normalize_date(rel.get("date")),
                    deadline=deadline,
                    detail=clean_text(desc),
                ))
            url = (data.get("links") or {}).get("next")
            pages += 1
        return out

    async def fetch_detail(self, notice: RawNotice) -> RawNotice:
        return notice  # OCDS description is the full notice text


class GrantsGovConnector(BaseConnector):
    tier = "tier1_api"
    API = "https://api.grants.gov/v1/api/search2"

    async def fetch_list(self) -> list[RawNotice]:
        cfg = self.source.config
        out = {}
        rows = int(cfg.get("rows", 50))
        for kw in cfg.get("keywords", ["Bangladesh"]):
            hits = []
            for page in range(int(cfg.get("max_pages", 10))):
                body = {"keyword": kw, "oppStatuses": "forecasted|posted", "rows": rows, "startRecordNum": page * rows}
                data = (await self.post(self.API, json=body)).json().get("data") or {}
                batch = data.get("oppHits") or []
                hits += batch
                if len(batch) < rows or (page + 1) * rows >= int(data.get("hitCount") or 0):
                    break
            for h in hits:
                oid = str(h.get("id"))
                if oid in out:
                    continue
                out[oid] = RawNotice(
                    source_id=self.source.id,
                    org_name=h.get("agency") or h.get("agencyCode") or "US Government",
                    tender_name=clean_text(h.get("title")),
                    ref_id=h.get("number") or oid,
                    source_url=f"https://www.grants.gov/search-results-detail/{oid}",
                    published_date=normalize_date(h.get("openDate")),
                    deadline=normalize_date(h.get("closeDate")),
                    detail=f"{h.get('title')}. Agency: {h.get('agency')}. Status: {h.get('oppStatus')}. Search keyword: {kw}",
                )
        return list(out.values())

    async def fetch_detail(self, notice: RawNotice) -> RawNotice:
        return notice  # detail page is a JS app; list metadata used
