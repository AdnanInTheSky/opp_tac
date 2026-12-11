"""Tier 1: World Bank official Procurement Notices API (verified live 2026-12-02).

Endpoint: https://search.worldbank.org/api/v2/procnotices?format=json
Verified response keys: procnotices[].id, notice_type, noticedate, notice_status,
submission_deadline_date, project_ctry_name, project_id, project_name, bid_reference_no,
bid_description, procurement_group, procurement_method_name, contact_organization,
submission_date, notice_text (HTML).
"""
from __future__ import annotations

from datetime import date

from core.base_connector import BaseConnector
from core.models import RawNotice
from core.normalizer import normalize_date

API = "https://search.worldbank.org/api/v2/procnotices"
NOTICE_URL = "https://projects.worldbank.org/en/projects-operations/procurement-detail/{id}"


class WorldBankConnector(BaseConnector):
    tier = "tier1_api"

    async def fetch_list(self) -> list[RawNotice]:
        cfg = self.source.config
        countries = cfg.get("countries", ["Bangladesh"])
        consulting_only_outside = set(cfg.get("consulting_only_countries", []))
        rows = int(cfg.get("rows", 100))
        today = date.today().isoformat()
        out: dict[str, RawNotice] = {}
        for country in countries:
            params = {"format": "json", "rows": rows, "os": 0, "srt": "submission_date", "order": "desc",
                      "countryshortname_exact": country}
            resp = await self.get(API, params=params)
            for n in (resp.json().get("procnotices") or []):
                if country in consulting_only_outside and n.get("procurement_group") != "CS":
                    continue
                deadline = normalize_date(n.get("submission_deadline_date"))
                if deadline and deadline < today:
                    continue
                nid = n.get("id")
                if not nid or nid in out:
                    continue
                title = (n.get("bid_description") or n.get("project_name") or "").strip()
                header = " | ".join(x for x in [n.get("notice_type"), n.get("procurement_method_name"),
                                                f"Project: {n.get('project_name')} ({n.get('project_id')})",
                                                f"Country: {n.get('project_ctry_name')}"] if x)
                out[nid] = RawNotice(
                    source_id=self.source.id,
                    org_name=f"World Bank / {n.get('contact_organization') or n.get('project_ctry_name') or ''}".strip(" /"),
                    tender_name=title,
                    ref_id=nid,
                    source_url=NOTICE_URL.format(id=nid),
                    published_date=normalize_date(n.get("submission_date") or n.get("noticedate")),
                    deadline=deadline,
                    detail=header,
                    html=n.get("notice_text") or None,
                )
        return list(out.values())

    async def fetch_detail(self, notice: RawNotice) -> RawNotice:
        # notice_text from the API already contains the full notice; no extra request.
        from core.extractor import find_document_links, html_to_text

        if notice.html:
            body = html_to_text(notice.html)
            notice.attachment_urls = find_document_links(notice.html, notice.source_url)
            notice.detail = f"{notice.detail}\n\n{body}".strip()
            notice.html = None
        return notice
