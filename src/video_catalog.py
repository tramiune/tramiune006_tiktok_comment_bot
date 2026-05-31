"""Lưu video đã scrape + bài đã comment xong (tránh check lại khi đổi keyword)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any


class VideoCatalog:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._data = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"processed_videos": {}, "videos": {}}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {"processed_videos": {}, "videos": {}}

    def save(self) -> None:
        self.path.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def is_processed(self, video_id: str) -> bool:
        return str(video_id) in self._data.get("processed_videos", {})

    def mark_processed(
        self,
        video_id: str,
        *,
        keyword: str = "",
        reason: str = "done",
        replies: int = 0,
    ) -> None:
        self._data.setdefault("processed_videos", {})[str(video_id)] = {
            "completed_at": datetime.now().isoformat(),
            "keyword": keyword,
            "reason": reason,
            "replies": replies,
        }
        self.save()

    def upsert_video(self, video_id: str, payload: dict[str, Any]) -> None:
        self._data.setdefault("videos", {})[str(video_id)] = {
            **payload,
            "video_id": str(video_id),
            "updated_at": datetime.now().isoformat(),
        }
        self.save()

    def get_video(self, video_id: str) -> dict[str, Any] | None:
        return self._data.get("videos", {}).get(str(video_id))

    def mark_comment_replied(
        self,
        video_id: str,
        comment_index: int,
        nick_id: str,
    ) -> None:
        vid = self.get_video(video_id)
        if not vid:
            return
        comments = vid.get("comments") or []
        for c in comments:
            if c.get("index") == comment_index:
                c["replied"] = True
                c["replied_by_nick"] = nick_id
                c["replied_at"] = datetime.now().isoformat()
                break
        self.upsert_video(video_id, vid)

    def processed_count(self) -> int:
        return len(self._data.get("processed_videos", {}))
