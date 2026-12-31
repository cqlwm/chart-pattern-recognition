#!/usr/bin/env bash
# 启动入口：本地默认「API + 两个前端」，Docker 默认「只启动 API」。
#
# 参数：
#   --docker              使用 Docker Compose 构建并启动
#   --service backend|web|both
#                         启动哪些 Web 服务（默认：Docker=backend，本地=both；
#                         web/both 同时包含研究前端与竞技场前端）
#   --role local|server   local 不启动 trader/jobs；server 启动全部常驻任务
#   --server              --role server 的简写
#   --trader              显式启动交易运行时（本地调试用）
#   --no-scan             不启动收敛扫描（默认随 API 一起启动）
#   --foreground          Docker 模式前台运行并跟随日志（默认后台 -d）
#   --dry-run             只打印解析结果与将执行的命令，不做任何检查
#
# 服务器标准用法：
#   git pull && ./start.sh --docker --server
#
# 需要 bash（数组与进程组回收）；被其它 shell 调用时自动切换。
if [ -z "${BASH_VERSION:-}" ]; then
  exec bash "$0" "$@"
fi

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_HOST="${BACKEND_HOST:-127.0.0.1}"
BACKEND_PORT="${BACKEND_PORT:-8000}"
FRONTEND_HOST="${FRONTEND_HOST:-127.0.0.1}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"
ARENA_FRONTEND_HOST="${ARENA_FRONTEND_HOST:-127.0.0.1}"
ARENA_FRONTEND_PORT="${ARENA_FRONTEND_PORT:-5174}"

MODE="local"
SERVICE=""
ROLE="local"
TRADER_REQUESTED=0
SCAN_DISABLED=0
FOREGROUND=0
DRY_RUN=0

usage() {
  cat <<'EOF'
用法: ./start.sh [--docker] [--service backend|web|both] [--role local|server]
                 [--server] [--trader] [--no-scan] [--foreground] [--dry-run]

  --docker       使用 Docker Compose 构建并启动
  --service      backend（只 API，Docker 默认）/ web / both（本地默认；web 含两个前端）
  --role         local（默认，不启动 trader/jobs）/ server（启动全部）
  --server       --role server 的简写
  --trader       显式启动交易运行时（本地调试用）
  --no-scan      不启动收敛扫描（默认随 API 启动）
  --foreground   Docker 模式前台运行（默认 -d 后台）
  --dry-run      只打印解析结果与命令
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --docker) MODE="docker" ;;
    --service)
      [ $# -ge 2 ] || {
        echo "缺少 --service 的值" >&2
        exit 2
      }
      SERVICE="$2"
      shift
      ;;
    --service=*) SERVICE="${1#*=}" ;;
    --role)
      [ $# -ge 2 ] || {
        echo "缺少 --role 的值" >&2
        exit 2
      }
      ROLE="$2"
      shift
      ;;
    --role=*) ROLE="${1#*=}" ;;
    --server) ROLE="server" ;;
    --local) ROLE="local" ;;
    --trader) TRADER_REQUESTED=1 ;;
    --no-scan) SCAN_DISABLED=1 ;;
    --foreground) FOREGROUND=1 ;;
    --dry-run) DRY_RUN=1 ;;
    -h | --help)
      usage
      exit 0
      ;;
    *)
      echo "未知参数: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

case "$ROLE" in
  local | server) ;;
  *)
    echo "无效 --role: ${ROLE}（仅支持 local / server）" >&2
    exit 2
    ;;
esac

case "$SERVICE" in
  "") [ "$MODE" = "docker" ] && SERVICE="backend" || SERVICE="both" ;;
  backend | web | both) ;;
  *)
    echo "无效 --service: ${SERVICE}（仅支持 backend / web / both）" >&2
    exit 2
    ;;
esac

START_API=1
START_WEB=0
START_ARENA_WEB=0
START_TRADER=0
START_JOBS=0
START_SCAN=1
[ "$SCAN_DISABLED" -eq 1 ] && START_SCAN=0
if [ "$SERVICE" != "backend" ]; then
  START_WEB=1
  START_ARENA_WEB=1
fi
if [ "$ROLE" = "server" ]; then
  START_TRADER=1
  START_JOBS=1
fi
[ "$TRADER_REQUESTED" -eq 1 ] && START_TRADER=1

yn() { [ "$1" -eq 1 ] && echo yes || echo no; }

if [ "$DRY_RUN" -eq 1 ]; then
  echo "mode=$MODE service=$SERVICE role=$ROLE" \
    "api=$(yn "$START_API") web=$(yn "$START_WEB") arena-web=$(yn "$START_ARENA_WEB")" \
    "trader=$(yn "$START_TRADER") jobs=$(yn "$START_JOBS")" \
    "scan=$(yn "$START_SCAN") foreground=$(yn "$FOREGROUND")"
  if [ "$MODE" = "docker" ]; then
    services="api"
    [ "$START_WEB" -eq 1 ] && services="$services web"
    [ "$START_ARENA_WEB" -eq 1 ] && services="$services web-arena"
    [ "$START_TRADER" -eq 1 ] && services="$services trader"
    [ "$START_JOBS" -eq 1 ] && services="$services jobs"
    [ "$START_SCAN" -eq 1 ] && services="$services scan"
    if [ "$FOREGROUND" -eq 1 ]; then
      echo "docker compose up --build $services"
    else
      echo "docker compose up -d --build $services"
    fi
  else
    parts="uvicorn"
    [ "$START_WEB" -eq 1 ] && parts="$parts vite"
    [ "$START_ARENA_WEB" -eq 1 ] && parts="$parts vite-arena"
    [ "$START_TRADER" -eq 1 ] && parts="$parts cpr-trader"
    [ "$START_JOBS" -eq 1 ] && parts="$parts cpr-jobs"
    [ "$START_SCAN" -eq 1 ] && parts="$parts cpr-scan"
    echo "local: $parts"
  fi
  exit 0
fi

SERVICE_NAMES=()
SERVICE_PIDS=()
STARTED_PID=""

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
  STARTED_PID="$!"
  SERVICE_NAMES+=("$name")
  SERVICE_PIDS+=("$STARTED_PID")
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

# ---------- Docker 模式：api / web / web-arena / trader / jobs，数据卷见 docker-compose.yml ----------
if [ "$MODE" = "docker" ]; then
  command -v docker >/dev/null 2>&1 || {
    echo "未找到 docker，请先安装 Docker Desktop 或 colima。" >&2
    exit 1
  }
  if docker compose version >/dev/null 2>&1; then
    COMPOSE_COMMAND=(docker compose)
  elif command -v docker-compose >/dev/null 2>&1; then
    COMPOSE_COMMAND=(docker-compose)
  else
    echo "未找到 Docker Compose v2（docker compose 或 docker-compose）。" >&2
    exit 1
  fi

  DOCKER_SERVICES=(api)
  [ "$START_WEB" -eq 1 ] && DOCKER_SERVICES+=(web)
  [ "$START_ARENA_WEB" -eq 1 ] && DOCKER_SERVICES+=(web-arena)
  [ "$START_TRADER" -eq 1 ] && DOCKER_SERVICES+=(trader)
  [ "$START_JOBS" -eq 1 ] && DOCKER_SERVICES+=(jobs)
  [ "$START_SCAN" -eq 1 ] && DOCKER_SERVICES+=(scan)

  ensure_port_free "$BACKEND_HOST" "$BACKEND_PORT"
  [ "$START_WEB" -eq 1 ] && ensure_port_free "$FRONTEND_HOST" "$FRONTEND_PORT"
  [ "$START_ARENA_WEB" -eq 1 ] && ensure_port_free "$ARENA_FRONTEND_HOST" "$ARENA_FRONTEND_PORT"

  cd "$ROOT_DIR"
  if [ "$FOREGROUND" -eq 1 ]; then
    echo "Docker 前台启动：${DOCKER_SERVICES[*]}（Ctrl+C 停止）"
    exec "${COMPOSE_COMMAND[@]}" up --build "${DOCKER_SERVICES[@]}"
  fi

  echo "Docker 后台启动：${DOCKER_SERVICES[*]}"
  "${COMPOSE_COMMAND[@]}" up -d --build "${DOCKER_SERVICES[@]}"
  echo "就绪："
  echo "  后端 API      http://$BACKEND_HOST:$BACKEND_PORT"
  [ "$START_WEB" -eq 1 ] && echo "  研究前端      http://$FRONTEND_HOST:$FRONTEND_PORT"
  [ "$START_ARENA_WEB" -eq 1 ] && echo "  竞技场前端    http://$ARENA_FRONTEND_HOST:$ARENA_FRONTEND_PORT"
  [ "$START_JOBS" -eq 1 ] && echo "  常驻任务      衍生品 1h 采集 + 前向 paper 4h 更新"
  [ "$START_SCAN" -eq 1 ] && echo "  收敛扫描  全市场结构扫描 → .data/convergence/"
  echo "查看日志：${COMPOSE_COMMAND[*]} logs -f"
  echo "停止：${COMPOSE_COMMAND[*]} down"
  exit 0
fi

# ---------- 本地模式：API + 前端（默认），trader/jobs 需显式开启 ----------
command -v uv >/dev/null 2>&1 || {
  echo "未找到 uv，请先安装：https://docs.astral.sh/uv/" >&2
  exit 1
}
if [ "$START_WEB" -eq 1 ]; then
  command -v npm >/dev/null 2>&1 || {
    echo "未找到 npm，请先安装 Node.js 20.19+ 或 22.12+" >&2
    exit 1
  }
  # uv run 会自动同步 Python 依赖，前端依赖缺失时补装一次
  for web_dir in frontends/chart frontends/arena; do
    if [ ! -d "$ROOT_DIR/$web_dir/node_modules" ]; then
      echo "安装前端依赖（$web_dir）..."
      (cd "$ROOT_DIR/$web_dir" && npm install)
    fi
  done
fi

ensure_port_free "$BACKEND_HOST" "$BACKEND_PORT"
[ "$START_WEB" -eq 1 ] && ensure_port_free "$FRONTEND_HOST" "$FRONTEND_PORT"
[ "$START_ARENA_WEB" -eq 1 ] && ensure_port_free "$ARENA_FRONTEND_HOST" "$ARENA_FRONTEND_PORT"

trap cleanup EXIT
trap on_signal INT TERM
set -m

start_service back "$ROOT_DIR" uv run uvicorn \
  chart_pattern_recognition.server.app:app \
  --reload --host "$BACKEND_HOST" --port "$BACKEND_PORT"
wait_port "后端" "$BACKEND_HOST" "$BACKEND_PORT" "$STARTED_PID"

if [ "$START_TRADER" -eq 1 ]; then
  start_service trader "$ROOT_DIR" uv run cpr trader run
fi
if [ "$START_JOBS" -eq 1 ]; then
  start_service jobs "$ROOT_DIR" uv run cpr jobs run
fi
if [ "$START_SCAN" -eq 1 ]; then
  start_service scan "$ROOT_DIR" uv run cpr scan run
fi
if [ "$START_WEB" -eq 1 ]; then
  start_service web "$ROOT_DIR/frontends/chart" npm run dev -- \
    --host "$FRONTEND_HOST" --port "$FRONTEND_PORT" --strictPort
  wait_port "研究前端" "$FRONTEND_HOST" "$FRONTEND_PORT" "$STARTED_PID"
fi
if [ "$START_ARENA_WEB" -eq 1 ]; then
  start_service arena-web "$ROOT_DIR/frontends/arena" npm run dev -- \
    --host "$ARENA_FRONTEND_HOST" --port "$ARENA_FRONTEND_PORT" --strictPort
  wait_port "竞技场前端" "$ARENA_FRONTEND_HOST" "$ARENA_FRONTEND_PORT" "$STARTED_PID"
fi

echo "就绪："
[ "$START_WEB" -eq 1 ] && echo "  图表/研究   http://$FRONTEND_HOST:$FRONTEND_PORT"
[ "$START_ARENA_WEB" -eq 1 ] && echo "  竞技场前端  http://$ARENA_FRONTEND_HOST:$ARENA_FRONTEND_PORT"
echo "  后端 API    http://$BACKEND_HOST:$BACKEND_PORT"
[ "$START_TRADER" -eq 1 ] && echo "  交易运行时  .data/trading/trading.db（账本唯一写者）"
[ "$START_JOBS" -eq 1 ] && echo "  常驻任务    衍生品 1h 采集 + 前向 paper 4h 更新"
[ "$START_SCAN" -eq 1 ] && echo "  收敛扫描    全市场结构扫描 → 监控面板"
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
