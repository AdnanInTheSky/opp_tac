"""Tier 1: generic RSS/Atom connector (feedparser). Configure `config.feed_url` per source."""
from __future__ import annotations

import feedparser

from core.base_connector import BaseConnector
from core.models import RawNotice
from core.normalizer import clean_text, normalize_date


class RSSConnector(BaseConnector):
    tier = "tier1_rss"

    async def fetch_list(self) -> list[RawNotice]:
        url = self.source.config.get("feed_url") or self.source.url
        resp = await self.get(url)
        feed = feedparser.parse(resp.content)
        if feed.bozo and not feed.entries:
            raise RuntimeError(f"Not a valid RSS/Atom feed: {feed.bozo_exception}")
        out = []
        for e in feed.entries:
            summary = e.get("summary") or ""
            out.append(RawNotice(
                source_id=self.source.id,
                org_name=self.source.org_name or self.source.name,
                tender_name=clean_text(e.get("title") or ""),
                source_url=e.get("link") or url,
                ref_id=e.get("id") or e.get("link"),
                published_date=normalize_date(e.get("published") or e.get("updated")),
                html=summary if "<" in summary else None,
                detail="" if "<" in summary else clean_text(summary),
            ))
        return out
