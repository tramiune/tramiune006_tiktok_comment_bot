#!/usr/bin/env python3
"""Chạy bot trong process riêng (Playwright không chạy được trong thread GUI)."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.bot_runner import run_bot

STOP_FILE = ROOT / "data" / "bot.stop"
STATUS_FILE = ROOT / "data" / "bot_status.json"


class FileStopEvent:
    def is_set(self) -> bool:
        return STOP_FILE.exists()

    def wait(self, timeout: float) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.is_set():
                return True
            time.sleep(0.4)
        return self.is_set()


def log(msg: str) -> None:
    print(msg, flush=True)


def on_status(**kwargs) -> None:
    try:
        STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATUS_FILE.write_text(
            json.dumps({**kwargs, "ts": time.time()}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def main() -> None:
    STOP_FILE.unlink(missing_ok=True)
    STATUS_FILE.unlink(missing_ok=True)
    ignore = os.environ.get("BOT_IGNORE_HOURS", "0") == "1"
    try:
        run_bot(
            stop_event=FileStopEvent(),
            ignore_active_hours=ignore,
            log=log,
            on_status=on_status,
        )
    except Exception as exc:
        log(f"❌ Lỗi bot: {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
