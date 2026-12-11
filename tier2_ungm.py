"""Tier 2: UNGM public notice search (XHR).

STATUS: needs_local_verification. On 2026-12-02 a plain POST to /Public/Notice/Search
returned HTTP 400 even with the anti-forgery token taken from /Public/Notice. The flow below
(GET page -> read __RequestVerificationToken -> POST JSON) mirrors the browser request;
confirm the payload in your browser DevTools (Network tab) and adjust `config.payload`
in config/sources.yaml. The response is an HTML fragment, parsed by link harvesting of
/Public/Notice/<id> anchors (no guessed CSS classes). The ILO UNGM feed source
(ilo_ungm_feed, verified) already covers ILO notices published on UNGM.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from core.base_connector import BaseConnector
from core.models import RawNotice
from core.normalizer import clean_text
from connectors.tier3_html_generic import DEADLINE_RE
from core.normalizer import normalize_date

BASE = "https://www.ungm.org"
TOKEN_RE = re.compile(r'name="__RequestVerificationToken"[^>]*value="([^"]+)"')
DEFAULT_PAYLOAD = {
    "PageIndex": 0, "PageSize": 50, "Title": "", "Description": "", "Reference": "",
    "PublishedFrom": "", "PublishedTo": "", "DeadlineFrom": "", "DeadlineTo": "",
    "Countries": [], "Agencies": [], "UNSPSCs": [], "NoticeTypes": [],
    "SortField": "DatePublished", "SortAscending": False, "isPicker": False,
    "IsSustainable": False, "IsActive": True, "NoticeDisplayType": None,
    "NoticeSearchTotalLabelId": "noticeSearchTotal", "TypeOfCompetitions": [],
}


class UNGMConnector(BaseConnector):
    tier = "tier2_xhr"

    async def fetch_list(self) -> list[RawNotice]:
        page = await self.get(f"{BASE}/Public/Notice")
        m = TOKEN_RE.search(page.text)
        headers = {"X-Requested-With": "XMLHttpRequest", "Referer": f"{BASE}/Public/Notice"}
        if m:
            headers["__RequestVerificationToken"] = m.group(1)
        payload = {**DEFAULT_PAYLOAD, **(self.source.config.get("payload") or {})}
        resp = await self.post(f"{BASE}/Public/Notice/Search", json=payload, headers=headers)
        return self.parse(resp.text)

    def parse(self, html: str) -> list[RawNotice]:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        out, seen = [], set()
        for a in soup.find_all("a", href=re.compile(r"/Public/Notice/\d+", re.I)):
            url = urljoin(BASE, a["href"])
            title = clean_text(a.get_text(" "))
            if not title or url in seen:
                continue
            seen.add(url)
            row = a.find_parent(["tr", "div"]) or a.parent
            ctx = clean_text(row.get_text(" ")) if row else ""
            dm = DEADLINE_RE.search(ctx)
            out.append(RawNotice(source_id=self.source.id, org_name="UNGM", tender_name=title,
                                 source_url=url, ref_id=url.rsplit("/", 1)[-1],
                                 deadline=normalize_date(dm.group(1)) if dm else None, detail=ctx))
        return out
