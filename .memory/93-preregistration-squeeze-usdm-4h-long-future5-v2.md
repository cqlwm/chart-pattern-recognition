# 预注册草案：usdm 4h 挤压释放·持续≥8根 → ATR14 上升·未来5根（base-rate，forward-only v2）

> 状态：`REGISTERED / FORWARD_ONLY v2`（2026-12-30 声明；冻结生效 2026-12-31 UTC 00:00）
> 替代：作废的 `R-BASE-SQUEEZE-4H-LONG-001`（旧 BB 2.0 / 旧时间语义，见 `.memory/92`）；
> 旧 `hypothesis_id` 永久退休，旧记录只留作历史，不得再用于前向判据或采样。
> 来源：基率池 `BASE_RATES`（`base-rate-v4`，1.5 修复后口径）`squeeze_expansion` 族候选；
> `cell_id = cef37372b596e086`；`spec_hash = 4b020dfa5928787c`；registry
> `.data/trade-review/BASE_RATES_PREREGS.json`。
> 只冻结**描述性定义 + 前向判据**，没有止损 / 目标 / 成本 / 仓位——策略层要用，自己决定这些参数。
> 发现样本（2020-01 ~ 2026-12）已用于发现该格，只作背景，不得再用于验证。
>
> 声明命令：
> `uv run python -m chart_pattern_recognition.evaluation.base_rate_prereg --cell-id cef37372b596e086 --hypothesis-id R-BASE-SQUEEZE-4H-LONG-002 --frozen-at 2026-12-31 --min-forward-n 100 --min-breadth 0.5 --min-lift-ci-low 0.0`
>
> 首轮前向扫描（2026-12-30）：status=`pending`，n=0/100；数据末端 2026-12-29T08:00:00+00:00，
> 早于冻结日 2026-12-31，pending 是预期；报告
> `.data/trade-review/BASE_RATE_FORWARD_R-BASE-SQUEEZE-4H-LONG-002.md/.json`。

## 一、假设

H1（频率假设）：在 `usdm 4h`、冻结的 8 个品种上，出现「挤压释放·持续≥8根」
（BB 完全落在 KC 内连续 ≥8 根后，首根转为 OFF 的释放根）后，未来 5 根 ATR14 高于
释放根 ATR14（`ATR14上升`）的概率，高于冻结基线 **42.02%**
（`0.4202084193322831`，n=118703，同 8 品种、同周期、所有有效 bar 的无条件 ATR14 上升频率）。

发现期快照（仅背景，不入判据；修复后 1.5 默认口径）：n=2615；成功 1446/2615 = 55.30%；
lift +13.28pp（Wald 95% CI [+11.35, +15.20]pp，下限 +11.35pp）；广度 8/8；
分段 lift：2025 +14.20pp、2026 +12.41pp；来源 `SQUEEZE_MOMENTUM_usdm_4h.json`。
旧口径（BB 2.0 / 旧时间语义）的发现快照 n=1784、+9.9pp 只作历史对照，不得与本预注册混用。

跨市场观察（仅作复现背景，**不重复预注册**）：`spot 4h` 同格（`cell_id = b9a09bed75eea51b`）
在修复后孔径下 lift +14.39pp（95% CI 下限 +12.66pp），不另立预注册。

## 二、冻结定义（`squeeze-momentum-scan-v1`，不可改）

| 项 | 冻结值 |
| --- | --- |
| 市场 / 周期 | `usdm` / `4h` |
| 品种（8） | `BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT, XRPUSDT, DOGEUSDT, ADAUSDT, LINKUSDT` |
| 指标参数 | 默认 `ScanSpec`：BB(20, 1.5) / KC(20, 1.5, useTrueRange=True) / ATR14；指纹 `f001775d9d0b1304` |
| 挤压状态 | `squeeze_momentum()` 的 ON / OFF / NONE 三态；ON = BB 完全在 KC 内 |
| 条件 | 连续 ON 段持续 ≥8 根（`duration = end − start + 1`）后，紧随首根为 OFF 的**释放根**（`index = run.end + 1`） |
| 可知时点 | 释放根 `index` 的 4h K 线**收盘时刻** `confirm_time = bar_close("4h", time[index])` |
| 有效事件范围 | 指标有效起点 `start`（首个有限动量 index）之后，且 `index + 5 < n − 1`（剔除未收盘末根） |
| 结果口径 | `ATR14上升 = atr[index + 5] > atr[index]`；窗口两端 ATR 都必须有限，否则删失 |
| 冻结基线 | **42.02%**（`0.4202084193322831`，n=118703；同 8 品种、同周期、所有有效 bar `[start, n−5)` 的无条件 ATR14 上升频率；按 bar 收盘时刻切分） |

> 本版明确记录修复后的两项口径：BB 默认倍数跟随原 Pine 脚本为 1.5；前向时间取 bar 收盘时刻，
> 且最后一根未收盘 K 线不参与事件、结果与基线统计。

## 三、前向样本规则（`frozen_at` 之后）

- 只有释放根 `confirm_time = bar_close("4h", time[index]) > 2026-12-31T00:00:00Z` 的事件计入前向样本；
  旧样本不得回测。
- 非重叠规则：同一品种上按 `confirm_index` 升序，若某释放事件的结果窗（`confirm_index + 5`）
  与上一个已接受信号的结果窗重叠（`confirm_index <= last_end`），则跳过该信号、不计数。
- 样本字段（append-only JSONL）：`symbol, confirm_time, squeeze_start_index, confirm_index,
  entry_close, atr, end_time, end_atr, atr_change, up`；其中 `squeeze_start_index = confirm_index − duration`，
  `end_time = bar_close("4h", time[confirm_index + 5])`，`atr_change = end_atr − atr`，
  `up = end_atr > atr`。
- 前向对照基线：在冻结之后、同 8 品种、同周期上重算的无条件 ATR14 上升率
  （所有满足 `[start, n−5)` 且 `close_time > frozen_at` 的有效 bar；按品种同样切分），仅作对照与
  广度判据分母，**不替换冻结基线 42.02%**。
- 最小前向样本：`n >= 100` 已结算、非重叠释放事件；不足则维持 `REGISTERED`，不下结论。
  按历史密度（修复后 8 品种合计 2615 事件 / 约 6.9 年 ≈ 31 事件/月），100 条约需 3–4 个月；
  本地缓存末端（2026-12-15 ~ 2026-12-29）早于冻结日，首轮 `pending n=0` 是预期。

## 四、前向判据（全部满足才可升级；n 达标仍不满足 → `KILLED`）

1. `n >= 100`（已结算、非重叠）；
2. 前向 lift = 前向 up 率 − 冻结基线 42.02%，其 95% Wald CI 下界 > 0
   （`min_lift_ci_low = 0.0`）；
3. 前向品种广度 >= 0.5（`min_breadth = 0.5`）：品种前向 `n >= 3` 且该品种前向 up 率 >
   该品种前向无条件 ATR14 上升率（同品种、冻结后）记 1 个正品种；正品种数 / 有前向事件的品种数；
4. 无任何参数改动（BB / KC / ATR 参数、挤压持续门槛、窗口 k、品种集合、指标口径）；
   任何改动 = 新 spec 新指纹，旧样本作废。

## 五、明确的禁止项

- 禁止用 2020-01 ~ 2026-12 旧样本“确认”本草案；旧样本只作发现背景。
- 禁止看到前向结果后替换判据（换 k / 换周期 / 换市场 / 换基线 / 放宽广度门槛）。
- 不预注册与目标格相关的其他 k / 周期 / 市场格（`spot 4h` 只作跨市场复现背景）；
  若本格 `KILLED`，不得换皮重测或自动转注册其他格。
- 禁止把本草案直接接前端、进策略或做回测；前向通过前，池与预注册都不是信号。
- 一个 definition（`cell_id = cef37372b596e086`）只允许这一次新预注册。

## 六、已知局限

- 发现期 lift 区间是 Wald 近似，未处理同一品种 ATR 窗口的自相关；所以只认前向样本
  （前向用非重叠规则降低重叠）。
- 发现期只有 8 个大币、约 6.9 年 4h 数据；结论不可外推到其他品种或其他周期。
- 本预注册只检验**频率**（ATR14 是否上升），不检验幅度、收益、回撤或成本；
  策略层若使用需自行评估盈亏结构。
- 广度判据的“品种前向 n >= 3”是为前向稀疏样本定的，只放宽度量，不放宽 lift 判据。
- 本地 4h 缓存末端早于冻结日 2026-12-31；首轮前向扫描预计 `pending n=0`，需要后续更新数据后再累积样本。

## 七、自动前向采样运行方式（2026-12-30）

- 服务器 `jobs` 的 `forward` 任务每 4h 收盘后第 5 分钟依次执行：
  1. `perp_bos_forward.update(now, fetch=True)` 刷新 8 主流 4h K 线并更新 paper；
  2. `refresh_base_rate_5m(now)` 从缓存末端补齐 8 主流 5m 已收盘 K 线（空缓存回看 30 天）；
  3. `base_rate_forward.update_active(now=now, intervals=("4h","5m"))` 同时自动处理本预注册
     （active、usdm 4h）与 `R-BASE-ATLAS-5M-001`（active、usdm 5m）；void 记录返回 `skipped`。
- 5m 缓存刷新失败时仍完成本预注册的 4h 采样，并把 forward 任务标记为失败；自动更新只追加冻结后
  样本与更新 `.data/trade-review/BASE_RATE_FORWARD_{hypothesis_id}.md/.json`；`pending` 不写
  evidence / 台账，终态由既有台账幂等保护只写一次。
- 2026-12-30 离线首跑结果：本预注册 `R-BASE-SQUEEZE-4H-LONG-002` 为 `pending n=0/100`，数据末端
  `2026-12-29T08:00:00+00:00`；5m `R-BASE-ATLAS-5M-001` 为 `pending n=0/50`，5m 缓存末端
  `2026-12-30T08:30:00+00:00`（不再 skipped）；`evidence/trials.jsonl` 保持 124 行且哈希未变。
