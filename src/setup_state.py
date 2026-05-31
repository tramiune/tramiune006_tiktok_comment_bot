"""Lưu trạng thái setup 1 lần — lần sau bot chạy luôn."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

SETUP_FILE = Path("data/setup_complete.json")


def setup_path(root: Path | None = None) -> Path:
    if root:
        return root / "data" / "setup_complete.json"
    return SETUP_FILE


def load_setup(path: Path | None = None) -> dict[str, Any]:
    p = path or SETUP_FILE
    if not p.exists():
        return {"completed": False, "accounts": [], "chatgpt": False}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"completed": False, "accounts": [], "chatgpt": False}


def is_setup_complete(path: Path | None = None) -> bool:
    return bool(load_setup(path).get("completed"))


def mark_setup_complete(account_ids: list[str], path: Path | None = None) -> None:
    p = path or SETUP_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(
            {
                "completed": True,
                "completed_at": datetime.now().isoformat(),
                "accounts": account_ids,
                "chatgpt": True,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def reset_setup(path: Path | None = None) -> None:
    p = path or SETUP_FILE
    if p.exists():
        p.unlink()
