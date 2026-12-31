# 预注册：交易心得 C31/C48 伦敦-纽约交集时段（5m）

**冻结时间**：2026-12-28（v1.1 运行前修订，见文末变更记录）
**研究编号**：`R-NOTES-SESSION-001`
**统计族**：`notes-session`（预算 20，已用 0）
**来源主张**：`.memory/61-claim-ledger-trading-notes.md` C31、C48（关联 C50）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**规则指纹（v1.1）**：

| 臂 | `spec_hash` |
| --- | --- |
| `overlap_long` | `abda574da0b86649` |
| `overlap_bias` | `d31311c930bd4ba8` |
| `extended_long` | `8688270c38303682` |

指纹为下列冻结 JSON 规范化后的 SHA-256 前 16 位；任一参数改动都会产生新指纹，
旧指纹作废并计入新的 `M`。

---

## 一、假设

原文：

- C31：“欧美开盘，往往是行情扩张的时间节点”
- C48：“伦敦与纽约交集时间前后的信号大概率更够盈利”
- C50：“临近 kill 时间段，触发 EMA200、各种高低点到反转，通常可以介入”

**H1（交易性）**：在伦敦与纽约交易时段的交集窗口内持有方向性头寸，扣除 14bp 往返成本后
净期望 > 0，且高于同一天、同长度、非交集窗口的对照收益。

**H2（描述性）**：交集窗口内的 5m 波动率（振幅与绝对收益）高于同日非交集时段。
H2 只做描述与机制旁证，不单独构成 Tier 判定。

原文的“信号”没有给定义。本节用两个可机械执行的代理臂检验：

1. `overlap_long`：交集窗口内无条件做多。
2. `overlap_bias`：交集窗口内按该品种前一完整 UTC 日 K 实体方向交易（衔接
   `R-NOTES-DAILY-BIAS-001` 的偏向定义）。
3. `extended_long`：可选的“前后”读法——交集开始前 60 分钟到结束后 60 分钟做多。

> 本检验测的是**时段本身的方向性漂移**，不是对某个未定义“信号”的背书。
> 若三个臂均为负，只能推出“无条件的交集时段漂移不足以覆盖成本”，不能推出
> “所有基于该时段的信号都无效”。

## 二、冻结口径（不得再改）

### 2.1 市场与数据

| 项 | 取值 |
| --- | --- |
| 市场 | Binance USDM 永续（`Market.USDM`） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、DOGEUSDT |
| 周期 | 5m（方向信号用同品种 1d） |
| 数据源 | `.data/klines/usdm/{symbol}_5m.parquet` 与 `_1d.parquet`，2026-12-28 快照 |
| 交易日窗口 | 2025-02-01 00:00 UTC → 2026-12-18 23:59:59 UTC（UTC 日，按交易日开始时） |
| 日边界 | UTC 00:00 |
| 成本 | 单边手续费 5bp + 单边滑点 2bp，往返 14bp（0.0014），每腿、每笔独立扣减 |
| 资金费 | 不计入（持有约 2–4 小时，影响小于隔夜；方向性影响见第五节） |
| 仓位 | 每腿 1 单位名义本金；篮子 = 四品种等权（各 1/4） |

### 2.2 时段窗口（DST 动态）

对每个 UTC 交易日 `d`：

```
London    = [2025-d 08:00 Europe/London, 2025-d 16:30 Europe/London)
New York  = [d 09:30 America/New_York, d 16:00 America/New_York)
Overlap   = [max(start_L, start_NY), min(end_L, end_NY))    # 换算到 UTC
Extended  = [Overlap.start - 60min, Overlap.end + 60min)
```

- 使用 IANA 时区（`zoneinfo`）自动处理夏令时：冬季交集为 14:30–16:30 UTC，
  夏季为 13:30–15:30 UTC。
- `Overlap` 长度通常为 120 分钟（24 根 5m）；在美英夏令时切换不同步的约 4 周内
  （3 月美国先进入 DST、10 月末英国先退出 DST）为 180 分钟（36 根 5m）。
  `Extended` 在交集两端各加 60 分钟，长度为 240 或 300 分钟。
- 若某日交集为空或窗口跨出 UTC 日，该日跳过。

### 2.3 可交易性过滤

某品种-日在某窗口内可用，必须同时满足：

1. 该 UTC 日 5m K 线根数 ≥ 259（288 根的 90%）；
2. 窗口内每个 5m 槽位（`start, start+5m, ..., end-5m`）都有 K 线，无缺口；
3. 窗口首根与末根存在（首根 `open` 入场、末根 `close` 出场）。

对同一品种-日，处理窗口与对照窗口使用同一套可用性要求；任一所需窗口不满足则
该品种-日从该臂剔除，不补数据、不插值。

### 2.4 收益、对照与 lift

**处理收益**（以 `overlap_long` 为例）：

```
r_treat = close[last_bar_in_overlap] / open[first_bar_in_overlap] - 1 - 0.0014
```

**对照收益**：同一品种-日、同方向、同长度的非交集窗口的平均净收益：

- 对每个交易日，按 30 分钟步长枚举所有起点的同长度窗口（长度 = 当日实际处理长度，
  可能为 2h/3h，扩展臂为 4h/5h），要求 `start + length <= 当日 24:00 UTC`；
- 剔除与处理窗口有交集的候选（相交判定 `start < treat_end and end > treat_start`）；
  对剩余窗口逐一计算同口径净收益并取均值；
- 每个品种-日至少需要 2 个有效对照窗口，否则该品种-日剔除；
- 对照窗口的方向与处理窗口相同（`overlap_bias` 用同一方向）。

```
lift_arm = mean_t(r_treat - r_control)
```

- 篮子：四品种等权；只有四腿在该日全部有效时才进入篮子样本。
- 同时报告每条腿的分品种结果，用于广度检查。

### 2.5 三个臂

| 臂 | 窗口 | 方向 | 对照 |
| --- | --- | --- | --- |
| `overlap_long` | `Overlap` | 恒 `+1` | 同日同长度（2h/3h）非交集滑动窗口 |
| `overlap_bias` | `Overlap` | 各品种前一 UTC 日 K 实体 `sign(close - open)`；`0` 跳过 | 同日同长度非交集滑动窗口、同方向 |
| `extended_long` | `Extended` | 恒 `+1` | 同日同长度（4h/5h）非交集滑动窗口 |

### 2.6 统计方法

| 项 | 取值 |
| --- | --- |
| 主统计 | `mean_net`（处理窗口净收益均值）与配对差 `lift`（处理 − 对照） |
| 分布 | n（交易日数）、均值、中位数、胜率（处理净收益 > 0 占比） |
| 95% CI | block bootstrap，块长 7 个日历日（604,800 秒），以交易日为时间戳；`n_boot = 2000`，`seed = 0`，对 `net` 与 `diff` 分别报告 |
| p 值 | 对配对差 `diff` 做单侧 block bootstrap：`p = (#{bootstrap_mean(diff) <= 0} + 1) / (n_boot + 1)`；即“均值不高于 0”的尾部概率 |
| 多重检验 | 3 个臂同族；BH-FDR 的 `M` 取台账 `notes-session` 的 distinct `spec_hash` 数，初始为 3 |
| 最小样本 | 每臂 `n >= 30`，否则 `INSUFFICIENT` |
| 时间切分 | train：交易日 `< 2026-05-01`；holdout：`>= 2026-05-01` |
| 分品种 | 每个品种的 n、`mean_net`、`lift`、胜率 |
| 描述性 H2 | 每品种-日：交集窗口平均 `(high-low)/close` ÷ 同日非交集窗口平均；报告中位数、IQR、比值 > 1 的日占比，以及平均 `|5m 收益|` 的同比值。不做 Tier 判定 |

### 2.7 Tier 判定（事先写死）

| 条件 | Tier |
| --- | --- |
| `n < 30` | `INSUFFICIENT` |
| `mean_net <= 0` 或 `lift <= 0` | `REJECTED`（进 kill list） |
| `mean_net > 0` 且 `ci_low(net) > 0` 且 `lift > 0` 且 `ci_low(diff) > 0` 且 `p_adj < 0.05` 且 train/holdout 均 > 0 且 4 品种中至少 2 个 `mean_net > 0` | `A` |
| 满足 `mean_net > 0`、`lift > 0`、`p_adj < 0.10`，但未满足 A 的其余条件 | `B` |
| 其余 `n >= 30` 情形 | `C` |

- 只有 `A/B` 才允许进入前向 paper；本轮不产生任何 live 授权。
- 三个臂分别判定；不得把 `overlap_long` 与 `overlap_bias` 的样本合并。

## 三、功效与局限声明

- 窗口内交易每日只发生 1 笔/腿，约 650 个交易日（2025-02-01 → 2026-12-18）。
  交集窗口通常 2 小时（DST 错位期 3 小时），日收益标准差约 0.3%–0.5%；
  14bp 成本相当于其中 30%–45%。若真实漂移 < 0.14%/2h，策略在扣除成本后必然为负。
- 未计资金费；做多永续在正资金费期为负 carry，忽略它会略微高估多头臂结果。
- 未模拟限价单成交、盘口深度与冲击成本；假设所有腿都能在首根开盘与末根收盘按均价成交。
- 5m 数据窗口两端受缓存长度限制（每品种 200,000 根），不外推到 2025-02 之前。
- 本预注册只覆盖“交集时段”主张；C50 的 kill zone、C63 的 8 点入场未纳入。

## 四、复现

```bash
uv run python -m chart_pattern_recognition.evaluation._archive.notes_claims_report --study session
```

输出 `.data/trade-review/NOTES_SESSION.md` 与 `NOTES_SESSION.json`；
证据写入 `evidence/notes_session.json`，台账写入 `evidence/trials.jsonl`。

## 五、冻结参数（指纹计算用）

```json
{
  "version": "notes-session-v1.1",
  "family": "notes-session",
  "market": "usdm",
  "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "DOGEUSDT"],
  "interval": "5m",
  "window_start": "2025-02-01T00:00:00+00:00",
  "window_end": "2026-12-18T23:59:59+00:00",
  "london_tz": "Europe/London",
  "london_start": "08:00",
  "london_end": "16:30",
  "ny_tz": "America/New_York",
  "ny_start": "09:30",
  "ny_end": "16:00",
  "extended_minutes": 60,
  "entry": "first_bar_open",
  "exit": "last_bar_close",
  "fee_side": 0.0005,
  "slippage_side": 0.0002,
  "cost_round_trip": 0.0014,
  "min_day_coverage": 0.9,
  "control_scheme": "same_length_non_overlapping_sliding",
  "control_step_minutes": 30,
  "split_date": "2026-05-01T00:00:00+00:00",
  "block_days": 7,
  "n_boot": 2000,
  "n_perm": 2000,
  "seed": 0,
  "min_samples": 30,
  "arm": "<overlap_long | overlap_bias | extended_long>"
}
```

## 六、当前状态

- 2026-12-28：v1.1 口径冻结，指纹已计算并写入代码；尚未查看任何时段统计。

## 七、变更记录

- **v1 → v1.1（2026-12-28，运行前）**：v1 假设交集窗口恒为 120 分钟、对照窗口
  按 2h/4h 对齐起点就能整除一天。实现与单元测试时发现：美英 DST 错位期间
  （如 2026-03-15）交集为 180 分钟，扩展窗口为 300 分钟，无法按长度整除 UTC 日。
  v1 未产生任何时段观测或结果；运行前将对照窗口改为 30 分钟步长的同长度非交集
  滑动窗口，并把 DST 规则写进冻结参数。`spec_hash` 随之更换：
  `overlap_long` `21d0ecfb3f185e91 → abda574da0b86649`、
  `overlap_bias` `d5da958eb63d4fb4 → d31311c930bd4ba8`、
  `extended_long` `fb74da623986d66d → 8688270c38303682`。
