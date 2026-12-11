"""Tier 3: UNDP Procurement Notices (procurement-notices.undp.org). Static HTML. Verified live 2026-12-11.

Each notice is an `a.vacanciesTable__row` with spans: Title | Ref No | Office/Country | Process |
Deadline ("18-Dec-26 12:00 PM (New York time)") | Posted.
The page's own country filter is not reliable, so rows are filtered on the office code here.
Process "IC - Individual contractor" = individual consultancy; RFP / RFQ / ITB = firms.

config (all optional):
  countries: [BGD]     UNDP office codes (as in "UNDP-BGD/BANGLADESH"); [] = all countries
  url: page to read (default search.cfm?cur_country_id=<first country>)
"""
from __future__ import annotations

from urllib.parse import urljoin

from core.base_connector import BaseConnector
from core.models import RawNotice
from core.normalizer import clean_text

from connectors.deadlines import parse_date
from connectors.postprocess import set_bidder_type

BASE = "https://procurement-notices.undp.org/"


class UNDPConnector(BaseConnector):
    tier = "tier3_html"

    async def fetch_list(self) -> list[RawNotice]:
        cfg = self.source.config or {}
        countries = [str(c).upper() for c in cfg.get("countries", ["BGD"])]
        url = cfg.get("url") or (f"{BASE}search.cfm?cur_country_id={countries[0]}" if countries else BASE)
        resp = await self.get(url)
        return self.parse(resp.text, countries)

    def parse(self, html: str, countries: list[str]) -> list[RawNotice]:
        from bs4 import BeautifulSoup

        out, seen = [], set()
        for row in BeautifulSoup(html, "html.parser").select("a.vacanciesTable__row[href]"):
            cells = [clean_text(s.get_text(" ")) for s in row.select("div.vacanciesTable__cell > span")]
            if len(cells) < 6 or not cells[0]:
                continue
            title, ref, office, process, deadline, posted = cells[:6]
            if countries and not any(f"-{c}/" in office.upper() or office.upper().endswith(f"-{c}") for c in countries):
                continue
            url = urljoin(BASE, row["href"])
            if url in seen:
                continue
            seen.add(url)
            n = RawNotice(
                source_id=self.source.id, org_name=f"UNDP / {office.split('/')[-1].title()}", tender_name=title,
                source_url=url, ref_id=ref or url, published_date=parse_date(posted), deadline=parse_date(deadline),
                detail=f"{process} | Ref: {ref} | Office: {office} | Deadline: {deadline}")
            p = process.upper()
            set_bidder_type(n, "individual" if p.startswith("IC") else "firm" if p[:3] in ("RFP", "RFQ", "ITB") else "unknown")
            out.append(n)
        return out
