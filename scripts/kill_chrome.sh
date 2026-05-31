#!/bin/bash
# Tắt Chrome bot (port 9222)
PORT=9222
pids=$(lsof -ti tcp:$PORT 2>/dev/null || true)
if [ -n "$pids" ]; then
  echo "🔪 Tắt Chrome port $PORT"
  kill $pids 2>/dev/null || true
  sleep 1
else
  echo "Chrome port $PORT không chạy"
fi
