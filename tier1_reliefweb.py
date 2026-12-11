"""Tier 1: ReliefWeb jobs API v2 - consultancy posts (mostly individual consultancies).

NEEDS an approved `appname`: ReliefWeb rejects unknown ones (HTTP 403, checked 2026-12-11).
Request one free at https://apidoc.reliefweb.int/#appname, then set config.appname.
Not yet run against the live API (no approved appname available when written).

config:
  appname: your-approved-appname   (required)
  countries: [Bangladesh]
  types: [Consultancy]             ReliefWeb job types; add "Job" to include staff posts
  limit: 100, max_pages: 5
"""
from __future__ import annotations

from core.base_connector import BaseConnector
from core.models import RawNotice
from core.normalizer import clean_text

from connectors.classify import FIRM, INDIVIDUAL, TITLE_FIRM
from connectors.postprocess import set_bidder_type

API = "https://api.reliefweb.int/v2/jobs"


class ReliefWebConnector(BaseConnector):
    tier = "tier1_api"

    async def fetch_list(self) -> list[RawNotice]:
        cfg = self.source.config or {}
        if not cfg.get("appname"):
            raise RuntimeError("ReliefWeb needs config.appname (request one at https://apidoc.reliefweb.int/#appname)")
        limit, out = min(int(cfg.get("limit", 100)), 1000), {}
        for page in range(int(cfg.get("max_pages", 5))):
            body = {
                "filter": {"operator": "AND", "conditions": [
                    {"field": "country.name", "value": cfg.get("countries", ["Bangladesh"]), "operator": "OR"},
                    {"field": "type.name", "value": cfg.get("types", ["Consultancy"]), "operator": "OR"}]},
                "fields": {"include": ["title", "url_alias", "url", "date.created", "date.closing",
                                       "source.shortname", "source.name", "type.name", "body"]},
                "sort": ["date.created:desc"], "limit": limit, "offset": page * limit,
            }
            data = (await self.post(API, params={"appname": cfg["appname"]}, json=body)).json()
            items = data.get("data") or []
            for it in items:
                f = it.get("fields") or {}
                src = (f.get("source") or [{}])[0]
                title = clean_text(f.get("title") or "")
                n = RawNotice(
                    source_id=self.source.id, org_name=src.get("shortname") or src.get("name") or "ReliefWeb",
                    tender_name=title, source_url=f.get("url_alias") or f.get("url") or "https://reliefweb.int/jobs",
                    ref_id=str(it.get("id")), published_date=(f.get("date") or {}).get("created", "")[:10] or None,
                    deadline=(f.get("date") or {}).get("closing", "")[:10] or None,
                    detail=clean_text(f.get("body") or "")[:4000])
                set_bidder_type(n, FIRM if TITLE_FIRM.search(title) else INDIVIDUAL)
                out[n.ref_id] = n
            if len(items) < limit or (page + 1) * limit >= int(data.get("totalCount") or 0):
                break
        return list(out.values())
