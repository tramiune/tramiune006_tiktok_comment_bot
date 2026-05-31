#!/bin/bash
# Args dùng chung khi mở Chrome cho bot
# Mở thẳng trang login QR — nhẹ hơn trang chủ, ít bị quay mãi hơn

chrome_bot_args() {
  local PROFILE="$1" PORT="$2"
  echo \
    "--user-data-dir=${PROFILE}" \
    "--remote-debugging-port=${PORT}" \
    "--remote-allow-origins=*" \
    "--no-first-run" \
    "--no-default-browser-check" \
    "--lang=vi-VN" \
    "https://www.tiktok.com/login/qr?lang=vi"
}
