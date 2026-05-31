#!/bin/bash
# Xóa profile Chrome — login lại từ đầu
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PROFILE="$ROOT/data/chrome"
SETUP="$ROOT/data/setup_complete.json"

echo "⚠️  Xóa profile Chrome + reset setup"
read -r -p "Gõ YES để xác nhận: " ans
if [ "$ans" != "YES" ]; then
  echo "Huỷ."
  exit 0
fi

bash "$ROOT/scripts/kill_chrome.sh" 2>/dev/null || true
rm -rf "$PROFILE"
rm -f "$SETUP"
echo "✅ Xong — chạy lại: bash scripts/start_chrome.sh"
