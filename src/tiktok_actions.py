"""Thao tác TikTok: search, scroll, click video, comment."""

from __future__ import annotations

import random
import re
import time
from urllib.parse import quote

from typing import Callable

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeout

from src.date_filter import format_age_display, is_within_max_age, parse_tiktok_age_days, video_id_to_age_days
from src.human_behavior import human_scroll, human_type, idle_on_page_no_scroll, jitter_mouse, think_pause, wander_mouse


class TikTokActions:
    COMMENT_INPUT_SELECTORS = [
        '[data-e2e="comment-input"]',
        'div[contenteditable="true"][role="textbox"]',
        '.public-DraftEditor-content',
        '[placeholder*="comment" i]',
        '[placeholder*="bình luận" i]',
    ]
    POST_BUTTON_SELECTORS = [
        '[data-e2e="comment-post"]',
        'button:has-text("Post")',
        'button:has-text("Đăng")',
    ]
    REPLY_EDITOR_CONTAINER = 'div[class*="DivReplyCommentEditorContainer"]'
    REPLY_INPUT_SELECTORS = [
        'div[class*="DivReplyCommentEditorContainer"] [contenteditable="true"]',
        'div[class*="DivReplyCommentEditorContainer"] .public-DraftEditor-content',
        'div[class*="ReplyCommentEditor"] [contenteditable="true"]',
    ]
    VIDEO_SELECTORS = [
        '[data-e2e="search-card-item"]',
        '[data-e2e="search_top-item"]',
        'div[id^="grid-item-container"]',
        'a[href*="/video/"]',
    ]
    COMMENT_ITEM_SELECTORS = [
        'div[class*="DivCommentItemWrapper"]',
        'div[class*="DivCommentObjectWrapper"]',
        '[data-e2e="comment-item"]',
        'div[class*="DivCommentItemContainer"]',
        'div[class*="CommentItemContainer"]',
        'div[class*="CommentItem"]',
        'div[class*="comment-item"]',
    ]
    REPLY_BTN_SELECTORS = [
        '[data-e2e="comment-reply-1"]',
        '[data-e2e="comment-reply-button"]',
        '[data-e2e*="comment-reply"]',
        'span:has-text("Reply")',
        'span:has-text("Trả lời")',
        'button:has-text("Reply")',
        'button:has-text("Trả lời")',
        'p:has-text("Reply")',
        'p:has-text("Trả lời")',
    ]
    TIME_HINT_SELECTORS = [
        '[data-e2e="comment-time"]',
        '[data-e2e="browser-create-time"]',
        'span[data-e2e="video-author-time"]',
        'span[class*="CommentTime"]',
        'span[class*="Time"]',
        'span[class*="time"]',
        'span[class*="SpanText"]',
    ]
    TIME_IN_TEXT_RE = re.compile(
        r"\d+\s*(?:"
        r"h|hr|hrs|hour|hours|giờ|"
        r"m|min|mins|minute|minutes|phút|"
        r"d|day|days|ngày|"
        r"w|week|weeks|tuần"
        r")\s*(?:ago|trước)?|just now|vừa xong|hôm qua|yesterday",
        re.I,
    )
    TIME_MD_RE = re.compile(r"\b(\d{1,2})[-/](\d{1,2})\b")
    PLACEHOLDER_USERNAMES = frozenset({"", "unknown", "user", "username"})

    def __init__(
        self,
        page: Page,
        base_url: str = "https://www.tiktok.com",
        max_comment_age_days: int = 30,
        max_video_age_days: int = 180,
        strict_date_filter: bool = True,
        strict_comment_age: bool = True,
        verify_guard: Callable[[Page], bool] | None = None,
    ):
        self.page = page
        self.base_url = base_url.rstrip("/")
        self.max_comment_age_days = max_comment_age_days
        self.max_video_age_days = max_video_age_days
        self.strict_date_filter = strict_date_filter
        self.strict_comment_age = strict_comment_age
        self.verify_guard = verify_guard
        self._locked_video_id: str | None = None
        self._locked_video_url: str | None = None

    def _wait_if_verify(self) -> None:
        """Dừng chờ user nếu TikTok bắt captcha."""
        if not self.verify_guard:
            return
        if not self.verify_guard(self.page):
            from src.bot_runner import BotStopped
            raise BotStopped()

    def _search_video_locator(self):
        """Một danh sách video thống nhất — index GPT = index bot."""
        for sel in self.VIDEO_SELECTORS:
            items = self.page.locator(sel)
            if items.count() > 0:
                return items
        return self.page.locator('a[href*="/video/"]')

    def _href_to_video_url(self, href: str | None) -> str | None:
        if not href or "/video/" not in href:
            return None
        return href if href.startswith("http") else f"{self.base_url}{href}"

    def get_search_video_url(self, index: int) -> str | None:
        items = self._search_video_locator()
        if items.count() <= index:
            return None
        item = items.nth(index)
        candidates = []
        try:
            candidates.append(item.get_attribute("href", timeout=2000))
        except PlaywrightTimeout:
            pass
        link = item.locator('a[href*="/video/"]').first
        if link.count() > 0:
            try:
                candidates.append(link.get_attribute("href", timeout=2000))
            except PlaywrightTimeout:
                pass
        for href in candidates:
            url = self._href_to_video_url(href)
            if url:
                return url
        return None

    def ensure_video_id(self, expected_id: str) -> bool:
        if not expected_id or not expected_id.isdigit():
            return True
        current = self.get_current_video_id()
        if expected_id in current:
            return True
        print(f"⚠️ Sai video: cần {expected_id}, đang ở {current}")
        return False

    def reopen_locked_video(self) -> bool:
        if not self._locked_video_url:
            return False
        print(f"↩️ Mở lại video đúng: ...{self._locked_video_url[-24:]}")
        try:
            self.page.goto(self._locked_video_url, wait_until="commit", timeout=90000)
        except PlaywrightTimeout:
            pass
        think_pause(2, 3)
        if self._locked_video_id:
            return self.ensure_video_id(self._locked_video_id)
        return "/video/" in (self.page.url or "")

    def open_video_by_url(self, url: str, video_id: str | None = None) -> bool:
        self._locked_video_url = url
        self._locked_video_id = video_id
        try:
            self.page.goto(url, wait_until="commit", timeout=90000)
        except PlaywrightTimeout:
            if "/video/" not in (self.page.url or ""):
                return False
        think_pause(2, 3)
        if video_id:
            ok = self.ensure_video_id(video_id)
            self._wait_if_verify()
            return ok
        self._locked_video_id = self.get_current_video_id()
        ok = "/video/" in (self.page.url or "")
        self._wait_if_verify()
        return ok

    def open_search_video_by_index(self, index: int) -> bool:
        """Mở video bằng URL trực tiếp — tránh click lệch / lăn feed."""
        url = self.get_search_video_url(index)
        vid = self.get_search_video_id(index)
        if url:
            print(f"▶️ Mở video #{index} (id {vid or '?'})")
            if self.open_video_by_url(url, vid):
                return True
            print("⚠️ goto video timeout — thử click")
        return self.click_video_by_index(index)

    @staticmethod
    def _parse_count_from_text(text: str) -> int:
        if not text:
            return 0
        cleaned = text.strip().upper().replace(",", "").replace(" ", "")
        m = re.search(r"([\d.]+)([KM])?", cleaned)
        if not m:
            return 0
        n = float(m.group(1))
        suffix = (m.group(2) or "").upper()
        if suffix == "K":
            n *= 1000
        elif suffix == "M":
            n *= 1_000_000
        return int(n)

    def collect_search_videos(self, limit: int = 16) -> list[dict]:
        """Quét grid search — index, tuổi, likes, url."""
        items = self._search_video_locator()
        count = min(items.count(), limit)
        results: list[dict] = []
        for i in range(count):
            vid = self.get_search_video_id(i)
            url = self.get_search_video_url(i)
            age = self.get_search_video_age_days(i)
            if age is None and vid:
                age = video_id_to_age_days(vid)
            likes = 0
            snippet = ""
            try:
                raw = items.nth(i).inner_text(timeout=2500)
                snippet = raw[:140].replace("\n", " | ")
                likes = self._parse_likes_from_card_text(raw)
            except PlaywrightTimeout:
                pass
            results.append(
                {
                    "index": i,
                    "video_id": vid,
                    "url": url,
                    "age_days": age,
                    "likes": likes,
                    "snippet": snippet,
                }
            )
        return results

    def scroll_and_collect_search_videos(
        self,
        scroll_rounds: int = 8,
        max_videos: int = 40,
    ) -> list[dict]:
        """Scroll search grid và gom video (dedupe theo video_id)."""
        seen: set[str] = set()
        merged: list[dict] = []
        for round_i in range(max(1, scroll_rounds)):
            batch = self.collect_search_videos(limit=max_videos)
            added = 0
            for v in batch:
                vid = v.get("video_id")
                if not vid or vid in seen:
                    continue
                seen.add(vid)
                merged.append(v)
                added += 1
            if round_i < scroll_rounds - 1:
                self.scroll_search_results()
                think_pause(1.5, 2.5)
            if added == 0 and round_i > 0:
                break
        return merged[:max_videos]

    @staticmethod
    def filter_videos_by_max_age(videos: list[dict], max_days: int) -> list[dict]:
        out = []
        for v in videos:
            age = v.get("age_days")
            if age is None and v.get("video_id"):
                age = video_id_to_age_days(v["video_id"])
                v["age_days"] = age
            if age is not None and age <= max_days:
                out.append(v)
        out.sort(key=lambda x: (x.get("age_days") if x.get("age_days") is not None else 9999))
        return out

    def _parse_likes_from_card_text(self, text: str) -> int:
        """Lấy số like trên thẻ search (proxy engagement trước khi mở video)."""
        if not text:
            return 0
        nums = []
        for part in re.split(r"[\n|]", text):
            part = part.strip()
            if re.fullmatch(r"[\d.,]+[KMkm]?", part.replace(" ", "")):
                nums.append(self._parse_count_from_text(part))
            elif re.search(r"^\d{1,3}-\d{1,2}$", part) or re.search(r"^\d{4}-\d", part):
                continue
        return max(nums) if nums else 0

    def get_page_comment_count(self) -> int:
        for sel in (
            '[data-e2e="comment-count"]',
            'strong[data-e2e="comment-count"]',
            '[data-e2e="browse-comment-count"]',
            'button[data-e2e="comment-icon"] strong',
        ):
            loc = self.page.locator(sel).first
            if loc.count() == 0:
                continue
            try:
                n = self._parse_count_from_text(loc.inner_text(timeout=2000))
                if n > 0:
                    return n
            except PlaywrightTimeout:
                continue
        return 0

    def pick_and_open_best_search_video(self, peek_count: int = 4) -> dict | None:
        """
        Bot tự chọn: video mới nhất trong grid → so số comment → mở video thắng.
        Không dùng ChatGPT / ảnh.
        """
        cands = self.collect_search_videos(limit=16)
        for c in cands:
            if c["age_days"] is None and c.get("video_id"):
                c["age_days"] = video_id_to_age_days(c["video_id"])

        eligible = [
            c
            for c in cands
            if c.get("url")
            and c.get("video_id")
            and c.get("age_days") is not None
            and c["age_days"] <= self.max_video_age_days
        ]
        if not eligible:
            eligible = [c for c in cands if c.get("url") and c.get("video_id")]

        eligible.sort(
            key=lambda c: (
                c.get("age_days") if c.get("age_days") is not None else 9999,
                -c.get("likes", 0),
            )
        )
        shortlist = eligible[: max(1, peek_count)]
        if not shortlist:
            print("⚠️ Không có video trên trang search")
            return None

        best: dict | None = None
        for c in shortlist:
            if not self.open_video_by_url(c["url"], c.get("video_id")):
                continue
            cc = self.get_page_comment_count()
            c["comment_count"] = cc
            age = c.get("age_days")
            print(
                f"📊 Video #{c['index']} ~{age if age is not None else '?'}d "
                f"— {cc} comment, {c.get('likes', 0)} like"
            )
            if best is None:
                best = dict(c)
                continue
            if cc > best.get("comment_count", 0):
                best = dict(c)
            elif cc == best.get("comment_count", 0):
                if (c.get("age_days") or 999) < (best.get("age_days") or 999):
                    best = dict(c)

        if not best:
            return None

        print(
            f"✅ Chọn video #{best['index']} "
            f"(~{best.get('age_days')}d, {best.get('comment_count', 0)} comment)"
        )
        if best.get("url") and not self.ensure_video_id(best.get("video_id") or ""):
            self.open_video_by_url(best["url"], best.get("video_id"))
        return best

    def goto_search(self, keyword: str) -> bool:
        # /search/video → tránh tab LIVE/User, chỉ lấy video
        url = f"{self.base_url}/search/video?q={quote(keyword)}"
        print(f"🔍 Search video: {keyword}")
        if self._navigate(url):
            self._click_videos_tab()
            wander_mouse(self.page)
            if self._search_results_ready():
                return True

        print("⚠️ URL search timeout — thử ô tìm kiếm TikTok...")
        if self._goto_via_search_box(keyword):
            self._click_videos_tab()
            wander_mouse(self.page)
            return self._search_results_ready()

        print("❌ Không mở được trang search TikTok")
        return False

    def _is_please_wait(self) -> bool:
        try:
            text = self.page.locator("body").inner_text(timeout=3000).lower()
        except PlaywrightTimeout:
            return False
        except Exception:
            return False
        return "please wait" in text or "vui lòng đợi" in text

    def _search_results_ready(self) -> bool:
        for sel in self.VIDEO_SELECTORS:
            if self.page.locator(sel).count() > 0:
                return True
        return False

    def _navigate(self, url: str, timeout_ms: int = 90000) -> bool:
        """Mở URL TikTok — retry nếu timeout / Please wait."""
        attempts = [
            ("commit", timeout_ms),
            ("domcontentloaded", max(45000, timeout_ms // 2)),
        ]
        for round_idx in range(3):
            for wait_until, to in attempts:
                try:
                    self.page.goto(url, wait_until=wait_until, timeout=to)
                    think_pause(2, 4)
                    if self._is_please_wait():
                        print("⚠️ TikTok 'Please wait...' — reload")
                        try:
                            self.page.reload(wait_until="commit", timeout=60000)
                        except PlaywrightTimeout:
                            pass
                        think_pause(3, 5)
                    if self._search_results_ready() or "tiktok.com" in (self.page.url or ""):
                        self._wait_if_verify()
                        return True
                except PlaywrightTimeout:
                    if self._search_results_ready():
                        print("⚠️ goto timeout nhưng đã có kết quả — tiếp tục")
                        return True
                    if "tiktok.com/search" in (self.page.url or ""):
                        print("⚠️ goto timeout — đang ở trang search, chờ thêm...")
                        think_pause(4, 6)
                        if self._search_results_ready():
                            return True
                except Exception as exc:
                    print(f"⚠️ goto lỗi: {exc}")
            think_pause(5, 8)
        return False

    def _goto_via_search_box(self, keyword: str) -> bool:
        if "tiktok.com" not in (self.page.url or ""):
            if not self._navigate(f"{self.base_url}/foryou", timeout_ms=60000):
                if not self._navigate(self.base_url, timeout_ms=60000):
                    return False

        for sel in (
            'input[data-e2e="search-box-input"]',
            'input[name="q"]',
            'form[action*="search"] input',
            'input[placeholder*="Search"]',
            'input[placeholder*="Tìm"]',
        ):
            inp = self.page.locator(sel).first
            if inp.count() == 0:
                continue
            try:
                inp.click(timeout=5000)
                think_pause(0.3, 0.6)
                inp.fill(keyword)
                think_pause(0.3, 0.6)
                self.page.keyboard.press("Enter")
                think_pause(3, 5)
                if self._search_results_ready():
                    return True
                video_url = f"{self.base_url}/search/video?q={quote(keyword)}"
                if self._navigate(video_url, timeout_ms=60000):
                    return self._search_results_ready()
            except PlaywrightTimeout:
                continue
        return False

    def _click_videos_tab(self) -> None:
        """Đảm bảo tab Video (không phải LIVE/User)."""
        tab_selectors = [
            '[data-e2e="search-video-tab"]',
            'span:has-text("Video")',
            'span:has-text("Videos")',
            'button:has-text("Video")',
        ]
        for sel in tab_selectors:
            tab = self.page.locator(sel).first
            if tab.count() == 0:
                continue
            try:
                tab.click(timeout=3000)
                think_pause(1.5, 2.5)
                print("📺 Tab Video")
                return
            except PlaywrightTimeout:
                continue

    def _parse_age_from_text(self, text: str) -> int | None:
        if not text:
            return None
        # Ưu tiên chuỗi kiểu "1h ago", "8h ago" (TikTok desktop hay dùng)
        for m in self.TIME_IN_TEXT_RE.finditer(text):
            chunk = m.group(0)
            age = parse_tiktok_age_days(chunk)
            if age is not None:
                return age
        candidates = re.findall(
            r"\d+\s*(?:giây|phút|giờ|ngày|tuần|tháng|năm|s|m|h|d|w|mo|y)\b(?:\s*(?:ago|trước))?"
            r"|\d+\s*(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?)\s*(?:ago|trước)?"
            r"|\d{4}[-/]\d{1,2}[-/]\d{1,2}"
            r"|vừa xong|hôm qua|just now|yesterday",
            text.lower(),
        )
        for chunk in candidates:
            age = parse_tiktok_age_days(chunk)
            if age is not None:
                return age
        return parse_tiktok_age_days(text)

    def _extract_age_from_blob(self, blob: str) -> tuple[int | None, str]:
        """Ưu tiên '4d ago' / '1h ago' trước '5-10' (tháng-ngày)."""
        if not blob:
            return None, ""
        # Relative trước — chính xác hơn với comment mới
        for m in self.TIME_IN_TEXT_RE.finditer(blob):
            raw = m.group(0).strip()
            age = parse_tiktok_age_days(raw)
            if age is not None:
                return age, raw
        # TikTok cũ hơn ~1 tuần hay hiện kiểu 5-10 = tháng 5 ngày 10
        for m in self.TIME_MD_RE.finditer(blob):
            raw = m.group(0)
            age = parse_tiktok_age_days(raw)
            if age is not None:
                return age, raw
        age = self._parse_age_from_text(blob)
        return age, blob.strip().split("\n")[0][:20] if blob else ""

    def _comment_item_text_blob(self, item) -> str:
        """Gom text trong comment item — bắt cả span thời gian riêng."""
        try:
            parts = item.evaluate(
                """el => {
                    const out = [];
                    const dateRe = /^(\\d{1,2}[-\\/]\\d{1,2}|\\d+[hdwm]\\s*ago|just now|vừa xong)$/i;
                    el.querySelectorAll('span, time, a, p, div').forEach(n => {
                        const t = (n.innerText || '').trim();
                        if (!t || t.length > 80) return;
                        if (n.children.length === 0 || dateRe.test(t)) out.push(t);
                    });
                    if (out.length) return out.join('\\n');
                    return (el.innerText || '').trim();
                }"""
            )
            if parts:
                return str(parts)
        except Exception:
            pass
        try:
            return item.inner_text(timeout=2000)
        except PlaywrightTimeout:
            return ""

    def _read_comment_age(self, item, index: int | None = None) -> tuple[int | None, str]:
        """Đọc tuổi comment từ nhiều nguồn DOM — ưu tiên label thời gian riêng."""
        sources: list[str] = []
        if index is not None:
            label = self.get_comment_time_label(index)
            if label:
                sources.append(label)
        try:
            sources.append(item.inner_text(timeout=2000))
        except PlaywrightTimeout:
            pass
        sources.append(self._comment_item_text_blob(item))

        seen: set[str] = set()
        for text in sources:
            if not text or text in seen:
                continue
            seen.add(text)
            age, raw = self._extract_age_from_blob(text)
            if age is not None:
                return age, raw
            for line in text.splitlines():
                line = line.strip()
                if not line or len(line) > 16:
                    continue
                age = parse_tiktok_age_days(line)
                if age is not None:
                    return age, line
        return None, ""

    def get_search_video_age_days(self, index: int) -> int | None:
        items = self._search_video_locator()
        if items.count() <= index:
            return None
        try:
            return self._parse_age_from_text(items.nth(index).inner_text(timeout=3000))
        except PlaywrightTimeout:
            return None

    def get_search_video_id(self, index: int) -> str | None:
        items = self._search_video_locator()
        if items.count() <= index:
            return None
        item = items.nth(index)
        hrefs: list[str | None] = []
        try:
            hrefs.append(item.get_attribute("href", timeout=2000))
        except PlaywrightTimeout:
            pass
        links = item.locator('a[href*="/video/"]')
        for i in range(min(links.count(), 5)):
            try:
                hrefs.append(links.nth(i).get_attribute("href", timeout=2000))
            except PlaywrightTimeout:
                continue
        for href in hrefs:
            if href:
                m = re.search(r"/video/(\d+)", href)
                if m:
                    return m.group(1)
        return None

    def is_search_video_fresh(self, index: int) -> bool:
        vid = self.get_search_video_id(index)
        if vid:
            age = video_id_to_age_days(vid)
            if age is not None:
                ok = age <= self.max_video_age_days
                if ok:
                    print(f"📅 Video #{index} ~{age} ngày trước (OK ≤{self.max_video_age_days}d)")
                else:
                    print(f"⏭️ Video #{index} quá cũ (~{age} ngày)")
                return ok

        age = self.get_search_video_age_days(index)
        ok = is_within_max_age(age, self.max_video_age_days, strict=self.strict_date_filter)
        if age is not None and not ok:
            print(f"⏭️ Video #{index} quá cũ (~{age} ngày, max {self.max_video_age_days})")
        elif age is not None:
            print(f"📅 Video #{index} ~{age} ngày trước (OK)")
        elif self.strict_date_filter:
            print(f"⚠️ Video #{index} không đọc được ngày — bỏ qua (strict)")
        else:
            print(f"⚠️ Video #{index} không đọc được ngày — cho qua")
        return ok

    def get_current_video_age_days(self) -> int | None:
        vid = self.get_current_video_id()
        if vid and vid.isdigit():
            age = video_id_to_age_days(vid)
            if age is not None:
                return age
        for sel in self.TIME_HINT_SELECTORS + ['[data-e2e="detail-video-upload-time"]']:
            loc = self.page.locator(sel).first
            if loc.count() == 0:
                continue
            try:
                age = self._parse_age_from_text(loc.inner_text(timeout=2000))
                if age is not None:
                    return age
            except PlaywrightTimeout:
                continue
        return None

    def is_current_video_fresh(self) -> bool:
        age = self.get_current_video_age_days()
        if age is None:
            vid = self.get_current_video_id()
            age = video_id_to_age_days(vid) if vid else None
        ok = is_within_max_age(age, self.max_video_age_days, strict=False)
        if age is not None and not ok:
            print(f"⏭️ Video quá cũ (~{age} ngày, max {self.max_video_age_days})")
        elif age is not None:
            print(f"📅 Video ~{age} ngày trước (OK ≤{self.max_video_age_days}d)")
        return ok if age is not None else not self.strict_date_filter

    def get_comment_age_days(self, index: int) -> int | None:
        item = self._comment_item(index)
        if item is None:
            return None
        age, _ = self._read_comment_age(item, index=index)
        return age

    def get_comment_time_raw(self, index: int) -> str:
        item = self._comment_item(index)
        if item is None:
            return ""
        _, raw = self._read_comment_age(item, index=index)
        return raw

    def is_comment_fresh(self, index: int) -> bool:
        age = self.get_comment_age_days(index)
        if age is None:
            if self.strict_comment_age:
                print(
                    f"⏭️ Comment #{index} không đọc được ngày — bỏ qua "
                    f"(strict ≤{self.max_comment_age_days} ngày)"
                )
                return False
            print(f"⚠️ Comment #{index} không đọc được ngày — cho qua (non-strict)")
            return True
        ok = age <= self.max_comment_age_days
        if not ok:
            print(f"⏭️ Comment #{index} quá cũ (~{age} ngày, max {self.max_comment_age_days})")
        else:
            print(f"📅 Comment ~{age} ngày trước (OK ≤{self.max_comment_age_days}d)")
        return ok

    def _comment_item(self, index: int):
        for sel in self.COMMENT_ITEM_SELECTORS:
            items = self.page.locator(sel)
            if items.count() > index:
                return items.nth(index)
        # Fallback: comment-level-1 là span text — leo lên wrapper cha
        level1 = self.page.locator('[data-e2e="comment-level-1"]')
        if level1.count() > index:
            wrapper = level1.nth(index).locator(
                'xpath=ancestor::div[contains(@class,"DivCommentItemWrapper")][1]'
            )
            if wrapper.count() > 0:
                return wrapper.first
            return level1.nth(index)
        return None

    def _reply_button(self, index: int):
        """Nút Reply desktop: [data-e2e=comment-reply-1] — sibling của text comment."""
        replies = self.page.locator('[data-e2e="comment-reply-1"]')
        if replies.count() > index:
            return replies.nth(index)
        item = self._comment_item(index)
        if item is not None:
            btn = item.locator('[data-e2e="comment-reply-1"]').first
            if btn.count() > 0:
                return btn
        return None

    def _reply_editor_visible(self) -> bool:
        return self.page.locator(
            f'{self.REPLY_EDITOR_CONTAINER} [contenteditable="true"]'
        ).count() > 0

    def _locate_reply_editor(self):
        """Ô 'Add a reply...' — không nhầm 'Add comment...' ở footer."""
        containers = self.page.locator(self.REPLY_EDITOR_CONTAINER)
        for i in range(containers.count() - 1, -1, -1):
            box = containers.nth(i)
            try:
                if not box.is_visible(timeout=800):
                    continue
            except PlaywrightTimeout:
                continue
            for sel in (
                '[contenteditable="true"]',
                '.public-DraftEditor-content',
                '[data-e2e="comment-text"]',
            ):
                editor = box.locator(sel).first
                if editor.count() > 0:
                    try:
                        if editor.is_visible(timeout=800):
                            return editor
                    except PlaywrightTimeout:
                        continue

        for sel in self.REPLY_INPUT_SELECTORS:
            editor = self.page.locator(sel).first
            if editor.count() == 0:
                continue
            try:
                if editor.is_visible(timeout=800):
                    return editor
            except PlaywrightTimeout:
                continue

        # Fallback: comment-input đầu tiên trong DOM (reply nằm trên footer)
        inputs = self.page.locator('[data-e2e="comment-input"]')
        if inputs.count() > 0:
            first = inputs.first
            try:
                label = first.inner_text(timeout=1500).lower()
            except PlaywrightTimeout:
                label = ""
            if "reply" in label or "trả lời" in label:
                editor = first.locator('[contenteditable="true"]').first
                if editor.count() > 0:
                    return editor
        return None

    def _locate_reply_post_button(self):
        """Nút Post trong khung reply — không bấm Post của ô comment mới."""
        containers = self.page.locator(self.REPLY_EDITOR_CONTAINER)
        for i in range(containers.count() - 1, -1, -1):
            box = containers.nth(i)
            try:
                if not box.is_visible(timeout=800):
                    continue
            except PlaywrightTimeout:
                continue
            btn = box.locator('[data-e2e="comment-post"]').first
            if btn.count() > 0:
                return btn
        btn = self.page.locator('[data-e2e="comment-post"]').first
        return btn if btn.count() > 0 else None

    def _ensure_comments_visible(self) -> bool:
        """Desktop: mở panel comment + tab Comments nếu chưa có DOM comment."""
        if self._comment_item_count() > 0:
            return True
        self.open_comment_section()
        self._wait_for_comments_loaded(timeout_sec=10.0)
        if self._comment_item_count() > 0:
            return True
        try:
            self.page.evaluate(
                """() => {
                    const vw = window.innerWidth;
                    for (const n of document.querySelectorAll('button, span, div')) {
                        const t = (n.innerText || '').trim();
                        const r = n.getBoundingClientRect();
                        if (t === 'Comments' && r.width > 0 && r.x > vw * 0.55) {
                            n.click();
                            return true;
                        }
                    }
                    return false;
                }"""
            )
            think_pause(1.5, 2.5)
            self.open_comment_section()
            self._wait_for_comments_loaded(timeout_sec=8.0)
        except Exception:
            pass
        return self._comment_item_count() > 0

    def get_comment_username(self, index: int) -> str | None:
        item = self._comment_item(index)
        if item is None:
            return None
        for sel in (
            '[data-e2e="comment-username-1"]',
            '[data-e2e="comment-username"]',
            'a[data-e2e="comment-username"]',
            'a[href*="/@"]',
        ):
            loc = item.locator(sel).first
            if loc.count() == 0:
                continue
            try:
                href = loc.get_attribute("href", timeout=2000)
                if href:
                    m = re.search(r"/@([\w.\-]+)", href)
                    if m:
                        return m.group(1)
                text = loc.inner_text(timeout=2000).strip().lstrip("@")
                if re.match(r"^[\w.\-]{2,24}$", text):
                    return text
            except PlaywrightTimeout:
                continue
        return None

    def screenshot_bytes(self) -> bytes:
        return self.page.screenshot(type="png", full_page=False)

    def scroll_search_results(self) -> None:
        human_scroll(self.page)
        time.sleep(random.uniform(1, 2))

    def click_video_by_index(self, index: int) -> bool:
        """Click trực tiếp trên grid search — fallback khi goto URL lỗi."""
        items = self._search_video_locator()
        count = items.count()
        if count == 0:
            return False
        idx = min(index, count - 1)
        jitter_mouse(self.page)
        try:
            items.nth(idx).click(timeout=8000)
            time.sleep(random.uniform(2, 4))
            self._locked_video_id = self.get_current_video_id()
            self._locked_video_url = self.page.url
            return "/video/" in (self.page.url or "")
        except PlaywrightTimeout:
            return False

    def get_current_video_id(self) -> str:
        url = self.page.url
        match = re.search(r"/video/(\d+)", url)
        return match.group(1) if match else url

    def get_creator_from_page(self) -> str:
        selectors = [
            '[data-e2e="browse-username"]',
            '[data-e2e="video-author-uniqueid"]',
            'h2[data-e2e="user-title"]',
            'a[href*="/@"]',
        ]
        for sel in selectors:
            loc = self.page.locator(sel).first
            if loc.count() > 0:
                text = loc.inner_text(timeout=2000).strip()
                if text:
                    return text.lstrip("@")
        match = re.search(r"/@([^/?#]+)", self.page.url)
        return match.group(1) if match else "unknown"

    def watch_video(self, seconds: float) -> None:
        print(f"👀 Xem video {seconds:.0f}s (không scroll — tránh lăn bài)...")
        idle_on_page_no_scroll(self.page, seconds)

    def open_comment_section(self) -> bool:
        selectors = [
            '[data-e2e="comment-icon"]',
            '[data-e2e="browse-comment-icon"]',
            'button[aria-label*="comment" i]',
        ]
        for sel in selectors:
            loc = self.page.locator(sel).first
            if loc.count() > 0:
                try:
                    jitter_mouse(self.page)
                    loc.click(timeout=5000)
                    time.sleep(random.uniform(1.5, 2.5))
                    self._wait_if_verify()
                    return True
                except PlaywrightTimeout:
                    continue
        # Fallback: click vùng comment bên phải (desktop layout)
        vp = self.page.viewport_size or {"width": 1280, "height": 800}
        self.page.mouse.click(vp["width"] * 0.75, vp["height"] * 0.7)
        time.sleep(2)
        self._wait_if_verify()
        return True

    def sort_comments_newest(self) -> bool:
        """Chuyển sort comment sang Mới nhất nếu có."""
        sort_triggers = [
            '[data-e2e="comment-sort"]',
            'span:has-text("Top")',
            'span:has-text("Hàng đầu")',
            'button[aria-label*="Sort"]',
        ]
        newest_options = [
            'span:has-text("Newest")',
            'span:has-text("Mới nhất")',
            'div:has-text("Newest")',
            'div:has-text("Mới nhất")',
            '[data-e2e="comment-sort-newest"]',
        ]
        for sel in sort_triggers:
            btn = self.page.locator(sel).first
            if btn.count() == 0:
                continue
            try:
                btn.click(timeout=3000)
                think_pause(0.5, 1)
                for opt in newest_options:
                    item = self.page.locator(opt).first
                    if item.count() > 0:
                        item.click(timeout=3000)
                        think_pause(1, 2)
                        print("📋 Sort comment: Mới nhất")
                        return True
            except PlaywrightTimeout:
                continue
        return False

    def scroll_comments_to_top(self) -> None:
        """Scroll lên đầu danh sách comment — chỉ trong panel comment."""
        for sel in (
            '[data-e2e="comment-list"]',
            '[class*="CommentList"]',
            '[class*="comment-list"]',
            'div[class*="DivCommentListContainer"]',
        ):
            box = self.page.locator(sel).first
            if box.count() == 0:
                continue
            try:
                box.evaluate("el => { el.scrollTop = 0; }")
                think_pause(0.8, 1.5)
                print("📋 Scroll comment panel lên đầu")
                return
            except Exception:
                continue
        vp = self.page.viewport_size or {"width": 1280, "height": 800}
        self.page.mouse.move(int(vp["width"] * 0.78), int(vp["height"] * 0.55))
        for _ in range(3):
            self.page.mouse.wheel(0, -250)
            time.sleep(0.25)
        think_pause(0.8, 1.5)

    def scroll_comments(self) -> None:
        """Scroll trong panel comment."""
        vp = self.page.viewport_size or {"width": 1280, "height": 800}
        self.page.mouse.move(vp["width"] * 0.75, vp["height"] * 0.55)
        human_scroll(self.page, random.randint(180, 350))
        think_pause(1, 2)

    def get_comment_time_label(self, index: int) -> str:
        item = self._comment_item(index)
        if item is None:
            return ""
        for tsel in self.TIME_HINT_SELECTORS:
            tloc = item.locator(tsel).first
            if tloc.count() == 0:
                continue
            try:
                return tloc.inner_text(timeout=2000).strip()
            except PlaywrightTimeout:
                continue
        return ""

    def get_comment_body_text(self, index: int) -> str:
        item = self._comment_item(index)
        if item is None:
            return ""
        for sel in (
            '[data-e2e="comment-level-1"]',
            '[data-e2e="comment-level-1-content"]',
            '[class*="CommentContent"]',
            'span[data-e2e="comment-level-1-content"]',
            'p[class*="comment"]',
        ):
            loc = item.locator(sel).first
            if loc.count() == 0:
                continue
            try:
                text = loc.inner_text(timeout=2000).strip()
                if text:
                    return text
            except PlaywrightTimeout:
                continue
        try:
            raw = item.inner_text(timeout=2000).strip()
        except PlaywrightTimeout:
            return ""
        return self._strip_comment_meta(raw)

    @staticmethod
    def _strip_comment_meta(raw: str) -> str:
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        if not lines:
            return ""
        skip = re.compile(
            r"^(reply|trả lời|\d+\s*(likes?|thích)|\d+$|\d{1,2}-\d{1,2}|\d{4}-\d|\d+\s*(d|ngày|day))",
            re.I,
        )
        body = [ln for ln in lines if not skip.match(ln) and not ln.startswith("@")]
        return body[-1] if body else lines[-1]

    def _wait_for_comments_loaded(self, timeout_sec: float = 12.0) -> int:
        """Chờ comment load sau mở video."""
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            n = self._comment_item_count()
            if n > 0:
                return n
            time.sleep(0.8)
        return self._comment_item_count()

    def prepare_comment_panel_light(self) -> bool:
        """Chuẩn bị panel comment — không scroll gom list (dùng sau GPT)."""
        self._ensure_comments_visible()
        self.sort_comments_newest()
        self.scroll_comments_to_top()
        think_pause(0.8, 1.5)
        return self._comment_item_count() > 0

    def prepare_comment_panel(self) -> bool:
        """Mở panel comment + sort mới nhất + scroll lên đầu."""
        if not self._ensure_comments_visible():
            print("⚠️ Không load được danh sách comment")
            return False
        print("💬 Comment panel đã mở (desktop)")
        self.sort_comments_newest()
        self.scroll_comments_to_top()
        think_pause(1.0, 1.8)
        n = self._comment_item_count()
        print(f"📋 Comment DOM: {n} items visible")
        return n > 0

    def ensure_comment_panel_for_post(self) -> bool:
        """Sau GPT / reload video — mở lại tab comment."""
        return self.prepare_comment_panel()

    def _comment_item_count(self) -> int:
        for sel in self.COMMENT_ITEM_SELECTORS:
            n = self.page.locator(sel).count()
            if n > 0:
                return n
        return 0

    def _parse_comment_at_index(self, i: int) -> dict | None:
        item = self._comment_item(i)
        if item is None:
            return None
        age, time_raw = self._read_comment_age(item, index=i)

        if age is None and self.strict_comment_age:
            print(
                f"⏭️ Comment #{i} không đọc được ngày — bỏ "
                f"(strict ≤{self.max_comment_age_days} ngày)"
            )
            return None

        if age is not None and age > self.max_comment_age_days:
            label = format_age_display(time_raw, age)
            print(f"⏭️ Comment #{i} quá cũ: {label} (max {self.max_comment_age_days} ngày)")
            return None

        username = self.get_comment_username(i) or "unknown"
        body = self.get_comment_body_text(i)
        if len(body) < 2:
            return None
        age_label = format_age_display(time_raw or self.get_comment_time_label(i), age)
        return {
            "index": i,
            "username": username,
            "text": body[:300],
            "age_days": age,
            "age_label": age_label,
        }

    def scroll_comment_into_view(self, index: int, max_steps: int = 12) -> bool:
        """Scroll panel comment để thấy comment cần reply."""
        for _ in range(max_steps):
            item = self._comment_item(index)
            if item is None:
                self.scroll_comments()
                continue
            try:
                if item.is_visible(timeout=800):
                    item.scroll_into_view_if_needed(timeout=4000)
                    think_pause(0.5, 1.0)
                    return True
            except Exception:
                pass
            self.scroll_comments()
        return self._comment_item(index) is not None

    def scroll_and_collect_recent_comments(self, limit: int = 10) -> list[dict]:
        """Scroll panel comment, gom ~limit comment mới nhất (≤ max_comment_age_days)."""
        self.prepare_comment_panel()
        collected: list[dict] = []
        seen: set[str] = set()
        no_add = 0

        for _ in range(10):
            if len(collected) >= limit:
                break
            count = self._comment_item_count()
            if count == 0:
                self.scroll_comments()
                no_add += 1
                if no_add >= 2:
                    break
                continue

            added = 0
            for i in range(count):
                if len(collected) >= limit:
                    break
                parsed = self._parse_comment_at_index(i)
                if not parsed:
                    continue
                key = f"{parsed['username'].lower()}:{parsed['text'][:60].lower()}"
                if key in seen:
                    continue
                seen.add(key)
                parsed["index"] = i
                collected.append(parsed)
                added += 1

            if len(collected) >= limit:
                break
            if added == 0:
                no_add += 1
                if no_add >= 2:
                    break
            else:
                no_add = 0
            self.scroll_comments()

        collected.sort(key=lambda x: x["index"])
        if collected:
            print(f"💬 Gom {len(collected)} comment (scroll panel, ≤{self.max_comment_age_days} ngày)")
        return collected[:limit]

    def _get_comment_snapshot(self, i: int) -> dict | None:
        """Đọc user + nội dung comment — không lọc tuổi (dùng khi match DOM)."""
        item = self._comment_item(i)
        if item is None:
            return None
        body = self.get_comment_body_text(i)
        if len(body) < 2:
            return None
        return {
            "index": i,
            "username": self.get_comment_username(i) or "unknown",
            "text": body[:300],
        }

    @classmethod
    def _comment_text_matches(cls, body: str, target: str) -> bool:
        body = body.strip().lower()
        target = target.strip().lower()
        if not target or len(target) < 6:
            return False
        if target[:50] in body or body[:50] in target:
            return True
        t_norm = re.sub(r"\s+", " ", target)
        b_norm = re.sub(r"\s+", " ", body)
        if len(t_norm) >= 8 and t_norm in b_norm:
            return True
        return len(t_norm) >= 12 and b_norm in t_norm

    def _comment_matches(self, i: int, username: str, their_comment: str) -> bool:
        snap = self._get_comment_snapshot(i)
        if not snap:
            return False
        user = username.lstrip("@").lower()
        target = their_comment.strip()
        body = snap.get("text", "")
        uname = snap.get("username", "").lower()
        has_real_user = user not in self.PLACEHOLDER_USERNAMES

        if has_real_user and uname == user:
            if not target or self._comment_text_matches(body, target):
                return True
        if self._comment_text_matches(body, target):
            return True
        return False

    def find_comment_for_reply(
        self,
        username: str,
        their_comment: str,
        hint_index: int | None = None,
    ) -> int | None:
        """Tìm comment theo user + nội dung — scroll nhẹ, không cuộn lung tung."""
        self.prepare_comment_panel_light()
        user = username.lstrip("@").strip()
        snippet = (their_comment or "").strip()[:80]

        if hint_index is not None and self._comment_matches(hint_index, user, snippet):
            if self.is_comment_fresh(hint_index):
                print(f"🎯 Comment #{hint_index} khớp GPT (hint)")
                return hint_index
            print(f"⏭️ Comment #{hint_index} khớp text nhưng quá cũ / không đọc được ngày")

        count = self._comment_item_count()
        for i in range(count):
            if self._comment_matches(i, user, snippet) and self.is_comment_fresh(i):
                print(f"🎯 Tìm thấy comment #{i} @{user}")
                return i

        for step in range(6):
            self.scroll_comments()
            think_pause(0.8, 1.2)
            count = self._comment_item_count()
            for i in range(count):
                if self._comment_matches(i, user, snippet) and self.is_comment_fresh(i):
                    print(f"🎯 Tìm thấy comment #{i} sau scroll {step + 1}")
                    return i

        print(f"❌ Không tìm thấy comment @{user}: «{snippet[:50]}»")
        return None

    def find_comment_index(
        self,
        username: str,
        their_comment: str,
        fallback: int = 0,
        *,
        limit: int = 15,
    ) -> int:
        """Legacy — ưu tiên find_comment_for_reply."""
        found = self.find_comment_for_reply(username, their_comment, hint_index=fallback)
        return found if found is not None else fallback

    def collect_recent_comments(self, limit: int = 10) -> list[dict]:
        """Bot tổng hợp comment text ≤ max_comment_age_days — scroll để gom đủ."""
        return self.scroll_and_collect_recent_comments(limit=limit)

    @staticmethod
    def format_comments_for_gpt(comments: list[dict]) -> str:
        lines = []
        for c in comments:
            lines.append(
                f"[#{c['index']}] @{c['username']} ({c['age_label']}) : {c['text']}"
            )
        return "\n".join(lines)

    def get_visible_comments_text(self) -> list[str]:
        texts: list[str] = []
        for sel in self.COMMENT_ITEM_SELECTORS:
            items = self.page.locator(sel)
            count = min(items.count(), 15)
            if count == 0:
                continue
            for i in range(count):
                try:
                    t = items.nth(i).inner_text(timeout=2000).strip()
                    if t:
                        texts.append(t)
                except PlaywrightTimeout:
                    continue
            if texts:
                break
        return texts

    def find_comment_by_keywords(
        self,
        keywords: list[str],
        skip_indices: set[int] | None = None,
    ) -> int | None:
        """Tìm comment MỚI NHẤT (index nhỏ) khớp keyword và ≤ max_comment_age."""
        skip_indices = skip_indices or set()
        for sel in self.COMMENT_ITEM_SELECTORS:
            items = self.page.locator(sel)
            count = min(items.count(), 15)
            if count == 0:
                continue
            for i in range(count):
                if i in skip_indices:
                    continue
                if not self.is_comment_fresh(i):
                    continue
                try:
                    text = items.nth(i).inner_text(timeout=2000).lower()
                    if any(kw.lower() in text for kw in keywords):
                        return i
                except PlaywrightTimeout:
                    continue
        return None

    def click_reply_on_comment(self, index: int) -> bool:
        """Bấm Reply trên comment cụ thể — không post comment mới."""
        self._ensure_comments_visible()
        btn = self._reply_button(index)
        if btn is None:
            print(f"⚠️ Không thấy nút Reply comment #{index}")
            return False

        for attempt in range(3):
            try:
                btn = self._reply_button(index)
                if btn is None:
                    break
                btn.scroll_into_view_if_needed(timeout=5000)
                think_pause(0.5, 1.0)
                jitter_mouse(self.page)
                btn.click(timeout=5000, force=True)
                think_pause(1.0, 2.0)
                if self._reply_editor_visible():
                    print(f"↩️ Bấm Reply comment #{index}")
                    return True

                box = btn.bounding_box()
                if box:
                    self.page.mouse.click(
                        box["x"] + box["width"] / 2,
                        box["y"] + box["height"] / 2,
                    )
                    think_pause(1.0, 2.0)
                    if self._reply_editor_visible():
                        print(f"↩️ Bấm Reply comment #{index} (coord)")
                        return True
            except Exception as exc:
                print(f"⚠️ Reply lần {attempt + 1}: {exc}")
            think_pause(1.0, 1.5)

        print(f"❌ Không bấm được Reply comment #{index}")
        return False

    def reply_to_comment(
        self,
        index: int,
        text: str,
        *,
        mistake_chance: float = 0.07,
    ) -> bool:
        """Chỉ reply comment có sẵn — không bao giờ post comment mới."""
        if not self.prepare_comment_panel_light():
            print("⚠️ Không mở được panel comment")
            return False
        if not self.click_reply_on_comment(index):
            return False
        return self.post_reply(text, mistake_chance=mistake_chance)

    def reply_to_comment_by_match(
        self,
        username: str,
        their_comment: str,
        text: str,
        *,
        hint_index: int | None = None,
        mistake_chance: float = 0.07,
    ) -> bool:
        idx = self.find_comment_for_reply(username, their_comment, hint_index=hint_index)
        if idx is None:
            return False
        return self.reply_to_comment(idx, text, mistake_chance=mistake_chance)

    def post_reply(self, text: str, mistake_chance: float = 0.07) -> bool:
        """Gửi reply comment (sau khi đã bấm Reply) — chỉ ô Add a reply."""
        self._wait_if_verify()
        think_pause(1.5, 3)

        editor = self._locate_reply_editor()
        if editor is None:
            print("⚠️ Không tìm thấy ô Add a reply")
            return False

        typed = False
        try:
            editor.scroll_into_view_if_needed(timeout=5000)
            try:
                editor.click(timeout=5000, force=True)
            except PlaywrightTimeout:
                editor.evaluate("el => el.focus()")
            think_pause(0.5, 1.0)
            for ch in text:
                if random.random() < mistake_chance and ch.isalpha():
                    wrong = random.choice("abcdefghijklmnopqrstuvwxyz")
                    self.page.keyboard.type(wrong, delay=random.randint(50, 120))
                    self.page.keyboard.press("Backspace")
                self.page.keyboard.type(ch, delay=random.randint(55, 140))
            typed = True
            think_pause(0.8, 1.5)
        except PlaywrightTimeout:
            pass

        if not typed:
            print("⚠️ Không gõ được vào ô Add a reply")
            return False

        btn = self._locate_reply_post_button()
        if btn is not None:
            try:
                jitter_mouse(self.page)
                btn.click(timeout=5000)
                think_pause(1.5, 2.5)
                print(f"✅ Đã reply: {text}")
                return True
            except PlaywrightTimeout:
                pass

        self.page.keyboard.press("Enter")
        think_pause(1.5, 2)
        print(f"✅ Đã reply (Enter): {text}")
        return True

    def post_comment(self, text: str, mistake_chance: float = 0.07) -> bool:
        self._wait_if_verify()
        think_pause(2, 5)
        for sel in self.COMMENT_INPUT_SELECTORS:
            loc = self.page.locator(sel).first
            if loc.count() == 0:
                continue
            try:
                human_type(self.page, sel, text, mistake_chance=mistake_chance)
                think_pause(0.8, 2.0)
                break
            except PlaywrightTimeout:
                continue
        else:
            print("⚠️ Không tìm thấy ô comment")
            return False

        for sel in self.POST_BUTTON_SELECTORS:
            btn = self.page.locator(sel).first
            if btn.count() > 0:
                try:
                    jitter_mouse(self.page)
                    btn.click(timeout=5000)
                    time.sleep(random.uniform(2, 3))
                    print(f"✅ Đã comment: {text}")
                    return True
                except PlaywrightTimeout:
                    continue

        # Fallback: Enter
        self.page.keyboard.press("Enter")
        time.sleep(2)
        print(f"✅ Đã comment (Enter): {text}")
        return True

    def go_back_to_search(self) -> None:
        self.page.go_back()
        time.sleep(random.uniform(2, 3))

    def browse_only(self, seconds: float) -> None:
        """Chỉ lướt xem, không comment — giống user bình thường."""
        print(f"📱 Chế độ lướt xem ({seconds:.0f}s)...")
        idle_on_page(self.page, seconds)
