"""Tier 3: YAML-driven HTML scraper.

Two deterministic modes (set `config.mode` in config/sources.yaml):
* selectors    - uses row_selector / title_selector / link_selector / date_selector /
                 org_selector / detail_selector / date_regex. Only set these after
                 running scripts/verify_connectors.py against the live page.
* link_harvest - (default for unverified sources) collects same-site anchors whose text
                 looks like a procurement notice and reads a deadline from the row text.

Both modes follow the listing's 'Next' page links (rel=next, "Next", "›", "»", class *next*)
up to `config.max_pages` (default 3; set 1 to turn off). `max_items` caps each page (60),
`max_total` caps the whole source (300). A `config.login` block signs in first (see auth.py).
"""
from __future__ import annotations

import html as html_lib
import re
from typing import Optional
from urllib.parse import urljoin, urlparse

from core.base_connector import BaseConnector
from core.models import RawNotice
from core.normalizer import clean_text, normalize_date

NOTICE_RE = re.compile(
    r"\b(tenders?|request for (proposals?|quotations?|expressions? of interest|information|applications?)|rfp|rfq|rfi|"
    r"eoi|expressions? of interest|consultan(cy|t|ts|cies)|terms of reference|tor|invitation (for|to) (bids?|tenders?)|"
    r"call for (proposals?|bids|tenders?)|bid(ding)? (notice|documents?)|procurement of|selection of|"
    r"hiring of|recruitment of a firm|services for|study on|evaluation of|assessment of|survey)\b", re.I)
NOISE_RE = re.compile(r"\b(login|log in|sign in|register|privacy|cookie|faq|help|contact us|terms of use|"
                      r"how to|guidelines?|annual report|newsletter|archive)\b", re.I)
DEADLINE_RE = re.compile(
    r"(?:deadline|closing(?: date)?|last date|due(?: date)?|submission(?: date)?|closes?)\s*[:\-]?\s*"
    r"([0-9]{1,2}[\s\-/\.][A-Za-z]{3,9}[\s\-/\.,]+[0-9]{2,4}|[A-Za-z]{3,9}\s+[0-9]{1,2},?\s+[0-9]{4}|"
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2}[/\.\-][0-9]{1,2}[/\.\-][0-9]{2,4})", re.I)


def parse_selectors(html: str, cfg: dict, base_url: str) -> list[dict]:
    try:
        from selectolax.lexbor import LexborHTMLParser as HTMLParser
    except ImportError:  # selectolax < 0.3.13
        from selectolax.parser import HTMLParser

    tree = HTMLParser(html)
    rows = []
    for node in tree.css(cfg["row_selector"]):
        title_n = node.css_first(cfg.get("title_selector") or "a")
        link_n = node.css_first(cfg.get("link_selector") or cfg.get("title_selector") or "a")
        if not title_n:
            continue
        row_text = clean_text(node.text(separator=" "))
        date_txt = None
        if cfg.get("date_selector"):
            dn = node.css_first(cfg["date_selector"])
            date_txt = dn.text(strip=True) if dn else None
        if cfg.get("date_regex"):
            m = re.search(cfg["date_regex"], date_txt or row_text, re.I)
            date_txt = m.group(1) if m else date_txt
        org = None
        if cfg.get("org_selector"):
            on = node.css_first(cfg["org_selector"])
            org = on.text(strip=True) if on else None
        detail = None
        if cfg.get("detail_selector"):
            dn = node.css_first(cfg["detail_selector"])
            detail = dn.text(separator=" ", strip=True) if dn else None
        href = link_n.attributes.get("href") if link_n else None
        rows.append({"title": " ".join(title_n.text(separator=" ").split()), "url": urljoin(base_url, href or ""),
                     "deadline": date_txt, "org": org, "detail": detail or ""})
    return rows


def harvest_links(html: str, base_url: str, same_site: bool = True) -> list[dict]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["nav", "header", "footer", "script", "style", "noscript"]):
        t.decompose()
    base_host = urlparse(base_url).netloc.lower().removeprefix("www.")
    seen, rows = set(), []
    for a in soup.find_all("a", href=True):
        title = " ".join(a.get_text(" ").split())
        href = a["href"].strip()
        if href.startswith(("javascript:", "mailto:", "#", "tel:")) or ("@" in href and "://" not in href):
            continue
        if not (20 <= len(title) <= 300) or not NOTICE_RE.search(title) or NOISE_RE.search(title[:40]):
            continue
        url = urljoin(base_url, href)
        host = urlparse(url).netloc.lower().removeprefix("www.")
        is_doc = url.lower().split("?")[0].endswith((".pdf", ".docx"))
        if same_site and host and base_host and not (host.endswith(base_host) or base_host.endswith(host)) and not is_doc:
            continue
        if url in seen:
            continue
        seen.add(url)
        container = a.find_parent(["tr", "li", "article"]) or a.parent
        ctx = clean_text(container.get_text(" ")) if container else title
        m = DEADLINE_RE.search(ctx)
        rows.append({"title": title, "url": url, "deadline": m.group(1) if m else None, "org": None,
                     "detail": ctx if len(ctx) > len(title) + 20 else ""})
    return rows


LISTING_RE = re.compile(
    r"\b(tenders?|procurements?|bids?|bidding|e-?tendering|eois?|expressions? of interest|rfps?|rfqs?|"
    r"requests? for (proposals?|quotations?)|calls? for (proposals?|tenders?|bids)|business opportunit(y|ies)|"
    r"opportunit(y|ies)|consultanc(y|ies)|notices?|invitations? (for|to) bid|vendors?|suppliers?|purchase)\b", re.I)
LISTING_HREF_RE = re.compile(r"(tender|procure|bid|eoi|rfp|rfq|opportunit|consultan|notice|vendor|supplier|purchas)", re.I)
ROW_CLASS_RE = re.compile(r"(^|[\s_-])(item|row|card|notice|tender|listing|result|post|entry|views-row)([\s_-]|$)", re.I)
DEADLINE_COL_RE = re.compile(r"(deadline|closing|last date|due date|submission|close date|end date|bid opening)", re.I)
DOC_EXT = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".zip")
SKIP_HREF = ("javascript:", "mailto:", "#", "tel:", "data:")


def _same_site(url: str, base_url: str) -> bool:
    host = urlparse(url).netloc.lower().removeprefix("www.")
    base = urlparse(base_url).netloc.lower().removeprefix("www.")
    return not host or not base or host.endswith(base) or base.endswith(host)


def _is_doc(url: str) -> bool:
    return url.lower().split("?")[0].endswith(DOC_EXT)


def _deadline_columns(table) -> list[int]:
    """Column indexes whose header reads like a deadline (closing date, last date of submission...)."""
    head = table.find("thead")
    hrow = head.find("tr") if head else None
    if hrow is None:
        first = table.find("tr")
        hrow = first if first is not None and first.find("th") is not None else None
    if hrow is None:
        return []
    cells = hrow.find_all(["th", "td"])
    return [i for i, c in enumerate(cells) if DEADLINE_COL_RE.search(c.get_text(" "))]


STRONG_START_RE = re.compile(
    r"^(\W*\d[\w./-]*\s*)?(invitation|request|call|tender|e-?tender|eoi|reoi|expression|rfp|rfq|rfi|itb|ifb|notice|"
    r"specific procurement notice|procurement|hiring|selection|supply|provision|recruitment of|consultan|terms of reference|tor\b)",
    re.I)


def _usable_href(href: str) -> bool:
    h = href.strip().lower()
    return bool(h) and not h.startswith(SKIP_HREF) and not ("@" in h and not h.startswith(("http://", "https://")))


def harvest_rows(html: str, base_url: str, same_site: bool = True, skip_urls: Optional[set] = None,
                 skip_titles: Optional[list] = None) -> list[dict]:
    """Row-based harvest for listings where the link text is short ("View", "Download") and the notice title
    sits in another cell: table rows, list items, articles and card-like blocks whose text reads like a notice.
    Rows that contain a notice already found by link harvest (skip_titles) are the same notice and are skipped."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["nav", "header", "footer", "script", "style", "noscript", "form"]):
        t.decompose()
    skip_urls = set(skip_urls or ())
    known = [t.lower() for t in (skip_titles or []) if t]
    page_title = " ".join((soup.title.get_text(" ") if soup.title else "").split()).lower()
    h1 = soup.find("h1")
    page_h1 = " ".join(h1.get_text(" ").split()).lower() if h1 else ""
    seen_titles: set[str] = set()
    rows = []
    candidates = soup.find_all(["tr", "li", "article"])
    candidates += [d for d in soup.find_all("div", class_=True) if ROW_CLASS_RE.search(" ".join(d.get("class") or []))]
    for node in candidates:
        if node.find(["tr", "li", "article"]):  # keep the innermost row only
            continue
        if node.name == "tr" and node.find("th") is not None and node.find("td") is None:
            continue  # header row
        row_text = clean_text(node.get_text(" "))
        if not (20 <= len(row_text) <= 1500) or not NOTICE_RE.search(row_text) or NOISE_RE.search(row_text[:40]):
            continue
        low_row = row_text.lower()
        if any(k in low_row for k in known):
            continue  # this row holds a notice the link harvest already has
        anchors = [a for a in node.find_all("a", href=True) if _usable_href(a["href"])]
        links = [(" ".join(a.get_text(" ").split()), urljoin(base_url, a["href"].strip())) for a in anchors]
        if same_site:
            links = [(t, u) for t, u in links if _same_site(u, base_url) or _is_doc(u)]
            if anchors and not links:
                continue  # only points off-site: an external link, not a notice of this source
        # title: notice-like link text > heading > longest notice-like cell > start of the row
        title = next((t for t, _ in links if 20 <= len(t) <= 300 and NOTICE_RE.search(t)), "")
        if not title:
            h = node.find(["h1", "h2", "h3", "h4", "h5", "h6", "strong", "b"])
            ht = " ".join(h.get_text(" ").split()) if h else ""
            title = ht if 15 <= len(ht) <= 300 else ""
        if not title and node.name == "tr":
            cells = [" ".join(c.get_text(" ").split()) for c in node.find_all(["td", "th"])]
            cells = [c for c in cells if 15 <= len(c) <= 300]
            notice_cells = [c for c in cells if NOTICE_RE.search(c)]
            title = max(notice_cells or cells, key=len, default="")
        if not title:
            title = row_text[:200]
        title = title.strip(" -|:")
        key = title.lower()
        if len(title) < 20 or len(title.split()) < 4 or key in seen_titles or key in (page_title, page_h1):
            continue
        url = next((u for t, u in links if t == title), None) or next((u for _, u in links if _is_doc(u)), None) \
            or (links[0][1] if links else None)
        if url and url in skip_urls:
            continue
        if url and url.split("#")[0].rstrip("/") == base_url.split("#")[0].rstrip("/"):
            url = None  # points back at the listing itself: no page of its own
        deadline = None
        m = DEADLINE_RE.search(row_text)
        if m:
            deadline = m.group(1)
        elif node.name == "tr":
            table = node.find_parent("table")
            cells = node.find_all(["td", "th"])
            for i in (_deadline_columns(table) if table is not None else []):
                if i < len(cells):
                    txt = " ".join(cells[i].get_text(" ").split())
                    if normalize_date(txt):
                        deadline = txt
                        break
        if url is None and not ((deadline or STRONG_START_RE.search(title)) and len(title.split()) >= 5):
            continue  # a bare text row needs a deadline or a notice-like opening to count as a notice
        seen_titles.add(key)
        if url:
            skip_urls.add(url)
        rows.append({"title": title, "url": url, "deadline": deadline, "org": None,
                     "detail": row_text if len(row_text) > len(title) + 20 else "", "row_only": url is None})
    return rows


def find_listing_links(html: str, base_url: str, limit: int = 3) -> list[str]:
    """Same-site links that look like the site's Tenders / Procurement / Opportunities page (menus included)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    here = base_url.split("#")[0].rstrip("/")
    scored: dict[str, int] = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith(SKIP_HREF):
            continue
        text = " ".join(a.get_text(" ").split())
        url = urljoin(base_url, href).split("#")[0]
        if url.rstrip("/") == here or not url.lower().startswith(("http://", "https://")):
            continue
        if not _same_site(url, base_url) or _is_doc(url) or len(text) > 60 or NOISE_RE.search(text):
            continue
        score = 0
        if LISTING_RE.search(text):
            score += 3 if re.search(r"tender|procure|bid|eoi|rfp|rfq|expression", text, re.I) else 2
        if LISTING_HREF_RE.search(urlparse(url).path):
            score += 1
        if score:
            scored[url] = max(score, scored.get(url, 0))
    return [u for u, _ in sorted(scored.items(), key=lambda kv: -kv[1])][:limit]


def guess_listing_urls(base_url: str) -> list[str]:
    """Common tender-list addresses, tried only when a page has no notices and no Tenders link."""
    p = urlparse(base_url)
    root = f"{p.scheme}://{p.netloc}"
    out = [f"{root}/tenders", f"{root}/procurement"]
    path = p.path.rstrip("/")
    if path and path.count("/") <= 2 and not _is_doc(path):
        out += [f"{root}{path}/tenders", f"{root}{path}/procurement"]
    return [u for u in dict.fromkeys(out) if u.rstrip("/") != base_url.rstrip("/")]


NEXT_TEXT_RE = re.compile(r"^(next|next page|next ›|next »|›|»|>|>>|older( posts| entries)?)$", re.I)


def find_next_page(html: str, base_url: str) -> Optional[str]:
    """URL of the listing's next page: rel=next, a 'Next'/'›'/'»' link, or a link whose class says next."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    here = base_url.split("#")[0].rstrip("/")
    cands = soup.select('link[rel~="next"][href], a[rel~="next"][href]')
    for a in soup.find_all("a", href=True):
        text = " ".join(a.get_text(" ").split())
        label = (a.get("aria-label") or a.get("title") or "").lower()
        classes = " ".join(a.get("class") or []) + " " + " ".join((a.parent.get("class") or []) if a.parent else [])
        if NEXT_TEXT_RE.match(text) or "next" in label or re.search(r"(^|[\s_-])next([\s_-]|$)", classes, re.I):
            cands.append(a)
    for a in cands:
        href = a["href"].strip()
        if not _usable_href(href):
            continue
        url = urljoin(base_url, href).split("#")[0]
        if url.rstrip("/") != here and _same_site(url, base_url):
            return url
    return None


def looks_like_feed(content_type: str, body: bytes) -> bool:
    ct = (content_type or "").lower()
    if "rss" in ct or "atom" in ct or ("xml" in ct and "html" not in ct):
        return True
    head = (body or b"")[:2000].lstrip().lower()
    return head.startswith(b"<rss") or head.startswith(b"<feed") or (
        head.startswith(b"<?xml") and (b"<rss" in head or b"<feed" in head))


def js_only_page(html: str) -> bool:
    """A page that ships almost no text but plenty of script: its list is built in the browser."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    scripts = len(soup.find_all("script"))
    anchors = len(soup.find_all("a", href=True))
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    text_len = len(" ".join(soup.get_text(" ").split()))
    return scripts >= 1 and (text_len < 600 or anchors <= 3)


class HTMLGenericConnector(BaseConnector):
    tier = "tier3_html"

    def __init__(self, source, session=None):
        super().__init__(source, session=session)
        self.empty_hint: Optional[str] = None  # shown in the Source watchlist when nothing was found
        self.auth_cookies = ""  # set by login() when config.login is present

    async def get(self, url, **kw):
        """Every request carries the login cookies, if this source logs in."""
        if self.auth_cookies:
            kw["headers"] = {**(kw.get("headers") or {}), "Cookie": self.auth_cookies}
        return await super().get(url, **kw)

    async def login(self) -> None:
        from connectors.auth import form_login, login_config

        cfg = login_config(self.source)
        if cfg and not self.auth_cookies:
            self.auth_cookies = await form_login(self, cfg)

    async def parse_pages(self, resp, url: str) -> list[RawNotice]:
        """Parse a listing page, then follow its 'Next' links (config.max_pages, default 3)."""
        found: list[RawNotice] = []
        visited = {url.rstrip("/")}
        for _ in range(max(1, int((self.source.config or {}).get("max_pages", 3)))):
            if looks_like_feed(resp.headers.get("content-type") or "", resp.content or b""):
                return found + self.parse_feed(resp.content)
            base = str(getattr(resp, "url", "") or url)
            items = self.parse(resp.text, base)
            found += items
            nxt = find_next_page(resp.text, base)
            if not items or not nxt or nxt.rstrip("/") in visited:
                break
            visited.add(nxt.rstrip("/"))
            try:
                resp = await self.get(nxt)
            except Exception as exc:  # a broken next page keeps what we have
                self.empty_hint = f"Could not open next page {nxt}: {exc}"[:300]
                break
        return found

    async def fetch_list(self) -> list[RawNotice]:
        cfg = self.source.config or {}
        await self.login()
        resp = await self.get(self.source.url)
        if looks_like_feed(resp.headers.get("content-type") or "", resp.content or b""):
            return self.parse_feed(resp.content)
        base = str(getattr(resp, "url", "") or self.source.url)
        html = resp.text
        out = await self.parse_pages(resp, base)
        if cfg.get("mode") != "selectors" and cfg.get("follow_links", True) and len(out) < 5:
            seen = {n.source_url for n in out}
            follow = find_listing_links(html, base, int(cfg.get("max_follow", 3)))
            guessed: set[str] = set()
            if not out:  # nothing on the page itself: also try the usual tender-list addresses
                guessed = {g for g in guess_listing_urls(base) if g not in follow}
                follow += [g for g in guess_listing_urls(base) if g in guessed]
            for url in follow:
                if guessed and url in guessed and out:
                    break  # a real Tenders page already gave notices: no need to guess
                try:
                    sub = await self.get(url)
                except Exception as exc:  # a broken sub-page never fails the source
                    if url not in guessed:
                        self.empty_hint = f"Could not open {url}: {exc}"[:300]
                    continue
                found = await self.parse_pages(sub, str(getattr(sub, "url", "") or url))
                for n in found:
                    if n.source_url not in seen or n.ref_id is None:
                        seen.add(n.source_url)
                        out.append(n)
        if not out:
            if js_only_page(html):
                self.empty_hint = ("This page builds its list with JavaScript, so no notices were readable. "
                                   "Add the site's direct tender-list page or its RSS link instead.")
            elif not self.empty_hint:
                self.empty_hint = ("No tender-like notices found on this page or its Tenders / Procurement pages. "
                                   "Check that the link opens the list of tenders.")
        uniq = {(n.source_url, n.tender_name.lower()): n for n in reversed(out)}  # first copy wins
        out = [n for n in out if uniq.get((n.source_url, n.tender_name.lower())) is n]
        return out[: int(cfg.get("max_total", 300))]

    def parse_feed(self, content: bytes) -> list[RawNotice]:
        import feedparser

        feed = feedparser.parse(content)
        out = []
        for e in feed.entries:
            title = clean_text(e.get("title") or "")
            if not title:
                continue
            summary = e.get("summary") or ""
            out.append(RawNotice(
                source_id=self.source.id, org_name=self.source.org_name or self.source.name, tender_name=title,
                source_url=e.get("link") or self.source.url, ref_id=e.get("id") or e.get("link"),
                published_date=normalize_date(e.get("published") or e.get("updated")),
                html=summary if "<" in summary else None, detail="" if "<" in summary else clean_text(summary),
                opportunity_type=self.source.type if self.source.type in ("tender", "job") else "tender"))
        return out

    def parse(self, html: str, base_url: Optional[str] = None) -> list[RawNotice]:
        cfg = self.source.config or {}
        base_url = base_url or self.source.url
        same_site = cfg.get("same_site", True)
        if cfg.get("mode") == "selectors" and cfg.get("row_selector"):
            rows = parse_selectors(html, cfg, base_url)
        else:
            rows = harvest_links(html, base_url, same_site)
            if cfg.get("row_harvest", True):
                rows += harvest_rows(html, base_url, same_site, skip_urls={r["url"] for r in rows},
                                     skip_titles=[r["title"] for r in rows])
        out = []
        for r in rows[: int(cfg.get("max_items", 60))]:
            if not r["title"]:
                continue
            row_only = bool(r.get("row_only")) or not r.get("url")
            url = r.get("url") or base_url
            detail = r.get("detail") or ""
            out.append(RawNotice(
                source_id=self.source.id,
                org_name=r.get("org") or self.source.org_name or self.source.name,
                tender_name=r["title"],
                source_url=url,
                ref_id=url if url and url not in (base_url, self.source.url) else None,
                deadline=normalize_date(r.get("deadline")),
                # a row with no link of its own keeps its row text as the detail (never the whole listing page)
                detail="" if row_only else detail,
                html=f"<p>{html_lib.escape(detail or r['title'], quote=False)}</p>" if row_only else None,
                opportunity_type=self.source.type if self.source.type in ("tender", "job") else "tender",
            ))
        return out
