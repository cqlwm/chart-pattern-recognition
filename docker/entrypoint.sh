#!/usr/bin/env bash
# app 容器入口：同容器内运行 API 与交易运行时。
# 两个进程相互独立，账本仍只有交易运行时写入；任一退出则容器整体退出。
set -euo pipefail

API_PID=""
TRADER_PID=""

cleanup() {
  trap - EXIT INT TERM
  local pid
  for pid in "$API_PID" "$TRADER_PID"; do
    [ -n "$pid" ] && kill "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}

on_signal() {
  cleanup
  exit 130
}

trap cleanup EXIT
trap on_signal INT TERM

uvicorn chart_pattern_recognition.server.app:app --host 0.0.0.0 --port 8000 &
API_PID=$!

cpr trader run &
TRADER_PID=$!

echo "app: uvicorn=$API_PID trader=$TRADER_PID"
while kill -0 "$API_PID" 2>/dev/null && kill -0 "$TRADER_PID" 2>/dev/null; do
  sleep 1
done
echo "app: API 或交易运行时已退出，容器停止。" >&2
exit 1
