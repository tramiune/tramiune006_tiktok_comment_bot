"""Kết nối nhiều Chrome CDP — 1 ChatGPT + n TikTok."""

from __future__ import annotations

import time
import urllib.error
import urllib.request
from typing import Any

from playwright.sync_api import Browser, BrowserContext, Playwright, sync_playwright

from src.accounts import TikTokAccountConfig, chatgpt_cdp_url


def cdp_alive(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/json/version", timeout=2) as r:
            return r.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


class MultiChromeSession:
    """Giữ kết nối ChatGPT (1) + TikTok (theo nick)."""

    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        self._playwright: Playwright | None = None
        self._chatgpt_browser: Browser | None = None
        self._tiktok_browsers: dict[str, Browser] = {}

    def start(self) -> None:
        self._playwright = sync_playwright().start()
        # Lazy connect — tránh kẹt im lặng lúc khởi động

    def close(self) -> None:
        for b in self._tiktok_browsers.values():
            try:
                b.close()
            except Exception:
                pass
        if self._chatgpt_browser:
            try:
                self._chatgpt_browser.close()
            except Exception:
                pass
        if self._playwright:
            self._playwright.stop()

    def __enter__(self) -> MultiChromeSession:
        self.start()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _connect(self, url: str) -> Browser:
        if not cdp_alive(url):
            raise RuntimeError(f"Chrome chưa chạy tại {url} — chạy: bash scripts/start_chrome.sh")
        assert self._playwright
        try:
            return self._playwright.chromium.connect_over_cdp(
                url, timeout=15000, no_defaults=True
            )
        except TypeError:
            return self._playwright.chromium.connect_over_cdp(url, timeout=15000)
        except Exception as exc:
            raise RuntimeError(f"Không gắn được Chrome {url}: {exc}") from exc

    def connect_chatgpt(self) -> BrowserContext:
        url = chatgpt_cdp_url(self.cfg)
        if not self._chatgpt_browser:
            self._chatgpt_browser = self._connect(url)
        ctx = self._chatgpt_browser.contexts[0] if self._chatgpt_browser.contexts else None
        if not ctx:
            raise RuntimeError(f"Chrome ChatGPT ({url}) không có context")
        return ctx

    def connect_tiktok(self, account: TikTokAccountConfig) -> BrowserContext:
        if account.id not in self._tiktok_browsers:
            self._tiktok_browsers[account.id] = self._connect(account.cdp_url)
        browser = self._tiktok_browsers[account.id]
        ctx = browser.contexts[0] if browser.contexts else None
        if not ctx:
            raise RuntimeError(f"Chrome {account.name} ({account.cdp_url}) không có context")
        return ctx

    def check_accounts(self, accounts: list[TikTokAccountConfig]) -> dict[str, bool]:
        gpt = cdp_alive(chatgpt_cdp_url(self.cfg))
        status = {"chatgpt": gpt}
        for acc in accounts:
            status[acc.id] = cdp_alive(acc.cdp_url)
        return status
