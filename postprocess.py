"""Clean-up applied to every connector's results (wired in by registry.get_connector_class).

After fetch_list:   fill missing deadlines from the text, tag Individual / Firm, drop results that
                    are not relevant (config.relevance, see classify.is_relevant) and, unless
                    config.keep_expired is true, notices whose deadline has passed.
After fetch_detail: try again to find a deadline and re-tag with the fuller detail text.

The tag is stored on the notice as `bidder_type` ("individual" / "firm" / "unknown"). For it to
reach the database and the dashboard, RawNotice in core/models.py needs that field:
    bidder_type: str = "unknown"
A connector that knows the answer from the source (e-GP method "IC" ...) sets it itself via
set_bidder_type(); finalize() never overrides a known tag.
"""
from __future__ import annotations

import logging
import re
from datetime import date
from functools import lru_cache

from connectors.classify import UNKNOWN, bidder_type, is_relevant
from connectors.deadlines import find_deadline

log = logging.getLogger(__name__)
_warned = False


def set_bidder_type(notice, value: str) -> None:
    global _warned
    try:
        setattr(notice, "bidder_type", value)
    except Exception:  # model without the field: tag cannot be stored until core/models.py has it
        if not _warned:
            log.warning("RawNotice has no bidder_type field; add `bidder_type: str = 'unknown'` to core/models.py")
            _warned = True


def get_bidder_type(notice) -> str:
    return getattr(notice, "bidder_type", None) or UNKNOWN


def _text(notice) -> str:
    html = getattr(notice, "html", None) or ""
    if html:
        html = re.sub(r"<[^>]+>", " ", html)
    return f"{notice.tender_name or ''}\n{notice.detail or ''}\n{html}"


def _fill_deadline(notice) -> None:
    if not getattr(notice, "deadline", None):
        found = find_deadline(_text(notice))
        if found:
            notice.deadline = found


def _tag(notice, force: bool = False) -> None:
    if force or get_bidder_type(notice) == UNKNOWN:
        set_bidder_type(notice, bidder_type(notice.tender_name or "", f"{notice.detail or ''} {getattr(notice, 'html', '') or ''}"))


def finalize(connector, notices: list) -> list:
    cfg = getattr(connector.source, "config", None) or {}
    is_job = getattr(connector.source, "type", "") == "job"
    today = date.today().isoformat()
    out, dropped = [], {"irrelevant": 0, "expired": 0}
    for n in notices:
        _fill_deadline(n)
        _tag(n)
        if not is_job and not is_relevant(n.tender_name or "", n.detail or "", cfg.get("relevance")):
            dropped["irrelevant"] += 1
            continue
        if n.deadline and str(n.deadline)[:10] < today and not cfg.get("keep_expired"):
            dropped["expired"] += 1
            continue
        out.append(n)
    if any(dropped.values()):
        log.info("%s: kept %d, dropped %s", connector.source.id, len(out), dropped)
    connector.dropped = dropped
    return out


def finalize_detail(notice):
    _fill_deadline(notice)
    _tag(notice)
    return notice


@lru_cache(maxsize=None)
def with_postprocess(cls):
    """Subclass of a connector whose fetch_list / fetch_detail run the clean-up above."""

    class Wrapped(cls):
        async def fetch_list(self):
            return finalize(self, await super().fetch_list())

        async def fetch_detail(self, notice):
            return finalize_detail(await super().fetch_detail(notice))

    Wrapped.__name__ = Wrapped.__qualname__ = cls.__name__
    Wrapped.__module__ = cls.__module__
    return Wrapped
