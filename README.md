# chart-pattern-recognition

基于 AlphaTrend 趋势段的 zigzag 指标库，附带 Binance 行情图表页面。

## 功能

- **AlphaTrend**：ATR 通道 + MFI 方向的棘轮趋势线，输出 `alpha_value / trend / is_breakout` 与交易信号。
- **Zigzag**：把 `trend` 的连续同号区间视为趋势段，空头段取最低 `low`、多头段取最高 `high`，
  按段序连成高低交替的折线；末段折点标记为未确认，避免误用会重绘的信号。
- **形态识别**：在折点窗口上识别头肩顶/底、双顶/底、对称三角形、上升/下降楔形；
  结构完成且收盘突破触发线为已确认，否则标记为形成中。
- **API**：FastAPI 从 Binance 公共接口（现货 / U 本位合约）拉取 K 线，服务端计算指标、折点与形态后返回 JSON；
  `/api/analysis` 额外返回 as-of 快照与 P1 最小指导。
- **页面**：Vite + TypeScript + lightweight-charts v5，展示 K 线、AlphaTrend、zigzag 与折点标记；
  右侧「决策 / 形态」两个标签：决策面展示 `NO_TRADE` 理由、关键位与情景，形态列表支持搜索与跳转。
- **研究页**：`/research.html` 只读展示假设看板、证据详情、试验台账与 FDR 预算，不参与交易决策。

## 环境

- Python 3.13 + [uv](https://docs.astral.sh/uv/)
- Node.js 20.19+ 或 22.12+（Vite 8 要求）

## 启动

终端一，启动后端：

```bash
uv sync
uv run uvicorn chart_pattern_recognition.server.app:app --reload --port 8000
```

终端二，启动前端：

```bash
cd web
npm install
npm run dev
```

打开 <http://127.0.0.1:5173>。页面通过 Vite 代理访问 `/api`，无需配置 CORS。

右侧默认「决策」标签：展示当前结构、regime、关键位、不交易理由与上下行情景；「形态」标签
列出当前行情识别到的形态，可按中文名称或类型搜索，点击条目会跳转到形态区间，并用蓝色
背景、颈线/轨道与关键点 marker 标出结构。标记为「形成中」的条目可能随新 K 线变化。

生产构建与本地预览（preview 同样代理 `/api`）：

```bash
cd web
npm run build
npm run preview
```

## API

```http
GET /api/chart?symbol=BTCUSDT&interval=1h&limit=500
```

| 参数 | 约束 | 默认 |
| --- | --- | --- |
| `symbol` | 5-20 位字母数字，自动转大写 | `BTCUSDT` |
| `interval` | `1m/3m/5m/15m/30m/1h/2h/4h/6h/8h/12h/1d/3d/1w` | `1h` |
| `limit` | 50-1000 | `500` |
| `market` | `spot` / `futures` | 自动：先现货，不存在再切合约 |

> `market` 缺省时先请求现货；交易对只在合约市场挂牌（如 `ZHIPUUSDT`）时自动回退到合约。
> 显式指定 `market` 则不做回退，该市场没有此交易对时返回 502。响应里的 `market`
> 是本次实际命中的市场。

> 行情走三层：内存缓存（10 秒 TTL）→ 磁盘缓存（`.data/klines/{market}/`，只存已收盘 K 线）
> → Binance 缺口补拉。磁盘按相邻 K 线间距判断覆盖，中间缺失同样补齐；磁盘已覆盖时
> 每次请求只拉 2 根尾部（最后一根已收盘 + 当前未收盘）。并发的同 key 请求共用一次上游调用；
> 拉取失败不写缓存，下次请求立即重试。服务启动后每 4 秒 ping 一次活跃市场，保持连接池
> 的 TCP/TLS 连接不被 Binance 的 5 秒空闲回收；持续 5 分钟无请求则自动停止 ping。

响应：

```json
{
  "symbol": "BTCUSDT",
  "interval": "1h",
  "market": "spot",
  "bars": [{ "time": 1791756000, "open": 83529.48, "high": 83697.58, "low": 83456.0, "close": 83652.01, "volume": 176.5 }],
  "alpha_trend": [{ "time": 1791784800, "value": 83334.56 }],
  "pivots": [{ "time": 1791792000, "value": 83991.52, "kind": "high", "confirmed": true }],
  "patterns": [
    {
      "id": "double_top-1791792000-1791820800",
      "kind": "double_top",
      "name": "双顶",
      "direction": "bearish",
      "status": "confirmed",
      "forming_reason": null,
      "score": 0.87,
      "start_time": 1791792000,
      "end_time": 1791820800,
      "confirmed_at_time": 1791828000,
      "points": [
        { "time": 1791792000, "value": 83991.52, "role": "first_peak", "kind": "high" },
        { "time": 1791806400, "value": 83120.0, "role": "neckline", "kind": "low" },
        { "time": 1791820800, "value": 83950.0, "role": "second_peak", "kind": "high" }
      ],
      "lines": [
        { "role": "neckline", "start_time": 1791792000, "start_value": 83120.0, "end_time": 1791828000, "end_value": 83120.0 }
      ]
    }
  ],
  "signals": [
    {
      "id": "S1_TREND_PULLBACK",
      "source": "setup",
      "direction": 1,
      "time": 1792173600,
      "price": 2406.58,
      "label": "趋势回撤",
      "basis": "barrier",
      "entry": 2406.58,
      "stop": 2362.42,
      "target": 2494.9
    },
    {
      "id": "H3_ZONE_ENTRY",
      "source": "hypothesis",
      "direction": 1,
      "time": 1791902400,
      "price": 2323.4,
      "label": "区间入场",
      "basis": "rule",
      "entry": 2323.4,
      "stop": 2296.1,
      "target": 2441.7
    }
  ]
}
```

- `time` 一律为 UTC 秒，页面按 UTC+0 展示。
- `alpha_trend` 已剔除 warmup 的 NaN。
- `pivots` 按时间升序，`kind` 交替；最后一个折点的 `confirmed` 为 `false` 时表示该段尚未闭合。
- `patterns` 为空数组表示当前区间未识别到形态；`status` 为 `forming` 时
  `forming_reason` 说明是末折点未确认还是等待突破。
- 服务端以倒数第二根 K 线作为已收盘边界，突破只认收盘价。
- `signals` 是图上标注用的触发点：`setup` 来自 S1/S2/S3，`hypothesis` 目前只有 H3。
  两者都带 `entry/stop/target`，但来源不同：`basis="rule"` 是预注册规则自带的价位，
  `basis="barrier"` 是 setup 没有价位时套用的 P2 评估屏障（1 ATR 止损 / 2 ATR 止盈）。
  它们**不是交易建议**，H3 仍是 `paper_only`。
- 1h 图会额外拉一次 4h 计算 H3 所需的 EMA200 上下文；其他周期只有 setup 信号。
- 决策面「信号」按时间倒序，每张卡片给出开仓/止损/目标三档价位与百分比、盈亏比；
  点选后图表定位到该根 K 线，并从该根向右画出仓位区间（红=风险、绿=收益、
  蓝虚线=开仓），区间右边界是止损与目标先到的那根 K 线。图上不写文字，
  文字全部在卡片里。

上游失败返回 502，参数非法返回 422。

### `GET /api/analysis`

参数与 `/api/chart` 相同；返回 as-of 快照与 P1 指导：

```json
{
  "symbol": "BTCUSDT",
  "interval": "1h",
  "market": "spot",
  "snapshot": {
    "version": "snapshot-v1",
    "symbol": "BTCUSDT",
    "interval": "1h",
    "as_of_index": 498,
    "as_of_time": 1793170800,
    "last_price": 81082.0,
    "alpha_value": 80612.7,
    "regime": { "vol": "low", "trend": "above", "atr_pct": 0.0032, "ema_distance_atr": 0.03 },
    "structure": {
      "state": "range",
      "pivots": [],
      "last_confirmed": null,
      "forming": null,
      "last_high_label": null,
      "last_low_label": null
    },
    "levels": [{ "price": 80612.7, "kind": "support", "source": "alpha", "index": 498, "time": 1793170800, "distance_atr": -1.2 }],
    "patterns": [],
    "quality": { "bars": 499, "first_time": 1696118400, "last_time": 1793170800, "warmup_ok": true, "atr_ready": true, "ema_ready": true }
  },
  "guidance": {
    "action": "no_trade",
    "reasons": [{ "code": "no_validated_setup", "message": "P1 尚未注册通过证据闸门的 setup；默认不交易。" }],
    "scenarios": [{ "direction": "up", "trigger_price": 82000.0, "invalidation_price": 80612.7, "label": "收盘站上 82000.00 后结构转强" }],
    "watch_levels": [80612.7],
    "snapshot_hash": "…",
    "snapshot_version": "snapshot-v1",
    "disclaimer": "P1 只提供事实与观察位，不构成交易建议。"
  }
}
```

- P1 的 `action` 恒为 `no_trade`；不返回 entry / stop / target / size。
- `snapshot` 只含已确认折点与已确认形态，避免未确认值被未来 K 线改写。
- 该端点只读，不写决策日志；`/api/chart` 继续只负责绘图数据。

## 结构出场评估

`exits.py` 把已确认形态翻译成结构止损、分层止盈与跟踪退出；评估脚本读取 `.data/*.parquet`
缓存，不触网：

```bash
uv run python -m chart_pattern_recognition.evaluation.pattern_report
```

报告按 `形态 × 出场模式` 输出样本数、胜率、均值/中位数 R、TP1/TP2 命中率、MFE 捕获率与
95% CI，并给出全样本、前 70% train、后 30% holdout 三组结果。当前只评估双顶/双底。

入场 × 出场矩阵：

```bash
uv run python -m chart_pattern_recognition.evaluation.entry_exit_report
```

比较 `breakout / retest_neckline / retest_continuation / alpha_retest / alpha_resumption`
五种入场与 `fixed_1r / fixed_2r / structure_ladder` 三种出场，报告 fill rate、样本数、
均值/中位数 R、TP 命中率与 train/holdout。矩阵口径与首轮结果见
`.memory/04-evaluation.md` 第十四节。

regime 分层 walk-forward：

```bash
uv run python -m chart_pattern_recognition.evaluation.walk_forward_report
```

按训练窗内 `vol × trend` regime 选择入场×出场，再在紧随其后的完整测试窗评估；
报告选择记录、各 regime 的 selected vs 固定 breakout×structure 基线，以及整体 CI。

> 结构出场目前是评估能力，尚未接入 `/api/chart` 与页面；先验证出场口径，再决定是否展示。

## P0/P1：as-of 快照与最小决策面

`analysis/snapshot.py` 把行情、折点、ATR/EMA 与形态折叠成只含事实的 `MarketSnapshot`；
`analysis/guidance.py` 将它翻译成 P1 指导（恒 `no_trade` + 理由 + 情景）；
`analysis/replay.py` 用未来污染审计快照；`analysis/decision_log.py` 记录
`no_trade / watch / trade` 与快照哈希。快照只收已确认折点与已确认形态，未确认值可能被
未来 K 线改写，不作为事实；P1 不生成入场、不计算收益，也不输出仓位/止损/目标。

P1 已接入 `/api/analysis` 与页面「决策」标签；指导动作恒为 `no_trade`，直到 P2 的
setup 注册与证据闸门通过。

```python
from chart_pattern_recognition.analysis.snapshot import snapshot_from_frame
from chart_pattern_recognition.analysis.replay import assert_asof_invariance

snapshot = snapshot_from_frame(df, "BTCUSDT", "1h", as_of_index=len(df) - 2)
assert_asof_invariance(df, "BTCUSDT", "1h", indices=[100, 200, 300])
```

`as_of_index` 是最后一根已收盘 K 线；回放时传历史下标。审计会用全历史输入计算指标，
再把 `as_of_index` 之后的 K 线替换成极端值，要求快照逐字段不变。

## 研究台账与生成器

所有假设（setup、H3、生成的 spec）共用同一条证据行 `EvidenceRecord` 与同一套 Tier
（`A / B / C / REJECTED / INSUFFICIENT / REGISTERED`）。证据写 `evidence/*.json`，
每次尝试同时写 `evidence/trials.jsonl`：

| 事实 | 口径 |
| --- | --- |
| M（多重检验次数） | distinct `spec_hash`，不是台账行数；同一 spec 重跑不增加 |
| 每族预算 | 默认 50；用尽后拒绝新的 spec，必须换族或扩大语料 |
| 近邻 | 数值参数相对距离 < 5% 视为同一尝试的变体，只提示，不改 M |
| 无基线 | `baseline_n / lift / p_adj` 为 `null`，不写 0 |

```bash
uv run python -m chart_pattern_recognition.evaluation.setup_report        # 证据 + 样本
uv run python -m chart_pattern_recognition.evaluation.zone_entry_report   # 证据 + 样本
uv run python -m chart_pattern_recognition.evaluation.generated_report --batch 6
# 重建样本等产物：允许重跑台账里已记录的 spec（幂等，不增加 M）
uv run python -m chart_pattern_recognition.evaluation.generated_report --batch 12 --include-tried
```

生成器只做**参数级枚举**：从 `zone-entry` 的参数网格生成 spec，先过三道先验闸门
（参数自洽、成本可达 ≤ 0.35R、台账去重/近邻/预算），再只在前 70% discovery 窗口跑。
生成批次的 Tier 上限是 `C`，理由固定写“未进入 holdout”，因此永远不会产生 live 卡；
要成为证据，必须作为新 spec 走一次完整流程（含 holdout）。

研究页 `http://127.0.0.1:5173/research.html` 读取上述文件，展示假设看板（按状态排序）、
CI 与 train/holdout、分品种表现，以及台账流与 `p<0.05` 所需的 |z| 门槛。
点击任意假设，右侧展开它的**说明书**：入场条件、出场规则（止损/目标/时间）、失效条件、
生效参数与规则来源；生成候选显示同一套模板，并标注参数与 discovery 身份。

说明书底部「查看逐笔样本」进入样本视图：

- 左侧按诊断视图筛选（全部 / 亏损 / 方向对但亏 / 差一点止盈 / 运气盈利），默认时间倒序；
- 右侧画该样本前后 150 / 60 根 K 线（窗口自动延长到覆盖出场），叠加 AlphaTrend、
  Zigzag 折线（黄色）与已确认/未确认折点、入场/止损/目标虚线、持仓区间底色，
  出场之后加暗罩；
- 「只看入场前」截断入场后的 K 线，↑/↓（或 J/K）切换相邻样本。

样本写 `evidence/samples/{hypothesis}.jsonl`，一行一笔；它只用于观察结构，
不参与 Tier 判定，也不影响 M。当前规模：S1 1680、S2 514、S3 11、H3 105，
生成候选 12 个 spec；台账 M=16。

## P2：Setup 证据（离线）

`analysis/setups.py` 注册三个 pivot-anchored 假设：

| ID | 假设 | 方向 |
| --- | --- | --- |
| `S1_TREND_PULLBACK` | 趋势中的已确认回撤折点，顺趋势入场 | `-pivot.kind` |
| `S2_RANGE_REVERSAL` | 区间边界附近的已确认折点，向区间内入场 | `-pivot.kind` |
| `S3_RANGE_BREAKOUT` | 区间边界被收盘突破，顺突破入场 | 突破方向 |

样本与证据报告只读 `.data/*.parquet`（只收 1h / 4h，15m 不计入），不触网：

```bash
uv run python -m chart_pattern_recognition.evaluation.setup_report
```

报告按 setup 输出 `n / baseline n / mean R / lift / p_adj / train / holdout / Tier`，
并写 `evidence/setup_evidence.json`、追加台账；`REJECTED` 进入 kill list。基线是
**同方向、同折点类型**的全部已判定 episode，不含 setup 过滤。

最新结果（2026-10-30，8 品种 1h + 8 品种 4h，16 个缓存文件）：

| setup | n | baseline | mean R | lift | p_adj | train / holdout | Tier |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S1_TREND_PULLBACK | 1680 | 6149 | -0.122 | +0.004 | 0.922 | -0.094 / -0.187 | `REJECTED` |
| S2_RANGE_REVERSAL | 514 | 6149 | -0.093 | +0.032 | 0.922 | -0.111 / -0.053 | `REJECTED` |
| S3_RANGE_BREAKOUT | 11 | 3053 | +0.523 | +0.649 | — | +1.031 / -0.364 | `INSUFFICIENT` |

`S1` / `S2` 均值为负、`p_adj` 不显著；`S3` 仅 11 条样本，`baseline` 不可识别，
不参与 FDR。**没有 Tier A/B，P3-live 不启动；P3-paper 仍可用于验证流程。**

`analysis/range.py` 把 `state=range` 细化为 `RangeContext`（shape / location /
width / touches），snapshot 与 setups 共用同一 `RangeSpec`。在此之上做描述性分层：

```bash
uv run python -m chart_pattern_recognition.evaluation.range_ablation
```

按 `setup × shape × location` 输出 cell，写 `evidence/range_ablation.json`
（`exploratory=true`、`tier_gate=false`），不改 Tier、kill list 或 live gate。
cell 基线只取**同 cell 的独立 episode**，排除 setup 自身，否则 `lift` 会被构造成 0。

首轮结果（2026-10-28）：

| setup | shape | location | n | base | mean R | lift | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S2 | mixed | inside | 413 | 1368 | -0.064 | +0.118 | `NO_EVIDENCE`（CI 跨 0） |
| S2 | expanding | inside | 26 | 6 | -0.091 | +0.042 | `INSUFFICIENT` |
| S3 | contracting | breakout_up | 1 | 0 | +1.893 | — | `INSUFFICIENT` |
| S3 | mixed | breakout_down | 4 | 0 | +0.414 | — | `INSUFFICIENT` |
| S3 | mixed | breakout_up | 6 | 0 | +0.368 | — | `INSUFFICIENT` |

S3 的 `breakout` 位置就是触发条件本身，任何同 cell 的基线都必然也是 S3 样本，
因此 `baseline_n=0`、`lift` 记为 `null`（不可识别），不能读成“无差异”。
S2 的分层没有显示正向差异；即使全部无证据也算完成，不得调参救结果。

## P3-paper / P4：案例与监控

ETH 2026-10-27 的样本注册为 `H1_MTF_REVERSAL`，状态 `INSUFFICIENT`，只作为
case_study fixture；它可以生成 paper 卡并跑 P4 monitor，但不能生成 live 卡。

```bash
uv run python -m chart_pattern_recognition.paper_demo
```

输出交易卡（entry 2310 / stop 2278 / target 2775）、paper 标记、当前 outcome、
MFE/MAE 与浮盈 R。P4 只读 `entry_time` 之后的 K 线；同一根双触发按 stop。

live 路径由 `evidence_tier ∈ {A, B}` 硬门禁；P2 当前没有 A/B，因此 `/api/analysis`
仍只输出 `no_trade`。

## H3_ZONE_ENTRY：趋势回调的区间入场（预注册）

`zone-entry-v1` 在 `analysis/zone_entry.py` 里写死，规则与状态判定见
`.memory/04-evaluation.md` 第二十节：

- 4h `close > EMA200` 且 EMA200 上行（只用已收盘 4h）；
- 1h 结构 `HH+HL`，腿长 2–12 ATR，回撤深度 38.2%–61.8%，未跌破腿低；
- 命中的第一根 1h 收盘入场，止损 `entry - 1.5 ATR`，目标 `leg_high + 1×腿长`。

```bash
uv run python -m chart_pattern_recognition.evaluation.zone_entry_report
```

写 `evidence/zone_entry.json`。首轮（8 品种 1h+4h，2023-10 ~ 2026-10）：

| n | 胜率 | 均值净 R | 95% CI | train / holdout | 品种为正 | 状态 |
| --- | --- | --- | --- | --- | --- | --- |
| 105 | 30.5% | +0.141 | [-0.223, +0.528] | -0.003 / +0.471 | 3/8 | `INSUFFICIENT` |

均值被 ADA / BNB / XRP 三个品种拉起，SOL、DOGE 为 0 胜率；CI 跨 0、广度不足，
因此**不通过**，H3 仍是 `paper_only`。这比探测阶段的 +0.18R 更差——预注册把
“看起来能赚”的版本拉回了它应有的样子。

## 验证

```bash
uv run pytest
uv run pyright
uv run ruff check .

cd web
npm run typecheck
npm run build
```

## 目录

```
chart_pattern_recognition/
  alpha_trend_indicator.py   # AlphaTrend 指标与交易信号
  zigzag.py                  # 趋势段 -> zigzag 折点
  atr.py                     # ATR 叶子工具
  patterns.py                # 头肩/双顶/三角/楔形识别
  entries.py                 # 突破/回抽/延续/AlphaTrend 入场变体
  exits.py                   # 结构止损 / 分层止盈 / 跟踪退出
  analysis/                  # 快照 / setup / 假设 / paper 卡 / 监控 / 回放 / 日志
  evaluation/                # Episode / 证据行 / 台账 / 生成器 / 各报告 CLI
  paper_demo.py              # H1 ETH case: P3-paper + P4 monitor CLI
  server/                    # FastAPI + Binance 客户端 + 研究面只读 API
tests/                       # zigzag、形态、入场、出场、setup 与 API 测试（不触网）
web/                         # Vite + TypeScript：图表页与 research.html
evidence/                    # 统一证据 JSON + trials.jsonl 台账
.memory/                     # 架构、领域模型、编码设计
```
