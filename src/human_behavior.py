"""Mô phỏng hành vi người thật — ưu tiên không bị track bot."""

from __future__ import annotations

import random
import time
from typing import Callable, TypeVar

from playwright.sync_api import Page

T = TypeVar("T")


def think_pause(min_sec: float = 1.5, max_sec: float = 4.0) -> None:
    time.sleep(random.uniform(min_sec, max_sec))


def wander_mouse(page: Page, moves: int | None = None) -> None:
    """Di chuột lang thang như đang đọc nội dung."""
    vp = page.viewport_size or {"width": 1280, "height": 800}
    n = moves or random.randint(2, 5)
    for _ in range(n):
        x = random.randint(80, vp["width"] - 80)
        y = random.randint(80, vp["height"] - 80)
        page.mouse.move(x, y, steps=random.randint(12, 28))
        time.sleep(random.uniform(0.15, 0.55))


def human_scroll(page, pixels: int | None = None) -> None:
    px = pixels or random.randint(220, 480)
    # Scroll từng đợt nhỏ — giống lăn chuột tay
    chunks = random.randint(2, 4)
    per = px // chunks
    for _ in range(chunks):
        page.mouse.wheel(0, per + random.randint(-30, 30))
        time.sleep(random.uniform(0.25, 0.7))
    time.sleep(random.uniform(0.6, 1.8))


def jitter_mouse(page) -> None:
    vp = page.viewport_size or {"width": 1280, "height": 800}
    x = random.randint(100, vp["width"] - 100)
    y = random.randint(100, vp["height"] - 100)
    page.mouse.move(x, y, steps=random.randint(10, 24))
    time.sleep(random.uniform(0.15, 0.45))


def human_type(page, selector: str, text: str, mistake_chance: float = 0.07) -> None:
    """Gõ chậm, thỉnh thoảng gõ nhầm rồi sửa."""
    page.click(selector)
    time.sleep(random.uniform(0.4, 1.0))

    i = 0
    while i < len(text):
        ch = text[i]

        if random.random() < mistake_chance and ch.isalpha():
            wrong = random.choice("abcdefghijklmnopqrstuvwxyz")
            page.keyboard.type(wrong, delay=random.randint(50, 140))
            time.sleep(random.uniform(0.15, 0.4))
            page.keyboard.press("Backspace")
            time.sleep(random.uniform(0.1, 0.25))

        page.keyboard.type(ch, delay=random.randint(55, 160))

        if random.random() < 0.06:
            time.sleep(random.uniform(0.3, 0.9))

        i += 1

    # Dừng như đang đọc lại trước khi post
    time.sleep(random.uniform(0.8, 2.2))


def idle_on_page(page: Page, seconds: float) -> None:
    """Treo trên trang, di chuột / scroll nhẹ — không làm gì cụ thể."""
    end = time.time() + seconds
    while time.time() < end:
        roll = random.random()
        if roll < 0.4:
            wander_mouse(page, random.randint(1, 2))
        elif roll < 0.7:
            human_scroll(page, random.randint(60, 180))
        else:
            time.sleep(random.uniform(1.5, 3.5))


def idle_on_page_no_scroll(page: Page, seconds: float) -> None:
    """Chờ trên trang video TikTok — KHÔNG scroll wheel (wheel = sang video khác)."""
    end = time.time() + seconds
    vp = page.viewport_size or {"width": 1280, "height": 800}
    while time.time() < end:
        roll = random.random()
        if roll < 0.45:
            x = random.randint(80, max(120, int(vp["width"] * 0.42)))
            y = random.randint(int(vp["height"] * 0.22), int(vp["height"] * 0.72))
            page.mouse.move(x, y, steps=random.randint(8, 18))
            time.sleep(random.uniform(0.2, 0.65))
        else:
            time.sleep(random.uniform(1.2, 3.2))


class TabHumanizer:
    """Chuyển tab TikTok ↔ ChatGPT — tự tìm lại tab nếu bị đóng."""

    def __init__(
        self,
        tab_registry,
        switch_delay_min: float = 3.0,
        switch_delay_max: float = 9.0,
    ):
        self.tabs = tab_registry
        self.switch_delay_min = switch_delay_min
        self.switch_delay_max = switch_delay_max

    def _switch_tiktok(self, light: bool = False) -> None:
        if light:
            think_pause(0.8, 1.8)
            self.tabs.focus_tiktok()
            time.sleep(random.uniform(0.3, 0.8))
            return
        think_pause(self.switch_delay_min, self.switch_delay_max)
        page = self.tabs.focus_tiktok()
        wander_mouse(page, random.randint(1, 2))
        time.sleep(random.uniform(0.5, 1.5))

    def _switch_chatgpt(self) -> None:
        think_pause(self.switch_delay_min, self.switch_delay_max)
        page = self.tabs.focus_chatgpt()
        wander_mouse(page, random.randint(1, 2))
        time.sleep(random.uniform(0.5, 1.5))

    def on_tiktok(self, fn: Callable[..., T], *args, **kwargs) -> T:
        self._switch_tiktok()
        return fn(*args, **kwargs)

    def ask_chatgpt(self, fn: Callable[..., T], *args, light_return: bool = False, **kwargs) -> T:
        """Sang ChatGPT làm việc, xong quay lại TikTok."""
        self._switch_chatgpt()
        result = fn(*args, **kwargs)
        think_pause(2.0, 5.0)
        page = self.tabs.chatgpt
        if page:
            try:
                if not page.is_closed():
                    wander_mouse(page, random.randint(1, 2))
            except Exception:
                pass
        self._switch_tiktok(light=light_return)
        return result


def maybe_take_break(
    chance: float,
    min_sec: float,
    max_sec: float,
) -> bool:
    """Thỉnh thoảng nghỉ dài — giống user đi uống nước."""
    if random.random() >= chance:
        return False
    duration = random.uniform(min_sec, max_sec)
    print(f"☕ Nghỉ {duration:.0f}s (giống user tạm rời máy)...")
    time.sleep(duration)
    return True
