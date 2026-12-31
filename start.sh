#!/usr/bin/env bash
# 启动入口：--runtime 选择运行环境，--services 选择要启动的服务。
#
# 用法：
#   ./start.sh [--runtime local|docker] [--services a,b,c|all] [--dry-run]
#
# 默认：--runtime local --services all（全部 6 个服务）
#
# 服务：
#   chart-backend    后端 API（uvicorn --reload；Docker 中为 uvicorn 容器）
#   chart-frontend   图表/研究前端（vite dev，5173）
#   arena-frontend   竞技场前端（vite dev，5174）
#   trader           交易运行时（cpr trader run，账本唯一写者）
#   jobs             常驻任务：衍生品采集 + 前向 paper（cpr jobs run）
#   scan             收敛扫描（cpr scan run）
#
# 服务器标准用法：
#   git pull && ./start.sh --runtime docker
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

ALL_SERVICES=(chart-backend chart-frontend arena-frontend trader jobs scan)

RUNTIME="local"
SERVICES_RAW="all"
DRY_RUN=0

usage() {
  cat <<'EOF'
用法: ./start.sh [--runtime local|docker] [--services a,b,c|all] [--dry-run]

  --runtime  运行环境：local（默认，本机进程）/ docker（docker compose 后台）
  --services 要启动的服务，逗号分隔，或 all（默认 = all）：
             chart-backend chart-frontend arena-frontend trader jobs scan
  --dry-run  只打印解析结果与将执行的命令，不做任何检查
  -h, --help 显示本帮助

默认：--runtime local --services all（全部 6 个服务）
示例：
  ./start.sh                                            # 本地全部服务
  ./start.sh --services chart-backend,chart-frontend    # 本地只起后端+图表前端
  ./start.sh --runtime docker                           # Docker 全部服务（后台）
  ./start.sh --runtime docker --services chart-backend,scan
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --runtime)
      [ $# -ge 2 ] || {
        echo "缺少 --runtime 的值" >&2
        exit 2
      }
      RUNTIME="$2"
      shift
      ;;
    --runtime=*) RUNTIME="${1#*=}" ;;
    --services)
      [ $# -ge 2 ] || {
        echo "缺少 --services 的值" >&2
        exit 2
      }
      SERVICES_RAW="$2"
      shift
      ;;
    --services=*) SERVICES_RAW="${1#*=}" ;;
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

case "$RUNTIME" in
  local | docker) ;;
  *)
    echo "无效 --runtime: ${RUNTIME}（仅支持 local / docker）" >&2
    exit 2
    ;;
esac

# 解析 --services：逗号分隔或 all；去空格、去重、按固定顺序归一化
if [ -z "$(printf '%s' "$SERVICES_RAW" | tr -d '[:space:],')" ]; then
  echo "无效 --services：至少指定一个服务（或 all）" >&2
  exit 2
fi
ALL_SERVICES_CSV="$(IFS=','; echo "${ALL_SERVICES[*]}")"
IFS=',' read -r -a REQUESTED <<< "$SERVICES_RAW"
for want in "${REQUESTED[@]}"; do
  want="$(printf '%s' "$want" | tr -d '[:space:]')"
  [ -n "$want" ] || continue
  if [ "$want" != "all" ]; then
    known=0
    for name in "${ALL_SERVICES[@]}"; do
      [ "$name" = "$want" ] && known=1
    done
    if [ "$known" -eq 0 ]; then
      echo "未知服务: ${want}（可选：${ALL_SERVICES_CSV}，或 all）" >&2
      exit 2
    fi
  fi
done

SERVICES=()
for name in "${ALL_SERVICES[@]}"; do
  for want in "${REQUESTED[@]}"; do
    want="$(printf '%s' "$want" | tr -d '[:space:]')"
    if [ "$want" = "all" ] || [ "$want" = "$name" ]; then
      SERVICES+=("$name")
      break
    fi
  done
done
if [ "${#SERVICES[@]}" -eq 0 ]; then
  echo "无效 --services：至少指定一个服务（或 all）" >&2
  exit 2
fi

has_service() {
  local target="$1" name
  for name in "${SERVICES[@]}"; do
    [ "$name" = "$target" ] && return 0
  done
  return 1
}

SERVICES_CSV="$(IFS=','; echo "${SERVICES[*]}")"

if [ "$DRY_RUN" -eq 1 ]; then
  echo "runtime=${RUNTIME} services=${SERVICES_CSV}"
  if [ "$RUNTIME" = "docker" ]; then
    echo "docker compose up -d --build ${SERVICES[*]}"
  else
    echo "local: ${SERVICES[*]}"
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
      printf '[%-14s] %s\n' "$name" "$line"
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

# ---------- Docker 模式：docker compose 后台启动所选服务，数据卷见 docker-compose.yml ----------
if [ "$RUNTIME" = "docker" ]; then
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

  if has_service chart-backend; then ensure_port_free "$BACKEND_HOST" "$BACKEND_PORT"; fi
  if has_service chart-frontend; then ensure_port_free "$FRONTEND_HOST" "$FRONTEND_PORT"; fi
  if has_service arena-frontend; then ensure_port_free "$ARENA_FRONTEND_HOST" "$ARENA_FRONTEND_PORT"; fi

  cd "$ROOT_DIR"
  echo "Docker 后台启动：${SERVICES[*]}"
  "${COMPOSE_COMMAND[@]}" up -d --build "${SERVICES[@]}"
  echo "就绪："
  if has_service chart-backend; then echo "  后端 API      http://$BACKEND_HOST:$BACKEND_PORT"; fi
  if has_service chart-frontend; then echo "  图表/研究前端 http://$FRONTEND_HOST:$FRONTEND_PORT"; fi
  if has_service arena-frontend; then echo "  竞技场前端    http://$ARENA_FRONTEND_HOST:$ARENA_FRONTEND_PORT"; fi
  if has_service trader; then echo "  交易运行时    账本唯一写者（trader 容器）"; fi
  if has_service jobs; then echo "  常驻任务      衍生品 1h 采集 + 前向 paper 4h 更新"; fi
  if has_service scan; then echo "  收敛扫描      全市场结构扫描 → .data/convergence/"; fi
  echo "查看日志：${COMPOSE_COMMAND[*]} logs -f"
  echo "停止：${COMPOSE_COMMAND[*]} down"
  exit 0
fi

# ---------- 本地模式：按 --services 选择进程启动 ----------
command -v uv >/dev/null 2>&1 || {
  echo "未找到 uv，请先安装：https://docs.astral.sh/uv/" >&2
  exit 1
}

if has_service chart-frontend || has_service arena-frontend; then
  command -v npm >/dev/null 2>&1 || {
    echo "未找到 npm，请先安装 Node.js 20.19+ 或 22.12+" >&2
    exit 1
  }
  # uv run 会自动同步 Python 依赖，前端依赖缺失时补装一次
  if has_service chart-frontend && [ ! -d "$ROOT_DIR/frontends/chart/node_modules" ]; then
    echo "安装前端依赖（frontends/chart）..."
    (cd "$ROOT_DIR/frontends/chart" && npm install)
  fi
  if has_service arena-frontend && [ ! -d "$ROOT_DIR/frontends/arena/node_modules" ]; then
    echo "安装前端依赖（frontends/arena）..."
    (cd "$ROOT_DIR/frontends/arena" && npm install)
  fi
fi

if has_service chart-backend; then ensure_port_free "$BACKEND_HOST" "$BACKEND_PORT"; fi
if has_service chart-frontend; then ensure_port_free "$FRONTEND_HOST" "$FRONTEND_PORT"; fi
if has_service arena-frontend; then ensure_port_free "$ARENA_FRONTEND_HOST" "$ARENA_FRONTEND_PORT"; fi

trap cleanup EXIT
trap on_signal INT TERM
set -m

if has_service chart-backend; then
  start_service chart-backend "$ROOT_DIR" uv run uvicorn \
    chart_pattern_recognition.server.app:app \
    --reload --host "$BACKEND_HOST" --port "$BACKEND_PORT"
  wait_port "后端" "$BACKEND_HOST" "$BACKEND_PORT" "$STARTED_PID"
fi
if has_service chart-frontend; then
  start_service chart-frontend "$ROOT_DIR/frontends/chart" npm run dev -- \
    --host "$FRONTEND_HOST" --port "$FRONTEND_PORT" --strictPort
  wait_port "研究前端" "$FRONTEND_HOST" "$FRONTEND_PORT" "$STARTED_PID"
fi
if has_service arena-frontend; then
  start_service arena-frontend "$ROOT_DIR/frontends/arena" npm run dev -- \
    --host "$ARENA_FRONTEND_HOST" --port "$ARENA_FRONTEND_PORT" --strictPort
  wait_port "竞技场前端" "$ARENA_FRONTEND_HOST" "$ARENA_FRONTEND_PORT" "$STARTED_PID"
fi
if has_service trader; then
  start_service trader "$ROOT_DIR" uv run cpr trader run
fi
if has_service jobs; then
  start_service jobs "$ROOT_DIR" uv run cpr jobs run
fi
if has_service scan; then
  start_service scan "$ROOT_DIR" uv run cpr scan run
fi

echo "就绪："
if has_service chart-backend; then echo "  后端 API      http://$BACKEND_HOST:$BACKEND_PORT"; fi
if has_service chart-frontend; then echo "  图表/研究前端 http://$FRONTEND_HOST:$FRONTEND_PORT"; fi
if has_service arena-frontend; then echo "  竞技场前端    http://$ARENA_FRONTEND_HOST:$ARENA_FRONTEND_PORT"; fi
if has_service trader; then echo "  交易运行时    .data/trading/trading.db（账本唯一写者）"; fi
if has_service jobs; then echo "  常驻任务      衍生品 1h 采集 + 前向 paper 4h 更新"; fi
if has_service scan; then echo "  收敛扫描      全市场结构扫描 → 监控面板"; fi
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
