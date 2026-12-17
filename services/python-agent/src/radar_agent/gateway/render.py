"""Local, clean browser context for built-in public pages whose data loads after the HTML."""
from __future__ import annotations

import os
import threading
from pathlib import Path

_BROWSER_SLOTS = threading.BoundedSemaphore(2)


def render_public_page(url: str, selector: str, timeout_s: float) -> str:
    from playwright.sync_api import sync_playwright

    with _BROWSER_SLOTS, sync_playwright() as pw:
        # Ubuntu GitHub-hosted runners have a sandboxed Chrome installation.
        cloud = os.getenv("RUNNER_OS") == "Linux" and os.getenv("GITHUB_ACTIONS") == "true"
        channel = "chrome" if cloud else None
        if os.name == "nt":
            for name, relative in (("msedge", "Microsoft/Edge/Application/msedge.exe"),
                                   ("chrome", "Google/Chrome/Application/chrome.exe")):
                if any((Path(os.getenv(key, "")) / relative).is_file()
                       for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")):
                    channel = name
                    break
        browser = pw.chromium.launch(channel=channel, headless=True, chromium_sandbox=True)
        try:
            page = browser.new_page(accept_downloads=False, service_workers="block", locale="zh-CN")
            # Cross-region documentation sites can navigate several times before loading the table.
            page.set_default_timeout((max(timeout_s, 60) if cloud else timeout_s) * 1000)
            page.route("**/*", lambda route: route.abort() if route.request.resource_type
                       in {"image", "media", "font"} else route.continue_())
            response = page.goto(url, wait_until="domcontentloaded")
            if not response or not response.ok:
                raise RuntimeError(f"动态页面读取失败 (HTTP {response.status if response else 0})")
            page.locator(selector).first.wait_for(state="visible")
            return page.content()
        finally:
            browser.close()
