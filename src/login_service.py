"""Kiểm tra Chrome + đăng nhập TikTok/ChatGPT — gọi từ GUI (nút Kiểm tra).

Quan trọng: kiểm tra thụ động — KHÔNG focus tab, KHÔNG mở tab mới.
User phải login tay trong Chrome mà không bị bot cướp focus.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.accounts import TikTokAccountConfig, chatgpt_cdp_url, load_accounts
from src.multi_browser import MultiChromeSession, cdp_alive
from src.session_check import is_chatgpt_logged_in, is_tiktok_logged_in
from src.setup_state import is_setup_complete, mark_setup_complete, reset_setup, setup_path
from src.tab_registry import find_page, safe_focus, safe_goto


@dataclass
class LoginStatus:
    chrome_online: bool = False
    tiktok: dict[str, Any] = field(default_factory=dict)
    chatgpt: dict[str, Any] = field(default_factory=dict)
    ready: bool = False
    setup_complete: bool = False
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "chrome_online": self.chrome_online,
            "tiktok": self.tiktok,
            "chatgpt": self.chatgpt,
            "ready": self.ready,
            "setup_complete": self.setup_complete,
            "message": self.message,
        }


def _check_tiktok_page(page, acc: TikTokAccountConfig) -> dict[str, Any]:
    ok = is_tiktok_logged_in(page)
    return {
        "id": acc.id,
        "name": acc.name,
        "port": acc.cdp_port,
        "logged_in": ok,
        "url": page.url[:80] if ok else "",
    }


def _check_chatgpt_page(page) -> dict[str, Any]:
    ok = is_chatgpt_logged_in(page)
    return {"logged_in": ok, "url": page.url[:80] if ok else ""}


def check_sessions(cfg: dict, root: Path) -> LoginStatus:
    """Đọc trạng thái — không focus, không mở tab (chỉ đọc tab đang có)."""
    accounts = load_accounts(cfg, root)
    setup_file = setup_path(root)
    status = LoginStatus(setup_complete=is_setup_complete(setup_file))

    if not accounts:
        status.message = "Chưa cấu hình nick trong config.yaml"
        return status

    acc = accounts[0]
    status.chrome_online = cdp_alive(acc.cdp_url)
    if not status.chrome_online:
        status.message = "Chrome chưa chạy — chạy: bash scripts/start_chrome.sh"
        status.tiktok = {"id": acc.id, "name": acc.name, "logged_in": False}
        status.chatgpt = {"logged_in": False}
        return status

    try:
        with MultiChromeSession(cfg) as ms:
            ctx = ms.connect_tiktok(acc)
            tiktok_page = find_page(ctx, "tiktok.com")
            if tiktok_page:
                status.tiktok = _check_tiktok_page(tiktok_page, acc)
            else:
                status.tiktok = {
                    "id": acc.id,
                    "name": acc.name,
                    "port": acc.cdp_port,
                    "logged_in": False,
                    "error": "Chưa có tab TikTok — bấm Mở trang đăng nhập",
                }

            gpt_page = find_page(ctx, "chatgpt.com")
            if gpt_page:
                status.chatgpt = _check_chatgpt_page(gpt_page)
            else:
                status.chatgpt = {"logged_in": False, "error": "Chưa có tab ChatGPT — mở tab chatgpt.com"}
    except Exception as exc:
        status.message = f"Lỗi kiểm tra: {exc}"
        return status

    tiktok_ok = bool(status.tiktok.get("logged_in"))
    chatgpt_ok = bool(status.chatgpt.get("logged_in"))
    status.ready = tiktok_ok and chatgpt_ok

    if status.ready:
        status.message = "✅ TikTok + ChatGPT đã đăng nhập — có thể chạy bot"
    elif not tiktok_ok and not chatgpt_ok:
        status.message = "Chưa login TikTok và ChatGPT — login trong Chrome rồi bấm Kiểm tra"
    elif not tiktok_ok:
        status.message = "Chưa login TikTok — quét QR trong Chrome rồi bấm Kiểm tra"
    else:
        status.message = "Chưa login ChatGPT — login tab chatgpt.com rồi bấm Kiểm tra"

    return status


def open_login_pages(cfg: dict, root: Path) -> dict[str, Any]:
    """Mở TikTok QR (focus 1 lần) + tab ChatGPT nền — không cướp focus liên tục."""
    accounts = load_accounts(cfg, root)
    if not accounts:
        return {"ok": False, "message": "Chưa cấu hình nick"}
    acc = accounts[0]
    if not cdp_alive(acc.cdp_url):
        return {"ok": False, "message": "Chrome chưa chạy — chạy: bash scripts/start_chrome.sh"}

    base = cfg["tiktok"]["base_url"].rstrip("/")
    gpt_url = cfg.get("chatgpt", {}).get("base_url", "https://chatgpt.com")

    with MultiChromeSession(cfg) as ms:
        ctx = ms.connect_tiktok(acc)

        tiktok = find_page(ctx, "tiktok.com")
        if not tiktok:
            tiktok = ctx.new_page()
        safe_goto(tiktok, f"{base}/login/qr?lang=vi")
        safe_focus(tiktok)

        gpt = find_page(ctx, "chatgpt.com")
        if not gpt:
            gpt = ctx.new_page()
            safe_goto(gpt, gpt_url)
        elif "chatgpt.com" not in (gpt.url or ""):
            safe_goto(gpt, gpt_url)

    return {
        "ok": True,
        "message": "Đã mở TikTok (tab đang focus) + ChatGPT (tab nền). Login xong bấm Kiểm tra.",
    }


def verify_and_complete_setup(cfg: dict, root: Path) -> LoginStatus:
    """User bấm Kiểm tra — nếu OK thì lưu setup_complete."""
    status = check_sessions(cfg, root)
    if status.ready:
        accounts = load_accounts(cfg, root)
        mark_setup_complete([a.id for a in accounts], setup_path(root))
        status.setup_complete = True
        status.message = "✅ Setup hoàn tất — bấm Bắt đầu bot để chạy"
    return status


def clear_setup(root: Path) -> None:
    reset_setup(setup_path(root))


def idle_login_hint(cfg: dict, root: Path) -> LoginStatus:
    """Trạng thái hiển thị khi chưa bấm Kiểm tra — không connect Playwright."""
    accounts = load_accounts(cfg, root)
    setup_file = setup_path(root)
    status = LoginStatus(setup_complete=is_setup_complete(setup_file))

    if not accounts:
        status.message = "Chưa cấu hình nick"
        return status

    acc = accounts[0]
    status.chrome_online = cdp_alive(acc.cdp_url)
    status.tiktok = {"id": acc.id, "name": acc.name, "logged_in": None}
    status.chatgpt = {"logged_in": None}

    if not status.chrome_online:
        status.message = "Chrome chưa chạy — bash scripts/start_chrome.sh"
    elif status.setup_complete:
        status.message = "Đã setup — bấm Kiểm tra nếu session hết hạn"
    else:
        status.message = "Login TikTok + ChatGPT trong Chrome (bot không can thiệp). Xong bấm Kiểm tra."

    return status
