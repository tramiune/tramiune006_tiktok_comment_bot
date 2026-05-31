"""Phát hiện captcha / xác minh TikTok — dừng bot chờ user làm tay."""

from __future__ import annotations

import re
import threading
import time
from typing import Callable

from playwright.sync_api import Page

VERIFY_URL_HINTS = (
    "captcha",
    "verify",
    "challenge",
    "seccaptcha",
    "/verify/",
    "security-check",
)

VERIFY_TEXT_PATTERNS = (
    r"verify you are human",
    r"verify you'?re human",
    r"drag the slider",
    r"drag to fit",
    r"slide to verify",
    r"slide the puzzle",
    r"security verification",
    r"security check",
    r"not a robot",
    r"are you a robot",
    r"confirm you are",
    r"complete the verification",
    r"xác minh bạn là người",
    r"xác minh rằng bạn",
    r"hoàn thành xác minh",
    r"kéo.*trượt",
    r"kéo thanh trượt",
    r"không phải robot",
    r"giải mã captcha",
)

CAPTCHA_SELECTORS = (
    'iframe[src*="captcha" i]',
    'iframe[src*="verify" i]',
    'iframe[src*="secsdk" i]',
    '[class*="captcha" i]',
    '[id*="captcha" i]',
    '[class*="secsdk-captcha" i]',
    '[class*="verify-wrap" i]',
    'div[id*="verify"]',
    '[data-e2e="captcha"]',
)


def is_verification_challenge(page: Page) -> bool:
    """TikTok đang bắt xác minh (captcha / slider / không phải bot)."""
    try:
        url = (page.url or "").lower()
        if any(h in url for h in VERIFY_URL_HINTS):
            return True

        for frame in page.frames:
            furl = (frame.url or "").lower()
            if "captcha" in furl or "verify" in furl or "secsdk" in furl:
                return True

        for sel in CAPTCHA_SELECTORS:
            loc = page.locator(sel).first
            if loc.count() == 0:
                continue
            try:
                if loc.is_visible(timeout=400):
                    return True
            except Exception:
                continue

        try:
            body = page.evaluate(
                "() => (document.body && document.body.innerText || '').slice(0, 5000).toLowerCase()"
            )
        except Exception:
            body = ""

        for pat in VERIFY_TEXT_PATTERNS:
            if re.search(pat, body):
                return True

        return False
    except Exception:
        return False


def wait_for_user_verification(
    page: Page,
    *,
    emit: Callable[[str], None],
    stop_event: threading.Event | None = None,
    on_status: Callable[..., None] | None = None,
    poll_sec: float = 5.0,
) -> bool:
    """
    Nếu đang có captcha → dừng, chờ user làm trong Chrome.
    Trả False nếu user dừng bot.
    """
    if not is_verification_challenge(page):
        return True

    emit("")
    emit("⏸ TikTok yêu cầu XÁC MINH (captcha / không phải bot)")
    emit("   → Làm xác minh trong Chrome — bot KHÔNG đụng gì, chờ bạn xong")
    if on_status:
        on_status(
            phase="waiting_verify",
            message="TikTok captcha — làm xác minh trong Chrome, bot đang chờ",
        )

    warned = False
    while is_verification_challenge(page):
        if stop_event and stop_event.is_set():
            emit("🛑 Dừng trong lúc chờ xác minh TikTok")
            return False
        if not warned:
            emit(f"⏳ Đang chờ bạn xác minh... (kiểm tra lại sau {poll_sec:.0f}s)")
            warned = True
        else:
            emit(f"⏳ Vẫn chờ xác minh TikTok... ({poll_sec:.0f}s)")
        if on_status:
            on_status(
                phase="waiting_verify",
                message="Đang chờ bạn xác minh TikTok trong Chrome",
            )
        if stop_event:
            if stop_event.wait(poll_sec):
                emit("🛑 Dừng trong lúc chờ xác minh TikTok")
                return False
        else:
            time.sleep(poll_sec)

    emit("✅ Xác minh TikTok xong — bot tiếp tục")
    if on_status:
        on_status(phase="running", message="Tiếp tục chạy bot")
    return True


def make_verify_guard(
    *,
    emit: Callable[[str], None],
    stop_event: threading.Event | None = None,
    on_status: Callable[..., None] | None = None,
    poll_sec: float = 5.0,
) -> Callable[[Page], bool]:
    """Tạo callback gắn vào TikTokActions — gọi trước mỗi thao tác."""

    def guard(page: Page) -> bool:
        return wait_for_user_verification(
            page,
            emit=emit,
            stop_event=stop_event,
            on_status=on_status,
            poll_sec=poll_sec,
        )

    return guard
