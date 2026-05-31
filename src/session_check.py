"""Kiểm tra đăng nhập TikTok / ChatGPT — chờ user login từng bước."""

from __future__ import annotations

import threading
import time
from typing import Callable

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeout

from src.accounts import TikTokAccountConfig


def is_tiktok_logged_in(page: Page) -> bool:
    try:
        url = page.url.lower()
        if "/login" in url or "login?" in url:
            return False

        login_btns = [
            '[data-e2e="top-login-button"]',
            'button:has-text("Log in")',
            'button:has-text("Đăng nhập")',
            'a:has-text("Log in")',
        ]
        for sel in login_btns:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=800):
                return False

        logged_in = [
            '[data-e2e="profile-icon"]',
            '[data-e2e="nav-profile"]',
            '[data-e2e="header-profile"]',
            'a[href*="/@"][data-e2e]',
        ]
        for sel in logged_in:
            if page.locator(sel).count() > 0:
                return True

        # Feed / search thường có sau khi login
        if "tiktok.com" in url and page.locator('[data-e2e="search-user-input"]').count() > 0:
            return True
        if page.locator('[data-e2e="browse-video"]').count() > 0:
            return True

        return "/login" not in url and "signup" not in url
    except Exception:
        return False


def is_chatgpt_logged_in(page: Page) -> bool:
    try:
        if "chatgpt.com" not in page.url:
            return False
        if page.locator('button:has-text("Log in")').count() > 0:
            loc = page.locator('button:has-text("Log in")').first
            if loc.is_visible(timeout=800):
                return False
        if page.locator('a:has-text("Log in")').count() > 0:
            loc = page.locator('a:has-text("Log in")').first
            if loc.is_visible(timeout=800):
                return False
        for sel in ('#prompt-textarea', 'textarea[placeholder*="Message"]', 'div[contenteditable="true"]'):
            if page.locator(sel).count() > 0:
                return True
        return False
    except Exception:
        return False


def open_tiktok_for_login(page: Page, base_url: str = "https://www.tiktok.com") -> None:
    from src.tab_registry import safe_goto

    if "tiktok.com" in (page.url or "") and "/login" not in page.url.lower():
        return
    try:
        safe_goto(page, f"{base_url}/login/qr", timeout_ms=60000)
    except Exception:
        safe_goto(page, base_url, timeout_ms=60000)
    time.sleep(2)


def open_chatgpt_for_login(page: Page) -> None:
    from src.tab_registry import safe_goto

    safe_goto(page, "https://chatgpt.com", timeout_ms=60000)
    time.sleep(2)


def wait_for_tiktok_login(
    page: Page,
    account: TikTokAccountConfig,
    *,
    emit: Callable[[str], None],
    stop_event: threading.Event | None = None,
    on_status: Callable[..., None] | None = None,
    poll_sec: float = 5.0,
    base_url: str = "https://www.tiktok.com",
) -> bool:
    """Chờ đến khi đăng nhập TikTok. Trả False nếu user dừng bot."""
    if is_tiktok_logged_in(page):
        emit(f"✅ {account.name}: TikTok đã đăng nhập")
        return True

    emit(f"⏸ {account.name}: CHƯA đăng nhập TikTok — dừng chờ bạn login (port {account.cdp_port})")
    emit(f"   → Mở Chrome {account.name}, quét QR / đăng nhập xong bot tự tiếp tục...")
    open_tiktok_for_login(page, base_url)

    while True:
        if stop_event and stop_event.is_set():
            return False
        if on_status:
            on_status(
                phase="waiting_login",
                account=account.name,
                account_id=account.id,
                message=f"Đăng nhập TikTok — {account.name} (port {account.cdp_port})",
            )
        if is_tiktok_logged_in(page):
            emit(f"✅ {account.name}: TikTok login OK — tiếp tục")
            return True
        emit(f"⏳ Đang chờ login TikTok [{account.name}]... (kiểm tra lại sau {poll_sec:.0f}s)")
        if stop_event:
            if stop_event.wait(poll_sec):
                return False
        else:
            time.sleep(poll_sec)


def wait_for_chatgpt_login(
    page: Page,
    *,
    emit: Callable[[str], None],
    stop_event: threading.Event | None = None,
    on_status: Callable[..., None] | None = None,
    poll_sec: float = 5.0,
) -> bool:
    if is_chatgpt_logged_in(page):
        emit("✅ ChatGPT đã đăng nhập")
        return True

    emit("⏸ ChatGPT CHƯA đăng nhập — dừng chờ bạn login (tab ChatGPT trên Nick 1)")
    emit("   → Login xong bot tự tiếp tục...")
    open_chatgpt_for_login(page)

    while True:
        if stop_event and stop_event.is_set():
            return False
        if on_status:
            on_status(phase="waiting_login", account="ChatGPT", message="Đăng nhập ChatGPT (Nick 1)")
        if is_chatgpt_logged_in(page):
            emit("✅ ChatGPT login OK — tiếp tục")
            return True
        emit(f"⏳ Đang chờ login ChatGPT... (sau {poll_sec:.0f}s)")
        if stop_event:
            if stop_event.wait(poll_sec):
                return False
        else:
            time.sleep(poll_sec)
