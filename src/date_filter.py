"""Parse tuổi video/comment TikTok — lọc theo ngày."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Optional


def video_id_to_age_days(video_id: str, reference: datetime | None = None) -> Optional[int]:
    """Decode tuổi video từ TikTok video ID (fallback chính xác nhất)."""
    ref = reference or datetime.now()
    try:
        vid = int(re.sub(r"\D", "", video_id))
        ts = vid >> 32
        if ts < 1_500_000_000 or ts > int(ref.timestamp()) + 86_400:
            return None
        return max(0, int((ref - datetime.fromtimestamp(ts)).total_seconds() // 86_400))
    except (ValueError, OSError, OverflowError):
        return None


def parse_tiktok_age_days(text: str, reference: datetime | None = None) -> Optional[int]:
    """
    Parse label thời gian TikTok → số ngày trước.
    VD: '2 tuần trước', '3-14', '3/14', '2025-12-1'
    """
    if not text:
        return None

    ref = reference or datetime.now()
    s = text.strip().lower()

    rel_patterns = [
        (r"(\d+)\s*(giây|seconds?|s)\b", 0),
        (r"(\d+)\s*(phút|mins?|minutes?|m)\b", 0),
        (r"(\d+)\s*(giờ|hours?|hrs?|h)\b", 0),
        (r"(\d+)\s*(ngày|days?|d)\b", 1),
        (r"(\d+)\s*(tuần|weeks?|w)\b", 7),
        (r"(\d+)\s*(tháng|months?|mo)\b", 30),
        (r"(\d+)\s*(năm|years?|y)\b", 365),
        # TikTok EN: "1h ago", "8h ago", "2d ago"
        (r"(\d+)\s*h(?:ours?)?\s*ago", 0),
        (r"(\d+)\s*m(?:ins?)?\s*ago", 0),
        (r"(\d+)\s*d(?:ays?)?\s*ago", 1),
        (r"(\d+)\s*w(?:eeks?)?\s*ago", 7),
        (r"(\d+)\s*mo(?:nths?)?\s*ago", 30),
    ]
    for pat, mult in rel_patterns:
        m = re.search(pat, s)
        if m:
            n = int(m.group(1))
            return n * mult if mult else 0

    if "vừa xong" in s or "just now" in s:
        return 0
    if "hôm qua" in s or "yesterday" in s:
        return 1

    # Tháng-ngày không có năm: 3-14, 3/14 (TikTok hay hiện kiểu này)
    md = re.search(r"\b(\d{1,2})[-/](\d{1,2})\b", s)
    if md and not re.search(r"\d{4}", s):
        month, day = int(md.group(1)), int(md.group(2))
        if 1 <= month <= 12 and 1 <= day <= 31:
            try:
                dt = datetime(ref.year, month, day)
                if dt > ref:
                    dt = datetime(ref.year - 1, month, day)
                return max(0, (ref - dt).days)
            except ValueError:
                pass

    # Ngày đủ năm
    for chunk in re.findall(
        r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{4}", s
    ):
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%m-%d-%Y", "%m/%d/%Y"):
            try:
                dt = datetime.strptime(chunk.replace("/", "-"), fmt.replace("/", "-"))
                return max(0, (ref - dt).days)
            except ValueError:
                continue

    return None


def format_age_display(raw: str, age_days: Optional[int]) -> str:
    """Hiển thị tuổi comment cho log/GPT — VD: '5-10 (~21 ngày)'."""
    raw = (raw or "").strip()
    if age_days is None:
        return raw or "?"
    if re.fullmatch(r"\d{1,2}[-/]\d{1,2}", raw):
        parts = re.split(r"[-/]", raw)
        return f"{raw} (tháng {parts[0]} ngày {parts[1]}, ~{age_days} ngày trước)"
    if raw:
        return f"{raw} (~{age_days} ngày)"
    return f"~{age_days} ngày trước"


def is_within_max_age(age_days: Optional[int], max_days: int, *, strict: bool = False) -> bool:
    """strict=False: không parse được → cho qua (check video ID riêng)."""
    if age_days is None:
        return not strict
    return age_days <= max_days
