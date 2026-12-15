# 12 · 运行手册

本章回答“怎么把系统跑起来、数据在哪、出问题先看什么”。

---

## 1. 环境要求

| 依赖 | 版本 | 用途 |
| --- | --- | --- |
| Python | 3.13+ | 后端/CLI/研究脚本 |
| uv | 最新 | 依赖与虚拟环境 |
| Node.js | 20.19+ 或 22.12+ | Vite 8 |
| npm | 随 Node | 前端依赖 |
| netcat (`nc`) | 任意 | `start.sh` 等待端口就绪 |
| Docker（可选） | Compose v2 | 容器部署 |

虚拟环境固定在 `.venv`，禁止全局安装。所有 Python 命令用 `uv run`。

---

## 2. 首次安装

```bash
# Python 依赖（含 dev：pytest/pyright/ruff/pandas-stubs/ta-lib）
uv sync

# 可选：终端彩色 K 线
uv sync --extra charts

# 前端依赖
cd web && npm install && cd ..
```

`pyproject.toml` 默认使用阿里云 PyPI 镜像；如网络环境不同，可自行调整 `[tool.uv.index]`。

---

## 3. 三种启动方式

### 3.1 一键本地（推荐）

```bash
./start.sh
```

启动三个进程：

| 服务 | 命令 | 默认地址 |
| --- | --- | --- |
| back | `uv run uvicorn chart_pattern_recognition.server.app:app --reload` | `127.0.0.1:8000` |
| trader | `uv run cpr trader run` | `.data/trading/trading.db` |
| web | `npm run dev` | `127.0.0.1:5173` |

行为：

- 首次运行若无 `web/node_modules` 自动 `npm install`。
- 启动前检查端口；被占用直接退出。
- 每个服务独立进程组；任一退出则全部停止。
- 日志前缀 `[back]` / `[trader]` / `[web]`。
- `Ctrl+C` 停止全部。

### 3.2 手动分终端

```bash
# 终端 1：后端
uv run uvicorn chart_pattern_recognition.server.app:app --reload --port 8000

# 终端 2：交易运行时
uv run cpr trader run

# 终端 3：前端
cd web
npm run dev
```

打开 <http://127.0.0.1:5173>。Vite 把 `/api` 代理到 8000，无需 CORS。

### 3.3 Docker

```bash
./start.sh --docker
# 或
docker compose up --build
```

| 容器 | 内容 | 端口 |
| --- | --- | --- |
| `app` | uvicorn + `cpr trader run` | `${BACKEND_PORT:-8000}:8000` |
| `web` | nginx 托管 `dist/`，`/api` 反代 `app:8000` | `${FRONTEND_PORT:-5173}:80` |

- `app` 健康检查 `GET /api/strategies`；`web` 等 `service_healthy` 后启动。
- `.data/` 与 `evidence/` 以 bind mount 持久化。
- 生产构建，无热更新。
- `TZ=UTC`。

停止：`Ctrl+C` 或 `docker compose down`。

---

## 4. 环境变量

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `BACKEND_HOST` | `127.0.0.1` | 本地后端监听地址 |
| `BACKEND_PORT` | `8000` | 本地后端端口 / Docker 宿主端口 |
| `FRONTEND_HOST` | `127.0.0.1` | 本地前端监听地址 |
| `FRONTEND_PORT` | `5173` | 本地前端端口 / Docker 宿主端口 |
| `TZ` | `UTC`（Docker 显式） | 容器时区 |

项目内部统一 UTC+0；环境变量 `TZ` 不改变存储口径，只影响系统日志展示。

---

## 5. 数据与目录

### 5.1 运行时会创建

```text
.data/
├─ klines/
│  ├─ spot/{symbol}_{interval}.parquet
│  ├─ spot/{symbol}_{interval}.meta.json
│  ├─ usdm/...
├─ trading/trading.db
├─ trade-review/*.md / *.json
├─ review/{dataset}/annotations.jsonl
├─ copy-trading/{dataset}/raw/*.json
└─ data_probe.json（可选）
evidence/
├─ *.json
├─ samples/*.jsonl
├─ trials.jsonl
├─ cases.json
├─ manifests/{case_id}.jsonl
└─ audits.jsonl
```

`.data` 与 `evidence` 在 `.gitignore` 中；Docker 通过 bind mount 持久化。

### 5.2 首次取数

- 打开页面即可触发 `/api/chart` 自动拉取。
- 或 CLI 主动补齐：

```bash
./CLI/cpr data status --symbol ETHUSDT
./CLI/cpr data fetch ETHUSDT 1h --last 5000
```

- 离线环境：把已有 parquet 放入 `.data/klines/{market}/`，CLI 用 `--offline`。
- 缓存只存已收盘 K 线；未收盘数据每次实时拉取。

### 5.3 数据旧版迁移

旧版本用 `futures` 目录与裸 symbol。迁移脚本默认 dry-run：

```bash
uv run python -m chart_pattern_recognition.migrations.instruments
uv run python -m chart_pattern_recognition.migrations.instruments --apply
uv run python -m chart_pattern_recognition.migrations.instruments --only data
uv run python -m chart_pattern_recognition.migrations.instruments --only evidence
```

迁移会移动 parquet、补证据/台账里的 `market` 字段；有冲突会列在报告里。

---

## 6. 常用操作

### 6.1 看图

```bash
./CLI/cpr analyze ETHUSDT 5m --last 500
./CLI/cpr chart ETHUSDT 5m --last 300 --width 120 --height 24
./CLI/cpr patterns ETHUSDT 5m --last 500 --kind symmetric_triangle
./CLI/cpr episode ETHUSDT 5m --at "2026-11-02 15:55"
```

### 6.2 回测

- 页面：添加策略 → 设置参数/窗口/成本 → 运行。
- API：

```bash
curl -s -X POST http://127.0.0.1:8000/api/backtest \
  -H 'content-type: application/json' \
  -d '{"strategy_id":"alpha_breakout_flip","symbol":"BTCUSDT","market":"usdm",
       "interval":"1h","params":{},"bars":5000,"segment":"full"}'
```

Holdout 必须显式确认，且同一 spec 只能一次：

```json
{"segment":"holdout","acknowledge_holdout":true}
```

### 6.3 研究脚本

```bash
uv run python -m chart_pattern_recognition.evaluation.setup_report
uv run python -m chart_pattern_recognition.evaluation.zone_entry_report
uv run python -m chart_pattern_recognition.evaluation.liquidity_sweep_report
uv run python -m chart_pattern_recognition.evaluation.order_block_report
uv run python -m chart_pattern_recognition.evaluation.trade_review
uv run python -m chart_pattern_recognition.evaluation.generated_report --batch 6
```

脚本只读本地 parquet，不触网；输出到 `evidence/` 或 `.data/trade-review/`。

### 6.4 模拟交易

1. 页面顶栏「交易」→ 创建模拟账户。
2. 交易对输入 `BTCUSDT.P`（USDT-M 永续）。
3. 选择策略/周期/单次名义 → 创建运行。
4. 确保 `cpr trader run` 在运行（`start.sh` 已包含）。
5. 在运行详情看持仓/订单/权益/命令。

### 6.5 逐根回放

页面「回放」→ 选择模式（手动/策略）→ 创建会话 → 播放/单步/跳转。
会话在内存，服务重启丢失。

---

## 7. 生产构建

```bash
cd web
npm run build       # tsc --noEmit + vite build
npm run preview     # 本地预览，/api 仍代理到 8000
```

`dist/` 由 nginx 托管；`docker/nginx.conf` 已配置 SPA fallback 与 300 秒 API 超时。

后端生产：

```bash
uv run uvicorn chart_pattern_recognition.server.app:app --host 0.0.0.0 --port 8000
uv run cpr trader run
```

Docker 镜像：

- `app`：python:3.13-slim + uv + 仅生产依赖。
- `web`：node:24-alpine 构建 + nginx:alpine 运行。

---

## 8. 验证与提交前检查

```bash
uv run pytest
uv run pyright
uv run ruff check .

cd web
npm run typecheck
npm run test
npm run build
```

只跑某一块：

```bash
uv run pytest tests/test_strategy_engine.py -q
uv run pytest tests/test_zigzag.py tests/test_patterns.py -q
```

---

## 9. 故障排查

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| `./start.sh` 报端口占用 | 8000/5173 已被占用 | 停掉进程，或 `BACKEND_PORT=8010 FRONTEND_PORT=5180 ./start.sh` |
| `未找到 uv` / `未找到 npm` | 环境未装 | 安装 uv / Node 20.19+ |
| `等待后端就绪超时` | 依赖未同步、端口冲突、启动报错 | 单独跑 uvicorn 看日志 |
| 页面图表 502 | Binance 网络不可达 | 检查网络/代理；`curl https://api.binance.com/api/v3/ping` |
| 图表空白但无报错 | 缓存为空且拉取失败 | `cpr data fetch`，看 `.data/klines` |
| 历史起点被后移 | 交易所历史空洞 | 正常行为；原始 parquet 仍保留真实数据 |
| 回测 409 | holdout 未确认/已消费/预算耗尽 | 改 `segment=full` 观察，或换 spec/族 |
| 回测 404 | 策略 id 错/本地无该语料 | `/api/strategies` 查 id；先拉数据 |
| 交易台“运行时离线” | `cpr trader run` 未启动/心跳超 30s | 启动运行时，看 `/api/trading/health` |
| 命令一直 pending | 运行时未 tick/报错 | 看运行时日志与 `commands.result` |
| 运行 error | HTF 策略/未知参数/行情不足 | 看 `runs.last_error`；P0 不支持 HTF |
| 前端类型错误 | 后端 DTO 变了 | 同步 `web/src/types.ts` |
| pyright 报 pandas 列类型 | 列访问推断失败 | 用项目既有 helper 或显式 cast |
| 测试触网/慢 | 未用注入/临时目录 | 按 `tests/` 既有模式改造 |

### 9.1 日志

- `start.sh` 前缀区分服务。
- 交易运行时 `logging` 输出到 stderr。
- API 异常由 FastAPI 返回 `detail`；前端 `readError()` 直接展示。
- 审计/研究脚本把结果写文件，不依赖日志。

### 9.2 端口与进程

```bash
# 查看端口
lsof -i :8000
lsof -i :5173

# 查看交易库
sqlite3 .data/trading/trading.db '.tables'
sqlite3 .data/trading/trading.db 'select id,status,last_error from strategy_runs;'
```

---

## 10. 安全与边界

- 没有鉴权：默认只监听 `127.0.0.1`；不要直接暴露到公网。
- 没有 API Key：只访问 Binance 公共行情。
- 交易是本地 paper：不接实盘，不保存凭证（`credential_ref` 仅为未来预留）。
- `.env` 在 `.gitignore`；项目当前不读取 `.env`。
- 证据/台账是 append-only；不要手工编辑 `trials.jsonl` 或 manifest。
- Docker 模式下 nginx 反代 `/api`，没有额外鉴权；生产需自行加网关。

---

## 11. 目录速查

| 想找 | 去哪 |
| --- | --- |
| 架构/领域模型 | `.memory/01`、`.memory/02` |
| 编码规范 | `AGENTS.md`、`.memory/03` |
| 评估方法 | `.memory/04`、`wiki/06` |
| 用户手册 | `README.md` |
| CLI 手册 | `CLI/README.md`、`wiki/09` |
| 研究产物 | `evidence/` |
| 诊断产物 | `.data/trade-review/` |
| 交易账本 | `.data/trading/trading.db` |
| 前端入口 | `web/index.html`、`web/src/main.ts` |
| 后端入口 | `chart_pattern_recognition/server/app.py` |

下一章：[参考索引](13-reference.md)
