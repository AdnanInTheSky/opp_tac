"""Tier 4: isolated Playwright (Chromium) connector for JS/JSP portals.

Only runs with `--include-playwright` or `--tier 4`. Requires:
    pip install playwright
    python -m playwright install chromium
The rendered HTML is parsed with the same deterministic Tier 3 logic (selectors or link_harvest).
"""
from __future__ import annotations

from connectors.tier3_html_generic import HTMLGenericConnector
from core.models import RawNotice


class PlaywrightConnector(HTMLGenericConnector):
    tier = "tier4_playwright"

    async def fetch_list(self) -> list[RawNotice]:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError("playwright not installed (pip install playwright; python -m playwright install chromium)") from exc
        cfg = self.source.config or {}
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                await page.goto(self.source.url, wait_until="networkidle", timeout=int(cfg.get("timeout_ms", 60000)))
                if cfg.get("wait_for_selector"):
                    await page.wait_for_selector(cfg["wait_for_selector"], timeout=30000)
                html = await page.content()
            finally:
                await browser.close()
        return self.parse(html)
