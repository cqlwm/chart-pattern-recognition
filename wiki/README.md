# Code Wiki · chart-pattern-recognition

> 以 OHLCV K 线为输入的技术分析、结构化研究、策略回测与模拟交易一体化终端。
> 后端 Python 3.13（FastAPI + pandas/numpy），前端 TypeScript（Vite + lightweight-charts v5）。

本 Wiki 面向需要**理解、维护或扩展**该仓库的工程师，内容由源码与项目现有架构文档交叉核对后编写。
所有代码引用均指向仓库内真实文件，可点击跳转。

---

## 文档地图

| 序号 | 文档 | 回答什么问题 |
| --- | --- | --- |
| 00 | **README（本页）** | 项目是什么、如何快速上手、文档怎么读 |
| 01 | [项目总览](01-project-overview.md) | 能力地图、仓库结构、技术栈、术语表、产物目录 |
| 02 | [整体架构](02-architecture.md) | 分层（L0–L6）、依赖方向、进程/部署拓扑、数据流、因果原则 |
| 03 | [领域模型](03-domain-model.md) | 关键数据结构、字段口径、状态机与不变式 |
| 04 | [分析引擎](04-analysis-engine.md) | AlphaTrend、Zigzag、形态、快照、Setup、SMC 结构事实、入场/出场 |
| 05 | [策略与回测](05-strategy-backtest.md) | SignalFrame 契约、撮合引擎、33 个内置策略、回测编排与统计 |
| 06 | [研究与评估](06-research-evaluation.md) | Episode、证据行、试验台账、Holdout 门禁、Tier、FDR、审计指纹 |
| 07 | [HTTP 服务与 API](07-server-api.md) | 全部端点、行情三层缓存、DTO、错误码映射 |
| 08 | [交易运行时](08-trading-runtime.md) | 模拟盘账本、PaperBroker、closed-bar 运行时、命令控制面 |
| 09 | [回放、复盘与 CLI](09-replay-review-cli.md) | 逐根回放、复盘台、`cpr` 命令参考 |
| 10 | [前端终端](10-web-frontend.md) | 多图工作区、图表层、绘图、指标实例、策略/交易/回放面板 |
| 11 | [测试与质量](11-testing-quality.md) | TDD 流程、测试清单、Pyright strict、Ruff、前端测试 |
| 12 | [运行手册](12-operations-runbook.md) | 环境准备、三种启动方式、环境变量、目录、故障排查 |
| 13 | [参考索引](13-reference.md) | 模块总表、依赖图、API 速查、产物与术语索引 |

> `.memory/` 是项目的“设计档案”（架构、领域模型、编码设计、预注册研究），本 Wiki 是“代码地图”。
> 两者职责不同：Wiki 解释**代码现在怎么组织、怎么运行**；`.memory` 解释**为什么这样设计、研究结论是什么**。

---

## 一分钟认识项目

```text
Binance REST
   │  server/binance.py（现货 /api/v3/klines，U 本位 /fapi/v1/klines）
   ▼
server/quotes.py ── 内存 TTL(10s) → 磁盘 parquet → 缺口补拉
   ▼
AlphaTrend（alpha_value / trend / is_breakout）
   ▼
Zigzag 折点（严格交替，含 confirmed / confirm_index）
   ├── patterns.py           经典形态（头肩/双顶底/三角/楔形）
   ├── analysis/*            结构事实（SMC/MSF/FVG/趋势线/流动性…）
   ├── analysis/snapshot.py  as-of 市场快照 → guidance（恒 no_trade）
   ├── strategy/*            33 个策略 → 统一撮合引擎 → 回测统计
   │      └── evaluation/*   证据 / 台账 / Holdout / Tier / 审计
   └── trading/*             paper 账本 + closed-bar 运行时
   ▼
FastAPI（30 个 HTTP 端点） ──► web/ 图表终端
```

关键事实：

| 项目 | 值 |
| --- | --- |
| Python 包 | `chart_pattern_recognition`（生产代码约 77.9k 行） |
| 测试 | `tests/` 175 个文件、约 2,074 个测试函数（全部离线） |
| 前端 | `web/src` 约 26.6k 行 TypeScript（Vite 8 + lightweight-charts 5） |
| 后端入口 | `chart_pattern_recognition.server.app:app`（uvicorn） |
| CLI 入口 | `cpr` → `chart_pattern_recognition.cli.app:main` |
| 交易入口 | `cpr trader run`（账本唯一写者） |
| 默认端口 | 后端 8000、前端 5173（可用 `BACKEND_PORT` / `FRONTEND_PORT` 覆盖） |
| 时区 | 全项目 UTC+0，展示层可按 `--tz` 转换 |
| 数据目录 | `.data/klines/`、`.data/trading/`、`.data/trade-review/`、`.data/review/` |
| 研究产物 | `evidence/*.json`、`evidence/samples/*.jsonl`、`evidence/trials.jsonl` |

---

## 5 分钟快速启动

```bash
# 依赖：Python 3.13 + uv；Node.js 20.19+ 或 22.12+
uv sync

# 一键启动三个进程：后端(8000) + 交易运行时 + 前端(5173)
./start.sh

# 打开 http://127.0.0.1:5173
```

只想看后端与 CLI：

```bash
uv run uvicorn chart_pattern_recognition.server.app:app --reload --port 8000
./CLI/cpr data status --symbol ETHUSDT
./CLI/cpr analyze ETHUSDT 5m --last 500
```

完整运行方式见 [运行手册](12-operations-runbook.md)。

---

## 推荐阅读路径

| 你的目标 | 建议顺序 |
| --- | --- |
| 第一次接手项目 | 01 → 02 → 03 → 12 |
| 改指标 / 形态识别 | 03 → 04（尤其 Snapshot 与因果口径）→ 11 |
| 新增策略 | 03 → 05（契约与引擎顺序）→ 06（Holdout/台账）→ 11 |
| 改 API / 前端 | 07 → 10 → 03（DTO 与领域对象对应）→ 11 |
| 排查模拟盘 | 08 → 07（trading 端点）→ 12（数据与端口） |
| 做研究 / 复现证据 | 06 → 04 → 13（产物索引） |
| 只关心怎么跑 | 12 |

---

## 文档约定

- **时间**：所有时间戳为 UTC 秒（`int`），ISO 字符串仅在展示/DTO 出现。
- **下标**：`index` 是 0-based 的行位置；`confirm_index` 是该事实“可知”的 K 线位置。
  任何 as-of 判断使用 `confirm_index`，不是极值所在的 `index`。
- **价格**：折点价格取极值根的 `high` / `low`，不取 `close`。
- **成本**：单边 `fee + slippage`，往返 `2 × (fee + slippage)`；默认 `fee=5bp`、`slippage=2bp`。
- **代码引用格式**：`[文件名](file:///绝对路径#Lx-Ly)`；在 GitHub 上可使用相对链接 `../chart_pattern_recognition/...`。
- **“证据”与“诊断”**：写 `evidence/` 与台账的才算证据；只写 `.data/trade-review/` 的是诊断，不改变 Tier。

---

## 当前验证基线

```bash
uv run pytest          # 单元/集成测试（不触网）
uv run pyright         # strict，0 error / 0 warning
uv run ruff check .    # All checks passed!

cd web
npm run typecheck      # tsc --noEmit
npm run test           # 24 个 node 测试文件
npm run build          # tsc + vite build
```

本 Wiki 不替代上述命令；任何代码变更后必须以命令结果为准。

---

编写基线：commit `6501df1`（2026-12-15）。代码规模与文件数量会随演进变化；
若 Wiki 与源码冲突，以源码、`tests/` 与 `.memory/` 的设计文档为准。
