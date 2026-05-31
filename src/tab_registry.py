"""Quản lý tab Chrome CDP — tự tìm lại tab nếu bị đóng."""

from __future__ import annotations

import time
from typing import Any

from playwright.sync_api import BrowserContext, Page, TimeoutError as PlaywrightTimeout


def _is_alive(page: Page) -> bool:
    try:
        return not page.is_closed()
    except Exception:
        return False


def safe_goto(page: Page, url: str, *, timeout_ms: int = 60000) -> None:
    """Mở URL — không crash khi ERR_ABORTED (tab đang chuyển trang)."""
    host = url.split("//")[-1].split("/")[0]
    last_err: Exception | None = None
    for wait_until in ("domcontentloaded", "commit"):
        try:
            page.goto(url, wait_until=wait_until, timeout=timeout_ms)
            return
        except PlaywrightTimeout as exc:
            last_err = exc
            if host in (page.url or ""):
                return
        except Exception as exc:
            last_err = exc
            msg = str(exc)
            if "ERR_ABORTED" in msg or "ERR_FAILED" in msg or "interrupted" in msg.lower():
                time.sleep(1.5)
                if host in (page.url or ""):
                    return
                continue
            if "Timeout" in msg and host in (page.url or ""):
                return
            raise
    if last_err and host not in (page.url or ""):
        raise last_err


def find_page(context: BrowserContext, url_part: str) -> Page | None:
    for page in context.pages:
        try:
            if _is_alive(page) and url_part in page.url:
                return page
        except Exception:
            continue
    return None


def get_or_open_page(
    context: BrowserContext,
    url_part: str,
    open_url: str,
    *,
    timeout_ms: int = 60000,
) -> Page:
    existing = find_page(context, url_part)
    if existing:
        return existing

    page = context.new_page()
    safe_goto(page, open_url, timeout_ms=timeout_ms)
    time.sleep(1)
    print(f"📑 Mở tab mới: {open_url}")
    return page


def safe_focus(page: Page) -> Page:
    """Focus tab; ném lỗi nếu tab đã chết để caller refresh."""
    if not _is_alive(page):
        raise RuntimeError("Tab đã đóng")
    page.bring_to_front()
    return page


class TabRegistry:
    """Giữ reference TikTok (+ ChatGPT chỉ khi cần — thường chỉ Nick 1)."""

    def __init__(
        self,
        tiktok_context: BrowserContext,
        tiktok_url: str,
        chatgpt_url: str,
        chatgpt_context: BrowserContext | None = None,
        *,
        with_chatgpt: bool = False,
    ):
        self.tiktok_context = tiktok_context
        self.chatgpt_context = chatgpt_context or tiktok_context
        self.tiktok_home = tiktok_url.rstrip("/")
        self.chatgpt_home = chatgpt_url.rstrip("/")
        self.with_chatgpt = with_chatgpt
        self.tiktok: Page | None = None
        self.chatgpt: Page | None = None
        self.refresh()

    def refresh(self) -> None:
        self.tiktok = get_or_open_page(
            self.tiktok_context, "tiktok.com", f"{self.tiktok_home}/"
        )
        if self.with_chatgpt:
            self.chatgpt = get_or_open_page(
                self.chatgpt_context, "chatgpt.com", f"{self.chatgpt_home}/"
            )
        else:
            self.chatgpt = find_page(self.chatgpt_context, "chatgpt.com")

    def focus_tiktok(self) -> Page:
        try:
            if self.tiktok and _is_alive(self.tiktok):
                return safe_focus(self.tiktok)
        except Exception:
            pass
        self.refresh()
        return safe_focus(self.tiktok)

    def focus_chatgpt(self) -> Page:
        if not self.with_chatgpt:
            raise RuntimeError("TabRegistry này không quản lý ChatGPT — dùng Nick 1")
        try:
            if self.chatgpt and _is_alive(self.chatgpt):
                return safe_focus(self.chatgpt)
        except Exception:
            pass
        self.refresh()
        return safe_focus(self.chatgpt)
