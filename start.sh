#!/usr/bin/env bash
# 一条命令启动开发环境（三个进程，职责隔离）：
#   [back]   FastAPI / uvicorn，默认 8000（研究、图表、回测、交易 API）
#   [web]    Vite，默认 5173（前端）
#   [trader] 交易运行时，账本唯一写者（cpr trader run）
# 用法：./start.sh   （Ctrl+C 停止全部；任一服务退出时其余服务一并停止）
# 需要 bash（数组与进程组回收）；被其它 shell 调用时自动切换
if [ -z "${BASH_VERSION:-}" ]; then
  exec bash "$0" "$@"
fi

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_HOST="${BACKEND_HOST:-127.0.0.1}"
BACKEND_PORT="${BACKEND_PORT:-8000}"
FRONTEND_HOST="${FRONTEND_HOST:-127.0.0.1}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"
TRADER_DB="${TRADER_DB:-.data/trading/trading.db}"

SERVICE_NAMES=()
SERVICE_PIDS=()

cleanup() {
  trap - EXIT INT TERM
  set +m
  local pid alive
  # 先摘掉作业表，避免 bash 在退出时打印 “Terminated” 噪音
  disown -a 2>/dev/null || true
  for pid in "${SERVICE_PIDS[@]:-}"; do
    [ -n "$pid" ] && kill -TERM -- "-$pid" 2>/dev/null || true
  done
  for _ in $(seq 1 10); do
    alive=0
    for pid in "${SERVICE_PIDS[@]:-}"; do
      [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && alive=1
    done
    [ "$alive" -eq 0 ] && break
    sleep 0.1
  done
  for pid in "${SERVICE_PIDS[@]:-}"; do
    [ -n "$pid" ] && kill -KILL -- "-$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}

on_signal() {
  cleanup
  exit 130
}

# 每个服务独占一个进程组，退出时整组回收（含 uvicorn reloader、npm/vite 子进程）
start_service() {
  local name="$1"
  local dir="$2"
  shift 2
  (
    cd "$dir"
    "$@" 2>&1 | while IFS= read -r line; do
      printf '[%-6s] %s\n' "$name" "$line"
    done
  ) &
  SERVICE_NAMES+=("$name")
  SERVICE_PIDS+=("$!")
}

wait_port() {
  local name="$1" host="$2" port="$3" pid="$4"
  local i
  for i in $(seq 1 150); do
    if nc -z "$host" "$port" 2>/dev/null; then
      return 0
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "$name 启动失败，请检查上方日志。" >&2
      exit 1
    fi
    sleep 0.2
  done
  echo "等待 $name ($host:$port) 就绪超时。" >&2
  exit 1
}

ensure_port_free() {
  if nc -z "$1" "$2" 2>/dev/null; then
    echo "端口 $2 已被占用，请先停止占用进程，或用环境变量覆盖端口。" >&2
    exit 1
  fi
}

command -v uv >/dev/null 2>&1 || {
  echo "未找到 uv，请先安装：https://docs.astral.sh/uv/" >&2
  exit 1
}
command -v npm >/dev/null 2>&1 || {
  echo "未找到 npm，请先安装 Node.js 20.19+ 或 22.12+" >&2
  exit 1
}

# uv run 会自动同步 Python 依赖，前端依赖缺失时补装一次
if [ ! -d "$ROOT_DIR/web/node_modules" ]; then
  echo "安装前端依赖..."
  (cd "$ROOT_DIR/web" && npm install)
fi

ensure_port_free "$BACKEND_HOST" "$BACKEND_PORT"
ensure_port_free "$FRONTEND_HOST" "$FRONTEND_PORT"

trap cleanup EXIT
trap on_signal INT TERM
set -m

start_service back "$ROOT_DIR" uv run uvicorn \
  chart_pattern_recognition.server.app:app \
  --reload --host "$BACKEND_HOST" --port "$BACKEND_PORT"
wait_port "后端" "$BACKEND_HOST" "$BACKEND_PORT" "${SERVICE_PIDS[0]}"

start_service trader "$ROOT_DIR" uv run cpr trader run --db "$TRADER_DB"

start_service web "$ROOT_DIR/web" npm run dev -- \
  --host "$FRONTEND_HOST" --port "$FRONTEND_PORT" --strictPort
wait_port "前端" "$FRONTEND_HOST" "$FRONTEND_PORT" "${SERVICE_PIDS[2]}"

echo "就绪："
echo "  图表/研究   http://$FRONTEND_HOST:$FRONTEND_PORT"
echo "  后端 API    http://$BACKEND_HOST:$BACKEND_PORT"
echo "  交易运行时  ${TRADER_DB}（账本唯一写者）"
echo "按 Ctrl+C 停止全部服务。"

while true; do
  for i in "${!SERVICE_PIDS[@]}"; do
    if ! kill -0 "${SERVICE_PIDS[$i]}" 2>/dev/null; then
      echo "服务 ${SERVICE_NAMES[$i]} 已退出，停止其余服务。" >&2
      exit 1
    fi
  done
  sleep 1
done
