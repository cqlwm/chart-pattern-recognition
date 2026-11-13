# 预注册：SMC 流动性池尺度检验（LTH）v1

**冻结时间**：2026-11-13
**规则指纹**：待实现后由 `evaluation/smc_lth_report.py::spec_hash()` 生成；指纹回填时不得伴随任何规则改动，任何改动都是 `smc-lth-v2`
**对应模块**：`analysis/price_zigzag.py`（新增）+ `evaluation/smc_lth_report.py`（新增）
**当前状态**：首轮已运行（2026-11-13）：注册口径 `REJECTED`；spot 稳健性同向。

---

## 一、动机：SMC1 可能没测到它声称的东西

SMC1（`smc-sweep-v1`）的结论是"插针破摆动点后收回没有方向信息"。但它用的 level 是 5 根分形（左右各 2），而 ICT 说的流动性是"老高老低"，两者不是一回事。

2026-11-13 做了一次只看事件密度、不看任何收益的诊断（BTCUSDT 1h，16,334 根）：

| 指标 | 2+2 分形（SMC1 口径） | AlphaTrend ZigZag | 价格-only LTH（k=3.5） |
| --- | --- | --- | --- |
| 折点数 | 4,523（277/千根） | 366（22/千根） | 358（22/千根） |
| 折点被扫距确认（中位 / p25） | **8 / 3 根** | 93 / 28 根 | **94 / 30 根** |
| 确认后 5 根内被扫 | **42%** | 4% | 4% |
| 确认滞后（中位 / p90） | 2 / 2 根（固定） | 14 / 34 根 | 12 / 33 根 |

近一半的 2+2 level 在确认后 5 根内就被刺破，中位 8 根。它们不是"老流动性"，是噪声级小摆动。**SMC1 测的可能是"扫小摆动"，而不是"扫老高老低"。**

本预注册在其余规则完全不变的前提下，只把 level 定义换成价格-only LTH，检验"尺度"是否是 SMC1 失败的原因。

这是**构念效度检验**，不是救援。如果 LTH 口径仍然没有 lift，SMC 线结案，不再尝试 AlphaTrend 版本、killzone、FVG 组合或 OB 变体。

## 二、规则（不得再改）

| 项 | 取值 |
| --- | --- |
| 品种 | BTC / ETH / SOL / BNB / XRP / DOGE / ADA / LINK（USDT 永续） |
| 周期 | 1h、4h，各自独立统计 |
| 样本区间 | USDM 缓存实际覆盖范围（起点 2024-07-28）~ 缓存末端；spot 稳健性见下方注；单品种数据缺口 > 5% 则整段剔除 |
| 折点来源 | 价格-only ATR ZigZag（算法见下），**不使用 AlphaTrend / MFI** |
| ATR | `atr_series(period=8)`，与 SMC1 评估一致 |
| 回撤阈值 | `k = 3.5`：从运行极值回撤 ≥ `k × ATR[extreme_index]`，用 **close** 确认 |
| 折点价格 | 极值根的 `high`（高点）/ `low`（低点），不取 close |
| 折点可知 | `confirm_index` = 首次触发回撤的 K 线；只用 `confirm_index < trigger` 的折点 |
| 交替 | 严格交替；不输出未确认的末段折点 |
| 同根歧义 | 初始段多空同时触发 → 高点优先；方向确定后每根最多一个触发 |
| 扫单事件 | 沿用 `smc-sweep-v1`：折点确认后第一根刺破、且 close 收回；一折点一事件；`close_through` / `ambiguous` 计数不变 |
| 入场 | 收回根 `close` |
| 止损 | 扫针外侧 `0.25×ATR`（与 SMC1 完全一致） |
| 目标（主） | `fixed_2r`：同入场同止损，固定 2R |
| 目标（不测） | `pool` 档不进入本实验——目标池会随 swing 定义变化，混进来就分不清是"扫单"还是"目标选择"的效应 |
| 风险约束 | `0.1 <= risk_atr <= 5.0`，否则丢弃并计数 |
| 盈亏比 | `rr >= 1.5`，否则丢弃并计数 |
| 时间屏障 | `max_hold_bars = 200`，超时按收盘出场 |
| 成本 | fee 0.05% + slippage 0.02%，双边 |
| 同根双触 | 按止损成交（保守） |
| 对照 | 同折点、`confirm_index < c < trigger` 内第一根"回踩未破"：`pivot_low <= low[c] <= pivot_low + 0.5×ATR[c]` 且 `close[c] > pivot_low`（空头镜像）；公式与 SMC1 完全一致；`pair_id = {symbol}:{interval}:{pivot_index}` |

> **数据源偏差（2026-11-13，运行前发现）**：USDM 缓存实际起点为 2024-07-28，
> 不是预注册写的 2018-01-01。注册运行因此覆盖 2024-07-28 ~ 2026-11-12。
> 为与 SMC1 证据（spot，2018-01-01 ~ 2026-10-24）可比，另做一次**同 spec 的 spot
> 稳健性检查**：只读、不进台账、不增加 M，结果与注册运行一起报告。

### LTH 折点算法（实现必须逐条落地）

1. 从第一个有效 ATR 根开始，`direction = 0`，同时跟踪运行最高与运行最低；
2. 上腿：`close[i] <= ext_high - k × ATR[ext_i]` → 产出 HIGH 折点 `(ext_i, ext_high)`，`confirm_index = i`；转入下腿，新腿极值取 `(ext_i, i]` 内最低 `low` 及其下标；
3. 下腿镜像：`close[i] >= ext_low + k × ATR[ext_i]` → 产出 LOW 折点，新腿极值取 `(ext_i, i]` 内最高 `high`；
4. 折点价格取极值根的 `high/low`；`confirm_index` 是触发根，不是极值根；
5. 同一根同时触发多空（仅初始段可能）→ 高点优先；方向确定后每根最多一个触发；
6. 复杂度 O(n)，不读盘、不触网、不看未来。

### 为什么是 k=3.5、为什么不用 AlphaTrend

- `k=3.5` 是按**事件密度**对齐 AlphaTrend ZigZag 选的：BTC 1h 上 358 个折点 vs 366 个，扫单中位 94 根 vs 93 根。也就是说，它复刻了"old liquidity"的尺度，但没有引入 MFI 和 ATR 棘轮模型。
- 不用 AlphaTrend 的原因：AlphaTrend 是另一个趋势模型，用它定义 swing 会把它的 alpha 混进 SMC，测出来的是"AlphaTrend 条件下 SMC 有没有增量"，无法归因。AlphaTrend 版本若要做，必须是独立 spec，且对照组必须取自同一批 AlphaTrend 段。

## 三、判据（事先写死）

已判定样本 `n >= 200` 后判定一次，五项同时满足才算 `A`：

1. **绝对期望**：净均值 `r_net > 0`；
2. **置信区间**：按时间块重采样（块长 = 中位持仓）的 95% CI 下界 `> 0`；
3. **超额**：相对同折点回踩对照的 `lift > 0`，且 `p_adj < 0.05`（BH-FDR，判定时 `M=6`）；
4. **时间稳健**：按 `trigger_time` 全局 70/30 切分，train 与 holdout 均值同为正；
5. **广度与周期**：8 个品种中 `>= 5` 个为正，且 1h/4h 均值同号。

状态沿用 Tier 词表：

| 状态 | 条件 |
| --- | --- |
| `A` | 五项全满足 |
| `B` | 样本与均值条件满足，但 `p_adj < 0.10` 或广度/周期一致性不足 |
| `C` | `n >= 200` 但未达 B |
| `REJECTED` | `n >= 200` 且（净均值 `<= 0` 或 `lift <= 0`） |
| `INSUFFICIENT` | `n < 200`，或 `median_risk_atr < 1.0` |

> 判定器口径（2026-11-13，运行前补充）：Tier 复用 `rule_stats.classify_rule`——
> 净均值 ≤ 0 先判 `REJECTED`；`median_risk_atr < 1.0` 只在均值 > 0 时降级
> `INSUFFICIENT`；对照 n < 200 也判 `INSUFFICIENT`。`A` 另加本实验的两条硬门槛：
> `ci_low > 0` 与 `positive_symbols >= 5/8`（在共享判定器之上做后置收紧）。

## 四、决策规则（本实验的核心）

| 结果 | 处置 |
| --- | --- |
| `A` | 仅进入 paper（不给资金）；不接 `/api/analysis`；至少 3 个月前向样本后再判一次 |
| `B` 且 `lift > 0`、净均值 `<= 0` | 允许**一次**后续预注册：只改出场/风险构造（更宽止损、更长持有、不同括号），不得改 swing 定义、k 或扫单规则 |
| `REJECTED` | **SMC 线结案**：不再注册 AlphaTrend 版本、killzone、FVG 组合、OB 变体；在 `05-research-log.md` 记"尺度不是原因"，kill list 追加 `smc-lth-v1` |
| `INSUFFICIENT`（`n < 200`） | 只允许扩大语料（增加品种/周期）；不得降低 n 门槛或改 k |

关键：**无论正负，本次都是 SMC 结构层的最后一次检验。** 如果 LTH 仍无 lift，说明"扫老流动性"也没有方向信息；如果 lift 为正但净期望为负，说明信息存在但括号不行，下一步换的是括号，不是再换 swing。

## 五、禁止事项（改了即违规，需新版本号）

1. 调整 `k`、ATR 周期、止损 buffer、2R、200 根中的任何一个；
2. 在看到结果后把 `pool` 档加入主判定；
3. 用 AlphaTrend ZigZag 替换 LTH 折点；
4. 追加 killzone、趋势过滤、成交量过滤、波动率过滤；
5. 把 2+2 分形的 SMC1 样本混入本实验；
6. `REJECTED` 后以"再试一个 k"的方式重开。

## 六、M 与台账

- `family = "smc"`，已有 `M = 5`（SMC1 的 3 个 + SMC2 的 2 个）；本批新增 1 个 spec（`fixed_2r`），判定时 `M = 6`；
- 同一 spec 重跑不增加 M；
- 证据：`evidence/smc_lth.json`；抽样样本：`evidence/samples/SMC1_LTH_SWEEP_2R.jsonl`（每档 <= 2,000 行，只用于人工翻看）；
- 状态由证据文件决定，不允许人工改。

## 七、实现与验证（机械落地，不改规则）

1. `analysis/price_zigzag.py`：纯函数，输入 `high / low / close / atr / k`，输出与 `Swing` 兼容的对象（`index / confirm_index / kind / price / amplitude_atr`）。
2. `analysis/liquidity_sweep.py`：增加可选 `swings` 注入参数（默认 `None` 保持现有 2+2 行为）；不得改变 SMC1 的默认口径。
3. `evaluation/smc_lth_report.py`：`SmcLthSpec` 组合 `PriceZigzagSpec` 与 `LiquiditySweepSpec`；复用 `liquidity_sweep_report` 的屏障、成本、对照与统计；只输出 `fixed_2r`；`spec_hash` 覆盖 k、ATR 周期、止损/目标与统计配置。
4. 测试（红-绿-重构，先失败后实现）：
   - `test_price_zigzag_confirms_only_after_threshold`
   - `test_price_zigzag_pivot_price_uses_extreme_high_low`
   - `test_price_zigzag_alternates`
   - `test_price_zigzag_future_bars_do_not_change_confirmed_pivots`
   - `test_price_zigzag_same_bar_double_trigger_prefers_high`
   - `test_smc_lth_stop_and_target_match_smc1_geometry`
   - `test_smc_lth_control_is_first_retest_not_break`
   - `test_evaluate_frame_uses_price_zigzag_and_fixed_2r`
   - `test_build_evidence_produces_single_fixed_2r_record`
   - `test_spec_hash_changes_with_k`
   - `test_smc_lth_rejects_non_fixed_2r_sweep`
   - `test_a_tier_requires_five_positive_symbols`
5. 验证：`uv run pytest`、`uv run pyright`、`uv run ruff check .` 全绿后才允许跑首轮。

## 八、记录方式

```bash
# 首轮（实现完成并通过三重验证后执行）
uv run python -m chart_pattern_recognition.evaluation.smc_lth_report
```

产物：

- `evidence/smc_lth.json`：n、均值/中位、胜率、CI、lift、p_adj、train/holdout、分品种、1h/4h 一致性、`median_risk_atr`、`mean_cost_r`、排除计数；
- `evidence/samples/SMC1_LTH_SWEEP_2R.jsonl`：固定步长抽样，只用于人工翻看。

## 九、已做诊断的披露

2026-11-13 已做的诊断只涉及：

- 折点数量 / 千根；
- `confirm_index - index`；
- 首次刺破距 `confirm_index` 的根数。

**没有计算任何收益、胜率、lift 或 CI。** `k=3.5` 是按"事件密度与 AlphaTrend ZigZag 对齐"选的，不是按收益选的。此披露用于区分"预注册前的样本诊断"与"看结果后调参"。

## 十、首轮结果（2026-11-13）

命令：`uv run python -m chart_pattern_recognition.evaluation.smc_lth_report`
证据：`evidence/smc_lth.json`；台账 `family=smc`，`M=6`。

### 注册口径（USDM，2024-07-28 ~ 2026-11-12）

| 指标 | 值 |
| --- | --- |
| n / 对照 n | 1,583 / 846 |
| 净均值 / 中位 | **-0.237R** / -1.069R |
| 胜率 | 29.9% |
| 95% CI | [-0.299, -0.170] |
| lift / p / p_adj | +0.069 / 0.243 / 1.000 |
| train / holdout | -0.239 / -0.311 |
| 正品种 | **0 / 8** |
| median risk | 1.08 ATR |
| mean cost | 0.128R |
| 持仓重叠率 | 21.5% |
| 排除计数 | candidates=3,494 / close_through=1,551 / no_control=737 / risk_cap=9 |

状态：`REJECTED`（均值 -0.237R <= 0）。

### spot 稳健性（同 spec，2018-01-01 ~ 2026-11-12，不进台账/M）

| 指标 | 值 |
| --- | --- |
| n / 对照 n | 5,681 / 2,914 |
| 净均值 / 中位 | **-0.200R** / -1.047R |
| 胜率 | 31.3% |
| 95% CI | [-0.235, -0.166] |
| lift / p / p_adj | +0.082 / 0.010 / 0.060 |
| train / holdout | -0.228 / -0.227 |
| 正品种 | **0 / 8** |
| median risk | 1.15 ATR |
| mean cost | 0.103R |
| 持仓重叠率 | 23.4% |
| 排除计数 | candidates=12,299 / close_through=5,805 / no_control=2,770 / risk_cap=20 / ambiguous=4 |

状态：`REJECTED`（均值 -0.200R <= 0）。

### 结论与处置

1. **两个数据源都否决**：净均值约 -0.20 ~ -0.24R，CI 整体在 0 以下，train/holdout 同为负，8 个品种无一为正。尺度假设不成立。
2. **尺度确实改善了标签信息，但不够**：同折点回踩对照的 lift 从 SMC1 2R 档的 +0.022 提升到 +0.069（USDM）/ +0.082（spot）；spot 的 lift 名义显著（p=0.010），但 `M=6` 校正后 `p_adj=0.060 > 0.05`。即便接受 lift，绝对期望仍为负。
3. **不是成本问题**：spot 口径毛期望约为 -0.097R（净 -0.200 + cost 0.103），零成本仍为负。与 SMC2 的结论一致——失败在"结构位入场 + 固定括号"这个范式本身，不在费率。
4. **按第四节决策规则，SMC 线结案**：不再注册 AlphaTrend 版本、killzone、FVG 组合或 OB 变体；`smc-lth-v1` 记入 kill list。
5. **口径披露**：USDM 缓存起点 2024-07-28，注册运行未覆盖预注册写的 2018 起点；spot 稳健性检查是为与 SMC1 证据对齐而补的只读诊断，不改变判定（两者同向）。

> spot 稳健性复现：把 `smc_lth_report._load_frame` 的 `usdm_path` 换成 `spot_path`，
> 其余不变；只聚合 `summarize_rule`，不写证据、不写台账。
