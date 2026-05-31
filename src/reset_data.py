"""Xóa log + data bot — giữ Chrome profile (session login)."""

from __future__ import annotations

import shutil
from pathlib import Path

from src.setup_state import reset_setup, setup_path

KEEP_DIRS = frozenset({"chrome"})

DATA_FILES = (
    "state.json",
    "state_nick1.json",
    "state_nick2.json",
    "state_nick3.json",
    "video_catalog.json",
    "inbox.json",
    "inbox_nick1.json",
    "inbox_queue.json",
    "gui_session.jsonl",
    "bot_status.json",
    "bot.stop",
)


def reset_bot_data(root: Path) -> dict[str, list[str]]:
    """Xóa catalog/state/log — không đụng data/chrome/."""
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    removed_files: list[str] = []
    removed_dirs: list[str] = []

    for name in DATA_FILES:
        p = data_dir / name
        if p.exists():
            p.unlink()
            removed_files.append(name)

    for p in data_dir.iterdir():
        if not p.is_dir():
            continue
        if p.name in KEEP_DIRS:
            continue
        shutil.rmtree(p)
        removed_dirs.append(p.name)

    reset_setup(setup_path(root))

    return {"files": removed_files, "dirs": removed_dirs}
