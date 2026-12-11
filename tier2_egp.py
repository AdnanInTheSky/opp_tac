"""Tier 2: Bangladesh e-GP (www.eprocure.gov.bd) live tenders. Public, no login. Verified live 2026-12-11.

The portal's Advanced Search (/resources/common/AllTenders.jsp) posts a form to
/TenderDetailsServlet (funName=AllTenders) and gets back HTML table rows:
  S.No | Tender ID, Ref No, Status | Nature, Title | Ministry, Division, Organization, PE |
  Type, Method | Published, Closing (dd-Mon-yyyy hh:mm)
A tender opens at /resources/common/ViewTender.jsp?id=<Tender ID>&h=t.

config (all optional):
  natures: [consulting]     goods | works | consulting (= Intellectual & Professional Services) |
                            physical_services | all       (default: consulting)
  methods: []               e.g. [IC] for Individual Consultant only; [QCBS, LCS, SFB] for firms
  page_size: 100
  max_pages: 10
Individual / Firm comes straight from the method: IC = individual, everything else = firm.
"""
from __future__ import annotations

from core.base_connector import BaseConnector
from core.models import RawNotice
from core.normalizer import clean_text

from connectors.deadlines import parse_date
from connectors.postprocess import set_bidder_type
from connectors.tier2_ungm import cookie_header

BASE = "https://www.eprocure.gov.bd"
SEARCH_PAGE = f"{BASE}/resources/common/AllTenders.jsp?h=t"
NATURES = {"goods": "1", "works": "2", "consulting": "3", "services": "3", "physical_services": "4", "all": ""}
METHODS = {"RFQ": "1", "OTM": "2", "LTM": "3", "TSTM": "5", "QCBS": "6", "LCS": "7", "SFB": "8", "DC": "9",
           "SBCQ": "10", "SSS": "11", "IC": "12", "CSO": "13", "DPM": "14", "OSTETM": "15", "RFQU": "16", "RFQL": "17"}
METHOD_NAMES = {"IC": "Individual Consultant", "QCBS": "Quality and Cost Based Selection", "LCS": "Least Cost Selection",
                "SFB": "Selection under Fixed Budget", "SBCQ": "Selection Based on Consultants' Qualifications",
                "SSS": "Single Source Selection", "CSO": "Community Service Organisation", "OTM": "Open Tendering Method",
                "LTM": "Limited Tendering Method", "RFQ": "Request for Quotation", "DPM": "Direct Procurement Method"}


def _lines(td) -> list[str]:
    return [x for x in (clean_text(s).strip(" ,") for s in td.get_text("\n").split("\n")) if x]


class EGPConnector(BaseConnector):
    tier = "tier2_xhr"
    timeout = 90  # the portal is slow

    async def fetch_list(self) -> list[RawNotice]:
        cfg = self.source.config or {}
        page = await self.get(SEARCH_PAGE)
        headers = {"Referer": SEARCH_PAGE, "X-Requested-With": "XMLHttpRequest"}
        if cookie_header(page):
            headers["Cookie"] = cookie_header(page)
        natures = [NATURES[str(n).lower()] for n in (cfg.get("natures") or ["consulting"])]
        methods = [METHODS[str(m).upper()] for m in (cfg.get("methods") or [])] or ["0"]
        size, max_pages = int(cfg.get("page_size", 100)), int(cfg.get("max_pages", 10))
        out: dict[str, RawNotice] = {}
        for nature in natures:
            for method in methods:
                for page_no in range(1, max_pages + 1):
                    form = {"funName": "AllTenders", "viewType": "Live", "departmentId": "", "office": "",
                            "procNature": nature, "procType": "", "procMethod": method, "budgetType": "",
                            "tenderId": "", "refNo": "", "pubDtFrm": "", "pubDtTo": "", "closeDtFrm": "",
                            "closeDtTo": "", "cpvCategory": "", "isFrame": "", "pageNo": str(page_no),
                            "size": str(size), "h": "t"}
                    resp = await self.post(f"{BASE}/TenderDetailsServlet", data=form, headers=headers)
                    rows, total_pages = self.parse(resp.text)
                    for n in rows:
                        out.setdefault(n.ref_id, n)
                    if not rows or page_no >= total_pages:
                        break
        return list(out.values())

    def parse(self, html: str) -> tuple[list[RawNotice], int]:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        tp = soup.find("input", id="totalPages")
        total_pages = int(tp["value"]) if tp and str(tp.get("value", "")).isdigit() else 1
        out = []
        for tr in soup.find_all("tr"):
            tds = tr.find_all("td", recursive=False)
            if len(tds) < 6:
                continue
            id_in = tds[2].find("input", attrs={"name": "id"})
            ids = _lines(tds[1])
            tender_id = (id_in.get("value") if id_in else None) or (ids[0] if ids else "")
            if not tender_id.isdigit():
                continue
            brief = tds[2].find(id=lambda v: v and v.startswith("tenderBrief"))
            title = clean_text(brief.get_text(" ")) if brief else " ".join(_lines(tds[2])[1:])
            nature = (_lines(tds[2]) or [""])[0]
            org = _lines(tds[3])
            type_method = _lines(tds[4])
            method = type_method[-1] if type_method else ""
            dates = _lines(tds[5])
            n = RawNotice(
                source_id=self.source.id,
                org_name=" / ".join(org[2:4]) or (org[-1] if org else "e-GP Bangladesh"),
                tender_name=title or f"e-GP tender {tender_id}",
                source_url=f"{BASE}/resources/common/ViewTender.jsp?id={tender_id}&h=t",
                ref_id=tender_id,
                published_date=parse_date(dates[0]) if dates else None,
                deadline=parse_date(dates[1]) if len(dates) > 1 else None,
                detail=" | ".join(x for x in [
                    f"Nature: {nature}", f"Method: {method} ({METHOD_NAMES.get(method, method)})",
                    f"Type: {type_method[0]}" if len(type_method) > 1 else "",
                    f"Ref: {ids[1]}" if len(ids) > 1 else "", f"Procuring entity: {', '.join(org)}"] if x),
            )
            set_bidder_type(n, "individual" if method == "IC" else "firm")
            out.append(n)
        return out, total_pages
