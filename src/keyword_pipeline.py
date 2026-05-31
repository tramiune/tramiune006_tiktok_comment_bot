"""Pipeline: search → 3 video mới nhất → scrape comment → GPT text → reply."""

from __future__ import annotations

from typing import Any, Callable

from src.multi_browser import MultiChromeSession
from src.product_reply import ensure_product_mention, is_allowed_reply
from src.tab_registry import TabRegistry
from src.tiktok_actions import TikTokActions
from src.video_catalog import VideoCatalog
from src.vision_agent import VisionAgent


def _nick_status_list(runtimes, ignore_active_hours: bool) -> list[dict[str, Any]]:
    rows = []
    for rt in runtimes:
        ok, reason = rt.guard.can_comment_now()
        if not ok and ignore_active_hours and reason == "Ngoài khung giờ hoạt động":
            ok = True
            reason = "OK"
        rows.append(
            {
                "id": rt.config.id,
                "name": rt.config.name,
                "replies_today": len(rt.state.comments_today),
                "daily_limit": rt.guard._effective_daily_limit(),
                "can_comment": ok,
                "status": reason,
            }
        )
    return rows


def _runtime_by_id(runtimes, nick_id: str):
    for rt in runtimes:
        if rt.config.id == nick_id:
            return rt
    return None



def _merged_recent_replies(runtimes) -> list[str]:
    texts: list[str] = []
    for rt in runtimes:
        texts.extend(rt.state.recent_reply_texts[-8:])
    return texts[-24:]


def run_keyword_pipeline(
    *,
    keyword: str,
    msession: MultiChromeSession,
    runtimes: list,
    cfg: dict,
    filters: dict,
    catalog: VideoCatalog,
    agent: VisionAgent,
    chatgpt_registry: TabRegistry,
    chatgpt,
    target_kw: list[str],
    inbox_cfg: dict,
    mistake_chance: float,
    ignore_active_hours: bool,
    emit: Callable[[str], None],
    stop_event,
    pause_comments: Callable,
    pause_action: Callable,
    check_stop: Callable,
    push_status: Callable,
    chatgpt_ctx,
    poll_sec: float,
    on_status: Callable | None,
) -> int:
    """Search 1 keyword → tối đa 3 video → reply. Trả số comment đã post."""
    from src.anti_spam import is_valid_tiktok_username
    from src.bot_runner import _can_comment
    from src.human_behavior import TabHumanizer
    from src.tiktok_verify import make_verify_guard

    scrape_acc = runtimes[0].config
    videos_per_search = int(filters.get("videos_per_search", 3))
    max_per_nick = int(filters.get("max_replies_per_nick_per_video", 3))
    verify_poll = float(cfg.get("tiktok", {}).get("verify_poll_sec", 5))

    verify_guard = make_verify_guard(
        emit=emit,
        stop_event=stop_event,
        on_status=on_status,
        poll_sec=verify_poll,
    )

    emit(f"\n🔍 Keyword: «{keyword}»")
    emit(f"   → Lấy {videos_per_search} bài gần nhất (≤{filters.get('max_video_age_days', 90)} ngày)")
    emit(f"   → Comment ≤{filters.get('max_comment_age_days', 7)} ngày · GPT chọn · text-only")

    ctx = msession.connect_tiktok(scrape_acc)
    registry = TabRegistry(
        ctx,
        cfg["tiktok"]["base_url"],
        cfg.get("chatgpt", {}).get("base_url", "https://chatgpt.com"),
        chatgpt_context=chatgpt_ctx,
        with_chatgpt=False,
    )
    registry.focus_tiktok()

    tiktok = TikTokActions(
        registry.tiktok,
        cfg["tiktok"]["base_url"],
        max_comment_age_days=int(filters.get("max_comment_age_days", 7)),
        max_video_age_days=int(filters.get("max_video_age_days", 90)),
        strict_date_filter=bool(filters.get("strict_date_filter", True)),
        strict_comment_age=bool(filters.get("strict_comment_age", True)),
        verify_guard=verify_guard,
    )

    if not tiktok.goto_search(keyword):
        emit("⚠️ Không mở được search — đổi keyword")
        return 0

    scroll_rounds = int(filters.get("search_scroll_rounds", 3))
    max_collect = int(filters.get("search_max_videos", 12))
    all_videos = tiktok.scroll_and_collect_search_videos(
        scroll_rounds=scroll_rounds,
        max_videos=max_collect,
    )
    fresh_videos = tiktok.filter_videos_by_max_age(all_videos, tiktok.max_video_age_days)
    emit(f"📅 {len(fresh_videos)}/{len(all_videos)} video ≤{tiktok.max_video_age_days} ngày (sort mới → cũ)")

    todo = [
        v for v in fresh_videos
        if v.get("video_id") and not catalog.is_processed(v["video_id"])
    ][:videos_per_search]

    skip_n = len([v for v in fresh_videos if v.get("video_id") and catalog.is_processed(v["video_id"])])
    if skip_n:
        emit(f"⏭️ Bỏ qua {skip_n} bài đã xử lý trước (lưu catalog)")
    if not todo:
        emit("💤 Hết bài mới cho keyword này — bot sẽ search keyword khác")
        return 0

    emit(f"🎯 Xử lý {len(todo)} bài: " + ", ".join(v["video_id"][-8:] for v in todo if v.get("video_id")))

    tabs = TabHumanizer(
        chatgpt_registry,
        cfg.get("stealth", {}).get("tab_switch_delay_min", 4),
        cfg.get("stealth", {}).get("tab_switch_delay_max", 12),
    )

    def sync_gpt():
        chatgpt_registry.refresh()
        agent.chatgpt.page = chatgpt_registry.chatgpt

    def plan_fn(*args, **kwargs):
        sync_gpt()
        kwargs.setdefault("max_per_nick_per_video", max_per_nick)
        return agent.plan_video_replies(*args, **kwargs)

    total_replies = 0

    for idx, v in enumerate(todo, 1):
        check_stop()
        vid = v["video_id"]
        url = v.get("url")
        if not url:
            catalog.mark_processed(vid, keyword=keyword, reason="no_url", replies=0)
            continue

        emit(f"\n📥 [{idx}/{len(todo)}] Video …{vid[-8:]} (~{v.get('age_days')} ngày)")
        if not tiktok.open_video_by_url(url, vid):
            emit("   ⚠️ Không mở được — đánh dấu xong, thử bài tiếp")
            catalog.mark_processed(vid, keyword=keyword, reason="open_failed", replies=0)
            continue

        scrape_limit = int(filters.get("scrape_comment_limit", 10))
        comments = tiktok.scroll_and_collect_recent_comments(limit=scrape_limit)
        record = {
            **v,
            "keyword": keyword,
            "comment_count_page": tiktok.get_page_comment_count(),
            "comments": comments,
        }
        catalog.upsert_video(vid, record)
        emit(f"   💬 {len(comments)} comment ≤{tiktok.max_comment_age_days} ngày")

        if not comments:
            emit("   ⏭️ Không có comment mới — lưu catalog, bài tiếp")
            catalog.mark_processed(vid, keyword=keyword, reason="no_fresh_comments", replies=0)
            pause_action()
            continue

        nicks = _nick_status_list(runtimes, ignore_active_hours)
        if not any(n["can_comment"] for n in nicks):
            emit("💤 Hết quota comment hôm nay")
            return total_replies

        block = TikTokActions.format_comments_for_gpt(comments)
        emit(f"   🤖 Gửi text ChatGPT ({len(comments)} comment)...")

        try:
            plan = tabs.ask_chatgpt(
                plan_fn,
                record,
                comments,
                nicks,
                keyword=keyword,
                recent_replies=_merged_recent_replies(runtimes),
                target_keywords=target_kw,
                light_return=True,
            )
        except Exception as exc:
            emit(f"   ⚠️ GPT lỗi: {exc} — thử bài tiếp")
            catalog.mark_processed(vid, keyword=keyword, reason="gpt_error", replies=0)
            pause_action()
            continue

        if not plan or plan.get("action") == "skip" or not plan.get("tasks"):
            emit(f"   ⏭️ GPT bỏ qua: {plan.get('reason', 'no tasks')}")
            catalog.mark_processed(vid, keyword=keyword, reason="gpt_skip", replies=0)
            pause_action()
            continue

        tasks = plan.get("tasks") or []
        emit(f"   📝 GPT chọn {len(tasks)} comment để reply")
        done = 0
        nick_video_counts: dict[str, int] = {}

        for task in tasks:
            check_stop()
            nick_id = (task.get("nick_id") or runtimes[0].config.id).strip()
            if nick_video_counts.get(nick_id, 0) >= max_per_nick:
                emit(f"   ⏭️ {nick_id} đủ {max_per_nick} reply/bài")
                continue

            rt = _runtime_by_id(runtimes, nick_id)
            if rt is None:
                continue
            ok_nick, reason_nick = _can_comment(rt, ignore_active_hours)
            if not ok_nick:
                emit(f"   ⚠️ {rt.config.name}: {reason_nick}")
                continue

            guard = rt.guard
            state = rt.state

            # Giữ tab video sau GPT — không reload / không scroll lại từ đầu
            registry.focus_tiktok()
            if tiktok.get_current_video_id() != vid:
                emit("   ↻ Quay lại tab video...")
                if not tiktok.open_video_by_url(url, vid):
                    emit("   ⚠️ không mở lại video")
                    continue

            username = (task.get("target_username") or "unknown").lstrip("@").strip()
            their_comment = (task.get("their_comment") or "").strip()
            hint_index = int(task.get("comment_index", 0))

            comment_index = tiktok.find_comment_for_reply(
                username, their_comment, hint_index=hint_index
            )
            if comment_index is None:
                emit(f"   ❌ Không tìm thấy comment @{username}: «{their_comment[:55]}»")
                continue

            if not tiktok.is_comment_fresh(comment_index):
                emit(f"   ⏭️ comment #{comment_index} quá cũ")
                continue

            dom_user = tiktok.get_comment_username(comment_index)
            if is_valid_tiktok_username(dom_user or ""):
                username = dom_user  # type: ignore[assignment]

            thread_key = username if username != "unknown" else f"anon_{vid}_{comment_index}"
            if guard.state.already_replied(vid, thread_key):
                emit(f"   ⏭️ đã reply @{thread_key} trên bài này")
                continue

            reply_text = (task.get("reply") or "").strip()
            if not reply_text:
                continue
            reply_text = ensure_product_mention(reply_text, cfg)

            if guard.is_similar_reply(reply_text):
                try:
                    sync_gpt()
                    reply_text = agent.regenerate_reply(keyword, username, their_comment, state.recent_reply_texts)
                    reply_text = ensure_product_mention(reply_text, cfg)
                except Exception:
                    pass
            if guard.is_similar_reply(reply_text):
                emit("   ⏭️ reply trùng câu cũ — bỏ")
                continue
            if not is_allowed_reply(reply_text, cfg):
                emit("   ⏭️ reply thiếu motionaistudio.cloud")
                continue

            emit(f"   ↩️ Reply #{comment_index} @{username}...")
            posted = tiktok.reply_to_comment(
                comment_index,
                reply_text,
                mistake_chance=mistake_chance,
            )

            if posted:
                track = username if is_valid_tiktok_username(username) else f"anon_{vid}_{comment_index}"
                guard.state.record_reply(
                    vid,
                    track,
                    their_comment,
                    reply_text,
                    keyword,
                    queue_inbox=inbox_cfg.get("enabled", False) and is_valid_tiktok_username(username),
                )
                state.save(rt.state_path, rt.inbox_path)
                catalog.mark_comment_replied(vid, comment_index, nick_id)
                nick_video_counts[nick_id] = nick_video_counts.get(nick_id, 0) + 1
                done += 1
                total_replies += 1
                emit(f"   ✅ → @{track}: {reply_text[:90]}...")
                push_status(phase="running", account=rt, last_reply=reply_text[:80])
                pause_comments()
            else:
                emit(f"   ⚠️ không reply được comment #{comment_index} — bỏ (chỉ reply, không comment mới)")

        catalog.mark_processed(vid, keyword=keyword, reason="done" if done else "no_post", replies=done)
        if done:
            emit(f"   ✔️ Bài …{vid[-8:]}: {done} reply — đã lưu catalog (không reply lại)")
        else:
            emit(f"   ⏭️ Bài …{vid[-8:]}: không comment được — thử bài tiếp")
        pause_action()

    if total_replies == 0:
        emit(f"\n📭 Keyword «{keyword}»: 0 reply trên {len(todo)} bài → search keyword khác")
    else:
        emit(f"\n✅ Keyword «{keyword}»: {total_replies} reply tổng")

    return total_replies
