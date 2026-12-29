# 预注册：usdm 5m 结构图谱高锚点 5 腿阶梯（base-rate，forward-only v1）

> 状态：`REGISTERED / FORWARD_ONLY v1`（2026-12-29 声明；冻结生效 2026-12-30 UTC 00:00）
> 来源：基率池 `BASE_RATES`（`base-rate-v2`）候选排序第 1；`cell_id = 40b4cfd15097454e`，
> `spec_hash = b216904687b6873e`；registry `.data/trade-review/BASE_RATES_PREREGS.json`。
> 只冻结**描述性定义 + 前向判据**，没有止损 / 目标 / 成本 / 仓位——策略层要用，自己决定这些参数。
> 发现样本（2025-01 ~ 2026-12）已用于发现该格，只作背景，不得再用于验证。
>
> 声明命令：
> `uv run python -m chart_pattern_recognition.evaluation.base_rate_prereg --cell-id 40b4cfd15097454e --hypothesis-id R-BASE-ATLAS-5M-001 --frozen-at 2026-12-30 --min-forward-n 50 --min-breadth 0.5 --min-lift-ci-low 0.0`

## 一、假设

H1（频率假设）：在 `usdm 5m`、冻结的 8 个品种上，出现结构图谱模式
`LH:4-8|LL:>=8|LH:4-8|LL:>=8|LH:4-8`（高锚点、5 腿）后，未来第 3 笔已确认折点的价格
高于锚点确认根收盘（`net_atr > 0`）的概率，高于冻结基线 **25.07%**
（n=21268，同锚点 × 腿数 × horizon 全部 patterns 的同口径频率）。

发现期快照（仅背景，不入判据）：n=99（2025-01-09 ~ 2026-12-05）；up 40/99 = 40.4%；
lift +15.3pp（Wald 95% CI [+5.6, +25.0]pp）；广度 6/8；2025 lift +16.6pp（n=56），
2026 lift +13.4pp（n=43）；发现期 `mean_net_atr ≈ −3.33`（见「已知局限」）。

## 二、冻结定义（`structure-atlas-v1`，不可改）

| 项 | 冻结值 |
| --- | --- |
| 市场 / 周期 | `usdm` / `5m` |
| 品种（8） | `BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT, XRPUSDT, DOGEUSDT, ADAUSDT, LINKUSDT` |
| 折点 | `zigzag_indicator(atr_multiple=1.0, period=8)` 的**已确认**折点（`confirmed=True`） |
| 腿标签 | 按 ATR(8) 与前一个同类已确认折点比较（HH / HL / LH / LL / EQH / EQL / NA），`epsilon_atr = 0.1` |
| 幅度桶 | `\|end − start\| / ATR[end_index]`，边界 `2 / 4 / 8`（桶：`<2`、`2-4`、`4-8`、`>=8`） |
| 窗口 | 连续 5 条腿（6 个折点 P0..P5），锚点 = P5 = **HIGH** |
| 模式 | `LH:4-8 \| LL:>=8 \| LH:4-8 \| LL:>=8 \| LH:4-8`（逐腿顺序一致） |
| 可知时点 | 锚点 `confirm_index` 那根 5m K 线的 `time`（`confirm_time`） |
| 结果口径 | `net_atr = (end_price − close[confirm_index]) / ATR(8)[confirm_index]`；`end_price` = 锚点之后第 3 个已确认折点的价格；`up = net_atr > 0` |
| 删失 | 未来第 3 个折点未确认或不存在 → 删失，不进分母 |
| 冻结基线 | **25.07%**（0.250705，n=21268；同 `anchor_kind=high × leg_count=5 × horizon=3` 全部 patterns 的 `up` 频率） |

## 三、前向样本规则（`frozen_at` 之后）

- 只有 `confirm_time >= 2026-12-30T00:00:00Z` 的窗口计入前向样本；旧样本不得回测。
- 非重叠规则：同一品种上，若某信号的结果窗（到 `end_confirm_index`）与上一个已接受信号的
  结果窗重叠，则跳过该信号，不计数。
- 样本字段（append-only JSONL）：`symbol, confirm_time, anchor_index, confirm_index,
  entry_close, atr, end_time, end_price, net_atr, up`。
- 同时记录前向区间内重算的同组基线率 `baseline_rate_forward`（全部 patterns，仅作对照，
  不替换冻结基线 25.07%）。
- 最小前向样本：`n >= 50` 已结算、非重叠信号（发现期约 4.3 个/月，约需 1 年）；
  不足则维持 `REGISTERED`，不下结论。

## 四、前向判据（全部满足才可升级；n 达标仍不满足 → `KILLED`）

1. `n >= 50`（已结算、非重叠）；
2. 前向 lift = 前向 up 率 − 冻结基线 25.07%，其 95% Wald CI 下界 > 0
   （`min_lift_ci_low = 0.0`）；
3. 前向品种广度 >= 0.5（`min_breadth = 0.5`）：品种前向 `n >= 3` 且该品种前向 up 率 >
   该品种前向同口径基线（同品种、同组全部 patterns）记 1 个正品种；正品种数 / 有前向事件的品种数；
4. 无任何参数改动（zigzag、ATR、桶边界、模式、horizon、品种集合）；
   任何改动 = 新 spec 新指纹，旧样本作废。

## 五、明确的禁止项

- 禁止用 2025-01 ~ 2026-12 旧样本“确认”本草案；旧样本只作发现背景。
- 禁止看到前向结果后替换判据（换 horizon / 换基线 / 放宽广度门槛）。
- 禁止把本草案直接接 live；池与预注册都不是信号。
- 若 n 达到 50 但判据不通过 → `KILLED`，不得加过滤条件复活。
- 一个 definition（`cell_id = 40b4cfd15097454e`）只允许这一次预注册；REJECTED 不换皮重测。

## 六、已知局限

- 发现期 lift 区间是 Wald 近似，未处理折点窗口的重叠自相关；所以只认前向样本。
- 发现期只有 8 个大币、约 23 个月（每品种 20 万根 5m）；结论不可外推到其他品种。
- 该格 up 率 40.4% 但发现期 `mean_net_atr ≈ −3.33`：本预注册只检验**频率**，
  不检验期望收益；策略层若使用需自行评估盈亏结构。
- 判据 3 的“品种前向 n >= 3”门槛是为前向稀疏样本定的（发现期口径是 10），
  只放宽度量，不放宽 lift 判据。