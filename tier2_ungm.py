"""Tier 2: UNGM public notice search (the site's own XHR). Verified live 2026-12-11.

How the site's search works (captured from the browser):
  1. GET  /Public/Notice                -> sets the `__RequestVerificationToken` COOKIE and has the
                                           same-named hidden <input> with the form token.
  2. POST /Public/Notice/Search (JSON)  -> needs BOTH the cookie and the form token sent in a header
                                           named `RequestVerificationToken` (no leading underscores).
                                           PageSize above 15 is rejected with HTTP 400.
  The response is an HTML fragment: one `div.tableRow.dataRow[data-noticeid]` per notice.

Why the old version returned HTTP 400: wrong header name (`__RequestVerificationToken`), PageSize 50,
and an extra `NoticeSearchTotalLabelId` field. It also took the title from the link text, which is
only an icon ("Open in a new window").

config (all optional):
  countries:   ["Bangladesh"]        names as shown on UNGM; turned into UNGM's numeric ids
  keywords:    ["health"]            one search per keyword (title search); omit for all notices
  notice_types: []                   e.g. ["IndividualConsultant"] (individual consultancies only),
                                     ["RequestForEoi", "RequestForProposal", "InvitationToBid"]
  max_pages:   20                    15 notices per page
  payload:     {}                    raw overrides for the search body
"""
from __future__ import annotations

import re
from datetime import date
from urllib.parse import urljoin

from core.base_connector import BaseConnector
from core.models import RawNotice
from core.normalizer import clean_text, normalize_date

from connectors.classify import bidder_type
from connectors.postprocess import set_bidder_type

BASE = "https://www.ungm.org"
PAGE_SIZE = 15  # the server rejects anything larger
TOKEN_RE = re.compile(r'name="__RequestVerificationToken"[^>]*value="([^"]+)"')
DEFAULT_PAYLOAD = {
    "PageIndex": 0, "PageSize": PAGE_SIZE, "Title": "", "Description": "", "Reference": "",
    "PublishedFrom": "", "PublishedTo": "", "DeadlineFrom": "", "DeadlineTo": "",
    "Countries": [], "Agencies": [], "UNSPSCs": [], "NoticeTypes": [],
    "SortField": "DatePublished", "SortAscending": False, "isPicker": False,
    "IsSustainable": False, "IsActive": True, "NoticeDisplayType": None, "TypeOfCompetitions": [],
}


def cookie_header(resp) -> str:
    """'a=1; b=2' from a response's cookies (works for httpx and aiohttp responses)."""
    jar = getattr(resp, "cookies", None)
    if not jar or not hasattr(jar, "items"):
        return ""
    return "; ".join(f"{k}={getattr(v, 'value', v)}" for k, v in jar.items())


def country_ids(page_html: str) -> dict[str, str]:
    """{'bangladesh': '2309', 'bd': '2309', ...} from the country <select> on /Public/Notice."""
    from bs4 import BeautifulSoup

    out = {}
    sel = BeautifulSoup(page_html, "html.parser").find("select", id="selNoticeCountry")
    for opt in (sel.find_all("option") if sel else []):
        val, name = opt.get("value"), clean_text(opt.get_text(" "))
        if not val or not name:
            continue
        out[name.lower()] = val
        for alt in (opt.get("data-alternative-spellings") or "").split()[:1]:  # ISO code, e.g. BD
            out.setdefault(alt.lower(), val)
    return out


class UNGMConnector(BaseConnector):
    tier = "tier2_xhr"

    async def fetch_list(self) -> list[RawNotice]:
        cfg = self.source.config or {}
        page = await self.get(f"{BASE}/Public/Notice")
        m = TOKEN_RE.search(page.text)
        if not m:
            raise RuntimeError("UNGM: no __RequestVerificationToken on /Public/Notice (page layout changed?)")
        headers = {"RequestVerificationToken": m.group(1), "X-Requested-With": "XMLHttpRequest",
                   "Referer": f"{BASE}/Public/Notice", "Content-Type": "application/json"}
        cookies = cookie_header(page)
        if cookies:  # harmless if the HTTP client already keeps cookies; required if it does not
            headers["Cookie"] = cookies

        ids = country_ids(page.text) if cfg.get("countries") else {}
        missing = [c for c in cfg.get("countries", []) if str(c).lower() not in ids and not str(c).isdigit()]
        if missing:
            raise RuntimeError(f"UNGM: unknown country name(s) {missing}; use the name shown on ungm.org")
        countries = [str(c) if str(c).isdigit() else ids[str(c).lower()] for c in cfg.get("countries", [])]

        base_payload = {**DEFAULT_PAYLOAD, "Countries": countries, "NoticeTypes": cfg.get("notice_types", []),
                        "DeadlineFrom": date.today().strftime("%d-%b-%Y"), **(cfg.get("payload") or {})}
        base_payload["PageSize"] = min(int(base_payload.get("PageSize") or PAGE_SIZE), PAGE_SIZE)
        max_pages = int(cfg.get("max_pages", 20))
        out: dict[str, RawNotice] = {}
        for kw in cfg.get("keywords") or [""]:
            for i in range(max_pages):
                body = {**base_payload, "PageIndex": i, "Title": kw}
                resp = await self.post(f"{BASE}/Public/Notice/Search", json=body, headers=headers)
                rows = self.parse(resp.text)
                for n in rows:
                    out.setdefault(n.ref_id, n)
                if len(rows) < base_payload["PageSize"]:
                    break  # last page
        return list(out.values())

    def parse(self, html: str) -> list[RawNotice]:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        out = []
        for row in soup.select("div.tableRow[data-noticeid]"):
            nid = row["data-noticeid"]
            title_n = row.select_one(".resultTitle .ungm-title") or row.select_one(".resultTitle")
            title = clean_text(title_n.get_text(" ")) if title_n else ""
            if not title:
                continue
            cells = [clean_text(c.get_text(" ")) for c in row.select("div[role=cell]")]
            dl = row.select_one(".deadline span")
            agency = row.select_one(".resultAgency")
            ref = row.select_one('[data-description="Reference"]')
            # cell order on the site: buttons, title, deadline, published, agency, type, reference, country
            published = cells[3] if len(cells) > 3 else None
            ntype = cells[5] if len(cells) > 5 else ""
            country = cells[7] if len(cells) > 7 else ""
            agency_txt = clean_text(agency.get_text(" ")) if agency else ""
            notice = RawNotice(
                source_id=self.source.id,
                org_name=f"UNGM / {agency_txt}" if agency_txt else "UNGM",
                tender_name=title,
                source_url=urljoin(BASE, f"/Public/Notice/{nid}"),
                ref_id=nid,
                published_date=normalize_date(published),
                deadline=normalize_date(clean_text(dl.get_text(" ")).split("(")[0]) if dl else None,
                detail=" | ".join(x for x in [ntype, f"Ref: {clean_text(ref.get_text(' '))}" if ref else "",
                                              f"Country: {country}" if country else ""] if x),
            )
            # "Call for individual consultants" = individual; bids, RFQs, RFPs, partner calls = firm
            set_bidder_type(notice, bidder_type(title, "", ntype))
            out.append(notice)
        return out
