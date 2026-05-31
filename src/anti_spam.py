"""Rate limits, tracking reply + inbox queue."""

from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any


def is_valid_tiktok_username(username: str) -> bool:
    u = username.strip().lstrip("@")
    if not u or u.lower() == "unknown" or u.startswith("user_") or " " in u:
        return False
    return bool(re.match(r"^[\w.\-]{2,24}$", u))


@dataclass
class AntiSpamConfig:
    max_comments_per_day: int = 20
    max_comments_per_hour: int = 4
    delay_between_comments_min: float = 120
    delay_between_comments_max: float = 360
    delay_action_min: float = 2.0
    delay_action_max: float = 5.0
    watch_video_min: float = 10
    watch_video_max: float = 30
    active_hours_start: int = 8
    active_hours_end: int = 23
    warmup_days: int = 5
    warmup_multiplier: float = 0.6
    skip_same_creator_streak: bool = False
    browse_only_ratio: float = 0.25


@dataclass
class InboxLead:
    username: str
    their_comment: str
    our_reply: str
    video_id: str
    keyword: str
    time: str
    dm_sent: bool = False
    dm_time: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "username": self.username,
            "their_comment": self.their_comment,
            "our_reply": self.our_reply,
            "video_id": self.video_id,
            "keyword": self.keyword,
            "time": self.time,
            "dm_sent": self.dm_sent,
            "dm_time": self.dm_time,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> InboxLead:
        return cls(
            username=raw.get("username", ""),
            their_comment=raw.get("their_comment", ""),
            our_reply=raw.get("our_reply", ""),
            video_id=raw.get("video_id", ""),
            keyword=raw.get("keyword", ""),
            time=raw.get("time", ""),
            dm_sent=raw.get("dm_sent", False),
            dm_time=raw.get("dm_time", ""),
        )


@dataclass
class BotState:
    first_run: str = ""
    comments_today: list[str] = field(default_factory=list)
    comments_log: list[dict[str, Any]] = field(default_factory=list)
    replied_threads: set[str] = field(default_factory=set)
    recent_reply_texts: list[str] = field(default_factory=list)
    inbox_queue: list[InboxLead] = field(default_factory=list)
    dms_today: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path, inbox_path: Path | None = None) -> BotState:
        if not path.exists():
            state = cls(first_run=datetime.now().isoformat())
        else:
            raw = json.loads(path.read_text(encoding="utf-8"))
            state = cls(
                first_run=raw.get("first_run") or datetime.now().isoformat(),
                comments_today=raw.get("comments_today", []),
                comments_log=raw.get("comments_log", []),
                replied_threads=set(raw.get("replied_threads", [])),
                recent_reply_texts=raw.get("recent_reply_texts", []),
                dms_today=raw.get("dms_today", []),
            )
            # migrate old fields
            if "commented_video_ids" in raw:
                for vid in raw["commented_video_ids"]:
                    state.replied_threads.add(f"video:{vid}")
            if "recent_comment_texts" in raw:
                state.recent_reply_texts.extend(raw["recent_comment_texts"])

        if inbox_path and inbox_path.exists():
            queue_raw = json.loads(inbox_path.read_text(encoding="utf-8"))
            state.inbox_queue = [InboxLead.from_dict(x) for x in queue_raw.get("leads", [])]

        state._reset_daily_if_needed()
        return state

    def save(self, path: Path, inbox_path: Path | None = None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "first_run": self.first_run,
            "comments_today": self.comments_today,
            "comments_log": self.comments_log[-300:],
            "replied_threads": sorted(self.replied_threads),
            "recent_reply_texts": self.recent_reply_texts[-80:],
            "dms_today": self.dms_today,
            "inbox_pending": len(self.pending_inbox()),
            "last_saved": datetime.now().isoformat(),
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        if inbox_path:
            inbox_path.parent.mkdir(parents=True, exist_ok=True)
            inbox_payload = {
                "leads": [x.to_dict() for x in self.inbox_queue[-500:]],
                "last_saved": datetime.now().isoformat(),
            }
            inbox_path.write_text(json.dumps(inbox_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _reset_daily_if_needed(self) -> None:
        today = datetime.now().date().isoformat()
        if not self.comments_today or not self.comments_today[0].startswith(today):
            self.comments_today = []
        if not self.dms_today or not self.dms_today[0].startswith(today):
            self.dms_today = []

    def thread_id(self, video_id: str, username: str) -> str:
        return f"{video_id}@{username.lower().lstrip('@')}"

    def already_replied(self, video_id: str, username: str) -> bool:
        return self.thread_id(video_id, username) in self.replied_threads

    def pending_inbox(self) -> list[InboxLead]:
        return [x for x in self.inbox_queue if not x.dm_sent and x.username]

    def record_reply(
        self,
        video_id: str,
        username: str,
        their_comment: str,
        our_reply: str,
        keyword: str,
        *,
        queue_inbox: bool = True,
    ) -> None:
        now = datetime.now()
        self._reset_daily_if_needed()
        self.comments_today.append(now.isoformat())
        self.replied_threads.add(self.thread_id(video_id, username))
        self.recent_reply_texts.append(our_reply)
        self.comments_log.append(
            {
                "time": now.isoformat(),
                "type": "reply",
                "video_id": video_id,
                "username": username,
                "their_comment": their_comment,
                "our_reply": our_reply,
                "keyword": keyword,
            }
        )
        if queue_inbox and is_valid_tiktok_username(username):
            self.inbox_queue.append(
                InboxLead(
                    username=username.lstrip("@"),
                    their_comment=their_comment,
                    our_reply=our_reply,
                    video_id=video_id,
                    keyword=keyword,
                    time=now.isoformat(),
                )
            )

    def purge_invalid_inbox_leads(self) -> int:
        n = 0
        for lead in self.inbox_queue:
            if not lead.dm_sent and not is_valid_tiktok_username(lead.username):
                lead.dm_sent = True
                lead.dm_time = "invalid_username"
                n += 1
        return n

    def mark_dm_sent(self, username: str) -> None:
        now = datetime.now()
        self._reset_daily_if_needed()
        self.dms_today.append(now.isoformat())
        for lead in self.inbox_queue:
            if lead.username.lower() == username.lower().lstrip("@") and not lead.dm_sent:
                lead.dm_sent = True
                lead.dm_time = now.isoformat()
                break


class AntiSpamGuard:
    def __init__(self, config: AntiSpamConfig, state: BotState):
        self.config = config
        self.state = state

    def _effective_daily_limit(self) -> int:
        first = datetime.fromisoformat(self.state.first_run)
        if datetime.now() - first < timedelta(days=self.config.warmup_days):
            return max(1, int(self.config.max_comments_per_day * self.config.warmup_multiplier))
        return self.config.max_comments_per_day

    def is_active_hours(self) -> bool:
        hour = datetime.now().hour
        return self.config.active_hours_start <= hour < self.config.active_hours_end

    def can_comment_now(self) -> tuple[bool, str]:
        if not self.is_active_hours():
            return False, "Ngoài khung giờ hoạt động"

        self.state._reset_daily_if_needed()
        daily_limit = self._effective_daily_limit()
        if len(self.state.comments_today) >= daily_limit:
            return False, f"Đã đủ {daily_limit} reply hôm nay"

        one_hour_ago = datetime.now() - timedelta(hours=1)
        recent_hour = [ts for ts in self.state.comments_today if datetime.fromisoformat(ts) > one_hour_ago]
        if len(recent_hour) >= self.config.max_comments_per_hour:
            return False, f"Đã {self.config.max_comments_per_hour} reply trong 1 giờ"

        return True, "OK"

    def can_dm_now(self, max_per_hour: int) -> bool:
        self.state._reset_daily_if_needed()
        one_hour_ago = datetime.now() - timedelta(hours=1)
        recent = [ts for ts in self.state.dms_today if datetime.fromisoformat(ts) > one_hour_ago]
        return len(recent) < max_per_hour

    def should_browse_only(self) -> bool:
        return random.random() < self.config.browse_only_ratio

    def is_similar_reply(self, text: str) -> bool:
        normalized = text.strip().lower()
        for prev in self.state.recent_reply_texts[-25:]:
            if normalized == prev.strip().lower():
                return True
            a, b = set(normalized.split()), set(prev.lower().split())
            if a and b and len(a & b) / max(len(a), len(b)) > 0.72:
                return True
        return False

    def pause_between_comments(self) -> None:
        delay = random.uniform(
            self.config.delay_between_comments_min,
            self.config.delay_between_comments_max,
        )
        print(f"⏳ Chờ {delay:.0f}s trước reply tiếp...")
        time.sleep(delay)

    def pause_action(self) -> None:
        time.sleep(random.uniform(self.config.delay_action_min, self.config.delay_action_max))

    def watch_duration(self) -> float:
        return random.uniform(self.config.watch_video_min, self.config.watch_video_max)
