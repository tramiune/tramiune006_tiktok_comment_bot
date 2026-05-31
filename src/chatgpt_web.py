"""Điều khiển ChatGPT web — dùng chung cho vision + rep tin nhắn."""

from __future__ import annotations

import re
import time
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image
from playwright.sync_api import Page, TimeoutError as PlaywrightTimeout

from src.human_behavior import jitter_mouse, think_pause, wander_mouse


class ChatGPTWeb:
    BASE_URL = "https://chatgpt.com"

    TEXTAREA_SELECTORS = [
        "#prompt-textarea",
        'textarea[placeholder*="Message"]',
        'textarea[placeholder*="Ask"]',
        'div[contenteditable="true"]',
    ]
    SEND_SELECTORS = [
        'button[data-testid="send-button"]',
        'button[data-testid="composer-send-button"]',
        'button[aria-label="Send prompt"]',
        'button[aria-label="Send message"]',
        'button[aria-label="Send"]',
        'button[aria-label="Gửi"]',
        'form.stretch button[type="submit"]',
        'form button[type="submit"]',
        'button.composer-submit-button',
    ]
    ATTACH_SELECTORS = [
        'button[data-testid="composer-plus-btn"]',
        'button[aria-label="Attach photos"]',
        'button[aria-label="Add photos & files"]',
        'button[aria-label="Add photos"]',
        'button[aria-label="Upload files"]',
        'input[type="file"]',
    ]
    IMAGE_PREVIEW_SELECTORS = [
        'img[alt*="Uploaded"]',
        'img[src*="blob:"]',
        '[data-testid="media-attachment"]',
        '[data-testid="file-attachment"]',
        'button[aria-label*="Remove file"]',
        'button[aria-label*="Remove image"]',
        '[class*="attachment"]',
    ]
    NEW_CHAT_SELECTORS = [
        '[data-testid="create-new-chat-button"]',
        'a[aria-label="New chat"]',
        'button:has-text("New chat")',
    ]
    ASSISTANT_SELECTORS = [
        '[data-message-author-role="assistant"]',
        'div[data-message-author-role="assistant"]',
        '[class*="agent-turn"]',
        'article[data-testid*="conversation-turn"] [data-message-author-role="assistant"]',
    ]
    STOP_SELECTOR = (
        'button[aria-label="Stop streaming"], button[data-testid="stop-button"], '
        'button[aria-label="Stop generating"]'
    )

    def __init__(self, page: Page, config: dict[str, Any] | None = None):
        self.page = page
        self.config = config or {}
        self.temp_dir = Path(self.config.get("temp_dir", "screenshots"))
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self._assistant_count_before = 0
        self._assistant_text_before = ""

    def _assistant_locator(self):
        for sel in self.ASSISTANT_SELECTORS:
            loc = self.page.locator(sel)
            if loc.count() > 0:
                return loc
        return self.page.locator(self.ASSISTANT_SELECTORS[0])

    def _assistant_count(self) -> int:
        return self._assistant_locator().count()

    def _last_assistant_text(self) -> str:
        loc = self._assistant_locator()
        if loc.count() == 0:
            return ""
        try:
            return loc.last.inner_text(timeout=5000).strip()
        except Exception:
            return ""

    def _snapshot_reply_baseline(self) -> None:
        self._assistant_count_before = self._assistant_count()
        self._assistant_text_before = self._last_assistant_text()

    def _reply_detected(self) -> bool:
        if self._assistant_count() > self._assistant_count_before:
            return True
        text = self._last_assistant_text()
        if len(text) >= 8 and text != self._assistant_text_before:
            return True
        if self.page.locator(self.STOP_SELECTOR).count() > 0:
            return True
        return False

    def _read_latest_reply_text(self) -> str:
        text = self._last_assistant_text()
        if len(text) >= 5:
            return text
        # Fallback DOM đọc trực tiếp (UI ChatGPT đổi selector)
        try:
            text = self.page.evaluate(
                """() => {
                  const sels = [
                    '[data-message-author-role="assistant"]',
                    'div[data-message-author-role="assistant"]',
                    '.agent-turn',
                  ];
                  for (const sel of sels) {
                    const nodes = document.querySelectorAll(sel);
                    if (nodes.length) return nodes[nodes.length - 1].innerText || '';
                  }
                  return '';
                }"""
            )
            return (text or "").strip()
        except Exception:
            return ""

    def ensure_ready(self) -> None:
        if "chatgpt.com" not in self.page.url:
            self.page.goto(self.BASE_URL, wait_until="domcontentloaded", timeout=60000)
            time.sleep(3)

        if self.page.locator('button:has-text("Log in")').count() > 0:
            raise RuntimeError(
                "ChatGPT chưa đăng nhập — chạy: python scripts/login_once.py"
            )

        self._wait_for_composer()

    def new_chat(self) -> None:
        for sel in self.NEW_CHAT_SELECTORS:
            btn = self.page.locator(sel).first
            if btn.count() == 0:
                continue
            try:
                btn.click(timeout=5000)
                time.sleep(1.5)
                self._wait_for_composer()
                return
            except PlaywrightTimeout:
                continue
        # Không có nút new chat → composer vẫn dùng được
        self._wait_for_composer()

    def ask_with_image(self, prompt: str, image_bytes: bytes) -> str:
        """Gửi ảnh + prompt, trả về text reply."""
        self.ensure_ready()
        self.new_chat()
        think_pause(1, 2)

        image_path = self._save_temp_image(image_bytes)
        self._attach_image(image_path)
        if not self._wait_image_attached():
            raise RuntimeError("Ảnh TikTok chưa attach lên ChatGPT — kiểm tra tab ChatGPT Plus")
        print(f"📎 Đã attach ảnh ({image_path.name})")
        self._type_and_send(prompt, require_image=True)
        return self._wait_for_latest_reply(
            timeout_sec=int(self.config.get("vision_timeout_sec", 240)),
        )

    def ask_text(self, prompt: str) -> str:
        """Chỉ gửi text — dùng cho sinh comment hoặc rep DM."""
        self.ensure_ready()
        self._type_and_send_text_only(prompt)
        return self._wait_for_latest_reply(
            timeout_sec=int(self.config.get("reply_timeout_sec", 180)),
        )

    def craft_dm_reply(
        self,
        user_message: str,
        conversation_context: str = "",
        product_hint: str = "",
    ) -> str:
        """Sinh reply tin nhắn TikTok."""
        prompt = f"""Trả lời tin nhắn TikTok như chat bạn bè.

Tin user: "{user_message}"
Ngữ cảnh: {conversation_context or "(không)"}

Tự nghĩ câu trả lời — tự nhiên, sáng tạo, đúng ngữ cảnh.
Dưới 200 ký tự. KHÔNG link.

Chỉ trả nội dung tin nhắn."""

        return self.ask_text(prompt).strip().strip('"')

    def _save_temp_image(self, png_bytes: bytes) -> Path:
        img = Image.open(BytesIO(png_bytes))
        if img.width > 1000:
            ratio = 1000 / img.width
            img = img.resize((1000, int(img.height * ratio)), Image.Resampling.LANCZOS)
        path = self.temp_dir / f"shot_{uuid.uuid4().hex[:8]}.jpg"
        img.save(path, format="JPEG", quality=80)
        return path

    def _attach_image(self, path: Path) -> None:
        # Ưu tiên file input trong form composer
        composer_inputs = self.page.locator(
            'form input[type="file"], [data-testid="composer"] input[type="file"], '
            '[class*="composer"] input[type="file"]'
        )
        if composer_inputs.count() > 0:
            composer_inputs.first.set_input_files(str(path))
            time.sleep(2)
            if self._has_attached_image():
                return

        file_inputs = self.page.locator('input[type="file"]')
        if file_inputs.count() > 0:
            file_inputs.first.set_input_files(str(path))
            time.sleep(2)
            if self._has_attached_image():
                return

        for sel in self.ATTACH_SELECTORS:
            if sel == 'input[type="file"]':
                continue
            btn = self.page.locator(sel).first
            if btn.count() == 0:
                continue
            try:
                btn.click(timeout=5000)
                time.sleep(0.8)
                # Menu con: Add photos / Upload file
                for menu_sel in (
                    'button:has-text("Add photos")',
                    'button:has-text("Upload file")',
                    'div[role="menuitem"]:has-text("photo")',
                    'div[role="menuitem"]:has-text("file")',
                ):
                    item = self.page.locator(menu_sel).first
                    if item.count() == 0:
                        continue
                    try:
                        with self.page.expect_file_chooser(timeout=8000) as fc:
                            item.click(timeout=5000)
                        fc.value.set_files(str(path))
                        time.sleep(2)
                        if self._has_attached_image():
                            return
                    except PlaywrightTimeout:
                        continue
                with self.page.expect_file_chooser(timeout=8000) as fc:
                    btn.click(timeout=5000)
                fc.value.set_files(str(path))
                time.sleep(2)
                if self._has_attached_image():
                    return
            except PlaywrightTimeout:
                continue

        raise RuntimeError("Không attach được ảnh lên ChatGPT — thử login lại")

    def _has_attached_image(self) -> bool:
        for sel in self.IMAGE_PREVIEW_SELECTORS:
            loc = self.page.locator(sel)
            if loc.count() > 0:
                try:
                    if loc.first.is_visible(timeout=500):
                        return True
                except Exception:
                    if loc.count() > 0:
                        return True
        return False

    def _wait_image_attached(self, timeout_sec: int = 25) -> bool:
        """Chờ ảnh upload xong trước khi gửi prompt."""
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            if self._has_attached_image():
                think_pause(1, 2)
                return True
            think_pause(0.5, 0.8)
        return False

    def _fill_composer(self, textarea, prompt: str) -> None:
        textarea.click()
        think_pause(0.2, 0.4)
        # KHÔNG dùng fill()/set value — dễ xóa ảnh đính kèm trên ChatGPT
        try:
            self.page.keyboard.insert_text(prompt)
        except Exception:
            self.page.evaluate(
                """([prompt]) => {
                  const el = document.querySelector('#prompt-textarea')
                    || document.querySelector('textarea')
                    || document.querySelector('[contenteditable="true"]');
                  if (!el) return;
                  el.focus();
                  if (el.tagName === 'TEXTAREA') {
                    el.value = (el.value || '') + prompt;
                  } else {
                    el.append(document.createTextNode(prompt));
                  }
                  el.dispatchEvent(new InputEvent('input', { bubbles: true }));
                }""",
                [prompt],
            )
        think_pause(0.5, 1.0)

    def _type_and_send(self, prompt: str, require_image: bool = False) -> None:
        textarea = self._find_composer()
        jitter_mouse(self.page)
        self._fill_composer(textarea, prompt)

        if require_image and not self._has_attached_image():
            raise RuntimeError("Ảnh bị mất sau khi gõ prompt — ChatGPT chỉ nhận text")

        self._snapshot_reply_baseline()
        if not self._click_send():
            raise RuntimeError("Không gửi được prompt ChatGPT — kiểm tra tab ChatGPT đang mở")

    def _find_send_button(self):
        for sel in self.SEND_SELECTORS:
            loc = self.page.locator(sel)
            for i in range(loc.count()):
                btn = loc.nth(i)
                try:
                    if btn.is_visible():
                        return btn
                except Exception:
                    continue
        # Nút cuối trong vùng composer
        form_btn = self.page.locator('form button').last
        if form_btn.count() > 0:
            return form_btn
        return None

    def _click_send(self, timeout_sec: int = 20) -> bool:
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            btn = self._find_send_button()
            if btn:
                try:
                    if btn.is_enabled(timeout=1000):
                        btn.click(timeout=5000)
                        return True
                except PlaywrightTimeout:
                    pass
                except Exception:
                    pass
            time.sleep(0.4)

        # Fallback: submit sau khi đã fill cả block (không gõ từng câu)
        composer = self._find_composer()
        composer.press("Enter")
        think_pause(0.5, 1)
        return True

    def _type_and_send_text_only(self, prompt: str) -> None:
        self._type_and_send(prompt, require_image=False)

    def _wait_for_latest_reply(self, timeout_sec: int = 180) -> str:
        deadline = time.time() + timeout_sec
        detected = False

        while time.time() < deadline:
            if self._reply_detected():
                detected = True
                break
            time.sleep(1)

        if not detected:
            text = self._read_latest_reply_text()
            if len(text) >= 8 and text != self._assistant_text_before:
                print("⚠️ Hết timeout nhưng đọc được reply ChatGPT — tiếp tục")
                detected = True
            else:
                raise TimeoutError(
                    f"ChatGPT không trả lời trong {timeout_sec}s "
                    "(tab có thể đã trả lời nhưng bot chưa đọc được — thử F5 tab ChatGPT)"
                )

        # Chờ stream xong
        stable = ""
        stable_since = time.time()
        while time.time() < deadline:
            streaming = self.page.locator(self.STOP_SELECTOR).count() > 0
            text = self._read_latest_reply_text()
            if not streaming and len(text) >= 5:
                if text == stable:
                    if time.time() - stable_since >= 1.5:
                        break
                else:
                    stable = text
                    stable_since = time.time()
            time.sleep(0.8)

        text = self._read_latest_reply_text()
        if len(text) < 5:
            raise TimeoutError("ChatGPT trả lời rỗng hoặc chưa load xong")
        print(f"💬 ChatGPT: {text[:120]}...")
        return text

    def _find_composer(self):
        for sel in self.TEXTAREA_SELECTORS:
            loc = self.page.locator(sel).first
            if loc.count() > 0:
                return loc
        raise RuntimeError("Không tìm thấy ô nhập ChatGPT")

    def _wait_for_composer(self, timeout_ms: int = 30000) -> None:
        for sel in self.TEXTAREA_SELECTORS:
            try:
                self.page.wait_for_selector(sel, timeout=timeout_ms)
                return
            except PlaywrightTimeout:
                continue
        raise RuntimeError("ChatGPT composer chưa sẵn sàng — kiểm tra đăng nhập")
