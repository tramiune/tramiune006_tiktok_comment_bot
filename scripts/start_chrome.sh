#!/bin/bash
# Mở Chrome thật cho bot (TikTok + ChatGPT cùng cửa sổ)
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
source "$ROOT/scripts/chrome_flags.sh"

if [ ! -f "$CHROME" ]; then
  echo "❌ Cài Google Chrome: https://www.google.com/chrome/"
  exit 1
fi

PROFILE="$ROOT/data/chrome"
PORT=9222

mkdir -p "$PROFILE"

if curl -s "http://127.0.0.1:$PORT/json/version" >/dev/null 2>&1; then
  echo "✅ Chrome đã chạy (port $PORT)"
else
  echo "🚀 Mở Chrome — port $PORT"
  # shellcheck disable=SC2046
  "$CHROME" $(chrome_bot_args "$PROFILE" "$PORT") &
  sleep 6
fi

echo ""
echo "=============================================="
echo " Chrome thật — TikTok + ChatGPT"
echo "=============================================="
echo ""
echo " 1. Quét QR login TikTok (tab đang mở)"
echo " 2. Tab mới → https://chatgpt.com → login"
echo " 3. bash scripts/start_gui.sh → bấm Kiểm tra đăng nhập"
echo ""
echo " Reset profile: bash scripts/reset_chrome.sh (gõ YES)"
echo ""
