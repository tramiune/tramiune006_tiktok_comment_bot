"""Đảm bảo comment nhắc motionaistudio.cloud + pitch 1k/1 video 20s."""

from __future__ import annotations

import random
import re
from typing import Any


def product_site(cfg: dict[str, Any]) -> str:
    return (cfg.get("product") or {}).get("site", "motionaistudio.cloud").strip().lower()


def pitch_checklist(product: dict[str, Any]) -> list[str]:
    site = product.get("site", "motionaistudio.cloud")
    price = product.get("price", "1k/1 video 20s")
    daily = product.get("daily_free", "1 lần/ngày")
    return [
        site.lower(),
        "1k",
        "follow",
    ]


def ensure_product_mention(text: str, cfg: dict[str, Any]) -> str:
    product = cfg.get("product") or {}
    if not product.get("required", True):
        return text.strip()

    site = product_site(cfg)
    max_len = int(cfg.get("comment_style", {}).get("max_length", 160))
    t = text.strip()
    lower = t.lower()

    has_site = site in lower
    has_price = "1k" in lower and ("20" in lower or "video" in lower)
    has_follow = "follow" in lower or "fl " in lower or " fl" in lower or "theo dõi" in lower

    if has_site and has_price and has_follow and ("1 lần" in lower or "1 lan" in lower or "ngày" in lower):
        return t[:max_len]

    snippets = product.get("mention_snippets") or [
        f" Vào {site} nha, 1 ngày 1 lần, 1k/1 video 20s. Ok thì fl mình!",
    ]
    suffix = random.choice(snippets)

    if has_site and not (has_price and has_follow):
        extra = f" 1 ngày 1 lần, 1k/1 video 20s. Ok thì follow nha!"
        combined = (t + extra).strip()
        if len(combined) <= max_len:
            return combined

    combined = (t + suffix).strip() if t else suffix.strip()
    if len(combined) <= max_len:
        return combined

    room = max_len - len(suffix) - 1
    if room > 25:
        return t[:room].rstrip(".,; ") + suffix
    return suffix[:max_len]


def is_allowed_reply(text: str, cfg: dict[str, Any]) -> bool:
    style = cfg.get("comment_style", {})
    if not style.get("forbid_links", False):
        return True
    allowed = [d.lower() for d in style.get("allowed_domains", [])]
    site = product_site(cfg)
    if site not in allowed:
        allowed.append(site)

    lower = text.lower()
    if "http://" in lower or "https://" in lower:
        return any(d in lower for d in allowed)
    for m in re.finditer(r"[\w-]+\.(com|net|io|cloud|vn|shop)\b", lower):
        token = m.group(0)
        if not any(d in token for d in allowed):
            return False
    return True
