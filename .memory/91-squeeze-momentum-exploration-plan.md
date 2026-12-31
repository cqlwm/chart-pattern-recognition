# 挤压动量（Squeeze Momentum）探索计划 — `squeeze-momentum-scan-v1`

**目标**：把 LazyBear Squeeze Momentum（前端 `squeeze_momentum` 指标）从「画在副图上的
柱子和零轴圆点」变成一组**可复现的基率事实**——先回答「挤压/四态/翻色之后，价格和波动
比无条件时多发生了什么」，再决定是否值得进入基率池、预注册与前向追踪。

**边界（先写死）**：本计划是**描述层探索**，不产出信号、不进策略、不写 `evidence/`、
不追加 `trials.jsonl`、不改前端提示。任何「可用概率」只在 `n >= 30` 的格上出现，且只是
描述性频率，不是验证结论。

**入口与产出**：`evaluation/squeeze_momentum_report.py`（只读 `.data/klines`，只写
`.data/trade-review/`）；`SQUEEZE_MOMENTUM_{market}_{interval}.md/.json`。

---

## Stage 0 · 冻结口径（`squeeze-momentum-scan-v1`）

### 指标参数（默认口径，全阶段不变）

| 参数 | 值 | 说明 |
| --- | ---: | --- |
| `bb_length` | 20 | 布林带周期（`sma(close, 20)`） |
| `bb_multiple` | 1.5 | 布林带标准差倍数（对齐原 Pine 实际使用的 `kc_mult`） |
| `kc_length` | 20 | 肯特纳通道周期 |
| `kc_multiple` | 1.5 | 肯特纳通道倍数（`sma(TR, 20) * 1.5`） |
| `use_true_range` | true | KC 用 True Range |
| `atr_period` | 14 | 波动测量用 Wilder ATR（`atr_series(..., 14)`） |

> 与 LazyBear 原 Pine 脚本的关系：原脚本 `dev = multKC * stdev(...)`，`mult` 实际是死
> 参数；本计划按原脚本实际计算取 `bb_multiple = 1.5` 为默认口径（与 `kc_multiple` 相同）。
> 审查修复前旧默认 2.0 的历史报告保留为 `_bb2` 后缀；Stage 2 改为用 `--bb-multiple 2.0`
> 做参数敏感性对照。

### 输出语义（与 `core/squeeze_momentum.py` / 前端一致）

- `state`：`SqueezeState.ON=1`（BB 完全在 KC 内 = 挤压中）、`OFF=-1`（BB 完全在 KC 外 =
  已释放）、`NONE=0`（交错）。默认 `bb_length == kc_length` 时 `NONE` 几乎不出现（保留）。
- `momentum`：`linreg(close − avg(avg(highest(high,kc)), lowest(low,kc)), sma(close,kc)), kc, 0)`
  的回归端点；首个有限下标 `2*kc_length − 2 = 38`，更早为 NaN（warmup，不参与任何统计）。
- **动量四态**（对应副图四色，首根 `prev = 0`，与 Pine `nz(val[1])` 一致）：
  - `亮绿`：`val > 0 且 val > prev`（多头加速）
  - `深绿`：`val > 0 且 val <= prev`（多头减速）
  - `红`：`val <= 0 且 val < prev`（空头加速）
  - `暗红`：`val <= 0 且 val >= prev`（空头减速）
- **挤压段**：连续 `state == ON` 的一串 bar，`duration = end − start + 1`。
- **挤压释放事件**：`state[i−1] == ON 且 state[i] == OFF`，事件根 `i` 为释放确认根，
  `duration` 为前面那一段 ON 的长度。
- **known_at**：事件根 `i` 的收盘（用 `i` 及之前的数据）。结果只取 `i+1..i+k`，绝不使用
  `i` 之后的数据来判定事件；`build_facts` 是逐点因果函数（第 7 号测试锁死）。

### 有效区间与测量窗

- 事件根 `i` 要求：`i >= 动量首个有效下标(38)`、`i + k < n - 1`（剔除未收盘末根后结果窗完整）；
  ATR 类结果另要求 `atr[i]` 与 `atr[i+k]` 都有限（`atr[:14]` 为 NaN）。
- 测量窗 `k ∈ {3, 5, 10}` 根（与周期无关的固定根数；在报告里以「未来 k 根」标注）。
- 阈值：`long_squeeze_bars = 8`（长挤压）；`min_samples = 30`；`min_breadth_n = 10`。
- 分段：事件根 UTC 年份 `discovery = 2025`、`holdout = 2026`（lift 用同年基线重算）。

---

## 假设清单（Stage 1 全量登记，不做挑选）

同口径基线：**同一批有效 bar 上、同一测量窗的无条件命中率**（上涨率 / 下跌率 / 波动
扩张率），按品种分别累计后汇总。lift = 情况命中率 − 基线命中率。

| # | family | 情况 condition | 结果 outcome | 窗 | 基线 |
| --- | --- | --- | --- | --- | --- |
| H1 | `squeeze_expansion` | 挤压释放（ON→OFF） | 未来 k 根 ATR14 上升（`atr[i+k] > atr[i]`） | k=3/5/10 | 全样本 ATR 上升率 |
| H2 | `squeeze_expansion` | 挤压释放·持续 ≥ 8 根 | 同上 | k=3/5/10 | 同上 |
| H3a | `squeeze_release_direction` | 挤压释放·动量为正 | 未来 k 根上涨（`close[i+k] > close[i]`） | k=3/5/10 | 全样上涨率 |
| H3b | `squeeze_release_direction` | 挤压释放·动量为负 | 未来 k 根下跌（`close[i+k] < close[i]`） | k=3/5/10 | 全样下跌率 |
| H4a | `squeeze_quadrant` | 动量四态·亮绿 | 未来 k 根上涨 | k=3/5/10 | 全样上涨率 |
| H4b | `squeeze_quadrant` | 动量四态·深绿 | 未来 k 根上涨 | k=3/5/10 | 全样上涨率 |
| H4c | `squeeze_quadrant` | 动量四态·红 | 未来 k 根下跌 | k=3/5/10 | 全样下跌率 |
| H4d | `squeeze_quadrant` | 动量四态·暗红 | 未来 k 根下跌 | k=3/5/10 | 全样下跌率 |
| H5a | `squeeze_flip` | 动量转弱·亮绿→深绿 | 未来 k 根下跌 | k=3/5/10 | 全样下跌率 |
| H5b | `squeeze_flip` | 动量转强·深绿→亮绿 | 未来 k 根上涨 | k=3/5/10 | 全样上涨率 |
| H5c | `squeeze_flip` | 空头减速·红→暗红 | 未来 k 根上涨 | k=3/5/10 | 全样上涨率 |
| H5d | `squeeze_flip` | 空头加速·暗红→红 | 未来 k 根下跌 | k=3/5/10 | 全样下跌率 |
| H6a | `squeeze_zero_cross` | 动量上穿零轴（prev<=0<val） | 未来 k 根上涨 | k=3/5/10 | 全样上涨率 |
| H6b | `squeeze_zero_cross` | 动量下穿零轴（prev>=0>val） | 未来 k 根下跌 | k=3/5/10 | 全样下跌率 |
| H7 | 参数敏感性 | `bb_multiple=1.5`（原 Pine 口径）重算 H1–H6，方向/lift 是否保持 | 同 H1–H6 | k=3/5/10 | 同 H1–H6 |
| H8 | 联合过滤（**暂不实施**） | 挤压释放 × 趋势（EMA200/结构）× 放量 × 波动 regime | 同 H1/H3 | 待定 | 同口径条件基线 |

> 「不预测方向」的 H1（波动扩张）与「带方向」的 H3–H6（收益方向）分开看：前者检验
> 「挤压→波动放大」这个指标名字本身，后者检验「动量柱/颜色有没有方向信息」。

---

## 统一统计口径

- 每个格：`n`、`successes`、`rate = successes/n`、95% Wilson 区间
  （`research.stats.wilson_interval`）、`baseline_n`、`baseline_rate`、`lift`、
  `lift` 95% Wald 区间（`se = sqrt(p1(1−p1)/n + p0(1−p0)/baseline_n)`，截断 `[−1, 1]`，
  与 `research/base_rates.py` 的 `lift_ci` 一致）。
- `status`：`n >= 30` → `OK`（可出概率/CI/lift）；否则 `INSUFFICIENT`（只报计数）。
- **广度**：单品种 `n_sym >= 10` 且 `baseline_n_sym > 0` 才计为可测品种；可测品种中
  `rate_sym > baseline_rate_sym` 的算正品种；`breadth = 正品种 / 可测品种`（无可测
  品种为 None）。
- **分段**：`discovery_lift`（2025 事件命中率 − 2025 基线命中率）、`holdout_lift`
  （2026 同理）；任一边样本为 0 则为 None。
- **雷达候选（描述性筛选，不是验证）**：`status == OK` 且 `lift_ci_low > 0` 且
  `breadth >= 0.5` 且 `discovery_lift > 0` 且 `holdout_lift > 0`。只用于排序「下一步
  值得写预注册的假设」，不改变任何格的数字。
- **多重比较**：H1–H6 × 3 窗 × 4 个族 ≈ 42 格/周期，全部预先登记、只报全表；任何
  「挑一个看起来最显著的」都无效，雷达候选也必须经过 Stage 3/4。
- **重叠**：事件根可能相邻（四态格尤其每根都有），结果窗重叠 → 有效样本远小于 `n`，
  CI 只是近似，结论看方向一致性/广度/分段，不看单格小数点。

---

## 实施路线图与验收

### Stage 0 · 口径锁定（本轮完成）
- 本文件落盘；`ScanSpec` 常量写入 `evaluation/squeeze_momentum_report.py`，`fingerprint()`
  为全部参数的 sha256 前 16 位，写进 JSON 与报告头。
- 验收：默认参数与上表一致；改动任一参数 fingerprint 必变（测试）。

### Stage 1 · 只读基率扫描（本轮实施）
- 模块：`evaluation/squeeze_momentum_report.py`（只读缓存，写
  `.data/trade-review/SQUEEZE_MOMENTUM_{market}_{interval}.md/.json`）。
  - `momentum_quadrants` / `SqueezeRun` / `release_events` / `build_facts` /
    `tally_facts` / `aggregate` / `RateCell` / `render_markdown` / `build_payload` /
    `main`。
  - 报告段落：① 数据与口径头 ② 状态画像（三态占比、挤压段数、持续时长分布、释放事件
    数、长挤压数）③ 雷达候选 Top ④ 全部 OK 格（按族分组）⑤ INSUFFICIENT 计数汇总 ⑥
    纪律声明。
- 测试：`tests/test_squeeze_momentum_report.py`（四态规则、挤压段/释放、lift CI、
  INSUFFICIENT 隐藏概率、广度/分段、因果性、计数对齐、聚合/排序、渲染、CLI 落盘、空样本、
  fingerprint）。
- 首轮实跑范围（缓存覆盖见 `.data/klines`）：
  - `spot 4h`、`spot 1h`、`usdm 4h`：8 主流品种（BTC/ETH/SOL/BNB/XRP/DOGE/ADA/LINK）；
  - `usdm 1h`、`spot 1d`、`usdm 1d` 作为补充（品种按缓存可用性自动跳过缺文件者）；
  - 15m 仅作备注（缓存历史短且不齐，不单独下结论）。
- 验收：报告落盘、测试全绿、`uv run pytest` / `pyright` / `ruff` 通过、不写
  `evidence/` 与 `trials.jsonl`。

### Stage 2 · 稳健性（Stage 1 出数字后按需执行）
- 参数敏感性：`--bb-multiple 2.0`（原脚本声明值）重跑，对照 H1–H6 的 lift 符号/广度是否
  一致（输出 `SQUEEZE_MOMENTUM_{market}_{interval}_bb2.*`）。
- 分段：已内置于每个格的 `discovery_lift` / `holdout_lift`；若某族在 2025 与 2026 方向
  相反，直接降级为不稳定，不进入 Stage 3。
- 多周期：同一假设在 4h / 1h / 1d 是否同向；15m 缓存不足则只列数据范围、不解读。
- H8 联合过滤：只有 Stage 1 雷达候选（如 H1 波动扩张或 H3 方向）才展开，且展开前要再
  写一个冻结假设，不能边看边试。

### Stage 3 · 进基率池（仅当雷达候选经 Stage 2 仍稳健）
- `BaseRateFamily` 新增 `squeeze_expansion` / `squeeze_release_direction` /
  `squeeze_quadrant` / `squeeze_flip` / `squeeze_zero_cross`（schema 变更 →
  `BASE_RATE_VERSION` 升 `base-rate-v4`），`base_rate_report.py` 把
  `SQUEEZE_MOMENTUM_*` 加入源报告白名单并映射 `source`。
- 过 `assert_no_strategy_fields`：池里只有频率，没有止损/目标/持有期/成本。
- 验收：池排序 `rank_candidates` 能读到新族；池契约测试全绿。
- **执行结果（2026-12-30）**：Stage 2 后仅 H1/H2 `squeeze_expansion` 稳健，实际只把
  `squeeze_expansion` 加进 `BaseRateFamily`（方向类 4 族未入枚举、留在描述层）；白名单只收
  默认口径 `SQUEEZE_MOMENTUM_{market}_{interval}.json`（排除 `_bb2` / `_k*` 变体）。
  重跑后 36 格全 OK、31 格入候选（前 15 名均为 squeeze）；详见 `.memory/04-evaluation.md`
  第三十八章与 `.memory/89-base-rate-pool.md`。

### Stage 4 · 预注册与前向（最后一步，未到不启动）
- 唯一出口：`research/base_rate_gate.py` → `evaluation/base_rate_prereg.py`
  写 `Preregistration`（固定一个格、测量窗、样本范围、判据）；`research/base_rate_forward.py`
  做冻结后的前向统计（目标 ≥ 100 笔）。
- 只有前向通过后才谈回测/产品提示；前端提醒是最后一步，不是探索工具。
- **执行结果（2026-12-30）**：只选 `usdm 4h` 长挤压释放（`挤压释放·持续≥8根 → ATR14上升 @ 未来5根`，
  `cell_id = cef37372b596e086`）声明唯一预注册 `R-BASE-SQUEEZE-4H-LONG-001`
  （`spec_hash = 895d7a09fd420de1`，`frozen_at = 2026-12-30`，`min_forward_n = 100`、
  `min_breadth = 0.5`、`min_lift_ci_low = 0.0`）；**该预注册绑定修复前旧 2.0/bar 开盘时间口径，
  审查修复后已于任何前向样本出现前标记作废，不得用于前向判据**；草案与完整判据见 `.memory/92`
  （作废状态以该文档为准），重新预注册需单独人工确认。
  `spot 4h` 同格只作跨市场复现背景，不重复预注册；不预注册其他 k / 周期 / 市场格。
  `base_rate_forward` 已新增挤压释放分支（`FrozenSqueeze`、`SqueezeForwardSample`、
  `collect_squeeze_forward`、`scan_squeeze_forward`、独立 JSONL 读写），前向对照基线为同品种
  冻结后有效 bar 的无条件 ATR14 上升率。首轮采样 `pending n=0/100`（8 品种 4h 末端
  2026-12-15 ~ 2026-12-29 08:00 UTC，早于冻结时刻）；前向通过前不接前端、不进策略、不做回测。
  详见 `.memory/04-evaluation.md` 第三十九章与 `.memory/89-base-rate-pool.md`。

---

## 明确不做

1. 不写 `evidence/`、不追加 `trials.jsonl`、不进 `strategy/`。
2. 不为了「好看」改 `k`、阈值、品种池或时间范围重试同一假设。
3. 不把单格 `lift > 0` 当作 edge；不把 Wilson/Wald 区间当作正式假设检验。
4. 不在前端加「买卖提示」；副图继续只显示柱子与零轴状态点。
5. 不改 `core/squeeze_momentum.py` 的计算口径（本计划只读它的输出）。

## 复现

```bash
uv run python -m chart_pattern_recognition.evaluation.squeeze_momentum_report \
  --market spot --intervals 4h,1h
```

参数：`--data-dir .data --output-dir .data/trade-review --symbols BTCUSDT,ETHUSDT,...`
`--bb-multiple 2.0 --windows 3,5,10 --long-squeeze-bars 8`。

---

## 随机中小市值复核脚本化（2026-12-30，只读探索）

12 币随机中小市值探索已收敛为只读 CLI `evaluation/squeeze_midsmall_report.py`，用于复现
`.data/trade-review/SQUEEZE_MOMENTUM_USDM_4H_MIDSMALL_RANDOM.md/.json`；不改变本计划 Stage 0–4
口径与「明确不做」边界，不新增预注册。

```bash
uv run python -m chart_pattern_recognition.evaluation.squeeze_midsmall_report \
  --data-dir .data --output-dir .data/trade-review --market usdm --interval 4h \
  --seed 20261230 --min-bars 2190 --as-of 2026-12-18 --generated-on 2026-12-30
```

- 分层：`$50–200M`（池 57 选 6）、`$200–500M`（19 选 3）、`$500M–1B`（13 选 3）；固定种子
  `20261230`，同一缓存/种子/快照日下逐项可复现。
- 口径：默认 `ScanSpec()` 指纹 `f001775d9d0b1304`；`挤压释放·持续≥8根 → ATR14上升 · 未来5根`；
  非重叠、全历史（`frozen_at=0`）；事件年取释放根收盘 UTC 年，基线年取 `bar_close` UTC 年。
- 只读边界：仅写 `<output-dir>/<stem>.md/.json`；不写 `evidence/`、不追加 `trials.jsonl`、不改
  `BASE_RATES_PREREGS.json`、不进策略/前端。
