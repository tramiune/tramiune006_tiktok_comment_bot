"""Cấu hình multi-account TikTok."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class TikTokAccountConfig:
    id: str
    name: str
    cdp_port: int
    profile_dir: str
    state_file: str
    inbox_queue: str

    @property
    def cdp_url(self) -> str:
        return f"http://127.0.0.1:{self.cdp_port}"

    @property
    def state_path(self) -> Path:
        return Path(self.state_file)

    @property
    def inbox_path(self) -> Path:
        return Path(self.inbox_queue)


def load_accounts(cfg: dict[str, Any], root: Path) -> list[TikTokAccountConfig]:
    raw = cfg.get("accounts")
    if not raw:
        # Legacy single account
        browser = cfg.get("browser", {})
        paths = cfg.get("paths", {})
        return [
            TikTokAccountConfig(
                id="default",
                name="Nick 1",
                cdp_port=int(browser.get("cdp_port", 9222)),
                profile_dir=browser.get("profile_dir", "data/chrome_profile"),
                state_file=paths.get("state", "data/state.json"),
                inbox_queue=paths.get("inbox_queue", "data/inbox_queue.json"),
            )
        ]

    accounts: list[TikTokAccountConfig] = []
    for i, row in enumerate(raw):
        accounts.append(
            TikTokAccountConfig(
                id=str(row.get("id", f"nick{i+1}")),
                name=str(row.get("name", f"Nick {i+1}")),
                cdp_port=int(row["cdp_port"]),
                profile_dir=str(row.get("profile_dir", f"data/chrome_{row.get('id', f'nick{i+1}')}")),
                state_file=str(row.get("state_file", f"data/state_{row.get('id', f'nick{i+1}')}.json")),
                inbox_queue=str(row.get("inbox_queue", f"data/inbox_{row.get('id', f'nick{i+1}')}.json")),
            )
        )
    return accounts


def chatgpt_cdp_url(cfg: dict[str, Any]) -> str:
    g = cfg.get("chatgpt", {})
    if "cdp_url" in g:
        return g["cdp_url"]
    if "cdp_port" in g:
        return f"http://127.0.0.1:{g['cdp_port']}"
    # Mặc định: ChatGPT cùng Chrome nick 1
    accounts = cfg.get("accounts") or []
    if accounts:
        return f"http://127.0.0.1:{accounts[0]['cdp_port']}"
    return cfg.get("browser", {}).get("cdp_url", "http://127.0.0.1:9222")
