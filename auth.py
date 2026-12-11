"""Optional login for sources that hide their tender list behind a sign-in form.

Add a `login:` block to a source's `config` in config/sources.yaml:

    config:
      login:
        url: https://portal.example.org/Account/Login     # the page with the login form
        post_url: https://portal.example.org/Account/Login # where the form posts (default: url)
        username_field: Email          # <input name=...> of the user box  (default: username)
        password_field: Password       # <input name=...> of the password box (default: password)
        username_env: EXAMPLE_USER     # env var holding the user name
        password_env: EXAMPLE_PASS     # env var holding the password
        code_field: Otp                # optional: <input name=...> for a one-time verification code
        code_env: EXAMPLE_OTP          # optional: env var holding that code
        success_text: Sign out         # text that only appears once logged in
        failure_text: Invalid login    # text that only appears when the login failed
        verify: text                   # text (default) | dummy

Passwords are never stored in YAML: only the NAMES of environment variables.

`verify: dummy` is a placeholder for development and tests. It skips the real check and accepts
any login, and when a `code_field` is set but `code_env` is empty it sends DUMMY_CODE. Replace it
with `verify: text` (or your own `verify_login`) before relying on a source.
Playwright sources use the same block plus CSS selectors: username_selector, password_selector,
code_selector, submit_selector (see tier4_playwright.py).
"""
from __future__ import annotations

import logging
import os
import re
from typing import Optional
from urllib.parse import urljoin

log = logging.getLogger(__name__)

DUMMY_CODE = "000000"  # placeholder one-time code used only with verify: dummy


class LoginError(RuntimeError):
    pass


def login_config(source) -> Optional[dict]:
    cfg = (getattr(source, "config", None) or {}).get("login")
    return cfg if isinstance(cfg, dict) and cfg.get("url") else None


def credentials(cfg: dict) -> tuple[str, str]:
    """(user, password) from the env vars the config names. Dummy mode allows blanks."""
    user = os.environ.get(cfg.get("username_env") or "", "")
    pwd = os.environ.get(cfg.get("password_env") or "", "")
    if (not user or not pwd) and cfg.get("verify") != "dummy":
        raise LoginError(f"Login needs env vars {cfg.get('username_env')!r} and {cfg.get('password_env')!r} set")
    return user, pwd


def verification_code(cfg: dict) -> Optional[str]:
    """One-time code for a second login step: from `code_env`, or DUMMY_CODE in dummy mode."""
    if not cfg.get("code_field") and not cfg.get("code_selector"):
        return None
    code = os.environ.get(cfg.get("code_env") or "", "")
    if not code and cfg.get("verify") == "dummy":
        log.warning("login: using DUMMY verification code %s (verify: dummy)", DUMMY_CODE)
        code = DUMMY_CODE
    if not code:
        raise LoginError(f"Login needs a verification code in env var {cfg.get('code_env')!r}")
    return code


def verify_login(page_text: str, cfg: dict) -> bool:
    """True when the page after login looks signed in.

    dummy: always True (placeholder; logs a warning).
    text:  failure_text must be absent and success_text (if given) present.
    """
    if cfg.get("verify") == "dummy":
        log.warning("login: verification skipped (verify: dummy) - not a real check")
        return True
    text = page_text or ""
    if cfg.get("failure_text") and cfg["failure_text"].lower() in text.lower():
        return False
    if cfg.get("success_text"):
        return cfg["success_text"].lower() in text.lower()
    # no markers configured: a page still showing a password box means we were not let in
    return not re.search(r'type=["\']?password', text, re.I)


def hidden_inputs(html: str) -> dict[str, str]:
    """Hidden form fields (CSRF tokens etc.) from the login page, sent back with the form."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    form = soup.find("form") or soup
    return {i["name"]: i.get("value", "") for i in form.find_all("input", type="hidden") if i.get("name")}


async def form_login(connector, cfg: dict) -> str:
    """Log in with plain HTTP. Returns a Cookie header for later requests ('' if none)."""
    from connectors.tier2_ungm import cookie_header

    user, pwd = credentials(cfg)
    page = await connector.get(cfg["url"])
    form = {**hidden_inputs(page.text), cfg.get("username_field", "username"): user,
            cfg.get("password_field", "password"): pwd}
    code = verification_code(cfg)
    if code:
        form[cfg["code_field"]] = code
    cookies = cookie_header(page)
    headers = {"Referer": cfg["url"], **({"Cookie": cookies} if cookies else {})}
    resp = await connector.post(urljoin(cfg["url"], cfg.get("post_url") or cfg["url"]), data=form, headers=headers)
    if not verify_login(resp.text, cfg):
        raise LoginError(f"Login to {cfg['url']} failed (check credentials, field names, success_text)")
    log.info("login: signed in to %s", cfg["url"])
    # session cookies are often set on the redirect after the POST, so read those too
    return merge_cookies(cookies, *(cookie_header(r) for r in [*getattr(resp, "history", []), resp]))


def merge_cookies(*headers: str) -> str:
    """Combine Cookie headers; a later value of the same cookie wins."""
    jar: dict[str, str] = {}
    for h in headers:
        for part in (h or "").split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                jar[k] = v
    return "; ".join(f"{k}={v}" for k, v in jar.items())
