"""Agent ChatGPT web — chọn video + reply nhắc motionaistudio.cloud."""

from __future__ import annotations

import json
import re
from typing import Any

from src.chatgpt_web import ChatGPTWeb
from src.product_reply import product_site

SEARCH_PROMPT = """Chọn video TikTok phù hợp để tìm comment cần trả lời.

CHỈ chọn video đăng trong {max_video_days} ngày gần đây (~{max_video_months} tháng).
BỎ QUA video cũ hơn.

Tìm video về: làm video nhảy AI, motion, Kling, affiliate, hướng dẫn TikTok Shop.

Không có video phù hợp / quá cũ → "scroll_down"

JSON:
{{"action":"click_video"|"scroll_down"|"skip","video_index":0,"reason":"..."}}"""

COMMENTS_PROMPT = """Phân tích screenshot COMMENT TikTok.

CHỈ reply comment đăng trong {max_comment_days} ngày gần đây (≤{max_comment_days} ngày).
Comment cũ hơn {max_comment_days} ngày → BẮT BUỘC "skip_video".
Tìm comment hỏi xin prompt / cách làm / tool / hướng dẫn motion AI / giá.

Viết reply tự nhiên tiếng Việt, dưới {max_len} ký tự.
BẮT BUỘC có đủ ý (gom 1-2 câu tự nhiên):
1) Vào {site} làm
2) {daily_limit}
3) Giá {price} (1k cho 1 video 20 giây — nói rõ)
4) Làm ok/chuẩn thì xin 1 follow

Tone share tip TikTok VN, KHÔNG spam.
VD: "Vào {site} nha, 1 ngày 1 lần, {price}. Ok thì fl mình!"
VD: "Mình dùng {site}, ngày dc 1 lần, 1k/1 video 20s thôi. Chuẩn thì follow nha"

Không có comment phù hợp → "skip_video"

JSON:
{{
  "action": "reply_comment"|"skip_video",
  "comment_index": 0,
  "target_username": "@...",
  "their_comment": "...",
  "reply": "...",
  "confidence": 0.0-1.0,
  "reason": "..."
}}"""

TEXT_COMMENT_PROMPT = """Bot gửi danh sách comment TikTok (TEXT, không ảnh).

Danh sách đã lọc ≤{max_comment_days} ngày. Chọn 1 comment hỏi cách làm / xin prompt / tool / affiliate / motion AI / video nhảy / bán hàng tiktok (tiếng Việt).

Khi reply BẮT BUỘC gom 1-2 câu tự nhiên:
1) Vào {site}
2) {daily_limit}
3) Giá {price} (1k/1 video 20 giây)
4) Ok/chuẩn thì xin 1 follow

Reply tiếng Việt, dưới {max_len} ký tự, tone share tip TikTok VN.

Không có comment phù hợp → "skip_video"

Trả JSON:
{{
  "action": "reply_comment"|"skip_video",
  "comment_index": 0,
  "target_username": "@user",
  "their_comment": "trích comment gốc",
  "reply": "nội dung reply để bot post"
}}"""


class VisionAgent:
    def __init__(
        self,
        chatgpt: ChatGPTWeb,
        comment_style: dict[str, Any] | None = None,
        product_pitch: dict[str, Any] | None = None,
        filters: dict[str, Any] | None = None,
        product: dict[str, Any] | None = None,
    ):
        self.chatgpt = chatgpt
        self.comment_style = comment_style or {}
        self.product = product or {}
        self.filters = filters or {}
        self.max_comment_days = int(self.filters.get("max_comment_age_days", 7))
        self.max_video_days = int(self.filters.get("max_video_age_days", 180))
        self.site = product_site({"product": self.product})

    def analyze_search_page(
        self,
        png_bytes: bytes,
        keyword: str,
        replied_users: list[str],
    ) -> dict[str, Any]:
        skip = ", ".join(replied_users[-8:]) or "(không)"
        search = SEARCH_PROMPT.format(
            max_video_days=self.max_video_days,
            max_video_months=self.max_video_days // 30,
        )
        prompt = f"""{search}

Keyword: {keyword}
Đã reply: {skip}
[screenshot search TikTok]"""

        raw = self.chatgpt.ask_with_image(prompt, png_bytes)
        return self._parse_json(raw)

    def analyze_comments(
        self,
        png_bytes: bytes,
        keyword: str,
        recent_replies: list[str],
        target_keywords: list[str],
    ) -> dict[str, Any]:
        avoid = "\n".join(f"- {r}" for r in recent_replies[-12:]) or "(chưa có)"
        hints = ", ".join(target_keywords[:15])
        max_len = self.comment_style.get("max_length", 160)
        price = self.product.get("price", "1k/1 video 20s")
        daily = self.product.get("daily_limit", "1 ngày chỉ 1 lần")
        desc = self.product.get("description", "")
        comments = COMMENTS_PROMPT.format(
            max_comment_days=self.max_comment_days,
            max_len=max_len,
            site=self.site,
            price=price,
            daily_limit=daily,
        )
        prompt = f"""{comments}

Video keyword: {keyword}
Pitch: {self.site} — {desc}
Quan trọng: 1 NGÀY 1 LẦN | {price} | CTA: xin 1 follow nếu ok
Tone: {self.comment_style.get('tone', 'tự nhiên, share tip')}
Từ khóa comment hay gặp: {hints}

Reply đã dùng — KHÔNG lặp:
{avoid}

[screenshot comments TikTok]"""

        raw = self.chatgpt.ask_with_image(prompt, png_bytes)
        return self._parse_json(raw)

    def decide_reply_from_comments(
        self,
        comments: list[dict],
        keyword: str,
        recent_replies: list[str],
        target_keywords: list[str],
    ) -> dict[str, Any]:
        """ChatGPT chỉ nhận text comment — bot đã tổng hợp + lọc ngày."""
        if not comments:
            return {"action": "skip_video", "reason": "no comments ≤ max age"}

        from src.tiktok_actions import TikTokActions

        avoid = "\n".join(f"- {r}" for r in recent_replies[-12:]) or "(chưa có)"
        hints = ", ".join(target_keywords[:15])
        max_len = self.comment_style.get("max_length", 160)
        price = self.product.get("price", "1k/1 video 20s")
        daily = self.product.get("daily_limit", "1 ngày chỉ 1 lần")
        block = TikTokActions.format_comments_for_gpt(comments)
        instructions = TEXT_COMMENT_PROMPT.format(
            max_comment_days=self.max_comment_days,
            max_len=max_len,
            site=self.site,
            price=price,
            daily_limit=daily,
        )
        prompt = f"""{instructions}

Video keyword: {keyword}
Từ khóa comment hay gặp: {hints}

DANH SÁCH COMMENT (bot đã lọc ≤{self.max_comment_days} ngày):
{block}

Reply đã dùng — KHÔNG lặp:
{avoid}

Chỉ trả JSON."""

        raw = self.chatgpt.ask_text(prompt)
        return self._parse_json(raw)

    def plan_video_replies(
        self,
        video: dict[str, Any],
        comments: list[dict],
        nicks: list[dict[str, Any]],
        keyword: str,
        recent_replies: list[str],
        target_keywords: list[str],
        max_per_nick_per_video: int = 3,
    ) -> dict[str, Any]:
        """GPT nhận 1 video + comment text + trạng thái 3 nick → giao việc reply."""
        if not comments:
            return {"action": "skip", "reason": "no comments", "tasks": []}

        from src.tiktok_actions import TikTokActions

        avoid = "\n".join(f"- {r}" for r in recent_replies[-16:]) or "(chưa có)"
        hints = ", ".join(target_keywords[:15])
        max_len = self.comment_style.get("max_length", 165)
        price = self.product.get("price", "1k/1 video 20s")
        daily = self.product.get("daily_limit", "1 ngày chỉ 1 lần")
        comment_block = TikTokActions.format_comments_for_gpt(comments)
        available = [n for n in nicks if n.get("can_comment")]
        max_total = max_per_nick_per_video * max(1, len(available))

        nick_lines = []
        for n in nicks:
            flag = "OK" if n.get("can_comment") else f"KHÔNG DÙNG ({n.get('status')})"
            nick_lines.append(
                f"- {n['id']} ({n['name']}): {n.get('replies_today', 0)}/{n.get('daily_limit', 20)} reply hôm nay — {flag}"
            )
        nick_block = "\n".join(nick_lines)

        nick_ids = ", ".join(n["id"] for n in nicks if n.get("can_comment")) or "nick1"
        prompt = f"""Bạn là planner TikTok comment bot. KHÔNG có ảnh — chỉ text.

VIDEO:
- id: {video.get('video_id')}
- tuổi: ~{video.get('age_days')} ngày
- mô tả: {video.get('snippet', '')[:200]}
- keyword search: {keyword}

COMMENT (đã lọc ≤{self.max_comment_days} ngày, sort mới nhất):
{comment_block}

NICK TIKTOK (chỉ dùng nick can_comment=true):
{nick_block}

QUY TẮC BẮT BUỘC:
1) MỖI NICK tối đa {max_per_nick_per_video} comment trên CÙNG 1 video này (không vượt)
2) Tổng tối đa {max_total} reply/video — PHÂN CHIA đều giữa các nick còn quota
3) Mỗi comment chỉ 1 nick reply, không trùng comment_index
4) target_username PHẢI copy đúng @username trong block comment (không dùng "user"/"unknown")
5) their_comment PHẢI trích đúng nội dung comment (≥10 ký tự) để bot match DOM
6) Chọn comment hỏi cách làm / xin prompt / tool / affiliate / motion AI / video nhảy / tiktok shop (tiếng Việt)
7) Reply tiếng Việt ≤{max_len} ký tự, MỖI REPLY PHẢI KHÁC NHAU (không copy-paste)
8) BẮT BUỘC có: {self.site} | {daily} | {price} (1k/1 video 20 giây) | ok/chuẩn thì xin follow
9) Từ khóa comment hay gặp: {hints}

Reply đã dùng — KHÔNG lặp:
{avoid}

Không có comment phù hợp → action "skip"

Trả JSON:
{{
  "action": "reply"|"skip",
  "reason": "...",
  "tasks": [
    {{
      "comment_index": 0,
      "nick_id": "nick1",
      "target_username": "ten_user_chinh_xac_tu_block",
      "their_comment": "trích nguyên văn comment từ block trên",
      "reply": "câu trả lời REPLY dưới comment đó (không phải comment mới)"
    }}
  ]
}}

nick_id chỉ được một trong: {nick_ids}. Mỗi nick tối đa {max_per_nick_per_video} comment/video."""

        raw = self.chatgpt.ask_text(prompt)
        parsed = self._parse_json(raw)
        if parsed.get("action") == "skip_video":
            parsed["action"] = "skip"
        tasks = parsed.get("tasks") or []
        if isinstance(tasks, dict):
            tasks = [tasks]
        parsed["tasks"] = self._enforce_nick_task_limits(
            tasks, nicks, max_per_nick_per_video=max_per_nick_per_video
        )
        return parsed

    @staticmethod
    def _enforce_nick_task_limits(
        tasks: list[dict[str, Any]],
        nicks: list[dict[str, Any]],
        *,
        max_per_nick_per_video: int = 3,
    ) -> list[dict[str, Any]]:
        """Mỗi nick ≤ N task/video; phân bổ lại task thừa sang nick còn slot."""
        available = [n["id"] for n in nicks if n.get("can_comment")]
        if not available:
            return []

        counts = {nid: 0 for nid in available}
        seen_comments: set[int] = set()
        accepted: list[dict[str, Any]] = []
        overflow: list[dict[str, Any]] = []

        for task in tasks:
            idx = int(task.get("comment_index", -1))
            nick = (task.get("nick_id") or "").strip()
            if idx in seen_comments:
                continue
            if nick not in available:
                overflow.append(task)
                continue
            if counts[nick] >= max_per_nick_per_video:
                overflow.append(task)
                continue
            counts[nick] += 1
            seen_comments.add(idx)
            accepted.append(task)

        for task in overflow:
            idx = int(task.get("comment_index", -1))
            if idx in seen_comments:
                continue
            placed = False
            for nid in available:
                if counts[nid] >= max_per_nick_per_video:
                    continue
                accepted.append({**task, "nick_id": nid})
                counts[nid] += 1
                seen_comments.add(idx)
                placed = True
                break
            if not placed:
                break

        return accepted

    def regenerate_reply(
        self,
        keyword: str,
        username: str,
        their_comment: str,
        recent_replies: list[str],
    ) -> str:
        avoid = "\n".join(recent_replies[-12:])
        max_len = self.comment_style.get("max_length", 160)
        price = self.product.get("price", "1k/1 video 20s")
        daily = self.product.get("daily_limit", "1 ngày chỉ 1 lần")
        prompt = f"""Viết 1 reply comment TikTok tiếng Việt.

@{username} comment: "{their_comment}"
Video về: {keyword}

BẮT BUỘC gom 1-2 câu:
- Vào {self.site}
- {daily}
- Giá {price} (1k/1 video 20 giây)
- Ok/chuẩn thì xin 1 follow

Dưới {max_len} ký tự. Giọng share tip TikTok VN, không giống spam.

Đừng giống:
{avoid}

Chỉ trả text comment."""

        text = self.chatgpt.ask_text(prompt).strip().strip('"')
        return text[:max_len]

    @staticmethod
    def _parse_json(raw: str) -> dict[str, Any]:
        raw = raw.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\n?", "", raw)
            raw = re.sub(r"\n?```$", "", raw)
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", raw, re.DOTALL)
            if match:
                return json.loads(match.group())
            return {"action": "skip", "reason": "parse error"}
