# 05 · 策略与回测

`chart_pattern_recognition/strategy/` 是 L4.7 层：**策略只产出信号，撮合只有一份实现**。

```text
Strategy.signals(frame, params, htf) → SignalFrame
        │
        ▼
engine.run_backtest / BacktestStepper（唯一持仓状态机）
        │
        ▼
BacktestOutcome(trades, open_positions)
        │
        ├─ stats.summarize_trades → BacktestStats
        ├─ stats.equity_curve    → EquityPoint[]
        └─ service.run_query     → BacktestRun + 台账（仅 holdout）
```

---

## 1. 模块职责

| 模块 | 职责 |
| --- | --- |
| [contracts.py](../chart_pattern_recognition/strategy/contracts.py) | 纯值对象：参数、信号、屏障、限价、金字塔、成交、手动动作 |
| [engine.py](../chart_pattern_recognition/strategy/engine.py) | 唯一撮合/持仓状态机；`run_backtest` 与 `BacktestStepper` |
| [registry.py](../chart_pattern_recognition/strategy/registry.py) | `id → Strategy` 注册表、参数校验 |
| [service.py](../chart_pattern_recognition/strategy/service.py) | 回测编排、70/30 切分、Holdout 门禁、台账写入 |
| [data.py](../chart_pattern_recognition/strategy/data.py) | 离线语料读取（只读 parquet，不触网） |
| [stats.py](../chart_pattern_recognition/strategy/stats.py) | 分布摘要、权益曲线、回撤、Tier 判定 |
| [status.py](../chart_pattern_recognition/strategy/status.py) | 研究台状态：retired/failed/passed/draft/pending |
| [report.py](../chart_pattern_recognition/strategy/report.py) | 跨数据集跑策略、写统一证据 |
| [htf.py](../chart_pattern_recognition/strategy/htf.py) | 5m 锚点与 1m 回调窗口的因果对齐 |
| [levels.py](../chart_pattern_recognition/strategy/levels.py) | 可见折点序列、关键位目标选择 |
| [money_management.py](../chart_pattern_recognition/strategy/money_management.py) | 固定风险 vs 连胜加码、并发约束、walk-forward |
| [money_report.py](../chart_pattern_recognition/strategy/money_report.py) | 资金管理对比报告 |
| [errors.py](../chart_pattern_recognition/strategy/errors.py) | 策略异常词表 |
| `builtins/` | 33 个内置策略 |
| `*_report.py` | 冻结规则的诊断/预注册报告脚本 |

---

## 2. 撮合引擎

[engine.py:1](../chart_pattern_recognition/strategy/engine.py#L1-L39) 的模块 docstring 是权威口径。
逐根收盘处理，顺序固定：

### 2.1 每根顺序

1. **已持仓**：
   - 按上一根推进移动止损（结构下限与 R 追踪，只收紧）；
   - 先判止损；
   - 再判止盈（同根双触按止损）；
   - 到期根按收盘超时。
2. **剩余持仓**：收到本方向 `exit_*` 时按收盘平仓；
   `exit_requires_profit=True` 时只有毛浮盈才平仓。
3. **限价成交**：`LimitFills` 标记的根按限价开仓；成交根必须空仓，且 low/high 必须触及限价；
   成交根不判屏障。
4. **空仓/可加仓**：按 `entry_*` 在当根收盘开仓；入场根不判屏障；
   同方向仍在 `cooldown_bars` 内则忽略。

### 2.2 两种持仓模型

| 模型 | 行为 |
| --- | --- |
| `SINGLE` | 单仓翻转；反向入场同根先平旧仓再开新仓；同向重复忽略 |
| `INDEPENDENT` | 每笔独立持仓、独立屏障；`max_concurrent > 0` 时限制并发；屏障先于入场，当根释放的名额可被同根新入场使用 |

### 2.3 逐层加仓（PyramidPlan）

- 一轮内只持有一个方向；反向候选忽略。
- 首层 `first_notional`，后续 `add_notional`，最多 `max_layers` 层。
- `slot_mode=total`：累计开仓上限；`concurrent`：同时持有上限，层离场释放名额。
- `price_mode`：任意 / 更有利 / 更不利。
- 每层可按 `stop_pct` / `take_profit_pct` 设置固定止损/止盈；盘中触及只平该层。
- 组合净盈亏（已实现 + 在场，扣成本）≥ `target_net` 或 ≤ `-max_loss_net` 时全平。
- 全部层离场后重置，下一次候选重新按首层开仓。

### 2.4 帧末

| `FrameEnd` | 行为 |
| --- | --- |
| `DROP` | 只丢弃未实现统计，仍返回 `open_positions` 供图表展示 |
| `MARK_OPEN` | 按最后收盘结算，标记 `ExitKind.OPEN` |

### 2.5 记账口径

```text
百分比：gross = direction × (exit/entry − 1)
        net   = gross − 2 × (fee + slippage)

R 倍数：risk  = direction × (entry − stop)
        r_gross = gross × entry / risk
        r_net   = r_gross − cost × entry / risk
```

无止损时 `risk/r_*` 为 `None`，统计退回百分比。

### 2.6 BacktestStepper

[engine.py:158](../chart_pattern_recognition/strategy/engine.py#L158-L268)

```python
stepper = BacktestStepper(frame, signals, instrument, cost=CostModel(...))
result = stepper.step(manual=())
result = stepper.step_to(index)
positions = stepper.positions()
outcome = stepper.outcome()
```

- `step` 先校验手动动作，再推进一根，最后应用手动动作。
- `StepResult`：本根开/平仓、在场持仓（按收盘估值）、已实现/未实现/权益。
- 只能前进；回放手动开平仓按当根收盘成交，手动平仓记 `ExitKind.MANUAL`。
- `run_backtest` 就是把 stepper 跑到底；二者必须逐笔一致（由测试守门）。

---

## 3. 策略注册表

[registry.py:46](../chart_pattern_recognition/strategy/registry.py#L46-L82)

```python
_BUILTINS: tuple[Strategy, ...] = (...)
STRATEGIES: dict[str, Strategy] = {item.id: item for item in _BUILTINS}
```

- 新增策略：实现 `Strategy` 协议 → 加入 `_BUILTINS`，不改引擎、不改 API。
- `get_strategy(id)`：未知 id 抛 `UnknownStrategyError`。
- `resolve_params(strategy, raw)`：补齐默认值，拒绝未知/非有限/非整数/越界参数。
- `param_defaults` / `param_specs` 供 API 与前端渲染参数表单。

### 3.1 内置策略总表（33 个）

| id | 名称 | 核心规则 | HTF |
| --- | --- | --- | --- |
| `alpha_breakout_flip` | AlphaTrend 突破翻转 | `is_breakout` 根按 `trend` 符号入场；反向突破平旧开新；`invert` 可反向 | 否 |
| `alpha_accel_rebound` | AlphaTrend 加速后反弹 | 前段 `\|trend\|` ≥ 8 后翻转，做反弹；止损前段折点；1:1 | 否 |
| `alpha_breakout_no_overlap` | 突破翻转 × 三线无重叠 | 以折点结尾最近三条腿无共同价格区域；止损最近反向折点；默认 3R | 否 |
| `alpha_trend_pyramid` | AlphaTrend 顺势金字塔 | 同向逐层加仓；每层 1% 止损/10% 止盈；本轮 +10U 全平；最多 10 层 | 否 |
| `alpha_fade_pyramid` | AlphaTrend 逆势金字塔 | 逆信号逐层 100U；每层 +1% 止盈；本轮 −10U 全平 | 否 |
| `alpha_ema200_pyramid` | AlphaTrend EMA200 顺势金字塔 | 收盘在 EMA200 一侧，每次反转加一层；只在更有利价加仓 | 否 |
| `alpha_htf_pyramid` | HTF AlphaTrend 回调金字塔 | 上位周期定方向；本周期回调后顺势；HTF 翻转全平 | 是 |
| `alpha_segment_filter` | AlphaTrend 段长过滤 1:3 | 前段持续 `min_prior_bars..max_prior_bars`；EMA 过滤；结构止损；1:3 | 否 |
| `alpha_regime_fade` | AlphaTrend 趋势回抽逆势 | 用最近一次盈利原始翻转判 UP/DOWN/RANGE；逆信号做回抽 | 否 |
| `alpha_fade_flip` | AlphaTrend 逆信号 | S1 趋势背景下逆翻转；止损最近确认前高/前低 | 否 |
| `alpha_zigzag_fvg_pullback` | 段 × FVG 回撤限价 | 段确认后，段内首个同向 FVG 近端限价；无反 FVG 则持有到反转 | 否 |
| `htf_pullback` | 多周期趋势内回调衰竭 | 5m HH/LL 锚点；1m 逆向结构衰竭（HL/LH）顺势入场；止损回调极值 | 是 |
| `htf_pullback_v2` | 同上 V2 | 加两道闸：HTF 结构翻转失效、对侧边界最小盈亏比 | 是 |
| `htf_pullback_v3` | 同上 V3 | 硬止损取执行周期回调极值与 HTF 摆动点更宽者；结构出场仅浮盈生效 | 是 |
| `alpha_double_break` | AlphaTrend 二次跌破 | 段内第二次跌破 alpha（棘轮同向推进）做空，镜像做多；段极值止损 | 否 |
| `alpha_double_break_v2` | 二次跌破 V2 | V1 + 跌破须在段起点价格有利一侧 | 否 |
| `alpha_double_break_v3` | 二次跌破 V3 | V2 + 固定 1:3 止盈；关闭反向突破出场 | 否 |
| `alpha_double_break_v4` | 二次跌破 V4 | V2 + 无止盈；浮盈 1R 后保本移动止损 | 否 |
| `alpha_double_break_v5` | 二次跌破 V5 | V2 入场；出场改为“持仓反向的突破” | 否 |
| `alpha_double_break_v6` | 二次跌破 V6 | V2 入场；有利翻转后新段第 1 次突破 alpha 离场 | 否 |
| `alpha_double_break_fvg` | 二次跌破 + 同向 FVG | V3 骨架 + 15m 信号落在 4h 同向 FVG 内才入场 | 是 |
| `s1_trend_pullback` | S1 趋势回调 | 趋势中已确认回撤折点顺势；1 ATR 止损 / 2 ATR 止盈；下个折点到期 | 否 |
| `s2_range_reversal` | S2 区间反转 | 区间边界附近折点反向；同一屏障口径 | 否 |
| `s3_range_breakout` | S3 区间突破 | 收盘越过区间边界 0.25 ATR 顺势 | 否 |
| `h3_zone_entry` | H3 趋势回调区间入场 | 4h 多头 + 1h uptrend + 腿回撤 38.2–61.8%；1.5 ATR 止损 | 是 |
| `smc1_liquidity_sweep` | SMC1 流动性扫单 | 摆动点插针后收盘收回；止损扫针外侧 0.25 ATR；目标池/2R/3R | 否 |
| `smc2_order_block` | SMC2 订单块回踩 | 位移腿最后一根反向 K 线区间首次回踩；结构止损 | 否 |
| `smc_structure_fvg` | SMC 结构突破 × FVG | BOS/CHoCH + 同向 FVG；1% 止损；1R 后保本并按 R 追踪 | 否 |
| `trendline_break_keylevel` | 趋势线突破（关键位止损） | 支撑跌破做空/压力突破做多；破线外侧 ATR 止损；最近关键位止盈 | 否 |
| `breakout_trend_long` | 突破顺势 A（多头） | 收盘破前 N 根高点 + 站上 EMA + EMA 上行；结构追踪止损 | 否 |
| `symmetric_triangle_breakout` | 对称三角形突破 | 只交易 confirmed 4h 三角；1 ATR 止损 / 3R；72 根屏障 | 否 |
| `daily_bias_trend_pullback` | 日线偏向 × 5m 顺势回踩 | 前一已收盘 UTC 日 K 方向定许可；5m 回抽 EMA200 后 AlphaTrend 同向越过 alpha | 是 |
| `daily_bias_countertrend_retest` | 日线偏向 × 5m 逆势转折 | 日偏与结构反向时，首次 LH/HL 后回抽该折点，AlphaTrend 重新同向 | 是 |

> “HTF=是”的策略需要上位周期数据；交易运行时 P0 **不支持** `requires_htf=True` 的策略，
> 创建运行会抛 `HTF_UNSUPPORTED`。回测 API 会自动加载所需 HTF frame。

### 3.2 策略元数据

每个策略声明：

```python
id / name / description / version / family / hypothesis_id
lifecycle: ACTIVE | RETIRED
intervals: 适用周期
requires_htf: bool
params: tuple[ParamSpec, ...]
```

- `family` 是统计族，台账预算与 M 按族统计。
- `hypothesis_id` 用于关联 `EvidenceRecord`。
- `Lifecycle.RETIRED` 的策略仍在注册表，但研究台不参与排序。

---

## 4. 回测编排

### 4.1 BacktestQuery

[service.py:42](../chart_pattern_recognition/strategy/service.py#L42-L63)

| 字段 | 说明 |
| --- | --- |
| `strategy_id` / `instrument` / `interval` | 策略与标的 |
| `params` | 原始参数，由 `resolve_params` 校验 |
| `segment` | `full` / `train` / `holdout` |
| `start/end` | 闭区间；CLI 离线读取时使用 |
| `marker_start/end` | 图表标注窗口，与统计窗口分离 |
| `acknowledge_holdout` | 必须显式确认 |
| `fee/slippage` | 单边成本 |

### 4.2 run_query

[service.py:155](../chart_pattern_recognition/strategy/service.py#L155-L282)

```text
get_strategy → resolve_params
  → frame = 传入的 frame 或 data.load_corpus(...)
  → 至少 _MIN_BARS=60 根
  → spec_payload / spec_hash（含策略版本、参数、市场、周期、成本、窗口、引擎版本）
  → 70/30 切分（train / holdout / full）
  → strategy.signals(segment_frame, params, htf)
  → engine.run_backtest
  → summarize_trades + equity_curve
  → classify_strategy（最高 C，除非有对照）
  → 仅 holdout：
       acknowledge_holdout 必须为 True
       spec 未被消费
       family 预算未耗尽
       TrialLedger.append(TrialRecord)
  → BacktestRun
```

重要行为：

- `full` / `train` **不写台账**；`full` 带 warning “包含 holdout，只用于展示”。
- `holdout` 需要 `acknowledge_holdout=true`；同一 `spec_hash` 只能消费一次。
- 每次 holdout 还会检查 `family` 预算（默认 50 个 distinct spec）。
- `trades` 最多返回最近 2,000 笔；`trades_truncated` 标记是否截断。
- `classify_strategy` 在策略层只给 `INSUFFICIENT/REJECTED/C`；A/B 需走完整证据流程
  （对照、Holdout、FDR、审计）。

### 4.3 离线语料

[data.py](../chart_pattern_recognition/strategy/data.py)：

- 读 `.data/klines/{market}/{symbol}_{interval}.parquet`。
- 只读，不触网。
- CLI 与验收测试走这里；API 走 `server/quotes`，保证与图表同一帧。
- 复用 `continuous_start` 处理“空洞无法补齐则后移起点”。

---

## 5. 统计与状态

### 5.1 BacktestStats

[stats.py:26](../chart_pattern_recognition/strategy/stats.py#L26-L64)

包含：

- 样本与胜负：`n/wins/losses/win_rate`。
- 百分比口径：`total_net/mean_net/median_net/ci_low/ci_high/profit_factor`。
- 回撤与持仓：`max_drawdown/avg_bars`。
- 多空拆分：`n_long/n_short/net_long/net_short/win_rate_long/short`。
- 成本：`fee_cost/slippage_cost`。
- R 口径：`mean_r/median_r/ci_r_low/ci_r_high/total_r/max_drawdown_r`。
- 出场分布：`n_stop/n_target/n_timeout/n_open`。

空样本返回零值，不抛错（面板需要展示“无交易”）。

### 5.2 权益曲线

`equity_curve(trades)` 按平仓时间累计净收益；最多保留 300 个点用于前端绘制
（`_MAX_EQUITY_POINTS`）。

### 5.3 研究台状态

[status.py](../chart_pattern_recognition/strategy/status.py)

| 状态 | 条件 |
| --- | --- |
| `retired` | `Lifecycle.RETIRED` |
| `failed` | 最新 holdout 均值 ≤ 0，或最新证据 `REJECTED` |
| `passed` | 最新 holdout n ≥ 30、均值 > 0、CI 下界 > 0（不等同 Tier A/B） |
| `draft` | 既无证据也无 trial |
| `pending` | 其余（C / INSUFFICIENT / 证据过期） |

只读已有数据，不重算统计。

---

## 6. 辅助模块

### 6.1 HTF 对齐

[htf.py](../chart_pattern_recognition/strategy/htf.py)

- 5m 折点/标签在 `confirm_index` 那根 5m bar 收盘后才可知；对 1m 而言，最早可见是
  下一根 5m bar 的开盘。
- 多头以确认 HH 为锚点，参考位是之前最近确认 LOW；空头镜像。
- 锚点窗口从极值所在 5m bar 到当前 1m 根；窗口内不利极值即回调极值。
- HTF 确认一个跌破参考位的 LOW（空头为突破 HIGH）即失效。

### 6.2 关键位

[levels.py](../chart_pattern_recognition/strategy/levels.py)

- `visible_pivot_series`：把已确认折点铺成逐 bar 可见的价格序列。
- `select_key_level_target`：在已确认对侧折点中选满足最小盈亏比的最近目标。
- 只依赖 `zigzag` 值对象。

### 6.3 资金管理

[money_management.py](../chart_pattern_recognition/strategy/money_management.py)

- 输入逐笔 R 净值或带时间戳的成交；`pnl = risk × r_net`。
- 对比固定风险 vs 连胜加码阶梯。
- 支持并发约束与 walk-forward 切分。
- 纯计算，不加载行情、不跑策略。

`money_report.py` 把成交序列喂给不同资金管理方案，输出
`.data/trade-review/MONEY_MANAGEMENT.md`。

### 6.4 跨数据集报告

[report.py](../chart_pattern_recognition/strategy/report.py)

- `run_suite`：对多个 `(instrument, interval, frame)` 跑同一策略，按 70/30 拆 train/holdout。
- `record_for` / `write_strategy_evidence`：把 suite 结果转成 `EvidenceRecord` 并写统一 schema。
- 均值/中位数/CI 用 R；没有风险单位时退回百分比并标注。
- `baseline_* / lift / p_value / p_adjusted` 留 `None`，不凭空补数。

### 6.5 报告脚本

| 脚本 | 内容 | 产物 |
| --- | --- | --- |
| `alpha_breakout_no_overlap_report.py` | 突破翻转 × 三线无重叠 2×2 诊断 | `.data/trade-review/` |
| `alpha_breakout_no_overlap_levels_report.py` | 中间腿水平位触及/突破/持续 | `.data/trade-review/` |
| `alpha_double_break_fvg_report.py` | 二次跌破 × 4h FVG 2×2 预注册回测 | `.data/trade-review/` |
| `alpha_zigzag_fvg_pullback_report.py` | 段 × FVG 回撤限价四臂 | `.data/trade-review/` |

这些脚本**不写 evidence、不追加台账**，只做诊断。

---

## 7. 新增策略清单

1. 在 `strategy/builtins/` 新建类，实现 `signals`，声明元数据与 `ParamSpec`。
2. 只使用 `frame` 与 `params`；需要 HTF 时用 `htf` 参数并设 `requires_htf=True`。
3. 不要复制撮合逻辑；止损/止盈/到期写进 `Barriers`，限价写进 `LimitFills`，
   加仓写进 `PyramidPlan`。
4. 在 `registry._BUILTINS` 登记。
5. 补 `tests/test_strategy_<id>.py`：正常路径、边界、空信号、同根冲突、成本口径。
6. 若要进入研究流程：写预注册文档 → 跑 holdout → 写证据 → 审计。

下一章：[研究与评估](06-research-evaluation.md)
