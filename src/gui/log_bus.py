"""Log buffer cho GUI — thread-safe, lưu file để xem lại sau khi tắt."""

from __future__ import annotations

import json
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass
class LogBus:
    max_lines: int = 500
    persist_path: Path | None = None
    _lines: deque[tuple[str, str]] = field(default_factory=deque)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _subscribers: list[threading.Event] = field(default_factory=list)

    def append(self, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            self._lines.append((ts, message))
            while len(self._lines) > self.max_lines:
                self._lines.popleft()
            for ev in self._subscribers:
                ev.set()
        if self.persist_path:
            self.persist_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.persist_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"time": ts, "message": message}, ensure_ascii=False) + "\n")

    def load_persisted(self, limit: int = 200) -> None:
        if not self.persist_path or not self.persist_path.exists():
            return
        lines = self.persist_path.read_text(encoding="utf-8").strip().splitlines()
        with self._lock:
            for raw in lines[-limit:]:
                try:
                    item = json.loads(raw)
                    self._lines.append((item.get("time", ""), item.get("message", "")))
                except json.JSONDecodeError:
                    continue

    def snapshot(self, limit: int = 200) -> list[dict[str, str]]:
        with self._lock:
            items = list(self._lines)[-limit:]
        return [{"time": t, "message": m} for t, m in items]

    def subscribe(self) -> threading.Event:
        ev = threading.Event()
        with self._lock:
            self._subscribers.append(ev)
        return ev

    def unsubscribe(self, ev: threading.Event) -> None:
        with self._lock:
            if ev in self._subscribers:
                self._subscribers.remove(ev)

    def clear(self) -> None:
        with self._lock:
            self._lines.clear()
