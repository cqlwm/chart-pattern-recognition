# 01 · 项目总览

## 1. 项目定位

`chart-pattern-recognition` 是一个**单仓库、离线优先、可复现研究**的加密货币技术分析系统。
它不只画图，而是把“看图”拆成一条可验证的流水线：

1. **事实层**：从 Binance 拉 K 线，计算 AlphaTrend、ATR/EMA/MFI，抽取 Zigzag 折点。
2. **结构层**：识别经典形态，构建 SMC / MSF / FVG / 趋势线 / 流动性等结构事实。
3. **决策层**：把事实折叠成 as-of 快照，生成只描述、不推荐的指导（恒 `no_trade`）。
4. **研究层**：把假设写成 spec，跑 Episode/屏障，产出证据行、试验台账与 Tier。
5. **执行层**：把通过注册的策略接到统一撮合引擎，做回测与 paper 模拟盘。
6. **交互层**：FastAPI 提供数据/回测/回放/复盘/交易 API；Vite 前端提供图表终端。

项目明确区分三类对象：

| 类别 | 例子 | 是否落盘 | 是否影响 Tier |
| --- | --- | --- | --- |
| 派生事实 | `ZigzagPivot`、`PatternMatch`、`MarketSnapshot` | 否（按需重算） | 否 |
| 研究证据 | `EvidenceRecord`、`TrialRecord`、`manifest` | 是（`evidence/`） | 是 |
| 交易事实 | 账户、运行、订单、成交、持仓、权益 | 是（SQLite） | 否 |

---

## 2. 能力地图

| 能力 | 入口 | 说明 |
| --- | --- | --- |
| K 线图表 | `GET /api/chart` + `web/src/chart.ts` | K 线、Zigzag、形态、SMC、趋势速度；AlphaTrend 实例由 studies 提供 |
| 趋势 K 线 | `GET /api/trend-bars` + `web/src/trendChart.ts` | 每个 AlphaTrend 方向段压缩为一根 OHLCV，横轴为段序号 |
| 指标实例 | `POST /api/studies` | 同一窗口批量计算 AlphaTrend / Zigzag / 趋势通道 / 结构健康度 |
| as-of 决策面 | `GET /api/analysis` | `MarketSnapshot` + `Guidance`（恒 `no_trade` + 理由 + 情景） |
| 策略回测 | `GET /api/strategies`、`POST /api/backtest` | 33 个内置策略，统一撮合、双口径统计、Holdout 台账 |
| 逐根回放 | `/api/replay/*` | 市场视图 + 持仓视图，手动/策略两种模式 |
| 研究看板 | `/api/research/*` | 策略 Tier、Holdout 预算、试验历史（只读） |
| 恢复复盘 | `/api/review/*` | 外部交易员仓位 → 逐笔 MAE/MFE、入场效率、人工标注 |
| 审计 | `/api/audit/*` | 冻结代码/数据/产物指纹，hash-only 校验，人工审计记录 |
| 模拟交易 | `/api/trading/*` + `cpr trader run` | paper 账户、策略运行、命令控制面、单写者账本 |
| CLI | `cpr` | 缓存盘点、as-of 分析、终端 K 线、形态统计、交易运行时 |
| 研究脚本 | `python -m chart_pattern_recognition.evaluation.*` | 证据报告、诊断报告、前向 paper 台账 |

---

## 3. 仓库结构

```text
/workspace
├── chart_pattern_recognition/     # Python 包（生产代码约 77.9k 行）
│   ├── alpha_trend_indicator.py   # L1 AlphaTrend 指标
│   ├── zigzag.py                  # L3 趋势段 → 折点
│   ├── patterns.py                # L4a 经典形态识别
│   ├── entries.py / exits.py      # L4c 入场变体 / 出场计划与成交模拟
│   ├── indicators.py / atr.py / oscillators.py  # 指标算术叶子
│   ├── trend_bars.py              # 趋势 K 线聚合
│   ├── pipeline.py                # L1→L4.0 拼装
│   ├── instruments.py / intervals.py  # 行情身份 / 周期
│   ├── data_probe.py              # Binance 衍生品端点探测（只读）
│   ├── analysis/                  # L4.5 快照、Setup、SMC、假设、paper、决策日志
│   ├── evaluation/                # L4.0/L4.5c 统计、证据、台账、报告、审计
│   ├── strategy/                  # L4.7 策略注册表、撮合引擎、统计、内置策略
│   ├── trading/                   # L6 paper 账本、撮合、运行时、服务
│   ├── replay/                    # L4.10 逐根回放（市场视图 + 持仓视图）
│   ├── review/                    # L4.9 复盘台领域逻辑
│   ├── server/                    # L5 FastAPI、行情缓存、DTO、各路由
│   ├── cli/                       # L5.1 `cpr` 只读命令行
│   └── migrations/                # 一次性行情身份迁移
├── tests/                         # 175 个测试文件，约 2,074 个测试函数
├── web/                           # Vite + TypeScript 图表终端（约 26.6k 行）
│   ├── index.html                 # 单页骨架（顶栏、侧栏、抽屉）
│   └── src/                       # 95 个 TS 文件（含 24 个测试）
├── evidence/                      # 证据 JSON、逐笔样本、试验台账、审计产物
├── .memory/                       # 41 份设计/研究档案（架构、领域模型、预注册）
├── CLI/                           # `cpr` 启动壳与 CLI 文档
├── docker/                        # 容器入口与 nginx 配置
├── demos/                         # 独立 HTML 演示、plotext demo
├── start.sh                       # 本地三进程 / Docker 一键启动
├── Dockerfile                     # 多阶段：web-build → app / web
├── docker-compose.yml             # app + web 两个服务
├── pyproject.toml                 # 依赖、脚本、pytest 配置
├── pyrightconfig.json             # strict 类型检查范围
├── AGENTS.md                      # 工程规范（TDD、uv、Pyright、时区）
├── README.md                      # 用户手册（功能、API、研究工作流）
└── main.py                        # 占位入口（非系统入口）
```

---

## 4. 技术栈

### 4.1 后端

| 组件 | 版本/约束 | 用途 |
| --- | --- | --- |
| Python | `>=3.13` | 运行环境 |
| FastAPI | `>=0.162` | HTTP API |
| Uvicorn | `>=0.54` | ASGI 服务器 |
| httpx | `>=0.28.1` | Binance REST 客户端 |
| pandas | `>=3.1.0` | DataFrame 行情容器 |
| numpy | 随 pandas | 向量化计算 |
| pyarrow | `>=26.0` | parquet 缓存读写 |
| plotext | 可选 `charts` extra | 终端彩色蜡烛图 |

开发依赖（`dependency-groups.dev`）：`pytest`、`pyright`、`ruff`、`pandas-stubs`、
`ta-lib`（仅作指标一致性参照）。依赖统一由 `uv` 管理，索引默认阿里云镜像。

### 4.2 前端

| 组件 | 版本 | 用途 |
| --- | --- | --- |
| TypeScript | `^7.0.2` | 严格模式（`strict`、`noUncheckedIndexedAccess`） |
| Vite | `^8.3.5` | 开发服务器与生产构建 |
| lightweight-charts | `^5.2.1` | K 线与叠加层渲染 |

前端没有框架运行时，全部是手写 DOM/TS；测试使用 Node 直接执行 `.test.ts`（Node 原生 TS 支持）。

### 4.3 存储

| 存储 | 位置 | 写入者 |
| --- | --- | --- |
| K 线缓存 | `.data/klines/{market}/{symbol}_{interval}.parquet` | `server/klines_store.py`（只存已收盘） |
| 交易账本 | `.data/trading/trading.db`（SQLite WAL） | `TradingLedger`（交易运行时唯一写者） |
| 研究证据 | `evidence/*.json`、`evidence/samples/*.jsonl` | 离线评估脚本 |
| 试验台账 | `evidence/trials.jsonl` | `TrialLedger`（append-only） |
| 审计指纹 | `evidence/manifests/{case_id}.jsonl`、`evidence/audits.jsonl` | 审计 API |
| 复盘标注 | `.data/review/{dataset}/annotations.jsonl` | 复盘 API（append-only） |
| 诊断报告 | `.data/trade-review/` | 诊断脚本（不改变证据） |

---

## 5. 关键术语

| 术语 | 定义 | 代码位置 |
| --- | --- | --- |
| AlphaTrend | ATR 通道 + MFI 方向的棘轮趋势线，输出 `alpha_value/trend/is_breakout` | [alpha_trend_indicator.py](../chart_pattern_recognition/alpha_trend_indicator.py) |
| 折点（Pivot） | 趋势段的价格极值；严格高低交替 | [zigzag.py](../chart_pattern_recognition/zigzag.py) |
| `confirm_index` | 折点“可知”的 K 线：下一段的突破根 | [zigzag.py:47](../chart_pattern_recognition/zigzag.py#L47-L70) |
| as-of | 只用 `<= as_of_index` 的数据计算事实 | [analysis/snapshot.py](../chart_pattern_recognition/analysis/snapshot.py) |
| Setup | 在折点上判定的可证伪交易假设（S1/S2/S3） | [analysis/setups.py](../chart_pattern_recognition/analysis/setups.py) |
| Episode | 一个已确认结构段折叠成的一行假设性交易（三重屏障） | [evaluation/episodes.py](../chart_pattern_recognition/evaluation/episodes.py) |
| 证据行 | 所有假设家族统一的 `EvidenceRecord` | [evaluation/evidence.py](../chart_pattern_recognition/evaluation/evidence.py) |
| Tier | `REGISTERED / A / B / C / REJECTED / INSUFFICIENT` | [evidence_tier.py](../chart_pattern_recognition/evidence_tier.py) |
| 台账（Ledger） | append-only 的每次尝试记录；M = distinct `spec_hash` | [evaluation/ledger.py](../chart_pattern_recognition/evaluation/ledger.py) |
| Holdout | 后 30% 时间窗；只有显式确认才可运行且只能消费一次 | [strategy/service.py:155](../chart_pattern_recognition/strategy/service.py#L155-L282) |
| Manifest | 冻结代码/数据/产物的稳定指纹 | [evaluation/manifest.py](../chart_pattern_recognition/evaluation/manifest.py) |
| Paper | 1x 保证金的 bar 级模拟撮合 | [trading/paper.py](../chart_pattern_recognition/trading/paper.py) |
| 单写者 | 交易运行时是订单/成交/持仓/权益的唯一写者 | [trading/ledger.py:1](../chart_pattern_recognition/trading/ledger.py#L1-L5) |

---

## 6. 研究世界观（为什么代码这样分层）

项目的 `.memory/04-evaluation.md` 与各预注册文档定义了一套“先登记、再验证、不许回头调参”的流程。
代码结构直接映射这套流程：

```text
假设登记（spec / preregistration）
      │
      ▼
Discovery（前 70%）── 允许枚举、诊断、看结构
      │  生成批次 Tier 上限 = C
      ▼
Holdout（后 30%）── 每个 spec 只能消费一次；写 TrialRecord
      │  多重检验 M 由台账统计，BH-FDR 校正
      ▼
Tier A/B/C/REJECTED/INSUFFICIENT
      │  Tier A/B 才允许生成 live 交易卡
      ▼
冻结 manifest → 人工审计 → 过期检测
```

因此你会看到一些“看起来过度设计”的约束：

- 回测的 `full/train` 不写台账，只有 `holdout` 写；避免“看完成绩再改参数”污染证据。
- 证据层的 `baseline_*` / `lift` / `p_value` 允许为 `null`，**不允许填 0**（不可识别不是无差异）。
- 诊断脚本只写 `.data/trade-review/`，不写 `evidence/`，不改 Tier。
- 快照拒绝未确认折点/形态；`assert_asof_invariance` 用未来污染验证无前视。

这些约束在 [06 研究与评估](06-research-evaluation.md) 展开。

---

## 7. 产物清单

### 7.1 `evidence/`

| 文件 | 内容 |
| --- | --- |
| `setup_evidence.json` | S1/S2/S3 的聚合证据 |
| `zone_entry.json` | H3 `zone-entry-v1` 证据 |
| `liquidity_sweep.json` | SMC1 扫单证据 |
| `order_block.json` | SMC2 订单块证据 |
| `smc_lth.json` | LTH 尺度检验证据 |
| `divergence.json` | 背离证据 |
| `range_ablation.json` | Range 分层探索（`tier_gate=false`） |
| `generated_batch.json` | 生成器批次（Tier 上限 C） |
| `trials.jsonl` | 试验台账（append-only） |
| `samples/{HYPOTHESIS}.jsonl` | 逐笔样本 |
| `cases.json` | 审计案件注册 |
| `manifests/{case_id}.jsonl` | 冻结指纹历史 |
| `audits.jsonl` | 人工审计记录 |

### 7.2 `.data/`

| 路径 | 内容 |
| --- | --- |
| `klines/{spot,usdm}/{symbol}_{interval}.parquet` | 已收盘 K 线；月线文件名为 `1month` |
| `klines/**/{symbol}_{interval}.meta.json` | 头部缺口“已确认无数据”下界 |
| `trading/trading.db` | 交易账本 |
| `trade-review/*.md/.json` | 逐笔复盘、出场对照、诊断报告 |
| `review/{dataset}/annotations.jsonl` | 复盘人工标注 |
| `copy-trading/{dataset}/raw/*` | 复盘原始数据（只读） |
| `data_probe.json` | 衍生品端点探测结果（可选） |

### 7.3 `.memory/`

41 份文档，按编号组织：`01` 架构、`02` 领域模型、`03` 编码设计、`04` 评估方法、
`05` 研究日志，`06`–`41` 为各阶段的预注册/研究记录。新增功能前应先查这三份主文档：

- [.memory/01-system-architecture.md](../.memory/01-system-architecture.md)
- [.memory/02-domain-model.md](../.memory/02-domain-model.md)
- [.memory/03-coding-design.md](../.memory/03-coding-design.md)

---

## 8. 代码规模与成熟度信号

| 指标 | 数值 |
| --- | --- |
| 生产 Python | 约 77,899 行（`chart_pattern_recognition/`） |
| 测试 Python | 约 45,179 行（`tests/`） |
| 内置策略 | 33 个（含 S1/S2/S3、SMC1/SMC2、H3 等） |
| HTTP 端点 | 30 个（9 主路由 + 5 审计 + 4 复盘 + 12 交易） |
| 前端 TS | 约 26,579 行（含 24 个测试文件） |
| 配置/文档 | `pyproject.toml`、`pyrightconfig.json`、`AGENTS.md`、`README.md`、41 份 `.memory` |

成熟度信号：

- 所有层都有显式契约（dataclass / Protocol / Pydantic DTO），并配有测试。
- 因果口径（`confirm_index`、`settled_index`、as-of）在多处重复强调并有专门审计。
- 交易层有单写者、幂等命令、崩溃恢复、心跳与 kill switch。
- 研究层有预注册、台账预算、Holdout 门禁、FDR、冻结指纹与人工审计。
- 前端把纯逻辑（布局、绘图几何、指标实例、回放播放器）与 DOM 分离，便于 Node 测试。

下一章：[整体架构](02-architecture.md)
