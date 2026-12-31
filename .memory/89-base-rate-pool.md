# 基率池（Base Rate Pool，base-rate-v4）

- **冻结时间**：2026-12-29；**v4 扩展**：2026-12-30（新增 `squeeze_expansion` 族，只收挤压扩张格）
- **契约版本**：`base-rate-v4`（v1 → v2：新增 3 个族、可选诊断字段 `breadth / discovery_lift / holdout_lift`、`lift_ci`、候选排序 `rank_candidates`；v2 → v3：新增可选诊断字段 `leave_one_out_lift`（稀疏事件族留一品种 lift 下限），候选规则允许它在 `breadth` 不可测时替代广度核验；sidecar 升 `base-rate-checks-v2`；v3 → v4：`BaseRateFamily` 新增 `squeeze_expansion`，`base_rate_report.py` 白名单接入默认口径 `SQUEEZE_MOMENTUM_{market}_{interval}.json`）
- **契约实现**：`src/chart_pattern_recognition/research/base_rates.py`
- **汇总/适配**：`src/chart_pattern_recognition/evaluation/base_rate_report.py`
- **核验补齐（sidecar）**：`src/chart_pattern_recognition/evaluation/base_rate_checks.py`
  → `.data/trade-review/BASE_RATES_CHECKS_usdm.json`
- **唯一出口（Step 3）**：`src/chart_pattern_recognition/research/base_rate_gate.py`
  + `src/chart_pattern_recognition/evaluation/base_rate_prereg.py`
  → `.data/trade-review/BASE_RATES_PREREGS.json`
- **产物**：`.data/trade-review/BASE_RATES.md` / `.data/trade-review/BASE_RATES.json`
- **首个预注册**：`.memory/90-preregistration-base-rate-atlas-5m-staircase.md`
  （`R-BASE-ATLAS-5M-001`，cell `40b4cfd15097454e`，spec `b216904687b6873e`）
- **定位**：Phase 0 **描述性事实层**（假设雷达 + 候选排序底座），不是策略、不是信号

---

## 一、为什么有这一层

EDGE 发现目前依赖"手写预注册 → Episode/屏障 → 净 R → 统计检验 → Tier"的单条流水线，
假设来源是离散的、一次性的。项目中大量已经算过的条件频率散落在各诊断报告的 JSON 里
（包含结构、收敛顺势、收敛反破、收敛边界突破、放量突破、结构图谱……），彼此口径与字段名各不相同，
无法横向查询、排序或复用。

基率池把这些"情况 → 结果 → 频率"统一成机器可读、可校验的格（`BaseRateCell`）：
**只描述历史频率，不做预测、不做判定、不进入证据链**。它的产出是"哪里值得写预注册"
的候选清单，而不是"现在该做什么"的信号。

## 二、格的定义（BaseRateCell）

一格 = 一个**情况**（condition）× 一个**结果定义**（outcome）× 一个**测量窗**（window），
在给定市场/周期下数出成功次数与观测次数。

| 字段 | 含义 | 约束 |
| --- | --- | --- |
| `family` | 统计族（`BaseRateFamily` 枚举） | `structure_containment` / `convergence_follow` / `convergence_reverse_break` / `convergence_breakout` / `volume_breakout` / `structure_atlas` / `squeeze_expansion`；新族必须进枚举 |
| `market` | 市场（`spot` / `usdm`） | 非空；与缓存/报告口径一致 |
| `interval` | 周期（`5m` / `4h` / `1d` / …，或 `all` 表示跨周期合计） | 非空 |
| `condition` | **情况定义**：在什么事件/结构状态下取样本 | 非空；同族内稳定命名 |
| `outcome` | **结果定义**：什么算成功 | 非空；只描述观测事实，不含盈亏/成本 |
| `window` | **测量窗**：结果在什么观测范围内判定（如"未来 3 笔"、"突破腿+后两笔"、"突破后 1 根"） | 非空；是测量口径，不是持有期 |
| `n` | 已判定观测数（分母） | `>= 0`；删失/未确认样本不计入 |
| `successes` | 其中成功数（分子） | `0 <= successes <= n` |
| `baseline_n` | 对照基线样本数 | 与 `baseline_rate` 同给或同缺 |
| `baseline_rate` | 同族同口径的对照频率 | `[0, 1]` 有限浮点 |
| `breadth`（可选） | 品种广度：支持结果方向的品种占比 | `[0, 1]` 有限浮点或 None；**不进 `cell_id`** |
| `leave_one_out_lift`（可选） | 稀疏事件族稳健性：逐个剔除一个有事件的品种（该品种的事件与同口径 bar 同时从分子与基线扣除）后重算 lift，取全部留一折的最小值 | `[-1, 1]` 有限浮点或 None；**不进 `cell_id`**；`breadth` 不可测时由它替代广度核验（须 > 0） |
| `discovery_lift` / `holdout_lift`（可选） | 时间分段（2025 / 2026）各自的 lift | `[-1, 1]` 有限浮点或 None；**不进 `cell_id`** |
| `source` | 来源产物文件名（审计用，不进 `cell_id`） | 字符串，可空 |

**派生量（不入库、按契约计算）**：

- `cell_id` = sha256(`family / market / interval / condition / outcome / window`) 前 16 位，
  规范 JSON；**不含计数、诊断字段与来源**（同一定义在不同时间重跑是同一格，便于去重与对拍）。
- `rate = successes / n`（`n = 0` 时为 `None`）。
- `wilson` = 95% Wilson 区间（`research.stats.wilson_interval`）。
- `lift = rate - baseline_rate`（两者都有时才给）。
- `lift_ci(z=1.96)`：lift 的 Wald 95% 区间，`se = sqrt(p1(1-p1)/n + p0(1-p0)/baseline_n)`，
  截断在 `[-1, 1]`；无基线或 `n=0` 时为 None。**描述性近似**，不替代预注册后的正式检验。
- `status`：`n >= min_samples` → `OK`，否则 `INSUFFICIENT`。

**门槛**：`min_samples = 30`（与 `research.stats.StatsConfig.min_samples` 一致）。
`INSUFFICIENT` 的格只报计数：`probability = None`、报告里不显示概率 / CI / lift / lift 区间。

**候选排序（`rank_candidates`，只给"值得写预注册"的雷达项，不是信号）**：

- `n >= min_samples`（状态 OK）；
- 有同口径基线，且 `lift_ci()` 的下限 > 0；
- 广度核验二选一：`breadth` 已知时须 `>= 0.5`（`DEFAULT_MIN_BREADTH`）；`breadth` 不可测（None）但 `leave_one_out_lift` 已知时须 `leave_one_out_lift > 0`（稀疏事件族的替代核验）；两者都缺才记入 `unchecked = ("breadth", ...)`；`breadth` 已知时以 `breadth` 为准；
- `discovery_lift` / `holdout_lift` 都已知时须同为正；缺任一项记入 `unchecked` 的 `split`；
- 排序：`lift_ci_low` 降序 → `n` 降序 → `cell_id` 升序。

`unchecked` 表示「源报告缺该项数据，未核验」，不代表通过。候选写入 `BASE_RATES.json` 顶层
`candidates`（`pool_from_dict` 忽略该键，仍可无损还原池）；`BASE_RATES.md` 列前 50 个。

## 三、明确不放的字段（策略层消费）

用户口径（2026-12-29 确认）：**池只给概率，止损 / 目标 / 持有期 / 成本 / 仓位属于策略层**，
不混进池。契约用 `STRATEGY_FIELDS` + `assert_no_strategy_fields` 在反序列化与写出时
逐层拒绝以下字段：

- 止损 / 目标：`stop_loss`、`sl`、`take_profit`、`target`、`targets`、`tp`、`reward`、`rr`
- 持有期 / 时间屏障：`holding`、`holding_period`、`hold_bars`、`max_holding_bars`、
  `horizon_bars`、`time_stop`
- 成本：`cost`、`costs`、`cost_round_trip`、`fee`、`fees`、`slippage`
- 仓位 / 风险：`position`、`position_size`、`size`、`sizing`、`leverage`、`risk`、
  `risk_per_trade`、`r_net`、`r_gross`
- 入场 / 出场价：`entry`、`entry_price`、`exit`、`exit_price`

边界说明：

- `window` **不是持有期**：它只说明"结果在哪个观测范围内定义"（例如未来 N 笔、两根反向腿），
  不表示"持仓多少根"。测量窗缺失会让概率无法解释，但它与策略持有上限无关。
- 池是**单向数据源**：策略层读池（按情况查格），池不读策略参数，也不回写策略字段。
- 策略层拿到概率后**自己**决定止损、目标、持有上限、成本与仓位；这些参数永远不进池。
- 源报告里带成本/仓位语义的列（如结构图谱 `mean_net_atr`、收敛 setups 的 rr/止损）**不入池**。

## 四、统计与治理纪律

1. **描述性**：每格只给计数、频率、Wilson 区间、基线率与 lift；不做显著性结论、不做 Tier。
   候选排序里的 `lift_ci` 是描述性近似，**未处理重叠窗口自相关**（结构图谱窗口共享折点），
   预注册时必须按时间切分与独立事件块重新复核。
2. **不写证据链**：池不写 `evidence/`、不追加 `trials.jsonl`、不占多重检验的 M、不碰 holdout。
3. **基线优先**：只有"频率 + 同口径基线 + lift"才说明条件有信息量；没有基线的格照常收录，
   但不会进入候选。
4. **一旦入策略必须预注册**：池本身不是候选；从池里挑出的情况必须走
   "预注册冻结 → evidence/trials → Tier" 的唯一出口（`research/base_rate_gate.py`，
   见第七节）；一个 definition 只允许一次预注册，REJECTED 不换皮重测。
5. **计数不足不猜**：`n < 30` 只报计数，不出概率。
6. **可复现**：同一来源 JSON → 同一组格（`cell_id` 稳定、排序稳定）；重新生成只改
   `generated_at`。

## 五、源报告映射（只读既有报告 JSON）

`evaluation/base_rate_report.py` 读 `.data/trade-review/` 下既有报告，不重算行情、不触网。
文件前缀白名单：`STRUCTURE_CONTAINMENT_`、`STRUCTURE_ATLAS_`、`CONVERGENCE_FOLLOW_STRUCTURE_`、
`CONVERGENCE_REVERSE_BREAK_`、`CONVERGENCE_BREAKOUT_`、`VOLUME_BREAKOUT_`、`SQUEEZE_MOMENTUM_`
（**仅默认口径** `SQUEEZE_MOMENTUM_{market}_{interval}.json`；带 `_bb2` / `_k3-5` 等参数后缀的
变体不读——`cell_id` 不含口径参数，默认与变体同名格会触发重复格错误）；
`CONVERGENCE_SETUPS_` / `CONVERGENCE_BASE_RATE_` / `STRUCTURE_SCAN_` / `BREAKOUT_FILTERS_` 等不读。

| 源报告 | family | condition | window | outcome | 分子 / 分母 | 基线 / 诊断 |
| --- | --- | --- | --- | --- | --- | --- |
| `STRUCTURE_CONTAINMENT_{market}_{interval}.json` | `structure_containment` | `上升笔包含事件` / `下降笔包含事件` | `未来{horizon}笔` | `顺势结构` | `trend_hit / n` | 同方向×笔数同端点非事件折点 `trend_rate`；广度 = `positive_symbols / eligible_symbols`（仅此结果口径） |
| 同上 | 同上 | 同上 | 同上 | `顺向结构（含区间方向）` | `broad_hit / n` | 同表 `broad_rate` |
| 同上 | 同上 | 同上 | 同上 | `收盘突破结构边界` | `breakout_hit / n` | 无基线 |
| `CONVERGENCE_FOLLOW_STRUCTURE_{market}.json` | `convergence_follow` | `收敛区间突破内部首个顶点·{分组}·{方向}` | `突破腿+后两笔（三笔结构）` | `顺势三笔` | `success / n`（删失不进分母） | 无基线 |
| `CONVERGENCE_REVERSE_BREAK_{market}.json` | `convergence_reverse_break` | 同上 | `两根反向腿` | `反向突破对侧内部顶点` | `success / n` | 无基线 |
| `CONVERGENCE_BREAKOUT_{market}.json` | `convergence_breakout` | `收敛边界突破·{分组}·{方向}` | `突破后{bars}根` | `方向化收益为正` | 由 `hit_rate × window.n` 还原整数 `successes`（需整除） | 基线 = 同周期全体 bar 无条件命中率：向上 `up_rate`，向下 `1 - up_rate`；`baseline_n = n_bars`。源报告无分段/广度 → 由 `BASE_RATES_CHECKS_{market}.json` sidecar 回填（见第六节） |
| `VOLUME_BREAKOUT_{market}_{interval}.json` | `volume_breakout` | `放量突破摆动点·{方向}` / `非放量突破摆动点·{方向}` | `突破后第{horizon}个同向折点` / `第{horizon}个同向折点确认时` | `同向离开（方向化为正）` / `确认时离开（方向化为正）` | `positive / n`、`confirm_positive / n`（校验计数与 rate 一致） | 放量格以同方向同 horizon 的非放量格为基线（分别对 `positive_rate` / `confirm_rate`）；非放量格无基线 |
| `STRUCTURE_ATLAS_{market}_{interval}.json` | `structure_atlas` | `结构图谱·{高锚点/低锚点}·{leg_count}腿·{pattern}` | `未来{horizon}笔` | `净位移向上（>0 ATR）` | `up / n`，**只收 `n >= min_samples` 的格** | 基线 n = 同 (锚点 × 腿数 × horizon) **全部格**（含 n<30）的 n 之和，逐格校验 `baseline_rate == sum(up)/sum(n)`；广度 = `breadth / symbols`；带入 `discovery_lift / holdout_lift`；`mean_net_atr` 不入池 |
| `SQUEEZE_MOMENTUM_{market}_{interval}.json` | `squeeze_expansion` | `挤压释放` / `挤压释放·持续≥8根`（源报告标签） | `未来{window_bars}根`（3 / 5 / 10） | `ATR14上升`（源报告标签） | `successes / n`，**只收 `family == "squeeze_expansion"` 且 `status == "OK"`、`n >= min_samples` 的格** | 基线 = 源报告的同周期全体结算窗口无条件 ATR14 上升率（`baseline_successes / baseline_n`，逐格校验 `baseline_rate` 一致）；广度 = `positive_symbols / eligible_symbols`（`eligible_symbols == 0` 为 None）；带入 `discovery_lift / holdout_lift`；方向类 4 族（`squeeze_release_direction` / `squeeze_quadrant` / `squeeze_flip` / `squeeze_zero_cross`）留在描述层、不入池 |

- 分组标签：`all` → `全部`，`4pt` → `4点`，`6pt` → `6点（首发）`，`4to6` → `4→6升级`；
  方向：`up` → `向上`，`down` → `向下`；放量方向 `1` → `向上`，`-1` → `向下`。
- 收敛两族（follow / reverse）的 `interval = all` 行对应源报告的"全周期合计"；各周期块按各自 `interval` 入池。
- `STRUCTURE_ATLAS_*` 的 `pattern` 含竖线，Markdown 表格里转义为 `\|`；大家族（>120 格）
  只列 lift 下限最高的前 30 格，全部格在 JSON `cells` 中。
- 验收（2026-12-29，v3 产物 + sidecar v2 回填后）：10 份源报告 → **4580 格**（达到门槛 4560、
  样本不足 20）、**候选 66 个且全部 `unchecked = ()`**：structure_atlas 64 个（全在 5m，广度/分段均已核验）；
  convergence_breakout 2 个（1d 4 点·向上·突破后 10 / 20 根，广度不可测，由留一品种 lift
  +9.6pp / +8.2pp 替代核验通过，见第六节）。4580 格逐格对拍源报告全部一致（`n / successes / rate / 基线`）。
- 验收（2026-12-30，v4 产物）：16 份源报告 → **4616 格**（达到门槛 4596、样本不足 20）、
  **候选 97 个且全部 `unchecked = ()`**：在 v3 的 66 个（structure_atlas 64、
  convergence_breakout 2）之外，新增 `squeeze_expansion` **36 格**（6 份默认口径挤压报告 ×
  2 情况 × 3 测量窗，全部 OK），其中 **31 个入候选**：4h/1h 两市场 24 格全入；spot 1d 5/6 格入
  （普通释放·未来5根 discovery −0.8pp 落选）；usdm 1d 2/6 格入（普通释放 3 格 lift 下限为负，
  长挤压·未来10根下限 −2.0pp 落选）。候选按 lift 下限降序，前 15 名均为 `squeeze_expansion`
  （第 1 名 spot 1d 长挤压·未来3根，n=158，lift +17.9pp，下限 +10.1pp，广度 100%）。
  `squeeze_expansion` 的 `leave_one_out_lift` 为 None（源报告已带广度与分段，不依赖 sidecar）。

## 六、核验补齐：`BASE_RATES_CHECKS_{market}.json` sidecar

`CONVERGENCE_BREAKOUT_{market}.json` 的 `events` 只是聚合字典，没有逐事件的 `symbol / time`，
所以 `convergence_breakout` 族的候选起初带 `unchecked = (breadth, split)`。补齐走独立离线脚本
`evaluation/base_rate_checks.py`（只读 `.data/klines/{market}`，不触网、不写 evidence）：

- **口径对齐 `STRUCTURE_ATLAS`**（`evaluation/base_rate_checks.py` 顶部 docstring 即契约）：
  - 基线：同周期全体 bar 的无条件方向化命中率（向上 `up_rate`，向下 `1 - up_rate`），与
    `convergence_breakout.baseline_summary` 同口径；用 `tally_frame` 按 UTC 年份 / 品种切分。
  - 广度：品种内事件 `n >= breadth_min_n(10)` 且该品种命中率 > 该品种同方向基线 → 记 1 个正品种；
    `breadth = 正品种数 / 格内品种数`。**若没有任何品种达到 `breadth_min_n`（稀疏事件格），
    广度不可测：`breadth = None`、`eligible_symbols = 0`**，由候选规则记入 `unchecked`，不报 0。
  - 分段：事件按 `breakout_time` 的 UTC 年份归年；该年 `n >= year_min_n(10)` 才给
    `该年命中率 − 该年基线`（2025 / 2026，与图谱 discover=2025 / holdout=2026 一致）。
  - 稀疏稳健性（`leave_one_out_lift`，sidecar `base-rate-checks-v2` 起）：逐个剔除一个有事件的
    品种（该品种的事件从分子/分母扣除，该品种同窗口的 bar 从无条件基线扣除）后重算 lift，
    取全部留一折的最小值；只有单一品种有事件（剔除后 n=0）时为 None。`breadth` 不可测时由
    候选规则用它替代广度核验（须 > 0）。
- **回填守卫**：`base_rate_report.build_pool` 读 sidecar 时，只有 sidecar 行的
  `n` 与 `hit_rate` 和池格完全一致才回填（`_checks_match_cell`）——`.data/klines` 有后台采集在
  持续追加数据，快照漂移的核验行一律忽略、按未核验处理。sidecar 不是来源报告，不进 `sources`。
- **实跑结果**（2026-12-29，`--intervals 4h,1d`，425 + 296 帧 → 40 格；30 格广度不可测）：
  - 原 3 个 convergence_breakout 候选：4h 6 点·向下·突破后 20 根（n=291，rate 65.3% vs 54.3%）
    分段 `2025 +19.3pp / 2026 −5.2pp` → 不满足「两段同为正」，退出候选；
    1d 4 点·向上·突破后 10 / 20 根（n=112 / 110）两段同为正（2025 n=11，+41.9 / +48.4pp；
    2026 +9.1 / +4.3pp）→ 仍为候选，但每品种最多 1–2 个事件（84 / 82 个品种），
    `eligible_symbols = 0` → `unchecked = (广度,)`。
  - 4h 4 点格（每品种事件足够，广度可测）：breadth 0.14–0.24，全部远低于 0.5。
  - 结论：**稀疏事件族缺「品种广度」的可测定义**——atlas 的「单品种 n>=10 且胜基线」在
    1d 收敛突破上无品种够格，这 2 个候选因此卡在出口外（`UncheckedCandidateError`）。
- **v3 落地**（2026-12-29 重跑 sidecar v2，40 格；17 格与 12-25 报告快照 `n / hit_rate`
  一致可回填，其余因后台采集漂移按未核验忽略）：
  - 2 个 1d 候选的留一品种 lift：突破后 10 根 **+9.6pp**（n=112，84 品种），突破后 20 根
    **+8.2pp**（n=110，82 品种）→ 均为正，`unchecked = ()`，解除出口阻塞，可被
    `base_rate_gate` 冻结为预注册（是否声明仍由人工决定，不自动转）。
  - 4h 4 点格（广度可测 0.14–0.24）与其余稀疏格的留一 lift 多在 −2.7pp ~ +1.4pp，不产生新候选；
    1d 4 点·向上 的 1/3/5 根留一 lift +2.7/+2.6/+2.2pp 但 lift 带下界 <= 0，仍非候选。

## 七、唯一出口：`base_rate_gate`（候选 → 冻结预注册）

池格与候选都不可直接交易；候选 → 预注册只有 `research/base_rate_gate.py` 一条路：

- `Preregistration(hypothesis_id, cell, frozen_at, min_forward_n, min_breadth, min_lift_ci_low,
  invalidated_at=None, invalidation_reason=None, superseded_by=None)`：
  冻结**描述性定义（六元组）+ 前向判据**，`cell` 是冻结时的池格快照；生命周期字段不进入
  `spec`，作废不改 `spec_hash`。`is_active` 仅在未作废时为真。
  `spec = {protocol, hypothesis_id, 六元组, frozen_at, min_forward_n, min_breadth, min_lift_ci_low}`，
  `spec_hash = spec_hash_of(spec)`（`research.evidence.spec_hash_of`，改判据即新指纹）。
  同样不含策略字段（复用 `cell_to_dict` / `cell_from_dict`，后者带 `assert_no_strategy_fields`）。
- `build_preregistration(pool, cell_id, ...)` 的前置校验：
  - 格必须在池里；
  - 必须是 `rank_candidates(pool, min_breadth=...)` 的候选，否则 `CandidateRequiredError`
    （附原因：样本不足 / 缺基线 / lift 下限 <= 0 / 广度或分段未过）；
  - 候选 `unchecked` 必须为空，否则 `UncheckedCandidateError`（列出未核验项中文名）。
- `declare_preregistration(...)` = 唯一出口：校验 → registry 查重（同一 `hypothesis_id`
  永久只能使用一次，作废记录也不得复用；同一 `cell_id` 仍有 active 记录则拒绝，
  REJECTED 不换皮重测）→ 台账查重（`spec_hash` 已在 `evidence/trials.jsonl` 则拒绝）→
  `TrialLedger.guard_new_attempt(spec_hash, family.value)` 预算守卫（family 维度默认 50，
  M 由台账按 distinct `spec_hash` 统计）→ 原子追加 registry。
- **作废/重开治理**：`invalidate_preregistration(registry, hypothesis_id, reason=...,
  superseded_by=...)`（CLI：`base_rate_prereg --void <id> --reason ... [--superseded-by ...]`）
  只把记录原位标记为 `invalidated_at / invalidation_reason / superseded_by`，保留冻结定义、
  `spec_hash` 与历史；`base_rate_forward` 读取到 void 记录立即返回 1，不采样、不写报告/evidence；
  `build_evidence_record` 也拒绝 void 预注册。旧记录作废后，同一 `cell_id` 可用**新
  hypothesis_id** 重新预注册（必须重新走候选校验、新冻结日与判据；旧 ID 永久退休）。
- CLI：`uv run python -m chart_pattern_recognition.evaluation.base_rate_prereg --cell-id ... --hypothesis-id ... --frozen-at YYYY-MM-DD [--min-forward-n 50] ...`；
  非候选 / 重复声明打印原因并返回 1；`--void <id> --reason ...` 作废已有记录。
- 首个预注册（2026-12-29）：候选排序第 1 的 `structure_atlas` 5m 格
  `40b4cfd15097454e`（高锚点 5 腿阶梯，n=99，up 40.4% vs 基线 25.1%，lift CI 下限 +5.6pp，
  广度 6/8，2025/2026 双正）→ `R-BASE-ATLAS-5M-001`，`spec_hash = b216904687b6873e`，
  `frozen_at = 2026-12-30`，`min_forward_n = 50`（约 1 年）、`min_breadth = 0.5`、
  `min_lift_ci_low = 0.0`。草案与完整判据见 `.memory/90-preregistration-base-rate-atlas-5m-staircase.md`。
- 第二个预注册（2026-12-30，Stage 4）：`squeeze_expansion` usdm 4h 格
  `cef37372b596e086`（挤压释放·持续≥8根 → ATR14上升·未来5根，n=1784，52.0% vs 基线 42.0%，
  lift +9.9pp CI 下限 +7.6pp，广度 8/8，2025/2026 +6.0/+11.4pp）→ `R-BASE-SQUEEZE-4H-LONG-001`，
  `spec_hash = 895d7a09fd420de1`，`frozen_at = 2026-12-30`，`min_forward_n = 100`、
  `min_breadth = 0.5`、`min_lift_ci_low = 0.0`。草案与完整判据见
  `.memory/92-preregistration-squeeze-usdm-4h-long-future5.md`；spot 4h 同格只作跨市场复现，不重复预注册。

## 七·续、前向采样与判据：`base_rate_forward`（base-rate-forward-v1）

`research/base_rate_forward.py`：把预注册变成可执行的前向检查；只读本地
`.data/klines/usdm/{symbol}_{interval}.parquet`（默认 5m，按预注册周期取文件），不触网。

- 输入：`BASE_RATES_PREREGS.json` 的 `Preregistration`；**void 记录直接拒绝（CLI 返回 1，
  不进入扫描）**；`parse_frozen_definition(condition, window)`
  把 `结构图谱·高锚点·5腿·...` + `未来3笔` 解析成
  `FrozenPattern(anchor_kind, leg_count, pattern, horizon)`，把 `挤压释放[·持续≥N根]` + `未来k根`
  解析成 `FrozenSqueeze(long_min_bars, window_bars)`（`outcome` 必须为 `ATR14上升`）。
- 结构图谱扫描口径与 `structure_atlas_report.scan_symbol` 一致：`zigzag_indicator`（默认
  atr_multiple=1, period=8）→ `atr_series(period=8)` → `settled_index = len - 2` →
  `build_atlas_windows(DEFAULT_ATLAS_SPEC)`；品种固定 8 个（`FROZEN_SYMBOLS`）。
- 挤压释放扫描口径与 `squeeze_momentum_report` 默认 `ScanSpec` 一致（指纹 `f001775d9d0b1304`，
  不一致直接报错）：`build_facts()`（`squeeze_momentum()` + `atr_series(14)`）→
  `release_events()` 的释放根 `index = run.end + 1` 与 `duration`；只收
  `momentum_start <= index < n - 1 - k`、释放根收盘时刻 `> frozen_at`、`duration >= long_min_bars`、
  窗口两端 ATR 有限的事件（剔除未收盘末根）；`up = atr[index + k] > atr[index]`（`ATR14上升`）。
- 前向样本（各 10 字段）：
  - 结构图谱 `ForwardSample`：`symbol, confirm_time, anchor_index, confirm_index, entry_close,
    atr, end_time, end_price, net_atr, up`；
  - 挤压释放 `SqueezeForwardSample`：`symbol, confirm_time, squeeze_start_index, confirm_index,
    entry_close, atr, end_time, end_atr, atr_change, up`（`squeeze_start_index = confirm_index - duration`，
    `confirm_time = 释放根收盘时刻`，`end_time = 释放根 + k 的收盘时刻`）。
  - 只收 `confirm_time > frozen_at`（UTC 00:00）；同品种按 `confirm_index` 升序，结果窗
    `[confirm_index, confirm_index + k]` 与上一个已接受信号重叠则跳过（不计数）。样本写
    append-only JSONL `.data/forward/base_rate_{hypothesis_id}.jsonl`，按 `(symbol, confirm_time)` 去重。
- 判据（`evaluate_forward`，两族共用）：前向 lift = 前向 up 率 − **冻结基线**（不换）；用
  `replace(cell, n=n, successes=up).lift_ci()` 复用契约的 Wald 95% 区间；广度 = 正品种数 / 有前向
  事件品种数（正品种：该品种前向 `n >= 3` 且前向 up 率 > 同品种前向同口径基线）。前向对照基线：
  - 结构图谱：同 group 全部 patterns 的 `frozen_at` 后已结算窗口；
  - 挤压释放：同品种冻结后所有有效 bar（`[start, n-1-k)` 且该 bar 收盘时刻 `> frozen_at`）的
    无条件 ATR14 上升率；
  两者都只作对照与广度分母，不替换冻结基线。
  - `n < min_forward_n` → `pending`（维持 REGISTERED，不写 evidence、不入台账）；
  - n 达标且「lift CI 下界 > min_lift_ci_low」且「breadth >= min_breadth」→ `passed`（tier C，线索级）；
  - 否则 `killed`（REJECTED）。终态写 `evidence/base_rate_forward_{hypothesis_id}.json` 并追加
    `evidence/trials.jsonl`（同 `spec_hash` 幂等跳过、`guard_new_attempt` 预算守卫）。
- 报告：`.data/trade-review/BASE_RATE_FORWARD_{hypothesis_id}.md/.json`（每次运行覆盖刷新）。
- CLI：`uv run python -m chart_pattern_recognition.evaluation.base_rate_forward --hypothesis-id R-BASE-ATLAS-5M-001`
  （可选 `--registry/--kline-dir/--samples/--output-dir/--ledger/--evidence-dir`）。
- 实跑（2026-12-29）：8 个 5m 文件末端 2026-12-19 ~ 2026-12-25，均早于 `frozen_at = 2026-12-30`
  → `n=0/50`，`status = pending`，无样本行、无 evidence、台账未动。这是预期状态：等 5m 缓存补到
  12-30 之后重跑即可累积前向样本。
- 实跑（2026-12-30，`R-BASE-SQUEEZE-4H-LONG-001`，修复前旧口径）：8 个 4h 文件末端
  2026-12-15 ~ 2026-12-29 08:00 UTC（ETH），早于冻结时刻 → `n=0/100`，`status = pending`，
  无样本行、无 evidence、台账未动（124 行不变）。口径校验（冻结前全历史、`frozen_at=0`）：
  8 品种原始长挤压释放 1784 条、非重叠接受 1784 条、前向对照基线 n=118711 / up=49887 /
  42.0239%，与旧 2.0 发现期源报告逐值一致。**审查修复后该预注册已作废**（见 `.memory/92`
  顶部横幅）：绑定旧 2.0、旧边界与 bar 开盘时间语义，不得再作为前向判据。2026-12-30 已通过
  `base_rate_prereg --void` 在 registry 原位写入 `invalidated_at/invalidation_reason`，
  保留原 `spec_hash = 895d7a09fd420de1`；`base_rate_forward --hypothesis-id ...` 对旧 ID
  返回 1（`预注册已作废，禁止前向采样`），不写任何新文件。重新预注册需人工确认，且必须使用
  新 hypothesis_id（建议 `R-BASE-SQUEEZE-4H-LONG-002`）、新冻结日与新 1.5 口径候选格。

## 八、后续步骤

- **v4 落地（2026-12-30，审查修复后重跑）**：`squeeze_expansion` 入池（36 格 / 33 候选；全池
  4616 格 / 99 候选），方向类 4 族按
  `.memory/91-squeeze-momentum-exploration-plan.md` 留在描述层、不入池。
- **Stage 4 落地（2026-12-30）**：按人工建议只预注册 1 个 squeeze 格（usdm 4h 长挤压释放 →
  ATR14 上升 · 未来5根，`cef37372b596e086` → `R-BASE-SQUEEZE-4H-LONG-001`，
  `spec_hash = 895d7a09fd420de1`；**修复后已作废**）；`base_rate_forward` 新增挤压释放分支、
  双 JSONL schema 与前向对照基线；旧预注册曾为 `pending n=0/100`。不预注册其他相关格；前向
  通过前不接前端、不进策略、不做回测。
- **Step 3 进展**：当前有效预注册仅 `R-BASE-ATLAS-5M-001`（`pending`）；旧
  `R-BASE-SQUEEZE-4H-LONG-001` 已标记 void，仅作历史保留，禁止用于前向采样
  （`R-BASE-ATLAS-5M-001` 未受影响）；前向采样与判据（`base_rate_forward`，
  base-rate-forward-v1）已支持两族，ATLAS 当前 `pending`（本地 5m 数据尚未覆盖
  `frozen_at = 2026-12-30`），待缓存续采后重跑累计样本。挤压旧记录的前向报告仍为历史
  `pending n=0/100`，重开必须另案使用新 ID 与新冻结日。
  - 2 个 1d convergence_breakout 候选已解除 `unchecked`（v3），是否声明预注册待人工决定。
- **Step 4 治理**：`research/stats.py` 补解析解/性质测试；池的 schema 再变更时继续提升
  `BASE_RATE_VERSION`（v2 → v3、v3 → v4 即此例）；候选的 lift 区间后续可评估更稳健的区间
  （如 Newey–West 处理重叠窗口）。

## 九、不做

- 不把池格当信号、不接前端/L6/L7、不用池调参救 REJECTED、不一次性重构全部 evaluation 模块。
- 不在池里放策略参数（止损/目标/持有期/成本/仓位）。
- 不把候选自动转成预注册（候选只是雷达，预注册必须人工确认并冻结）。