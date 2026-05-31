"""Bot loop — 1+ nick TikTok, 1 ChatGPT, comment motionaistudio.cloud."""

from __future__ import annotations

import random
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml

ROOT = Path(__file__).resolve().parent.parent

from src.accounts import TikTokAccountConfig, chatgpt_cdp_url, load_accounts
from src.anti_spam import AntiSpamConfig, AntiSpamGuard, BotState, is_valid_tiktok_username
from src.chatgpt_web import ChatGPTWeb
from src.human_behavior import maybe_take_break
from src.multi_browser import MultiChromeSession, cdp_alive
from src.product_reply import ensure_product_mention, is_allowed_reply
from src.session_check import is_chatgpt_logged_in, is_tiktok_logged_in
from src.setup_state import is_setup_complete, setup_path
from src.tab_registry import TabRegistry
from src.tiktok_actions import TikTokActions
from src.keyword_pipeline import run_keyword_pipeline
from src.video_catalog import VideoCatalog
from src.vision_agent import VisionAgent


class BotStopped(Exception):
    pass


@dataclass
class AccountRuntime:
    config: TikTokAccountConfig
    state: BotState
    guard: AntiSpamGuard
    state_path: Path
    inbox_path: Path
    recent_users: list[str] = field(default_factory=list)
    replies_since_inbox: int = 0


def load_config() -> dict:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _sleep(seconds: float, stop_event: threading.Event | None) -> None:
    if stop_event is None:
        time.sleep(seconds)
        return
    if stop_event.wait(seconds):
        raise BotStopped()


def _pause_comments(guard: AntiSpamGuard, stop_event: threading.Event | None, log: Callable[[str], None]) -> None:
    delay = random.uniform(guard.config.delay_between_comments_min, guard.config.delay_between_comments_max)
    log(f"⏳ Chờ {delay:.0f}s...")
    _sleep(delay, stop_event)


def _pause_action(guard: AntiSpamGuard, stop_event: threading.Event | None) -> None:
    _sleep(random.uniform(guard.config.delay_action_min, guard.config.delay_action_max), stop_event)


def _check_stop(stop_event: threading.Event | None) -> None:
    if stop_event and stop_event.is_set():
        raise BotStopped()


def _init_accounts(cfg: dict, emit: Callable[[str], None]) -> list[AccountRuntime]:
    anti_cfg = AntiSpamConfig(**cfg["anti_spam"])
    runtimes: list[AccountRuntime] = []
    for acc in load_accounts(cfg, ROOT):
        state_path = ROOT / acc.state_file
        inbox_path = ROOT / acc.inbox_queue
        state = BotState.load(state_path, inbox_path)
        n = state.purge_invalid_inbox_leads()
        if n:
            state.save(state_path, inbox_path)
            emit(f"🧹 {acc.name}: bỏ {n} inbox lead không hợp lệ")
        guard = AntiSpamGuard(anti_cfg, state)
        runtimes.append(
            AccountRuntime(
                config=acc,
                state=state,
                guard=guard,
                state_path=state_path,
                inbox_path=inbox_path,
                recent_users=[x.username for x in state.inbox_queue[-20:]],
            )
        )
    return runtimes


def _can_comment(rt: AccountRuntime, ignore_active_hours: bool) -> tuple[bool, str]:
    ok, reason = rt.guard.can_comment_now()
    if not ok and ignore_active_hours and reason == "Ngoài khung giờ hoạt động":
        return True, "OK"
    return ok, reason


def _verify_sessions_ready(
    msession: MultiChromeSession,
    runtimes: list[AccountRuntime],
    cfg: dict,
    *,
    emit: Callable[[str], None],
) -> bool:
    """Kiểm tra nhanh — login đã verify trên GUI trước khi start."""
    setup_file = setup_path(ROOT)
    if not is_setup_complete(setup_file):
        emit("❌ Chưa setup — mở dashboard, login TikTok + ChatGPT, bấm Kiểm tra đăng nhập")
        return False

    base = cfg["tiktok"]["base_url"]
    gpt_url = cfg.get("chatgpt", {}).get("base_url", "https://chatgpt.com")

    for rt in runtimes:
        acc = rt.config
        if not cdp_alive(acc.cdp_url):
            emit(f"❌ Chrome chưa chạy (port {acc.cdp_port}) — chạy: bash scripts/start_chrome.sh")
            return False
        try:
            ctx = msession.connect_tiktok(acc)
            reg = TabRegistry(ctx, base, gpt_url, with_chatgpt=False)
            reg.focus_tiktok()
            if not is_tiktok_logged_in(reg.tiktok):
                emit(f"❌ {acc.name}: TikTok chưa login — bấm Kiểm tra đăng nhập trên dashboard")
                return False
            emit(f"✅ {acc.name}: TikTok OK")
        except Exception as exc:
            emit(f"❌ {acc.name}: {exc}")
            return False

    gacc = runtimes[0].config
    try:
        chatgpt_ctx = msession.connect_chatgpt()
        tiktok_ctx = msession.connect_tiktok(gacc)
        greg = TabRegistry(tiktok_ctx, base, gpt_url, chatgpt_context=chatgpt_ctx, with_chatgpt=True)
        greg.focus_chatgpt()
        if not is_chatgpt_logged_in(greg.chatgpt):
            emit("❌ ChatGPT chưa login — bấm Kiểm tra đăng nhập trên dashboard")
            return False
        emit("✅ ChatGPT OK")
    except Exception as exc:
        emit(f"❌ ChatGPT: {exc}")
        return False

    emit("✅ Session OK — bắt đầu comment")
    return True


def _finalize_reply(text: str, cfg: dict, guard: AntiSpamGuard, state: BotState, tabs, regen_fn, keyword, username, their_comment, sync_pages) -> str:
    text = ensure_product_mention(text, cfg)
    if guard.is_similar_reply(text):
        text = tabs.ask_chatgpt(regen_fn, keyword, username, their_comment, state.recent_reply_texts)
        sync_pages()
        text = ensure_product_mention(text, cfg)
    if not is_allowed_reply(text, cfg):
        text = tabs.ask_chatgpt(regen_fn, keyword, username, their_comment, state.recent_reply_texts)
        sync_pages()
        text = ensure_product_mention(text, cfg)
    return text[: int(cfg.get("comment_style", {}).get("max_length", 150))]


def run_bot(
    *,
    stop_event: threading.Event | None = None,
    ignore_active_hours: bool = False,
    log: Callable[[str], None] | None = None,
    on_status: Callable[..., None] | None = None,
) -> None:
    def emit(msg: str) -> None:
        if log:
            log(msg)
        else:
            print(msg)

    def status(**kwargs) -> None:
        if on_status:
            on_status(**kwargs)

    cfg = load_config()
    stealth = cfg.get("stealth", {})
    filters = cfg.get("filters", {})
    inbox_cfg = cfg.get("inbox", {})
    keywords = cfg["tiktok"]["search_keywords"]
    target_kw = cfg.get("target_comment_keywords", [])
    anti_cfg = AntiSpamConfig(**cfg["anti_spam"])
    accounts = load_accounts(cfg, ROOT)

    runtimes = _init_accounts(cfg, emit)
    poll_sec = float(cfg.get("setup", {}).get("poll_interval_sec", 5))

    def push_status(phase: str = "idle", account: AccountRuntime | None = None, **extra) -> None:
        totals = {rt.config.id: len(rt.state.comments_today) for rt in runtimes}
        status(
            phase=phase,
            account=account.config.name if account else "",
            account_id=account.config.id if account else "",
            replies_by_account=totals,
            replies_today=sum(totals.values()),
            daily_limit=anti_cfg.max_comments_per_day * len(runtimes),
            per_account_limit=anti_cfg.max_comments_per_day,
            inbox_pending=sum(len(rt.state.pending_inbox()) for rt in runtimes),
            active_hours=f"{anti_cfg.active_hours_start}h–{anti_cfg.active_hours_end}h",
            in_active_hours=AntiSpamGuard(anti_cfg, runtimes[0].state).is_active_hours(),
            **extra,
        )

    emit(f"🤖 TikTok Bot — motionaistudio.cloud")
    emit(f"   Flow: search → 3 bài mới nhất (≤90 ngày) → comment ≤7 ngày → GPT text → reply")
    for rt in runtimes:
        emit(f"   {rt.config.name}: {len(rt.state.comments_today)}/{rt.guard._effective_daily_limit()} reply hôm nay")
    emit(f"   ChatGPT: {chatgpt_cdp_url(cfg)}")
    if ignore_active_hours:
        emit("   ⚡ Bỏ qua khung giờ")

    push_status(phase="starting")

    try:
        emit("🔌 Đang kết nối Playwright + Chrome...")
        with MultiChromeSession(cfg) as msession:
            emit("🔍 Kiểm tra session...")
            push_status(phase="setup")
            if not _verify_sessions_ready(msession, runtimes, cfg, emit=emit):
                emit("🛑 Session chưa sẵn sàng — dừng")
                push_status(phase="stopped", message="Login chưa OK — bấm Kiểm tra trên dashboard")
                return

            chatgpt_ctx = msession.connect_chatgpt()
            first_acc = runtimes[0].config
            chatgpt_registry = TabRegistry(
                msession.connect_tiktok(first_acc),
                cfg["tiktok"]["base_url"],
                cfg.get("chatgpt", {}).get("base_url", "https://chatgpt.com"),
                chatgpt_context=chatgpt_ctx,
                with_chatgpt=True,
            )
            chatgpt = ChatGPTWeb(chatgpt_registry.chatgpt, cfg.get("chatgpt", {}))
            agent = VisionAgent(
                chatgpt,
                cfg.get("comment_style", {}),
                cfg.get("product_pitch", {}),
                filters,
                cfg.get("product", {}),
            )
            mistake_chance = stealth.get("typing_mistake_chance", 0.07)
            catalog_path = ROOT / cfg.get("paths", {}).get("video_catalog", "data/video_catalog.json")
            catalog = VideoCatalog(catalog_path)
            emit(f"📚 Catalog: {catalog.processed_count()} video đã xử lý")
            push_status(phase="running")

            while True:
                _check_stop(stop_event)

                if not any(_can_comment(rt, ignore_active_hours)[0] for rt in runtimes):
                    reasons = [f"{r.config.name}: {_can_comment(r, ignore_active_hours)[1]}" for r in runtimes]
                    emit(f"💤 Hết quota comment hôm nay: {' | '.join(reasons)}")
                    push_status(phase="waiting", message="Tất cả nick đủ limit — nghỉ 10 phút")
                    _sleep(600, stop_event)
                    continue

                totals = ", ".join(
                    f"{rt.config.name} {len(rt.state.comments_today)}/{rt.guard._effective_daily_limit()}"
                    for rt in runtimes
                )
                emit(f"\n📊 Hôm nay: {totals}")

                maybe_take_break(
                    stealth.get("session_break_chance", 0.08),
                    stealth.get("session_break_min", 120),
                    stealth.get("session_break_max", 300),
                )
                _check_stop(stop_event)

                keyword = random.choice(keywords)
                push_status(phase="running", keyword=keyword)

                run_keyword_pipeline(
                    keyword=keyword,
                    msession=msession,
                    runtimes=runtimes,
                    cfg=cfg,
                    filters=filters,
                    catalog=catalog,
                    agent=agent,
                    chatgpt_registry=chatgpt_registry,
                    chatgpt=chatgpt,
                    target_kw=target_kw,
                    inbox_cfg=inbox_cfg,
                    mistake_chance=mistake_chance,
                    ignore_active_hours=ignore_active_hours,
                    emit=emit,
                    stop_event=stop_event,
                    pause_comments=lambda: _pause_comments(runtimes[0].guard, stop_event, emit),
                    pause_action=lambda: _pause_action(runtimes[0].guard, stop_event),
                    check_stop=lambda: _check_stop(stop_event),
                    push_status=push_status,
                    chatgpt_ctx=chatgpt_ctx,
                    poll_sec=poll_sec,
                    on_status=status,
                )

                _pause_comments(runtimes[0].guard, stop_event, emit)

    except BotStopped:
        emit("🛑 Bot đã dừng")
        push_status(phase="stopped", message="Dừng bởi user")
    except KeyboardInterrupt:
        emit("👋 Dừng bởi user")
        push_status(phase="stopped")
    except Exception as exc:
        emit(f"❌ Lỗi: {exc}")
        push_status(phase="error", message=str(exc))
        raise
    finally:
        for rt in runtimes:
            rt.state.save(rt.state_path, rt.inbox_path)
        total = sum(len(rt.state.comments_today) for rt in runtimes)
        emit(f"👋 Xong. Tổng reply hôm nay: {total}")
        push_status(phase="idle")
