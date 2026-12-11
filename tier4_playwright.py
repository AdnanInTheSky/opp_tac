"""Tier 4: isolated Playwright (Chromium) connector for JS/JSP portals.

Only runs with `--include-playwright` or `--tier 4`. Requires:
    pip install playwright
    python -m playwright install chromium
The rendered HTML is parsed with the same deterministic Tier 3 logic (selectors or link_harvest).

config (all optional):
  wait_for_selector: "table.results"   wait for the list before reading the page
  wait_until: networkidle              networkidle (default) | load | domcontentloaded; use load when a
                                       page keeps polling and networkidle times out
  timeout_ms: 60000
  max_pages: 3                         pages to read; the next page is opened by
  next_selector: "a.next"              clicking this, or (if unset) by the Tier 3 'Next' link finder
  login:                               see auth.py; for the browser also give
    username_selector / password_selector / code_selector / submit_selector (CSS)
"""
from __future__ import annotations

from connectors.tier3_html_generic import HTMLGenericConnector, find_next_page
from core.models import RawNotice


class PlaywrightConnector(HTMLGenericConnector):
    tier = "tier4_playwright"

    async def fetch_list(self) -> list[RawNotice]:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError("playwright not installed (pip install playwright; python -m playwright install chromium)") from exc
        cfg = self.source.config or {}
        timeout = int(cfg.get("timeout_ms", 60000))
        wait_until = cfg.get("wait_until", "networkidle")
        out: list[RawNotice] = []
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await self.browser_login(page, timeout)
                await page.goto(self.source.url, wait_until=wait_until, timeout=timeout)
                for i in range(max(1, int(cfg.get("max_pages", 3)))):
                    if cfg.get("wait_for_selector"):
                        await page.wait_for_selector(cfg["wait_for_selector"], timeout=30000)
                    html, url = await page.content(), page.url
                    items = self.parse(html, url)
                    out += items
                    if not items or i + 1 >= int(cfg.get("max_pages", 3)) or not await self._next(page, html, url, cfg, timeout):
                        break
            finally:
                await browser.close()
        if not out:
            self.empty_hint = "The browser loaded the page but found no tender-like notices; set wait_for_selector or selectors."
        seen, uniq = set(), []
        for n in out:
            key = (n.source_url, n.tender_name.lower())
            if key not in seen:
                seen.add(key)
                uniq.append(n)
        return uniq[: int(cfg.get("max_total", 300))]

    async def _next(self, page, html: str, url: str, cfg: dict, timeout: int) -> bool:
        """Open the next page: click `next_selector`, else follow the Tier 3 'Next' link. False at the end."""
        sel = cfg.get("next_selector")
        if sel:
            btn = await page.query_selector(sel)
            if not btn or not await btn.is_enabled() or not await btn.is_visible():
                return False
            await btn.click()
            await page.wait_for_load_state(cfg.get("wait_until", "networkidle"), timeout=timeout)
            await page.wait_for_timeout(int(cfg.get("after_click_ms", 1500)))  # let XHR lists re-render
            return True
        nxt = find_next_page(html, url)
        if not nxt:
            return False
        await page.goto(nxt, wait_until=cfg.get("wait_until", "networkidle"), timeout=timeout)
        return True

    async def browser_login(self, page, timeout: int) -> None:
        """Fill the login form in the browser when config.login is present (see auth.py)."""
        from connectors.auth import LoginError, credentials, login_config, verification_code, verify_login

        cfg = login_config(self.source)
        if not cfg:
            return
        user, pwd = credentials(cfg)
        await page.goto(cfg["url"], wait_until="load", timeout=timeout)
        await page.fill(cfg.get("username_selector", 'input[type="email"], input[name*="user" i], input[name*="email" i]'), user)
        await page.fill(cfg.get("password_selector", 'input[type="password"]'), pwd)
        code = verification_code(cfg)
        if code and cfg.get("code_selector"):
            await page.fill(cfg["code_selector"], code)
        await page.click(cfg.get("submit_selector", 'button[type="submit"], input[type="submit"]'))
        await page.wait_for_load_state("load", timeout=timeout)
        if not verify_login(await page.content(), cfg):
            raise LoginError(f"Browser login to {cfg['url']} failed (check credentials, selectors, success_text)")
