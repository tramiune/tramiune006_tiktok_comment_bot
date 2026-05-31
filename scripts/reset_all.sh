#!/bin/bash
# Xóa TOÀN BỘ data runtime — chạy lại từ đầu (login + setup)
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "⚠️  Xóa hết: Chrome profile, state, catalog, setup, logs, cookies, screenshots"
read -r -p "Gõ YES để xác nhận: " ans
if [ "$ans" != "YES" ]; then
  echo "Huỷ."
  exit 0
fi

bash "$ROOT/scripts/kill_chrome.sh" 2>/dev/null || true
rm -rf \
  "$ROOT/data/chrome" \
  "$ROOT/data/chrome_nick1" \
  "$ROOT/data/chrome_nick2" \
  "$ROOT/data/chrome_nick3" \
  "$ROOT/data/chrome_profile" \
  "$ROOT/cookies/"* \
  "$ROOT/screenshots/"*

rm -f "$ROOT/data/"*.json "$ROOT/data/"*.jsonl "$ROOT/data/bot.stop" 2>/dev/null || true
mkdir -p "$ROOT/data" "$ROOT/cookies" "$ROOT/screenshots"

echo ""
echo "✅ Đã xóa hết data"
echo ""
echo " Chạy lại:"
echo "   1. bash scripts/start_chrome.sh   → login TikTok + ChatGPT"
echo "   2. bash scripts/start_gui.sh      → Kiểm tra đăng nhập → ▶ Start"
echo ""
