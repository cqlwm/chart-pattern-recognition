# 评估口径

## 定位

回答唯一一个问题：**某个结构模式是否带来可重复、可交易、扣成本后仍为正的优势。**

本层不产生信号，只产生"证据"。它消费 L3 的折点，产出 `Episode` 表；
L4a / L4b 只负责给 `Episode` 打模式标签，统计与结论全部回到本层。

```
L3 折点 ──┐
ATR/EMA ──┼─→ L4.0 评估底座 ──→ Episode 表 ──→ 统计 / lift / 闸门
          │                            ↑
          └──────── L4a 规则形态 ──────┤ 只打标签，不算收益
                    L4b 相似性 ────────┘
```

**模式无权自己计算收益。** 它只能给已经算好收益的 `Episode` 打标签，这是防止
"用同一段代码既定义模式又定义成败"的唯一手段。

## 一、两层标签，严禁混用

| | 标签层（label） | 验证层（validation） |
| --- | --- | --- |
| 目的 | 模式发现、kNN 目标变量 | 判断能否交易 |
| 入场 | `close[confirm_index]` | `close[confirm_index]` |
| 出场 | 下一个 `confirm_index`（结构边界） | 三重屏障，见第三节 |
| 止损 | 无 | ATR 屏障 |
| 成本 | 不计 | 计 |
| 覆盖 | 所有已确认段 | 所有已确认段 |
| 输出 | `label_atr`、`label_sign` | `r_net`、`outcome` |

两层用的是同一批样本、同一个入场价，唯一区别是**出场规则**。这让"预测力"与
"可交易性"可以分开归因。

诊断规则：

| 标签层 | 验证层 | 结论 |
| --- | --- | --- |
| 有 edge | 有 edge | 形态有效，可进入执行研究 |
| 有 edge | 无 edge | 预测力真实，但被出场规则吃掉 → 改出场 |
| 无 edge | 有 edge | 标签定义错了，先查标签 |
| 无 edge | 无 edge | 形态无效 |

## 二、Episode（评估底座的核心实体）

一个已确认段 = 一个 episode = 一行样本。段边界由 `confirm_index` 决定，
因此**样本天然非重叠**——这是本框架最重要的统计优势，任何改动都不得破坏它。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| symbol / interval | str | 交易对与周期 |
| episode_id | str | `{symbol}:{interval}:{confirm_index}`，幂等主键 |
| pivot_index / pivot_kind | int / PivotKind | 被确认折点的位置与类型 |
| confirm_index | int | 段起点 = 入场根 |
| direction | int | `-pivot_kind`（低点确认 → 做多） |
| entry_price | float | `close[confirm_index]`，**恒有值** |
| atr_at_entry | float | 入场根 ATR，即风险单位与归一化分母 |
| segment_bars | int \| None | 段长（到下一个确认根）；未平仓为 None |
| tp_price / sl_price | float \| None | 屏障价位；未平仓为 None |
| outcome | Outcome | `TARGET` / `STOP` / `TIMEOUT` / `UNRESOLVED` |
| exit_index / exit_price | int \| None / float \| None | 出场位置与价格 |
| r_gross / r_net | float \| None | 毛 / 净 R，见第四节 |
| mfe_atr / mae_atr | float \| None | 段内最大有利 / 不利偏移（ATR 计，含入场根） |
| label_atr / label_sign | float \| None / int \| None | 结构标签，见第五节 |
| regime | str | 见第六节，格式 `{vol}/{trend}` |

不变式：

1. `episode_id` 唯一；同一 `(symbol, interval, confirm_index)` 只产一行。
2. `outcome == UNRESOLVED` 当且仅当没有下一个确认根；此时 `segment_bars / tp_price /
   sl_price / exit_* / r_* / mfe / mae / label_*` 全为 None。
3. 已判定时 `confirm_index < exit_index <= confirm_index + segment_bars`。
4. `label_atr` 与 `label_sign` 对已判定段恒有值；符号为 0 时 `label_sign` 为 None。
5. 相邻 episode 首尾衔接：`episode[k].confirm_index + segment_bars ==
   episode[k+1].confirm_index`。

## 三、三重屏障

风险单位固定为**入场根的 1 个 ATR**，不依赖任何策略止损：

```
tp_price = entry + direction * tp_atr * ATR
sl_price = entry - direction * sl_atr * ATR
vertical = 下一个 confirm_index（结构段末）
```

从入场后一根开始逐根判定，先到者为准：

| 结果 | 条件 |
| --- | --- |
| `TARGET` | 触及 `tp_price` |
| `STOP` | 触及 `sl_price` |
| `TIMEOUT` | 到段末都未触及，按 `close[boundary]` 出场 |
| `UNRESOLVED` | 没有下一个确认根 |

两条判定规则是硬约定：

1. **同一根同时触及止盈与止损时，按止损成交。** 没有分笔数据就无法知道先后，
   取保守假设。
2. **按屏障价成交。** 这是乐观假设：真实跳空会以更差价格成交。`mae_atr` 与
   `mfe_atr` 用来观察这个偏差有多大。

默认 `tp_atr = 2.0`、`sl_atr = 1.0`，是**临时值**，不代表任何结论；
屏障宽度必须作为敏感性分析项报告，不得只报一档。

## 四、R 倍数

```
r_gross = direction * (exit_price - entry_price) / ATR
cost_price = entry_price * (2 * fee + 2 * slippage)
r_net = r_gross - cost_price / ATR
```

- `fee` 默认 `0.0005`（taker），`slippage` 默认 `0.0002`（单边）
- 所有统计一律使用 `r_net`；`r_gross` 只用于诊断成本占比

> **成本以 R 计，不随屏障放宽而下降。** 因为风险单位是 1 ATR，而成本是价格的
> 固定比例。ATR/价格 越小，成本占比越高。BTC 1h 上 ATR ≈ 价格的 0.66%，
> 往返成本 ≈ 0.21R。这是 1h 周期的结构性门槛，换周期比调参数更有效。

**2026-12-08 修正**：上面最后一句只在“入场本身有毛边”时成立。成本随止损放宽
而下降（`c_R ∝ 1 / stop_atr`），但**毛 R 不会因此上升**；零期望的入场在任何
止损宽度下都仍是负的。定量曲面见 `.memory/45-cost-frontier.md`
（`cost-frontier-v1`），代数与仓位口径见 `.memory/44-trading-system.md`。

## 五、标签层

```
label_atr = direction * (close[boundary] - entry_price) / ATR
label_sign = sign(label_atr)   # 0 → None
```

- 用 `close[confirm_index]` 而非 `pivot.price`：后者是过去的极值，不可能成交。
- 不使用任何屏障，因此它回答的是"这段结构本身朝哪走、走多远"，与出场规则无关。
- `label_sign` 是 kNN / 分类的离散目标，`label_atr` 是连续目标；两者同时落库。

## 六、regime 标注

只取两维，均为**因果可算**（只用 `confirm_index` 及之前的数据）：

| 维度 | 定义 | 取值 |
| --- | --- | --- |
| vol | `atr / close` 在**过去 500 根**中的分位 | `vol_low` / `vol_mid` / `vol_high` / `vol_na` |
| trend | `close` 相对 EMA200 的位置 | `above` / `below` / `trend_na` |

`vol_na` = 回溯窗口内没有有效样本；`trend_na` = 未传入 EMA 或仍为 NaN。

分位窗口严格不含当前根，否则 regime 本身带未来信息。EMA 由 `core/atr.py` 的
`ema_series` 计算后传入，评估层不 import 指标层。

## 七、基线

**基线 = 同一 symbol × interval × 时间段 × regime 格子内，全部已判定的 episode。**

因为每段都是一笔假设性交易，基线天然覆盖全样本，不存在"门禁未通过"的空洞。
形态的价值只能表示为相对基线的增量：

```
lift = E[r_net | pattern] - E[r_net | baseline]
```

没有基线的"胜率 73%"不是证据。

基线的硬性要求：

1. 与形态样本**同时间段、同品种、同周期、同 regime**。
2. 使用同一套 `r_net` 口径（同屏障、同费率、同滑点）。
3. 必须给出去掉形态过滤后的原始分布（均值、中位数、胜率、n），而不只是均值。

## 八、统计报告口径

| 指标 | 要求 |
| --- | --- |
| `n` | 必须给；`n < 30` 只输出"样本不足"，不下结论 |
| 均值 / 中位数 `r_net` | 两者都给，均值单独会掩盖尾部 |
| 胜率 | 仅作参考，不得作为结论 |
| `lift` | 相对同格子基线的差值 |
| 95% CI | circular block bootstrap；块长以**样本**计，默认 1 |
| `p` | 置换检验（打乱标签重算 lift），报告校正后 p |

**多重检验**：必须记录累计尝试过的形态数 `M`，并用 Bonferroni 或 BH-FDR 校正。
屏障宽度、K、阈值这些调参项也要计入 `M`。

## 九、独立性与去重

- 一个段一个 episode，天然不重叠。
- 模式标签的锚点固定为 `as_of_index == confirm_index`，一段内唯一，禁止滑窗多次取样。
- 若同一形态命中连续多段，需报告"相邻命中占比"：该比例高时有效样本量接近独立段数。

## 十、时间切分

| 集合 | 规则 |
| --- | --- |
| train | 按时间前 70% |
| holdout | 后 30%，**只允许看一次** |
| walk-forward | 参数与阈值只允许在滚动窗口内选择 |
| embargo | 切分点前后各留 `max(segment_bars)` 根隔离带 |

## 十一、go/no-go 闸门

| 闸门 | 条件 | 不通过的含义 |
| --- | --- | --- |
| G1 | 全样本 `E[r_net] > 0` | 结构信号在该市场无优势，形态择时救不回来 |
| G2 | 至少 2 个 regime 格子 `E[r_net] > 0` | 优势只存在于单一环境，大概率过拟合 |
| G3 | ≥ 2 个 symbol 符号一致 | 单品种结果不可外推 |
| G4 | 1h 与 4h 符号一致 | 结果由单周期噪音驱动 |
| G5 | train 与 holdout 的 `E[r_net]` 差 < 0.2R | 参数不稳，先解决稳定性 |

**G1/G3 任一不通过即停止 L4 工作**，转而处理周期选择、屏障口径或市场选择。

## 十二、已确定的语义决策

| 决策 | 结论 | 理由 |
| --- | --- | --- |
| 样本单位 | 一个已确认段 = 一行 | 非重叠，绕开近邻自相关 |
| 入场价 | `confirm_index` 根收盘价 | `pivot.price` 是过去极值，不可成交 |
| 风险单位 | 入场根 1 个 ATR | 跨品种、跨波动率可比；不依赖策略止损 |
| 出场 | 三重屏障，段末为垂直屏障 | 自定规则，不复刻任何外部策略 |
| 同根双触发 | 按止损成交 | 无分笔数据，取保守 |
| 成交价 | 屏障价 | 乐观假设，用 MFE/MAE 观察偏差 |
| 末段 | `UNRESOLVED`，统计排除 | 无下一个确认根，收益未知 |
| 统计口径 | 只用 `r_net` | `r_gross` 仅供诊断成本占比 |
| 模式职责 | 只打标签，不算收益 | 防止模式与成败互相定义 |
| 显著性 | 必须报 `n`、CI、校正后 `p`、`M` | 无 CI 的 lift 无法区分信号与噪音 |

## 十三、实现与测试

```
evaluation/
  episodes.py     # 已实现：段 → Episode（纯函数，输入 df + pivots + atr + ema）
  stats.py        # 已实现：分布 / bootstrap CI / lift / 置换检验（纯函数）
  pattern_exits.py # 已实现：形态 × 出场模式聚合（纯函数）
  pattern_report.py # 已实现：读取 .data 缓存并打印 L4c 报告
  history.py      # 已实现：分页拉取 + parquet 缓存（唯一有 IO 的模块）
```

`episodes.py` / `stats.py` 与 IO 解耦，测试用手工构造的 DataFrame 与浮点序列。
`stats.py` 只接受**已过滤**的 `r_net` 序列（已判定段），不感知 Episode 类型。
`history.py` 允许 import `market.binance`（行情客户端），但评估层不得 import `server.app`。

### 语料库（`history.py`）

- 缓存按 `{symbol}_{interval}.parquet`，`time` 为 UTC 秒，与全项目口径一致。
- 缓存被当作**已覆盖区间** `[min_time, max_time]`：请求超出两端时只补缺口。
  该模型依赖交易所数据连续；遇到数据空洞需改成显式空洞检测。
- 分页游标 = 上一页最后一根时间 + 一个周期，`page_limit` 上限 1000。
- 写入用临时文件再 `replace`，中断不会留下半个缓存。
- 拉取失败收敛为 `BinanceError`，评估层不吞异常——语料缺口必须暴露。

### 必测场景

| 场景 | 用例 |
| --- | --- |
| 正常路径 | 三种 outcome 各构造一条，`r_net` 与手算一致 |
| 边界：同根双触发 | 同一根触及两侧屏障 → `STOP` |
| 边界：超时 | 未触及屏障 → 段末收盘价出场 |
| 边界：末段 | 无下一个确认根 → `UNRESOLVED`，收益字段全 None |
| 边界：屏障宽度 | 改 `tp_atr` / `sl_atr` 后屏障价与结果随之变化 |
| 空值 | 空 pivots / 单折点 → 空表 |
| 幂等 | 同一输入重复生成，`episode_id` 与结果一致 |
| 隔离 | 不同 symbol / interval 的 episode 不得混行 |
| 非重叠 | 相邻 episode 首尾衔接 |
| 统计 | 已知小样本的均值、CI、lift 与手算一致 |
| 时间切分 | embargo 内的 episode 不出现在 train 或 holdout |
| 语料库 | 分页游标前进、缓存命中不触网、只补头尾缺口 |

## 附：首个真实基线（BTCUSDT 1h，2023-10-01 ~ 2026-10-24）

586 个已判定段，默认屏障 2:1：

| 指标 | 值 |
| --- | --- |
| outcome | stop 381 / target 199 / timeout 6 |
| `r_net` | 均值 **-0.223**，中位数 -1.157，胜率 0.34，CI [-0.337, -0.102] |
| `label_atr` | 均值 **+0.746**，中位数 -1.043，正比例 0.38 |
| 成本 | 0.21R / 笔 |
| 全段 MAE | 中位数 2.22 ATR，p90 4.83 ATR |

### 八品种池化（1h，同期，4,873 段）

| 品种 | n | 均值 | 中位数 | 胜率 |
| --- | --- | --- | --- | --- |
| BTC / ETH / SOL / BNB | 586 / 604 / 602 / 631 | -0.223 / -0.197 / -0.101 / -0.200 | ≈ -1.1 | 0.32–0.34 |
| XRP / DOGE / ADA / LINK | 588 / 605 / 610 / 647 | -0.125 / -0.050 / -0.043 / -0.150 | ≈ -1.1 | 0.32–0.36 |

池化：`n = 4873`，均值 **-0.136**，CI [-0.174, -0.096]，**0/8 品种为正**。

屏障敏感性（池化）：`(tp,sl)` 取 (2,1)/(1,1)/(1,2)/(1,3) 均值分别为
-0.136 / -0.140 / -0.133 / -0.142。**方向反过来也不行**：`(1,2)` 胜率 0.67、
中位数 +0.805，均值仍是 -0.133。毛期望在各形态下都接近 0，净值为负几乎全部来自成本。

### 三条结论

1. **方向命中率 38%**（`label_atr > 0` 的比例）。信号在段级尺度上是**反预测**的，
   正均值完全由少数大赢家贡献（前 5% 贡献约 175% 的总收益，后 50% 均值 -2.97 ATR）。
   因此形态研究的目标不是"提高胜率"，而是找到命中率 > 50% 且幅度不塌的子集。
2. **换周期无效**。4h 上 MAE 中位数、收益集中度、中位数 R 与 1h 几乎相同，
   只有成本从 0.21R 降到 0.10R。ATR 归一化让结果尺度不变。
3. **不要用段长做条件**。按本段长度分层，"长段"均值 +0.201、短段 -0.513，跨度 0.714，
   看起来很诱人——但段长要到段末才知道，是纯回溯。改用**上一段**长度（入场时已知）
   后跨度塌到 0.072。这是本项目最容易踩的陷阱，任何新条件变量都必须先自问
   "这个值在 confirm_index 那一刻是否已知"。

G1 / G3 均不通过。继续做 L4 的前提是先把闸门改成"lift 超过成本 + 多重检验校正"，
并以**命中率**（而非 `r_net` 均值）作为形态的第一评估指标——因为 `r_net` 被屏障形状
和尾部主导，命中率才是结构方向信息量的直接度量。

## 十四、L4c 交易计划评估

L4c 引入“结构止损 + 分层止盈 + 跟踪退出”后，不能直接复用单屏障的 `Episode`：
分层成交、保本移动与 runner 跟踪需要逐笔成交序列。评估层因此新增
`evaluation/pattern_exits.py`，消费 `TradeResult`，口径如下。

### 样本定义

- 只评估 `status == confirmed` 且 `confirmed_at_index is not None` 的形态。
- 入场 = `close[confirmed_at_index]`，方向由形态给出（看涨 +1 / 看跌 -1）。
- 同一形态、同一入场，比较不同出场模式；**入场必须完全相同**，否则无法归因。
- 一个形态 = 一个样本；同一形态不因出场模式不同而重复计入统计基数。

### 出场模式

| 模式 | 说明 |
| --- | --- |
| `fixed_1r` / `fixed_2r` | 同入场的固定 ATR 单屏障，作基线 |
| `structure_ladder` | 结构止损 + TP1/TP2 + runner 保本/跟踪 |
| `structure_single` | 结构止损 + 单一结构目标，用于拆解分层贡献 |

### 指标

| 指标 | 要求 |
| --- | --- |
| `n` | 必须给；`n < 30` 只报“样本不足” |
| TP1 / TP2 命中率 | 分层模式必须单独报，不能只报最终胜率 |
| `r_net` 均值 / 中位数 | 两者都给；权重按成交份额 |
| 胜率 | 仅作参考 |
| MFE 捕获率 | `max(r_gross, 0) / mfe_atr` 的均值，亏损单记 0 |
| 出场原因分布 | stop / breakeven / tp1 / tp2 / trail / timeout |
| 95% CI | 对 `r_net` 做 bootstrap，块长默认 1 |
| 多重检验 | `M` 计入形态 × 入场 × 出场模式；报告校正后 p |

### 与固定 ATR 的对照

结构出场必须和**同入场、同成本**的固定 ATR 出场比较，不能用不同样本的“2:1 基线”冒充。
至少报告：

- `fixed_1r`：TP 1 ATR / SL 1 ATR
- `fixed_2r`：TP 2 ATR / SL 1 ATR
- `structure_ladder`
- 若结构止损距离不是 1 ATR，额外报 `r_risk = PnL / (entry - stop)`，避免只看 ATR 归一化。

### 时点与独立性

- 所有结构位必须满足 `confirm_index <= entry_index`；回抽高低点只能在回抽收盘后使用。
- 时间边界 = `min(下一个折点 confirm_index, entry_index + max_hold_bars)`。
- 同一形态只产生一个样本；不允许在持仓期间滑动窗口重复取样。
- 若同一形态在相邻段重复命中，报告“相邻命中占比”，提示有效独立样本量。

### 结论口径

结构出场的第一目标是**提高命中率与 MFE 捕获率**，不是单纯拉高平均 R。
若结构出场的 `r_net` 均值没有超过固定 ATR，但 TP1 命中率与 MFE 捕获率显著更高，
应把它视为风险更平滑的变体，而不是“更赚钱的形态”。

### 入场变体矩阵

入场与出场必须分开归因，矩阵口径：

| 维度 | 取值 |
| --- | --- |
| 入场 | `breakout / retest_neckline / retest_continuation / alpha_retest / alpha_resumption` |
| 出场 | `fixed_1r / fixed_2r / structure_ladder` |
| 形态 | 双顶 / 双底（当前） |

指标：

- **fill rate**：某入场模式触发次数 / 该形态机会数。未触发必须计入分母，不能只统计成交样本。
- `n`：触发后的样本数；`n < 30` 只报样本不足。
- `r_net` 均值/中位数、胜率、TP1/TP2 命中率、MFE 捕获率。
- 按 `entry × exit` 分组，**同一入场**下比较不同出场；不能拿不同入场的样本互相比。
- train/holdout 按形态整体切分，同一形态的三种出场不得跨集合。
- `M` 计入形态 × 入场 × 出场；报告校正后 p 或至少标注未校正。

判读：

1. 先看 fill rate。alpha 回抽/回落可能长期不触发，低 fill rate 的高均值没有意义。
2. 再看同一入场下，结构出场是否优于固定 ATR；若没有，说明该入场的瓶颈在止损/目标形状。
3. 最后看 holdout。若 train 与 holdout 符号相反，视为未验证，不得上线。

### 首轮入场 × 出场矩阵结果（2026-10-25）

数据：9 个缓存文件（8 品种 1h + BTC 4h），214 个双顶/双底，1070 个形态×入场机会，
2643 个形态×入场×出场样本。

| 入场 | fill rate | structure_ladder 全样本均值 | train 70% | holdout 30% |
| --- | --- | --- | --- | --- |
| breakout | 100.0% | **+0.053R** | +0.191 | -0.264 |
| retest_neckline | 85.0% | +0.030R | +0.130 | -0.200 |
| retest_continuation | 60.3% | +0.007R | -0.010 | +0.040（n=34） |
| alpha_retest | 90.7% | -0.228R | -0.190 | -0.320 |
| alpha_resumption | 75.7% | -0.176R | -0.160 | -0.220 |

结论：

1. **breakout 的结构出场仍是全样本最好的组合，但没有通过 holdout**；train +0.191、
   holdout -0.264，差距 0.455R，超过 G5 的 0.2R 阈值。
2. **retest_neckline 略低于 breakout**，但 train/holdout 同样符号反转。
3. **retest_continuation 的 holdout 为正（+0.040R），但 n=34、train 为负**，不构成证据。
4. **AlphaTrend 回抽/回落（alpha_retest / alpha_resumption）全样本与 train/holdout 均为负**，
   不应作为默认入场；它们更适合作为方向过滤或失效条件，而不是入场触发。
5. 当前瓶颈不在入场/出场的组合数量，而在形态本身与 regime；下一步应按 regime/品种/
   周期分层并做 walk-forward，而不是继续增加入场变体。

### 首轮 regime 分层 walk-forward 结果（2026-10-25）

配置：expanding train=365d，test=180d，step=180d，按 `vol × trend` regime 在训练窗内选
入场×出场（训练 n>=10 且均值>=0），测试窗只评估。baseline = 同窗口/同 regime 的
`breakout × structure_ladder`。

| 指标 | selected | baseline |
| --- | --- | --- |
| n | 86 | 114 |
| mean r_net | **-0.041R** | +0.001R |
| median | +0.367R | +0.481R |
| win rate | 54.7% | 66.7% |
| 95% CI | [-0.394, +0.321] | [-0.298, +0.321] |

结论：

1. **按 regime 选择策略没有跑赢简单基线**：selected 均值 -0.041R，baseline +0.001R；
   胜率 54.7% vs 66.7%。
2. 选择频繁在 `breakout×structure`、`breakout×fixed_2r`、`alpha_resumption×...` 之间切换，
   训练均值高（常见 +0.6~+1.0）但测试均值经常转负，是典型的选择过拟合。
3. 分 regime 看，`vol_mid/above`、`vol_mid/below`、`vol_high/below` 的基线为正；
   但除 `vol_mid/below`（n=31）外样本都 <30，且 selected 在这些格子没有更好。
4. **regime 分层不能修复形态本身的弱 edge**；继续调 regime 切分/窗口只是在同一份数据上
   做更多选择。下一步应换更高周期/趋势过滤/形态定义，或扩大样本，而不是继续增加条件。

## 十五、P0：as-of 快照与回放审计

P0 不产生信号、不计算 R、不判断 setup 是否可交易；它只建立后续所有阶段都必须站立的
**事实地基**与**反未来函数审计**。

### 快照的定位

- `MarketSnapshot` 是描述性的：结构状态、regime、关键位、形态状态、数据质量。
- P0 只收 `confirmed` 折点与 `confirmed` 形态；未确认折点的价格是整段极值，可能被
  未来 K 线改写，不能作为 as-of 事实。`forming` 字段保留，但 P0 恒为 None。
- 它不能作为证据行，也不能直接授权交易；证据仍只能由 `evaluation/` 的 Episode + 基线
  + CI 产生。
- 快照里的 `regime` 与 `research/episodes.py` 的 `regime` 必须同口径：
  `atr/close` 在**过去 500 根**中的分位（不含当前根）+ EMA200 上下方。
  P0 允许实现落在 `analysis/snapshot.py`，但口径变更必须同步两处，并由测试锁住。

### 回放审计铁律

对每个采样下标 `i`：

1. 用**全历史行情**计算指标、折点与形态，但 `settled_index = i`；
2. `build_snapshot(..., as_of_index=i)`；
3. 把 `i` 之后的 K 线替换成极端值（未来污染），重复 1–2；
4. 两次快照的 `snapshot_to_dict` 必须完全相等。

任何差异都视为未来函数，必须修复后才能进入 P1。审计必须走“全历史输入 + 内部过滤”
路径，不能只用 `df.iloc[:i+1]` 重算——后者会把泄漏藏在输入切片里。

### 决策日志

P0 只记录 `no_trade` / `watch` / `trade`、理由、快照哈希与证据引用（P0 为空）。
日志是 append-only JSONL；`decision_id` 由
`symbol:interval:as_of_index:action:snapshot_hash` 稳定生成。

### P1 准入条件

| 条件 | 要求 |
| --- | --- |
| 回放 | 至少覆盖 3 个品种 × 1h/4h 的采样点，全部通过未来污染审计 |
| 数据质量 | warmup、ATR/EMA 未就绪时显式输出 `na` / None，不抛异常也不伪装 |
| 快照稳定 | 同一输入重复运行，`snapshot_hash` 完全一致 |
| 日志 | 同一决策重复写入的 `decision_id` 稳定；坏行读取报错 |
| 边界 | 不产生任何入场、收益或“建议”字段 |

> P0 不追求“有用信号”。它的成功标准是：**以后任何一个快照字段被问“当时知道吗”，
> 都能用一条 replay 测试回答“知道”。**

## 十六、行情概览（事实面）

行情概览把 symbol 的 1d/4h/1h/15m/5m 五个周期接到 API 与页面，**只描述事实，不产生证据、不产生交易卡、不提供建议**。

### 输出契约

- 固定五行，每行独立 as-of（该周期最后一根已收盘 K 线）；不同周期不共享时间戳。
- 每行：bar 涨跌/振幅/ATR(8)、AlphaTrend 多头/空头段与触及、EMA200 位置与 zigzag 交叉、
  zigzag 结构与未确认折点、confirmed 形态、关键位、数据质量与 stale/warning。
- 顶层 `key_levels`：跨周期平铺关键位表（价格 / 周期 / 类型 / 来源 / 距现价 / 形成时间 /
  突破时间），来源为 confirmed Zigzag 折点（含被收盘突破翻转的高/低点）、AlphaValue、EMA200；
  `reference_price` 为 5m as-of 收盘价，5m 失败时为 None 且距离为空。
- `forming` 折点显式标记未确认、可能变化；confirmed 结构与关键位只来自快照/确认折点。
- `/api/overview` 只读：不写决策日志、不改状态；单周期失败为该行 error，其余行正常。

### 验收标准

| 条件 | 要求 |
| --- | --- |
| 五行 | 固定 1d/4h/1h/15m/5m，顺序稳定 |
| 关键位表 | 平铺行含价格/周期/类型/来源/距现价/形成时间/突破时间；前高突破→潜在支撑、前低跌破→潜在阻力；按 abs(distance_pct) 升序；5m 失败时 reference_price=None |
| as-of | 每行 `as_of_index` 与 `quality.bars` 一致；未来污染不改变结果 |
| 失败隔离 | 单周期 `BinanceError`/`ValueError` 只影响该行；symbol/market 非法 422 |
| 解耦 | 概览请求失败不影响图表渲染；切图表周期不重新请求概览 |
| 前端 | `npm run typecheck` 与 `npm run build` 通过；不显示胜率/置信度 |
| 边界 | 不出现 action / entry / stop / target / size / 建议 |

> 行情概览的价值是让“当时事实是什么”一眼可见，而不是把判断换一个字段名。

## 十七、P2：Setup 证据闸门

P2 注册三个 pivot-anchored setup，用与 P0/P1 相同的 `r_net` 口径评估；结论写入
`evidence/setup_evidence.json`。P2 不接前端、不改 `/api/overview`。

### Setup 与基线

| Setup | 假设 | 方向 |
| --- | --- | --- |
| `S1_TREND_PULLBACK` | 趋势中的已确认回撤折点，顺趋势入场 | `-pivot.kind` |
| `S2_RANGE_REVERSAL` | 区间边界附近的已确认折点，向区间内入场 | `-pivot.kind` |
| `S3_RANGE_BREAKOUT` | 区间边界被收盘突破，顺突破入场 | `+pivot.kind` |

- 基线 = 同 `symbol × interval × pivot_kind × direction` 的全部已判定 episode；
  不使用 setup 条件过滤。
- setup 与基线必须使用同一屏障（默认 2:1）、同一费率/滑点、同一时间段。
- 一个折点最多一个同方向样本；未判定 episode 不进入统计。

### 指标

| 指标 | 要求 |
| --- | --- |
| `n / baseline_n` | 必须给；`n < 30` 只报样本不足 |
| `mean / median r_net` | 两者都给；成本已计入 |
| `win_rate` | `r_net > 0` 的比例 |
| `direction_hit` | `label_sign == 1` 的比例，与 win_rate 分开 |
| `lift` | setup 均值 - 同方向同折点类型基线均值 |
| 95% CI | setup 与基线各自 bootstrap CI |
| `p_value` | 置换检验；主检验按 `M = n>=30 的 setup 数` 做 BH-FDR |
| train / holdout | 按 `trigger_time` 前 70% / 后 30%；两者均值都要报 |
| 符号一致性 | 有样本的 symbol 中均值为正的比例 |
| 周期一致性 | 1h 与 4h 都有样本时，均值符号必须一致 |

### Tier 与 kill list

| Tier | 条件 | 用途 |
| --- | --- | --- |
| A | `n/baseline_n >= 30`；`mean > 0`；`lift > 0`；`p_adj < 0.05`；train/holdout 均值都 > 0；正 symbol 占比 >= 0.5；1h/4h 同号 | 可进入 P3 交易卡 |
| B | 满足 A 的样本与均值条件，但 `p_adj < 0.10` 或广度/周期一致性不足 | 小仓/paper，不默认上线 |
| C | `n >= 30` 但未达 B | 仅描述，不进入 P3 |
| REJECTED | `n >= 30` 且 `mean <= 0` 或 `lift <= 0` | 进 kill list，停止该假设 |
| INSUFFICIENT | `n < 30` | 不结论，不 kill，等更多样本 |

- 主检验只包含 `n >= 30` 的 setup；regime 分层与单品种结果只作探索性报告，不参与 Tier。
- 任何参数调整都视为新 setup 版本，必须重新走 P2；不得在同一份数据上改阈值再宣称通过。
- 没有 Tier A/B 时，P3-live 不得开始；P3-paper 只用于流程验证与案例 fixture。
  继续做的是扩大样本、换周期或换假设，而不是调参。

### 验收标准

| 条件 | 要求 |
| --- | --- |
| 可复现 | `uv run python -m chart_pattern_recognition.evaluation.setup_report` 生成同一份 JSON |
| 因果 | setup 触发只用 `confirm_index` 及之前的数据；基线同口径 |
| 统计 | 每个 setup 有 n、CI、lift、p_adj、train/holdout、符号/周期一致性 |
| 结论 | 明确列出 Tier A/B/C/REJECTED/INSUFFICIENT 与 kill list |
| 边界 | P2 不修改 `/api/overview`、前端与任何交易动作 |

### 首轮结果（2026-10-28）

数据：`.data` 9 个缓存文件（8 品种 1h + BTC 4h），区间 2023-10-01 ~ 2026-10-24；
屏障 2:1，成本 0.0005 手续费 + 0.0002 单边滑点。`primary M = 2`。

| setup | n | baseline n | mean R | lift | p_adj | train | holdout | Tier |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S1_TREND_PULLBACK | 1372 | 5032 | -0.127 | +0.007 | 0.860 | -0.113 | -0.160 | REJECTED |
| S2_RANGE_REVERSAL | 439 | 5032 | -0.066 | +0.068 | 0.684 | -0.069 | -0.058 | REJECTED |
| S3_RANGE_BREAKOUT | 11 | 3053 | +0.523 | +0.649 | 1.000 | +1.031 | -0.364 | INSUFFICIENT |

结论：

1. **S1/S2 的 lift 为正但绝对期望为负**：baseline 均值 -0.134，S1 -0.127、S2 -0.066；
   相对基线略好，但扣成本后仍亏损。**lift 不能替代绝对净期望**。
2. **S1/S2 的 p_adj 远高于 0.10**，且 S1 的 8 个品种全部为负；不构成证据。
3. **S3 样本只有 11 条**：均值 +0.523 看似诱人，但 CI [-0.299, +1.341]，
   train +1.031 / holdout -0.364；这是“少数大赢家 + 样本外反转”的典型形态，
   **不得调参去救**。
4. 本轮无 Tier A/B；P3-live 不启动（P3-paper 只用于流程验证）。下一步是扩大样本、换周期/换假设，而不是在同一份
   数据上改 `range_lookback`、`boundary_tolerance_atr` 或屏障宽度。
5. 证据已落盘 `evidence/setup_evidence.json`；`generated_at` 是运行时间，证据行本身
   可复现。

### 扩展窗口结果（2026-10-31）

数据：8 品种 × 1h/4h，2018-01-01 ~ 2026-10-24；15m 仅用于复盘，不计入证据。
样本 5526 行，`primary M = 3`。

| setup | n | baseline n | mean R | lift | p_adj | train | holdout | Tier |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S1_TREND_PULLBACK | 4255 | 15459 | -0.123 | +0.014 | 0.543 | -0.098 | -0.180 | REJECTED |
| S2_RANGE_REVERSAL | 1236 | 15459 | -0.244 | -0.107 | 0.036 | -0.301 | -0.110 | REJECTED |
| S3_RANGE_BREAKOUT | 35 | 11246 | +0.383 | +0.550 | 0.036 | +0.318 | +0.523 | B |

1. S1/S2 扩样本后仍为负，kill list 不变；S2 的 `mixed/inside` 分层也转为负且 CI 不跨 0。
2. S3 从 `INSUFFICIENT` 升到 `B`：p_adj 0.036、lift +0.550、train/holdout 同为正。
   但 **CI [-0.062, +0.876] 仍跨 0、中位数 -0.608、周期一致性不足、8 品种只有 6 个为正**，
   属于“右尾驱动”的 B 级，不是 A 级；只能小仓 / paper。
3. 扩样本前 S3 的 holdout 为 -0.364，扩样本后为 +0.523；这变化本身说明 11 笔时
   的结论不稳定，不能拿旧窗口当证据。
4. 证据已重写 `evidence/setup_evidence.json` 与 `evidence/samples/*.jsonl`；
   `trials.jsonl` 同一 spec 重跑不增加 M。

### 逐笔复盘（2026-10-31，35 笔）

```bash
uv run python -m chart_pattern_recognition.evaluation.trade_review
```

读 `evidence/samples/S3_RANGE_BREAKOUT.jsonl` + `.data/*.parquet`，写
`.data/trade-review/S3_RANGE_BREAKOUT.md/.json`。35 笔的结论：

1. **规则没有误触发**：9 项核对（S3 复现、state、宽度、位置、突破缓冲、入场价、
   1/2 ATR 屏障、触发根锚定、extras 一致）全部通过。
2. **入场位置**：边界外 0.26–4.37 ATR（中位 0.68），12 笔超过 1 ATR；
   首个越界收盘到入场大多只滞后 0–1 根，折点确认本身发生在突破后。
3. **止损与区间不匹配**：23/35 笔的 1 ATR 止损整体落在区间内部；33/35 笔的区间极值
   年龄 >100 根（79–518），16/35 笔区间宽度 ≥8 ATR（1.7–18.7）；2 ATR 目标只覆盖
   测量幅度的一小部分。
4. **亏损归因**：14/18 笔由影线触发止损，9/18 笔先收盘收回区间，13/18 笔段末方向不利；
   亏损 MFE 上限 1.75 ATR，盈利 MFE 下限 2.07 ATR。
5. **盈利归因**：17 笔盈利的 MFE 2.07–5.81 ATR；突破后立即跟随的样本占多数。
6. **结论**：问题不在 S3 触发条件，而在“固定 1/2 ATR 括号”与“宽区间、老区间”不匹配。
   复盘只描述，不调参、不改 Tier；任何改法必须作为新 spec 重新走证据流程。

### 出场对照（2026-10-31，35 笔）

```bash
uv run python -m chart_pattern_recognition.evaluation.exit_variants
```

同一入场、同一行情，只改 SL/TP；最大持仓 72 根，超过原段末继续计算，仅诊断。

| 变体 | 均值 R | 中位 R | 胜率 | 说明 |
| --- | --- | --- | --- | --- |
| `fixed_1_2` | +0.385 | -0.526 | 49% | 当前口径，右尾驱动 |
| `fixed_1p5_2` | +0.588 | +1.856 | 63% | 加宽止损，中位数转正 |
| `fixed_1p5_3` | +0.802 | +2.829 | 54% | 均值最高 |
| `fixed_1_3` | +0.528 | -1.022 | 40% | 只加宽目标不成立 |
| `fixed_1p5_partial_trail` | +0.676 | +1.453 | 63% | 半仓 2 ATR + 余仓跟踪 |
| `fixed_1_2_reentry` | +0.199 | -0.579 | 40% | 收回退出砍掉赢家 |
| `struct_2` | +0.214 | -0.607 | 43% | 边界 ∓0.25 ATR 太紧 |
| `struct_cap1p5_2` | -0.006 | -0.726 | 32% | 跳过 10 笔，含赢家 |

episode 口径交叉验证（段末时间出场）：`1/2` CI [-0.065, +0.874]；
`1.5/2` 均值 +0.571、CI [+0.055, +1.101]；`1.5/3` 均值 +0.811、CI [+0.140, +1.545]。
**加宽止损是主导杠杆，但必须同时放宽目标或部分止盈；结构止损与“收回即退出”在本样本上不成立。**
这些数字仍来自同一批样本，不能替代新 spec 的 70/30 验证。

## 十八、P3-paper / P4 监控

P3 的交易卡必须分 paper / live 两条路径：

| 路径 | 条件 | 输出 |
| --- | --- | --- |
| paper | 任意注册假设；`evidence_tier` 可为 C/INSUFFICIENT | 交易卡带 `mode=paper` 与 warning |
| live | 仅 `EvidenceTier.A/B` | 交易卡可进入执行；S3 目前为 B，但 CI 跨 0、中位数为负，按小仓 / paper 对待 |

### ETH 案例的定位

- ETH 2026-10-27、entry 2310 / stop 2278 / target 2775 是 **case_study fixture**；
- 它只用于 P3 卡渲染、P4 监控与 CLI 复现，不进入 P2 的统计样本；
- `evidence_tier=INSUFFICIENT`，因此只能生成 paper 卡，不能生成 live 卡；
- 案例的 outcome（当前 +1.87R）是事后观察，不是假设验证。

### P4 监控指标

| 指标 | 要求 |
| --- | --- |
| outcome | `target / stop / timeout / open` |
| `r_gross / r_net` | 以 entry 到 stop 的距离为 1R；成本按全仓位 |
| `mfe_r / mae_r` | 入场后的最大有利/不利偏移 |
| `bars_held` | 入场后的 K 线数 |
| 同根双触发 | 按 stop 成交（保守） |
| 时点 | 只用 `entry_time` 之后的 K 线；未触发为 `open` |

### 验收标准

| 条件 | 要求 |
| --- | --- |
| paper 卡 | ETH fixture 生成 paper 卡，live 被拒绝 |
| 监控 | target/stop/timeout/open 四分支可复现 |
| 日志 | paper 卡 JSONL 往返、坏行报错 |
| 边界 | P4 不修改证据、不产生 live 授权 |
| 结论 | 监控用于观察偏差与漂移，不用于宣称 edge |

## 十九、Range 分层探索

### 目的

`range` 从兜底状态升级为 `RangeContext`（shape/location/width/touches）后，先回答一个
描述性问题：**在不同区间形状/位置下，S2/S3 的表现是否有差异？** 这不是新的 Tier，
也不改变 live gate。

### 预注册 cells

- setup：`S2_RANGE_REVERSAL`、`S3_RANGE_BREAKOUT`
- shape：`expanding / contracting / box / mixed`
- location：`inside / upper_edge / lower_edge / breakout_up / breakout_down`
- 只报告 `n >= 1` 的 cell；主检验只包含 `n >= 30 且 baseline_n >= 30` 的 cell；
- baseline：同 `symbol × interval × pivot_kind × direction` 且**同 shape/location** 的
  已判定 `BaselineSample`，并**排除 setup 自身的 episode**；没有独立基线时
  `baseline_n=0`、`lift=null`，不得写成 0。

### 状态

| 状态 | 条件 |
| --- | --- |
| `INSUFFICIENT` | `n < 30` 或 `baseline_n < 30` |
| `NO_EVIDENCE` | CI 跨 0，或 `p_adj >= 0.10` |
| `DESCRIPTIVE_DIFFERENCE` | CI 不跨 0 且 `p_adj < 0.10`，仍不是 Tier |

- BH-FDR 只对 `n/baseline_n >= 30` 的 cells 做校正；
- 必须报告所有 cells，包括空/null 结果；
- 输出 `evidence/range_ablation.json`，含 `exploratory=true`、`tier_gate=false`；
- 不以结果修改 `setup_evidence.json`、P2 Tier 或 live gate。

### 验收

| 条件 | 要求 |
| --- | --- |
| 可复现 | 同一输入重复运行，cells 数值一致（`generated_at` 除外） |
| 因果 | 所有 range 字段来自 `<= trigger_index` 的 confirmed 折点 |
| 不漂移 | S2/S3 触发行数与 `setup_evidence.json` 不变 |
| 结论 | 即使全部 `INSUFFICIENT`/`NO_EVIDENCE`，也算完成；不得调参救结果 |

### 首轮结果（2026-10-28，8 品种 1h + BTC 4h）

| setup | shape | location | n | base | mean R | lift | status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S2 | mixed | inside | 413 | 1368 | -0.064 | +0.118 | `NO_EVIDENCE` |
| S2 | expanding | inside | 26 | 6 | -0.091 | +0.042 | `INSUFFICIENT` |
| S3 | contracting | breakout_up | 1 | 0 | +1.893 | null | `INSUFFICIENT` |
| S3 | mixed | breakout_down | 4 | 0 | +0.414 | null | `INSUFFICIENT` |
| S3 | mixed | breakout_up | 6 | 0 | +0.368 | null | `INSUFFICIENT` |

结论：

1. `S2` 的分层没有给出正向差异；大 cell 的 lift 为正但绝对值仍为负，且 CI 跨 0。
2. `S3` 的 `baseline_n` 恒为 0：`breakout` 位置就是触发条件，同 cell 的基线必然
   也是 S3 样本。cell-matched baseline 对 S3 **结构性不可识别**，只能用
   between-cell 比较（不同 shape/location 的 S3 之间）或扩大样本后再看。
   报告用 `lift=null` 表达这一点，禁止写成 `0.000`。
3. `expanding / inside` 只有 26 条，`contracting` 在 S2 上为 0 条：
   收敛区间的末端折点天然远离上沿，S2 的边界条件与 `contracting` 在结构上互斥。
   这不是 bug，是“形态与触发条件耦合”的证据，需在扩大样本后再判断。

## 二十、H3_ZONE_ENTRY 预注册（趋势回调的区间入场）

### 动机

H2 的探索（`/tmp` 脚本，未入库）显示：同一批 4h 多头 + 1h 回撤事件，在回调区间
买入（E1）比等 1h 突破（E3）在配对比较中多 +0.49R（CI [+0.19,+0.81]，n=113）；
15m CHoCH（E2）相对 E1 没有增量（+0.03R，CI 跨 0）。因此把 E1 单独注册。

### 预注册规则（zone-entry-v1，写死，不得回头看结果再改）

| 项 | 值 |
| --- | --- |
| HTF | 4h `close > EMA200` 且 `EMA200` 相对 6 根前上行；只用已收盘 4h |
| 腿 | 滚动最高价；低点只在新高且上一段回调 ≥1 ATR 时更新 |
| 腿长 | 2–12 ATR（1h，ATR 周期 8） |
| 回调 | `depth ∈ [0.382, 0.618]`，且 `close > leg_low` |
| 入场 | 命中区间的**第一根** 1h 收盘价 |
| 止损 | `entry - 1.5 ATR` |
| 目标 | `leg_high + 1.0 × (leg_high - leg_low)` |
| 成本 | fee 0.05% + slippage 0.02%，双边 |
| 同根双触发 | 按止损 |

### 状态判定

| 状态 | 条件 |
| --- | --- |
| `A`（旧称 VALIDATED） | `n >= 100`、均值净 R > 0、95% CI 下界 > 0、≥60% 品种为正、train/holdout 同为正 |
| `REJECTED` | 均值净 R ≤ 0，或 95% CI 上界 < 0 |
| `INSUFFICIENT` | 其余情况（含 CI 跨 0、样本不足、品种广度不足） |

`train/holdout` 按 `trigger_time` 的 70/30 分位切分，不按品种。

### 约束

- 状态由 `evidence/zone_entry.json` 决定，不允许人工改；
- `A` 之前 `paper_only=true`，不得生成 live 卡；
- 任何参数改动都必须是新版本（`zone-entry-v2`），旧证据不得复用；
- 同一条规则不得在 1h 之外的数据上反复调参后再回来宣称通过。

### 首轮结果（2026-10-29，8 品种 1h+4h，2023-10-01 ~ 2026-10-24）

| n | 胜率 | 均值净 R | 95% CI | train | holdout | 品种为正 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 105 | 30.5% | +0.141 | [-0.223, +0.528] | -0.003 | +0.471 | 3/8 | `INSUFFICIENT` |

分品种（均值净 R）：ADA +1.83（n=10）、BNB +1.32（n=12）、XRP +1.12（n=8）、
ETH -0.03（n=32）、BTC -0.20（n=21）、SOL -1.04（n=12）、DOGE -1.04（n=9）、
LINK -1.05（n=1）。

结论：

1. **不通过。** CI 跨 0、品种广度 3/8 < 60%，train 与 holdout 反向偏离。
2. 均值完全由 ADA/BNB/XRP 三个品种贡献；SOL/DOGE 是 0 胜率。这不是“弱 edge”，
   是“分布双峰 + 样本太小”。
3. 正式实现比探测阶段更差（+0.141 vs 约 +0.18，n 从 156 降到 105），差异来自
   两处语义：新高的判定用 `high` 而不是 `close`，以及加了 1h 结构过滤。
   **这两处都是在看到结果前写进文档的，因此保留，不回改。**
4. 下一步不是调 `depth/bin`、`stop_atr` 或 `leg_max_atr`；要做的是扩大语料
   （更多品种、1d）或换成不同的假设 ID。H3 保持 `paper_only`，不进 P3 live。

## 二十一、统一证据与试验台账

### 动机

P2 之前每个假设长出一套自己的证据结构与状态词表（`SetupTier` vs `HypothesisStatus`），
每加一个想法还要新增一个 report 模块。自动化生成假设之前，必须先让证据只有一种形状、
并且知道"一共试了多少次"——否则 FDR 的 M 只统计单次报告，跨假设的尝试次数无人记账。

### 统一证据行

- 一行 `EvidenceRecord` 覆盖所有家族，字段见 `02-domain-model.md`。
- 家族差异只能进 `extras`，不得新增判定字段；`tier` 是唯一结论词表。
- 无基线时 `baseline_n / baseline_mean / lift` 为 None，禁止写 0。
- 文件带 `schema_version`；字段增删必须升版本并重跑，不保留旧格式兼容。

### 台账规则（强制）

| 规则 | 说明 |
| --- | --- |
| append-only | `evidence/trials.jsonl`，不删改；重复 `trial_id` 幂等跳过 |
| M 的算法 | distinct `spec_hash` 计数，全局与 family 两级 |
| 重跑 | 同一 spec 同一数据窗口重跑不增加 M，只更新时间 |
| 预算 | family 新 spec 超过预算即拒绝运行，必须换 family 或扩大语料 |
| 近邻 | 数值参数相对距离 < 5% 视为同一尝试的近邻，只提示 |
| holdout | 台账记录每个 spec 是否已消费 holdout，界面必须可见 |

预算默认值 `50`（每个 family），是可配置常量，不是调参对象。

### 生成器规则

- spec 必须是可序列化的声明式规则，不接受代码分支或闭包。
- 生成阶段就跑三道先验闸门：样本可达性（估 n ≥ 30）、成本可达性（gross R 需覆盖
  1h 的 0.21R 成本）、结构互斥（如 S2 × contracting）。
- 生成批次固定大小（默认 20），每批跑完先看台账再决定下一批；不允许一次跑完全部组合。
- 生成的 spec 与手写假设走同一个证据函数、同一个 Tier 判定、同一本台账。
- **生成器不参与判定**：它只产出 spec，Tier 只能由证据计算得出。

### 判定标准不变

`A/B/C/REJECTED/INSUFFICIENT` 的阈值沿用第十七节。生成器与台账只改变"试了多少次"和
"结论记在哪"，不改变通过门槛；任何为了让生成结果通过而放宽阈值的行为都视为作弊。

## 二十二、2026-10-30 复跑：统一 schema 与语料口径

- 根因：`setup_report` 原先 glob 全部 `*.parquet`，`.data` 多了 15m 缓存后会静默把 15m
  纳入 P2 语料（1R 约 0.16%，往返成本超过 1R，结构上不可能为正）。
- 修正：`load_setup_datasets` 只收 `1h / 4h`；语料从 9 个文件（8×1h + BTC 4h）变为
  16 个文件（8×1h + 8×4h）。这是**输入变化**，不是调参。
- 复跑结果（屏障 2:1，成本同前）：

| setup | n | baseline | mean R | lift | p_adj | train / holdout | Tier |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S1_TREND_PULLBACK | 1680 | 6149 | -0.122 | +0.004 | 0.922 | -0.094 / -0.187 | REJECTED |
| S2_RANGE_REVERSAL | 514 | 6149 | -0.093 | +0.032 | 0.922 | -0.111 / -0.053 | REJECTED |
| S3_RANGE_BREAKOUT | 11 | 3053 | +0.523 | +0.649 | null | +1.031 / -0.364 | INSUFFICIENT |

- H3 不受影响（只读 1h + 4h）：n=105、+0.141R、CI [-0.223,+0.528]、3/8，仍 INSUFFICIENT。
  （2026-10-31 扩到 2018 后为 n=121、-0.042R、REJECTED，见第二十四节。）
- 结论方向不变：S1/S2 无绝对优势，S3 样本不足；没有 Tier A/B。
  （该结论已被 2026-10-31 扩展窗口更新：S3 升 B，见第二十四节。）
- 台账：`evidence/trials.jsonl` 共 4 行，M=4（S1/S2/S3 + H3）。


## 二十三、逐笔样本导出（2026-10-30）

- 动机：只看聚合数字无法判断“结构当时长什么样”；样本必须可回溯到具体 K 线。
- 落盘：`evidence/samples/{hypothesis}.jsonl`，由三个报告在写证据时同步生成。
  它不是证据，不参与 Tier、FDR 或预算；删除它不影响任何结论。
- 诊断视图口径（服务端计算）：`direction_right_loss`（`label_sign == direction` 且
  `r_net <= 0`）、`near_target`（`mfe_atr >= 1.8` 且 `timeout`）、`lucky`
  （`label_sign == -direction` 且 `r_net > 0`）、`adjacent`（同品种触发间隔 < 20 根）。
- 这些视图是**选择性视角**：计数只用于找问题，不能反向当作胜率或 lift。
- 样本量在 2026-10-31 扩展窗口后变为：S1 4255、S2 1236、S3 35；H3 121（已重跑，REJECTED）。

## 二十四、2026-10-31 扩展窗口与出场对照

### 数据窗口

- 8 品种（ADA/BNB/BTC/DOGE/ETH/LINK/SOL/XRP）× 1h/4h，历史从 2023-10 前推到
  2018-01-01（各品种以上市日为准，SOL 从 2020-08-11）；15m 同步回填，仅供复盘。
- 共 16 个缓存文件、5526 个 setup 样本；S3 从 11 笔增至 35 笔（含 2 笔 4h）。
- 这是**输入变化**，不是调参；同一 `spec_hash` 重跑不增加 M。

### 证据结果

| setup | n | baseline | mean R | lift | p_adj | train / holdout | Tier |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S1_TREND_PULLBACK | 4255 | 15459 | -0.123 | +0.014 | 0.543 | -0.098 / -0.180 | REJECTED |
| S2_RANGE_REVERSAL | 1236 | 15459 | -0.244 | -0.107 | 0.036 | -0.301 / -0.110 | REJECTED |
| S3_RANGE_BREAKOUT | 35 | 11246 | +0.383 | +0.550 | 0.036 | +0.318 / +0.523 | B |

- S3 的 95% CI 为 [-0.062, +0.876]，仍跨 0；中位数 -0.608、胜率 48.6%、
  8 品种 6 个为正、1h/4h 不同号。Tier B 是规则判定，不等于稳定正期望。
- 与 11 笔时的 holdout -0.364 相比，扩窗口后 holdout +0.523；旧窗口结论不稳定，
  不能反过来作为“已验证”的证据。
- H3 重跑：n=121、胜率 26.4%、均值 -0.042、中位 -1.036、train +0.041 / holdout -0.231，
  `REJECTED`。R:R 中位 2.59、86% 的样本 R:R ≥2，但胜率只有 26%——**R:R > 2 不是充分条件**。
- S1/S2 继续 REJECTED；S2 的 `mixed/inside` 分层（n=1173）也转为负且 CI 不跨 0。
- `range_ablation` 已重跑：S3 各 cell 仍 `INSUFFICIENT`（n=1~22、同 cell 无独立基线）；
  S2 `mixed/inside` 为 `DESCRIPTIVE_DIFFERENCE`（均值 -0.242、CI 不跨 0，但方向为负）。

### 复盘与出场对照

- 35 笔复盘：9 项规则 35/35 通过；23/35 止损落在区间内，33/35 区间年龄 >100 根，
  16/35 宽度 ≥8 ATR；亏损 14/18 影线止损、9/18 先收回区间。
- 出场对照（72 根 horizon，诊断）：
  - `fixed_1_2` +0.385、中位 -0.526、49%；
  - `fixed_1p5_2` +0.588、中位 +1.856、63%；
  - `fixed_1p5_3` +0.802、中位 +2.829、54%；
  - `fixed_1_3` +0.528、中位 -1.022、40%（只加宽目标不成立）；
  - `fixed_1p5_partial_trail` +0.676、中位 +1.453、63%；
  - `fixed_1_2_reentry` +0.199（收回退出砍赢家）；
  - `struct_2` +0.214（边界 ∓0.25 ATR 太紧）；`struct_cap1p5_2` -0.006（跳过 10 笔）。
- episode 口径交叉验证：`1.5/2` 均值 +0.571、CI [+0.055, +1.101]；`1.5/3` 均值 +0.811、
  CI [+0.140, +1.545]；`1/2` CI [-0.065, +0.874]。

### S3 + 形态共振（2026-10-31，诊断）

```bash
uv run python -m chart_pattern_recognition.evaluation.pattern_confluence
```

条件：S3 触发根存在同向、已确认、`confirmed_at_index <= trigger`、年龄 0 根、
`score >= 0.5` 的形态。35 笔中 11 笔共振：

| 指标 | 全部 S3 | 共振子集 |
| --- | --- | --- |
| n | 35 | 11 |
| 均值 R | +0.383 | +0.576 |
| 中位 R | -0.608 | +1.850 |
| 胜率 | 49% | 55% |
| train / holdout | — | +0.675 / +0.403 |

- 形态分布：双顶 6、双底 3、头肩底 1、对称三角 1。
- n=11 < 30，`INSUFFICIENT`；子集与全量嵌套，`lift` 不能当独立样本显著性。
- 用户举例的 ADA 2026-04-07 双底（score 0.977）就在这 11 笔里，且是 5 笔亏损之一；
  “形态共振”不等于“双底突破更优”。
- 同一 ADA 样本：颈线回抽 0.2603，固定 1/2 仍 -1.09R；回抽 + 结构出场才 +0.41R。
  但双底回抽在 2018–2026 的 200 笔上均值 -0.052R（train -0.121 / holdout +0.107），
  仍不构成证据。
- 结论：不注册为假设；先扩大品种池，让共振样本达到 30 笔后再预注册。

### MTF 回抽诊断（2026-10-31）

```bash
uv run python -m chart_pattern_recognition.evaluation.mtf_pullback
```

以 H3 的 121 个 1h 回调机会为样本单位，15m 只决定入场/出场：

| 入场 | 成交/机会 | risk ATR | cost/R | fixed 2R | fixed 3R | 15m 结构 |
| --- | --- | --- | --- | --- | --- | --- |
| A 15m CHoCH | 26/121 | 9.93 | 0.02 | +0.087 | +0.125 | +0.088 |
| B CHoCH + 1h 下限 | 26/121 | 9.93 | 0.02 | +0.087 | +0.125 | +0.088 |
| D 15m HL 回抽 | 23/121 | 0.93 | 0.21 | -0.363 | -0.624 | +0.673 |
| E HL 回抽 + 1h 下限 | 23/121 | 1.51 | 0.11 | -0.396 | -0.479 | +0.069 |
| C H3 原始 1h | 121/121 | 1.50 | 0.05 | -0.046 | — | — |

- CHoCH 突破确认入场风险 9.9 ATR，不是“小止损”；2R/3R 略正但 n=26，不可用。
- HL 回抽是小止损（0.93 ATR），但胜率 26–30%，固定 2R/3R 负；结构退出的均值
  被极少数大赢家拉起，中位数 -1.1，holdout 不稳。
- H3 的 1h 结构本身 -0.046R、REJECTED；15m 定时无法修复负基率。
- 结论：先做“结构基率扫描”（n + P(2R before 1R)），再决定是否值得上 15m 规则；
  不要在这 121 个机会上调 15m 参数。

### 结构基率扫描（2026-10-31）

```bash
uv run python -m chart_pattern_recognition.evaluation.structure_scan
```

统一口径：1 ATR 止损、2R/3R 目标、72 根 horizon、同根先止损。

| 结构 | n | 2R 均值 | 2R 中位 | 2R 命中 | 2R 超额 | 3R 均值 | 3R 命中 | 3R 超额 | train/hold 2R |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S3 | 35 | +0.385 | -0.526 | 49% | +0.124 | +0.528 | 40% | +0.128 | +0.267 / +0.679 |
| H3 | 121 | -0.089 | -1.047 | 33% | -0.030 | -0.133 | 24% | -0.031 | +0.024 / -0.357 |
| S1 | 4255 | -0.123 | -1.070 | 33% | -0.041 | -0.094 | 26% | -0.021 | -0.099 / -0.177 |
| S2 | 1236 | -0.247 | -1.069 | 29% | -0.081 | -0.284 | 21% | -0.066 | -0.303 / -0.115 |

- 只有 S3 的基率过线，但 n=35、中位 -0.526，靠右尾；不是高频结构。
- S1/H3/S2 的 2R 命中率 29–33%，低于约 35–38% 的盈亏平衡；高频结构没有基率优势。
- 结论：这四个候选里不存在“样本多且正期望”的结构；继续在它们上面调入场/止损
  是负基率上的微调。下一步应引入新的结构候选，再做基率扫描。

### 趋势线回踩 / 突破（2026-11-10）

```bash
uv run python -m chart_pattern_recognition.evaluation.trendline_report
```

预注册 `trendline-v1`（指纹 `748a9a74ecf7c6db`）：8 品种 × 1h/4h，
2025-01-01 ~ 2026-11-01；最近两个已确认同类折点的两点趋势线；支撑升、压力降；
第二锚点确认后有效 120 根；回踩/突破 0.25 ATR；事件根收盘入场；1 ATR 止损；
2R/3R；200 根屏障；14bp 成本；每事件 5 个同方向随机对照。

| 假设 | 目标 | n | 均值 R | 95% CI | 事件−对照 | 成本/R | train / holdout | 品种正/总 | 判定 |
| --- | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: | --- |
| `TL_RETEST` | 2R | 1227 | −0.156 | [−0.246, −0.065] | +0.015 | 0.154 | −0.136 / −0.203 | 1/8 | FAIL |
| `TL_RETEST` | 3R | 1227 | −0.182 | [−0.290, −0.068] | −0.048 | 0.154 | −0.137 / −0.287 | 1/8 | FAIL |
| `TL_BREAK` | 2R | 1154 | −0.077 | [−0.173, +0.023] | +0.077 | 0.150 | −0.021 / −0.208 | 3/8 | FAIL |
| `TL_BREAK` | 3R | 1154 | −0.016 | [−0.141, +0.120] | +0.122 | 0.150 | +0.071 / −0.219 | 4/8 | FAIL |

- `TL_RETEST` 被证伪：置信区间整体在 0 以下，仅 1/8 品种为正。
- `TL_BREAK` 相对随机入场有 +0.08 ~ +0.12R 增量，说明突破条件有一点信息；
  但绝对期望仍 ≤0、holdout 为 −0.21R、品种广度不足，不能覆盖成本。
- 结论：两个假设都不进入 paper/live，不调参重试。若继续，只能预注册独立的新假设
  （如趋势线 × 高周期趋势过滤），不能复用 `trendline-v1` 的样本做参数搜索。

#### 宽括号消融（2026-11-10）

```bash
uv run python -m chart_pattern_recognition.evaluation.trendline_wide
```

同一事件集，止损 10 ATR、目标 20/30/50 ATR（2R/3R/5R）、最长 2000 根。
`TL_BREAK` 结果：

| 括号 | 目标 | n | 未决 | 均值 R | 95% CI | 事件−对照 | 成本/R | train / holdout | 品种正/总 |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- | ---: |
| 1 ATR | 2R | 1154 | 0 | −0.077 | [−0.173, +0.023] | +0.077 | 0.150 | −0.021 / −0.208 | 3/8 |
| 1 ATR | 3R | 1154 | 0 | −0.016 | [−0.141, +0.120] | +0.122 | 0.150 | +0.071 / −0.219 | 4/8 |
| 10 ATR | 2R | 1094 | 60 | +0.008 | [−0.116, +0.134] | +0.022 | 0.015 | +0.025 / −0.031 | 4/8 |
| 10 ATR | 3R | 1077 | 77 | +0.013 | [−0.232, +0.238] | +0.025 | 0.015 | +0.042 / −0.056 | 5/8 |
| 10 ATR | 5R | 1059 | 95 | −0.003 | [−0.296, +0.277] | −0.001 | 0.015 | +0.042 / −0.108 | 2/8 |

- 成本/R 降为原来的 1/10，最大亏损从 −2.12R 收敛到 −1.07R，绝对均值接近零。
- 随机对照也同步改善，事件−对照反而收窄：改善主要来自成本下降，不是信号增量。
- CI 跨 0、holdout 为负、PF 约 1.01/1.02，不能交易；宽括号还有 60–95 笔未决。
- 探索性结论，不改变 `trendline-v1` 的 FAIL 判定；确认需要新样本和新预注册。

### 趋势突破回抽（2026-10-31）

4h 趋势 + 1h 前 20 根整理（1.5–6 ATR）突破 + 20 根内回抽 0.5 ATR 并收盘守住；
突破 8210 次，回抽成交 6399（77.9%）。

| 止损 | 目标 | 毛均值 | 净均值 | 中位 R | 胜率 | 超额 | train / holdout |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 固定 1 ATR | 2R | +0.041 | -0.097 | -1.081 | 35% | -0.032 | -0.095 / -0.101 |
| 结构 | 2R | +0.034 | -0.132 | -1.077 | 35% | -0.042 | -0.122 / -0.156 |
| 固定 1 ATR | 3R | +0.053 | -0.085 | -1.091 | 27% | -0.019 | -0.092 / -0.070 |
| 结构 | 3R | +0.072 | -0.093 | -1.091 | 28% | -0.016 | -0.095 / -0.089 |

- 这是目前唯一同时具备高频（6399）与正毛期望（+0.04–0.07R）的候选。
- 0.14–0.17R 的往返成本把净期望打到 -0.085R 左右；3R 胜率距盈亏平衡约 1.5–2 个点。
- 结论：不是结构无效，而是毛边际太小、成本太高。下一步只能：
  1) 预注册小范围过滤器，把胜率提高 2–3 点，n≥100 且 train/holdout 同号；
  2) 用限价/maker 与真实滑点重算成本，不能假设零成本。
- 在此之前不注册为 live 假设。

### 突破回抽过滤器（2026-10-31）

预声明维度 + 3 个二维组合；基准结构 3R：n=6399、胜率 28%、净 -0.093R、超额 -0.016。

| cell | n | 胜率 | 净均值 | train / holdout | 超额 |
| --- | --- | --- | --- | --- | --- |
| 窄整理 1.5–2.5 ATR | 814 | 31% | +0.016 | +0.022 / +0.001 | +0.012 |
| 空头 × 窄整理 | 440 | 33% | +0.115 | +0.158 / +0.015 | +0.038 |
| 窄整理 × 趋势 2–4 ATR | 119 | 37% | +0.280 | +0.250 / +0.348 | +0.076 |
| 回抽深 ≥0.5 × 波动 0.8–1.2 | 157 | 31% | +0.068 | +0.080 / +0.040 | +0.027 |

- 单维只有窄整理 PASS，但 holdout +0.001R，刚过线；空头×窄整理 holdout +0.015R。
- 最好的二维 cell n=119，明显有选择偏差。
- 结论：过滤器不能把毛边际稳定转成净正；不注册。下一步要么按 maker/限价重算成本，
  要么换新结构候选。

### 1d 趋势 + 4h 入场（2026-10-31）

- 突破机会 1903、回抽成交 1519（fill 79.8%）。
- 固定 1 ATR 3R：净 +0.010R，train +0.020 / holdout -0.012；结构 3R -0.048R。
- 过滤器候选：浅回抽（低点未破突破位）× 波动比 ≥1.2：
  n=296、胜率 30%、净 +0.142R、train +0.117 / holdout +0.199、超额 +0.041。
- 稳健性：7/8 品种为正（ETH -0.326），前半 +0.171 / 后半 +0.113；
  2018、2025 为负，其余年份为正；中位仍 -1.03，右尾驱动。
- 该 cell 来自约 30 个预声明 cell 的选择，holdout 已参与筛选；不能直接注册。
  下一步：写成新 spec，用独立窗口/walk-forward 再确认，通过后才 paper。

### 结构出场对照（2026-10-31，1d→4h 1519 事件）

同一批事件、同一结构止损，只换出场（R 以入场到结构止损归一）：

| 入场 | 出场 | n | 胜率 | 净均值 | train / holdout |
| --- | --- | --- | --- | --- | --- |
| retest | 固定 3R | 1519 | 26% | -0.048 | -0.044 / -0.059 |
| retest | 前高前低 | 925 | 28% | -0.144 | -0.150 / -0.130 |
| retest | 测量幅度 | 1512 | 28% | -0.087 | -0.094 / -0.068 |
| retest | AlphaValue 反向 | 1519 | 24% | +0.094 | +0.162 / -0.065 |
| retest | 4h 结构跟踪 | 1519 | 16% | +0.212 | +0.354 / -0.120 |
| breakout | 固定 3R | 1519 | 30% | +0.070 | +0.096 / +0.009 |
| breakout | 前高前低 | 925 | 40% | -0.056 | -0.054 / -0.061 |
| breakout | 测量幅度 | 1509 | 41% | +0.068 | +0.093 / +0.010 |
| breakout | AlphaValue 反向 | 1519 | 32% | +0.188 | +0.281 / -0.029 |
| breakout | 4h 结构跟踪 | 1519 | 24% | +0.431 | +0.617 / -0.005 |

- 前高前低把胜率从 30% 抬到 40%，净均值却转负：目标太近，赢的 R 抵不过亏损单。
- 测量幅度 ≈ 固定 3R；AlphaValue 与结构跟踪均值最高但 holdout 转负、胜率 16–24%。
- 结论：结构出场只改变分布形状，不产生稳定边际；瓶颈在入场基率。ATR 只是横向
  比较的标尺，不是“最优出场”。

### FVG 限价入场（2026-10-31，诊断）

同批 1519 事件；突破根（index 与 index-2 无重叠）形成三根 FVG 后，在上沿 / 50% /
远边挂限价，止损在缺口远边外侧 0.25 ATR，目标固定 3R。限价按 maker
（0.02% 入场 + taker 出场）计费，另跑 taker 档做压力对照。

| 入场 | 成本 | 成交 | 胜率 | 毛均值 | 净均值 | train / holdout | risk ATR | cost/R |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| market_retest | taker | 1519 | 26% | +0.030 | -0.048 | -0.044 / -0.059 | 1.04 | 0.08 |
| market_breakout | taker | 1519 | 30% | +0.112 | +0.070 | +0.096 / +0.009 | 1.73 | 0.04 |
| fvg_edge | taker | 186 | 28% | +0.118 | -0.023 | +0.198 / -0.538 | 0.60 | 0.14 |
| fvg_edge | maker | 186 | 28% | +0.118 | +0.027 | +0.243 / -0.474 | 0.60 | 0.09 |
| fvg_ce | maker | 174 | 29% | +0.172 | +0.056 | +0.251 / -0.391 | 0.39 | 0.12 |
| fvg_full | maker | 159 | 25% | +0.006 | -0.172 | -0.081 / -0.384 | 0.22 | 0.18 |

- 突破根形成 FVG 的只有 286/1519（19%），其中 65% 在 20 根内回补，净成交率 10–12%。
- 全部净期望跨 0（bootstrap CI 约 [-0.22, +0.29]）；maker 仅比 taker 好 +0.05R，
  等于省下的手续费 → **没有信号 alpha，只有执行收益**。
- 同事件基准（同一批 186 笔追突破收盘）净 -0.723R、胜率 9%：FVG 被回补是突破失败的
  证据，限价入场只是避免追高。
- 分年：2020 +0.43（n=29）、2021 +0.80（n=41）为正，2023–2026 连续为负。
- **方法学教训**：限价入场若允许在成交根内止盈，会得到 +0.31R 的假优势（平均持有
  0.06 根）；OHLC 无子根路径，成交根只能判止损、不能判目标。该修正把结果打回 0。
- 结论：FVG 是执行工具（maker 省成本、避免追高），不是入场信号；不注册。

### FVG 触及后的反弹概率（2026-10-31，诊断）

问题：趋势回抽遇到 FVG 并反弹的概率有多大？口径：4h 入场、1d 趋势，趋势向 FVG
（多头 `low[i] > high[i-2]`，空头镜像），60 根内首次进入区间算触及；从触及收盘起
±1 ATR 对称竞速、30 根内先到顺势方算反弹，同根先算失败。对照 = 同趋势、回抽 ≥0.5 ATR、
且不是 FVG 触及的 K 线。

- 缺口 11664 个，首次触及 9714（83%）；其中收盘击穿远边 2761（28.4%）。
- **反弹率 50.0%（n=9687，95% CI 49.0–51.0）**；对照 49.9%（n=116980）→ lift +0.0%。
- 分向：多头 +1.2%、空头 -1.0%；分缺口：≥1 ATR +0.9%；分深度：<1 ATR +5.2%（n=386）。
- 阈值稳健性：0.5 ATR +1.0%、1 ATR +0.0%、2 ATR -0.1%。
- 分品种 -2.1%~+2.2%，分年份 -1.6%~+1.8%，均无一致性。
- **缺口守住 71.6% 是几何假象**：触及根收盘通常在缺口上半部，回到近边只需一小段，
  跌到远边要穿越整个缺口；不是 1:1 赔率，不能当胜率引用。
- 4h FVG 中位高度 0.29 ATR，≥1 ATR 仅 8.7%——多数所谓 FVG 是噪声。
- 结论：FVG 不含方向信息，与 `fvg_entry` 净期望≈0 一致；只可作为执行价位的参考，
  不可作为入场信号或失效条件。记入 kill list。

### 决策

1. 不改 `setup-v1` 的触发、`range_lookback`、`boundary_tolerance_atr` 或 1/2 屏障；
   上述差异全部当作“出场假设”的新候选。
2. 下一步只注册两个新 spec（各自计数 M）：`1.5/2` 保守版（胜率/中位数）与
   `1.5/3` 进攻版（均值/右尾）；结构止损与收回退出暂不注册。
3. S3 + 形态共振只有 11 笔，先不注册；把品种池扩大、共振样本 ≥30 后再预注册。
4. 新 spec 必须重新走 70/30、FDR、广度/周期一致性与台账预算；不能在 35 笔上
   反复挑参数。
5. S3 的 Tier B 只允许小仓 / paper；`/api/overview` 只展示事实，不产生交易卡。
6. 性能：`setup_samples` 改为一次性计算全历史 facts，再按 `confirm_index` 前缀切片，
   把 O(P²) 降到 O(P log P)；16 个数据集的样本生成从 >11 分钟降到约 1 分钟。
7. 结构出场（前高前低 / 测量幅度 / AlphaValue / 4h 跟踪）在 1519 事件上全部未能
   稳定改善净期望，改为“分布形状工具”，不再作为提升均值的候选。
8. FVG 限价入场记为 kill list：净期望跨 0、holdout -0.39~-0.47。maker 成本只在
   0.05R 量级，不足以翻正。以后凡“限价成交”类假设，成交根一律不得止盈。

## 二十五、SMC1_LIQUIDITY_SWEEP 预注册（2026-11-02）

### 动机

本仓库已测过 SMC 的三个构件：FVG 限价入场（kill list）、FVG 触及后反弹（lift +0.0%）、
15m CHoCH（n=26、风险 9.9 ATR）。**流动性扫单尚未测过**：它天然把止损放在扫针外侧，
风险单位宽于 1 ATR，而成本以 R 计，因此它是唯一可能同时改善"方向信息"与"cost/R"的构件。
`exit_variants` 的 35 笔诊断显示加宽止损是主导杠杆，但那是同一批样本内的诊断，
不能替代本节的 70/30 验证。

本节规则在看到任何结果前写死。任何参数改动都是新版本（`smc-sweep-v2`），旧证据不得复用。

### 数据与语料

8 品种（BTC/ETH/SOL/BNB/XRP/DOGE/ADA/LINK）× 1h/4h，2018-01-01 至缓存末端。
同一 spec 在 1h 与 4h 上各跑一遍，周期一致性按两档均值符号判定。

### 预注册规则（`smc-sweep-v1`）

| 项 | 值 |
| --- | --- |
| 摆动点 | 5 根分形（左右各 2），两侧严格；`confirm_index = index + 2` |
| 幅度过滤 | 与之前最近已确认反向摆动点的距离 ≥ `0.5×ATR[confirm_index]` |
| 扫单 | 摆动点确认后，第一根 `low < 摆动低点` 的 K 线；`close > 摆动低点` 才算扫单 |
| 事件基数 | 一个摆动点最多一个事件；首次刺破即消费，`close` 未收回计 `close_through` |
| 同根歧义 | 同根首次刺破多空两个池 → 两个都丢弃，计 `ambiguous` |
| 入场 | 收回根 `close` |
| 止损 | 多头 `low - 0.25×ATR`；空头 `high + 0.25×ATR` |
| 风险约束 | `0.1 <= risk_atr <= 5.0`，否则丢弃并计数 |
| 目标（主） | 上方最近的、`confirm_index < trigger` 且截至 trigger 未被突破的摆动高点 |
| 目标（对照档） | `fixed_2r` / `fixed_3r`：同入场同止损，固定 R 倍数 |
| 盈亏比 | `rr >= 1.5`，否则丢弃并计数 |
| 时间屏障 | `max_hold_bars = 200`，超时按收盘出场 |
| 成本 | fee 0.05% + slippage 0.02%，双边；`cost_r = entry×(2fee+2slip)/risk` |
| 同根双触 | 按止损 |

### 对照组（同几何，去掉"扫破"）

同一摆动低点，在 `confirm_index < c < trigger` 内找**第一根**回踩但未破的 K 线：

```
swing_low <= low[c] <= swing_low + 0.5×ATR[c]  且  close[c] > swing_low
```

入场/止损/目标按同一规则在 `c` 上重算（目标必须是 `c` 时刻已知且未被突破的池），
`pair_id = {symbol}:{interval}:{swing_index}`。无法配对的事件计 `no_control`，
**不得用"任意高于摆动低点的 K 线"顶替**。

问的是：扫破这个动作本身，是否比"回踩不破"多出方向信息。

### 排除计数与 fill-rate

`candidates / close_through / ambiguous / min_risk / risk_cap / no_target_pool /
rr_below_min / no_control` 全部进 `extras`。被过滤的事件必须留在分母里，
禁止只报存活样本的比例。

### 统计与状态

| 指标 | 要求 |
| --- | --- |
| `n` | 必须给；`n < 100` 只报样本不足 |
| 均值 / 中位数 `r_net` | 两者都给；成本已计入 |
| 胜率 | 仅参考 |
| 95% CI | `stats.summarize` 的 circular block bootstrap |
| `lift` / `p` | 相对同批对照组，`stats.compare` 的双侧置换检验 |
| train / holdout | 按 `trigger_time` 全局 70/30，不按品种 |
| 广度 | 分品种均值为正的比例，≥ 0.5 才算通过 |
| 周期一致性 | 1h 与 4h 均值同号，且两档 `n >= 30` |
| 风险与成本 | `median_risk_atr`、`mean_cost_r` 必须报 |

状态：

| 状态 | 条件 |
| --- | --- |
| `A` | `n >= 100`、均值 > 0、CI 下界 > 0、`lift > 0` 且 `p_adj < 0.05`、train/holdout 同为正、正品种 ≥ 50%、1h/4h 同号 |
| `B` | 满足 A 的样本与均值条件，但 `p_adj < 0.10` 或广度/周期一致性不足 |
| `C` | `n >= 100` 但未达 B |
| `REJECTED` | `n >= 100` 且均值 ≤ 0 或 `lift ≤ 0` |
| `INSUFFICIENT` | `n < 100`，或 `median_risk_atr < 1.0`（风险单位过窄，成本占比过高） |

### 台账与 M

- `family = "smc"`，`spec_hash` 覆盖完整 spec（含嵌套 `SwingSpec` 与 `target_rule`）与统计配置；
- 本批三档目标 = 3 个 spec，BH-FDR 的 `M` 取台账已有 spec 数 + 本批新增数；
- 同一 spec 重跑不增加 M；新构件（OB/BOS/CHoCH）必须独立注册并累加。

### 约束

- 事实层（`analysis/swings.py`、`analysis/liquidity_sweep.py`）不算收益；收益只由
  `evaluation/liquidity_sweep_report.py` 计算。
- 状态由 `evidence/liquidity_sweep.json` 决定，不允许人工改。
- `A` 之前 `paper_only=true`，不生成 live 卡，不接 `/api/analysis`。
- 首轮结果只记录，不调参；不通过就扩大语料或换假设，不在同一版本上改阈值。

### 首轮结果（2026-11-02，8 品种 1h+4h，2018-01-01 ~ 2026-10-24）

命令：`uv run python -m chart_pattern_recognition.evaluation.liquidity_sweep_report`
证据：`evidence/liquidity_sweep.json`；台账 `family=smc`，`M=3`。

| 目标 | n | 对照 n | 均值净 R | 中位 | 胜率 | 95% CI | lift | p_adj | train / holdout | median risk ATR | cost/R | 重叠率 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| pool | 71,652 | 36,617 | **-0.239** | -1.100 | 22.9% | [-0.253, -0.225] | -0.085 | 0.0025 | -0.195 / -0.247 | 0.82 | 0.170 | 65.2% |
| fixed_2r | 92,673 | 57,679 | **-0.198** | -1.070 | 32.2% | [-0.207, -0.189] | +0.022 | 0.0162 | -0.184 / -0.258 | 0.93 | 0.154 | 69.5% |
| fixed_3r | 92,667 | 57,679 | **-0.195** | -1.084 | 24.6% | [-0.206, -0.184] | -0.004 | 1.000 | -0.168 / -0.252 | 0.93 | 0.154 | 78.3% |

排除计数（pool）：`candidates=191,967 / close_through=93,070 / ambiguous=3,026 /
risk_cap=134 / no_target_pool=83 / rr_below_min=20,938 / no_control=35,049`；
固定 R 档的 `no_target_pool` 与 `rr_below_min` 均为 0（不需要池）。

结论：

> 口径修正（2026-11-02）：首轮 `m=3`；SMC2 入库后 family 累计 `M=5`，下表 `p_adj` 已按 `m=5` 重算。
> 另：首轮实现里"首次刺破"以摆动点 `index` 为键，同一根 K 线同时
> 是高点与低点时互相覆盖（BTC 1h 单品种就有 484 例），导致池的有效性判断与 `ambiguous`
> 计数失真。改为 `(index, kind)` 键后重跑；2R/3R 不受影响，pool 档 n 从 72,213 变为 71,652，
> 结论不变。已补回归测试 `test_one_pierce_per_swing_even_on_outside_bar`。

1. **三档全部 REJECTED**：均值 -0.195 ~ -0.237R，CI 整体在 0 以下，train/holdout 同号且都为负。
   扫单（插针破摆动点后收回）在 1h/4h 上没有可交易的优势。
2. **毛期望仍为负**：`mean + cost/R` 分别约 -0.068 / -0.044 / -0.041R。成本不是唯一原因，
   方向信息本身也不足；这与 FVG 的结论一致（毛≈0、净为负）。
3. **"加宽风险单位"的假设没有兑现**：median risk 只有 0.83–0.93 ATR，因为入场在收回根收盘，
   离扫针极值很近。cost/R 从 1h 结构信号的 0.21R 降到 0.154R，改善存在，但毛期望已经为负，
   省下的成本不足以翻正。**真正加宽风险需要新的构造（止损放到被扫摆动点外侧、入场等回抽），
   不是改本 spec 的参数。**
4. **`fixed_2r` 的 lift +0.022 有统计显著性（p_adj 0.0162）但没有经济意义**：+0.022R 远小于
   0.154R 的成本，且绝对期望为负。`lift` 不能替代绝对净期望，这一条再次成立。
5. **样本高度重叠**：65.9%–78.3% 的触发落在其他事件的持仓窗内。因此有效独立样本远小于 9 万，
   CI 与 p 值都偏乐观；但均值距离 0 有 0.2R，符号不会因为去重叠而翻转。
6. **对照组的作用得到验证**：扫单相对"回踩未破"只多 +0.022R（2R 档），说明"扫破"这个动作
   本身几乎不携带方向信息；真正决定结果的是出场形状与成本。

处置：

- 记入 kill list，`smc-sweep-v1` 不再调参；不进入 P3，不接 `/api/analysis`。
- 逐笔样本按固定步长抽样到每档约 2,000 行（`_SAMPLE_CAP`），只用于人工翻看；n 太大时导出全量
  没有意义，也会让 `evidence/samples/` 膨胀到数百 MB。
- 下一步若要继续 SMC，只能作为**新 spec**：例如"止损放到被扫摆动点外侧 + 回抽入场"（风险单位
  预期 1.5–2 ATR）或 order block 回踩，且必须重新预注册、重新计 M。不得在本节结果上改阈值。



## 二十六、SMC2_ORDER_BLOCK_RETEST 预注册（2026-11-02）

### 动机

SMC 的三条主线已测：FVG（kill list）、CHoCH（n=26）、流动性扫单（SMC1，三档全部 REJECTED）。
订单块是最后一个未测的核心构件，且它和扫单的失败原因不同：

- 扫单证明"插针破位后收回"不带方向信息，止损也太窄（0.83–0.93 ATR）；
- 订单块是**位移 + 结构突破**之后的回踩，风险单位由区间宽度决定，天然比扫针宽；
- 它同时检验一个尚未验证的假设：**突破后的回踩**是否比"任意回踩"更有信息。

本节规则在看到任何结果前写死。任何参数改动都是新版本（`smc-ob-v2`），旧证据不得复用。

### 数据与语料

8 品种（BTC/ETH/SOL/BNB/XRP/DOGE/ADA/LINK）× 1h/4h，2018-01-01 至缓存末端。
同一 spec 在 1h 与 4h 上各跑一遍，周期一致性按两档均值符号判定。

### 预注册规则（`smc-ob-v1`）

| 项 | 值 |
| --- | --- |
| 摆动点 | 沿用 `smc-v1`：5 根分形（左右各 2），两侧严格 |
| 腿 | 已确认摆动低点 `L` + 之前最近已确认摆动高点 `P`（`confirm_index(P) <= L.index`） |
| 位移过滤 | `(P.price - L.price) / ATR[L.confirm_index] >= 1.0` |
| 结构突破 | `t_break` = `L.confirm_index` 之后第一根 `close > P.price`；没有则丢弃 |
| 订单块 | `[L.index, t_break)` 内**最后一根阴线**；区间 = 该 K 线的 `[low, high]` |
| 回踩入场 | `t_break` 之后 60 根内，第一根 `low <= zone_high` 且 `close >= zone_low` 的收盘 |
| 作废 | 回踩前任何一根 `close < zone_low` → `invalidated`，不再触发 |
| 止损 | `zone_low - 0.25×ATR`（空头镜像 `zone_high + 0.25×ATR`） |
| 风险约束 | `0.1 <= risk_atr <= 5.0`，否则丢弃并计数 |
| 目标（主） | 上方最近的、`confirm_index < trigger` 且截至 trigger 未被突破的摆动高点 |
| 目标（对照档） | `fixed_2r`：同入场同止损，固定 2R |
| 盈亏比 | `rr >= 1.5`，否则丢弃并计数 |
| 时间屏障 | `max_hold_bars = 200`，超时按收盘出场 |
| 成本 | fee 0.05% + slippage 0.02%，双边；`cost_r = entry×(2fee+2slip)/risk` |
| 同根双触 | 按止损 |

空头镜像：已确认摆动高点 `H` + 之前最近已确认摆动低点，收盘跌破后，`[H.index, t_break)` 内
最后一根**阳线**成区，回踩 `high >= zone_low` 且 `close <= zone_high` 入场，止损在区间上沿外侧。

### 对照组（同腿、同色 K 线）

同一位移腿 `[L.index, t_break)` 内，取**最后一根与订单块同色的 K 线**（多头为阳线），
用同一套回踩/止损/目标公式。`pair_id = {symbol}:{interval}:{ob_index}:{side}`。

问的是：**"最后一根反向 K 线"这个选择本身，是否比"同一腿里任意最近的 K 线区间"更有信息。**
没有同色 K 线则不配对，计 `no_control`，不得用其他区间顶替。

### 排除计数与 fill-rate

`candidates / no_prior_swing / short_leg / no_break / no_ob / invalidated / expired /
duplicate / min_risk / risk_cap / no_target_pool / rr_below_min / no_control` 全部进 `extras`。
被过滤的事件必须留在分母里。

### 统计与状态

指标与 SMC1 相同：`n`、均值/中位 `r_net`、胜率、CI、相对对照的 `lift` 与 `p`、
train/holdout（按 `trigger_time` 全局 70/30）、分品种广度、1h/4h 周期一致性、
`median_risk_atr`、`mean_cost_r`、`overlap_share`。

状态沿用 Tier 词表：

| 状态 | 条件 |
| --- | --- |
| `A` | `n >= 100`、均值 > 0、CI 下界 > 0、`lift > 0` 且 `p_adj < 0.05`、train/holdout 同为正、正品种 ≥ 50%、1h/4h 同号 |
| `B` | 满足 A 的样本与均值条件，但 `p_adj < 0.10` 或广度/周期一致性不足 |
| `C` | `n >= 100` 但未达 B |
| `REJECTED` | `n >= 100` 且均值 ≤ 0 或 `lift ≤ 0` |
| `INSUFFICIENT` | `n < 100`，或 `median_risk_atr < 1.0` |

### 台账与 M

- `family = "smc"`；本批两档目标 = 2 个新 spec；`M` = 台账已有 spec 数（SMC1 的 3 个）+ 本批新增；
- 同一 spec 重跑不增加 M；OB 的变体（body 区间、50% 入场、限价）都是新版本，各自计数。

### 约束

- 事实层 `analysis/order_block.py` 不算收益；收益只由 `evaluation/order_block_report.py` 计算。
- 状态由 `evidence/order_block.json` 决定，不允许人工改。
- `A` 之前 `paper_only=true`，不生成 live 卡，不接 `/api/analysis`。
- 首轮结果只记录，不调参；不通过就扩大语料或换假设。

### 首轮结果（2026-11-02，8 品种 1h+4h，2018-01-01 ~ 2026-10-24）

命令：`uv run python -m chart_pattern_recognition.evaluation.order_block_report`
证据：`evidence/order_block.json`；台账 `family=smc`，`M=5`（SMC1 的 3 个 + 本批 2 个）。

| 目标 | n | 对照 n | 均值净 R | 中位 | 胜率 | 95% CI | lift | p_adj | train / holdout | median risk ATR | cost/R | 重叠率 | 正品种 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| pool | 29,885 | 19,615 | **-0.195** | -1.088 | 24.7% | [-0.216, -0.173] | **+0.136** | 0.00125 | -0.257 / -0.231 | 0.93 | 0.160 | 29.0% | 0/8 |
| fixed_2r | 47,820 | 45,421 | **-0.154** | -1.059 | 32.8% | [-0.167, -0.141] | **+0.118** | 0.00125 | -0.207 / -0.220 | 1.13 | 0.134 | 48.8% | 0/8 |

排除计数（pool）：`candidates=191,967 / duplicate=45,711 / no_prior_swing=1,914 /
short_leg=7,097 / no_break=5,535 / no_ob=8,694 / invalidated=11,745 / expired=43,120 /
risk_cap=39 / no_target_pool=571 / rr_below_min=37,654 / no_control=10,272`。

> 口径修正（2026-11-02）：首轮实现把"已占用"标记放在回踩判定之前，同一订单块一旦被前面的
> 腿尝试失败就被永久占用（`duplicate=106,831`，`expired` 只有 9,759）。预注册规则是
> "一个区间最多一个**事件**"，因此改为"成功产出事件才占用"后重跑；n 从 29,524 变为 29,885，
> `duplicate` 降到 45,711、`expired` 升到 43,120，结论不变。台账两行已按修正后结果替换。

结论：

1. **两档全部 REJECTED**：均值 -0.154 ~ -0.195R，CI 整体在 0 以下，train/holdout 同为负，
   8 个品种**没有一个为正**，1h/4h 同号（都为负）。这是比 SMC1 更一致的负面结果。
2. **但订单块这个标签本身是有信息的**：相对"同腿最后一根同色 K 线"的对照，pool 档 lift
   **+0.136R**、2R 档 **+0.118R**，p_adj 0.00125，远高于 SMC1 的 +0.022。也就是说
   "最后一根反向 K 线"这个选择不是噪声——它确实比任意最近 K 线区间更好。
3. **信息量仍然小于成本**：毛期望 `mean + cost/R` 约为 -0.035 / -0.020R。即使把成本压到 0，
   绝对期望仍为负。**这是本轮最重要的结论：订单块不是被成本吃掉的，而是毛期望本身略负。**
   因此"降低手续费 / maker 入场 / 换更高周期"都救不了它，不必再试。
4. **风险单位没有变宽**：median risk 0.93 ATR（pool）/ 1.13 ATR（2R）。订单块区间通常只有
   一两根 K 线的高度，止损贴着区间外侧，风险仍然接近 1 ATR，没有实现"宽止损"的设想。
5. **同一区间被多条腿共享**：191,967 个候选里 45,711 个落入已有事件的区间（`duplicate`），
   另有 43,120 个在回踩窗口内既未成交也未作废（`expired`）。真正独立的区间远少于候选数；
   叠加 29.0%–48.8% 的持仓重叠，有效样本量进一步下降。
6. **订单块与扫单的失败方式不同**：SMC1 是"标签没信息"（lift≈0），SMC2 是"有信息但不够"。
   这条区分对后续假设有价值——找 SMC 构件时，应优先看 lift 是否显著，而不是只看净期望。

处置：

- 记入 kill list，`smc-ob-v1` 不再调参；不进入 P3，不接 `/api/analysis`。
- **不建议再在 1h/4h 上试 SMC 的其余构件**（BOS/CHoCH 已测、FVG 已测、sweep 与 OB 已测）：
  四条主线的毛期望都不为正，问题不在构件选择，而在"结构位入场 + 固定括号"这个范式本身。
- 若继续，应换问题而不是换构件：例如"同一入场下改变持仓时间/仓位"，或改用完全不同的
  信息源（资金费率、成交量、跨品种）。这需要新的 spec 与新的预注册，不能在本次结果上调参。


## 二十七、策略回测口径（L4.7，2026-11-02）

本节把"一次性研究报告"固化成可重复调用的回测口径。策略是代码，**规格**是可哈希的声明式参数集合。

### 成交与仓位

1. 信号在当根收盘可知，成交价 = 信号根收盘价；无滑点以外的成交价假设。
1b. **限价成交（`LimitFills`）**：策略只在首触根声明成交事件，成交价 = 限价；
   引擎校验该根必须空仓、且 `low <= 限价`（多）/ `high >= 限价`（空）；
   成交根不判止盈（引擎跳过入场根本身），同一根不得同时有成交事件与市价信号。
   不做跳空改善，也不维护跨根挂单簿；`limits=None` 的策略行为逐位不变。
   无价格止损的策略没有 R 口径，证据退回净百分比并在 `extras.r_based=False` 标注。
2. 成本单边默认 `fee = 0.0005` + `slippage = 0.0002`，往返计两次：
   `net = direction * (exit/entry - 1) - 2 * (fee + slippage)`。回测请求可用
   `fee/slippage` 按次覆盖（单边比例，0 表示不计成本），策略本身不携带成本参数；
   成本进入 `spec_hash`，不同成本不共享台账身份。
3. 默认仓位固定 **1 单位名义**，收益为小数百分比；统计用**算术加总**，不复利、不折美元。
   与 `evaluation/` 各诊断报告同口径，面板数字可直接与 CLI 报告对账。例外：`PyramidPlan`
   按层名义记账；`RiskSizingPlan` 按「初始资金 + 已实现平仓盈亏」× `risk` 反推名义，
   含成本风险距离 d = 价差 + 入场价 × round_trip，名义 = 风险金额 × 入场价 ÷ d，
   止损净亏恰为风险金额；设置 `reward_multiple` 时目标价距离 =
   `reward_multiple × d + 入场价 × round_trip`，止盈净利恰为 `reward_multiple` × 风险
   金额，交易 R 口径以 d 为单位（止损 -1R、止盈 +reward_multiple R）。实际名义与 U
   盈亏记录在 `StrategyTrade.notional/pnl`，可用资金 ≤ 0 时跳过新入场，同根出场先结算。
4. 单仓：任一时刻最多一个方向；反向信号在同根平旧开新；同向重复信号忽略；
   同根多空同时入场视为策略 bug，抛错。帧末未平仓持仓丢弃。
5. **离场类型**：每个策略必须声明 `exit_mode`，并接受信号校验：
   - `dynamic`：入场时不预设价格止损/止盈，行情条件失效才离场；只允许 `exit_*`，
     不得有价格止损/止盈/移动止损或 `PyramidPlan`；
   - `static`：入场时定好止损/止盈，只等价格触发；不得输出 `exit_*`，每个入场根
     （含限价成交根）必须有价格止损或止盈；
   - `hybrid`：两者并存，不额外限制。
6. **同一根内的离场优先级**：止损（含移动/结构止损）> 金字塔组合止损 `max_loss_net` >
   逻辑离场 `exit_*` > 到期 > 止盈 > 金字塔组合止盈 `target_net`。止损先于一切是风控；
   逻辑离场先于止盈/到期是「趋势不再支持」优先；到期先于止盈表示时间屏障到点即按收盘平。
   同根已触发组合止损/止盈时，该根的新入场忽略。

### 数据与切分

1. 行情统一走 `.data/klines/{market}/{symbol}_{interval}.parquet`（与图表同一份缓存）；
   `market` 必须是 `spot` / `usdm`，不能留空或写 `futures`。
   窗口二选一：`bars`（最近 N 根已收盘 K 线，默认 5000）或 `start/end` 闭区间；
   区间结束时间晚于最后一根已收盘 K 线时自动裁剪。`data_end` 变化即视为新 spec。
2. 时间切分沿用 70/30：前 70% 为 train，后 30% 为 holdout，切点随 `data_start/data_end` 固定。
3. `segment` 三档：`train`（默认推荐）、`holdout`（需显式确认）、`full`（仅用于展示）。

### 台账

1. `family = f"strategy-{strategy_id}"`，预算沿用 `DEFAULT_FAMILY_BUDGET = 50`。
2. `spec_hash` 载荷：`kind + strategy_id + version + 排序 params + market + symbol + interval +
   cost + sizing + data_start + data_end + segment + engine_version`。
   增加 `market` 后所有新 spec 的 hash 都会变化；旧台账保留旧 hash，新旧结果不可直接比较。
3. **普通回测不写台账**，只回显 `attempts / budget / holdout_consumed`；
   **holdout 写入一条 `TrialRecord`**，同一 spec 第二次直接拒绝（409）。
4. Tier：无同几何对照组时最高只能到 `C`；`n < 30` → `INSUFFICIENT`；`mean <= 0` → `REJECTED`。

### 冻结验收数字

策略 #1 `alpha_breakout_flip` 在 5m、2024-11-01 → 2025-11-01（train 段）上的样本量必须与
`evaluation/alpha_breakout_5m.py` 同一窗口一致；成交列表必须与 `flip_trades` 逐笔相等。
窗口写死在测试里，不随 `now` 漂移。


## 二十八、策略研究台口径（2026-11-02）

研究单位从「假设 + 一次性报告」改为「策略 + 可复发回测」。

1. **出场语义统一到引擎**：止损/止盈/到期都由 `Barriers` 表达；从入场根之后逐根判定，
   同根优先级为 止损 > 组合止损 > 逻辑离场 > 到期 > 止盈 > 组合止盈（详见第二十七节第 5~6 条）。
   帧尾未平仓按 `frame_end` 处理：`drop`（SMC / S1-S3）或 `mark_open`（H3 按最后收盘计入）。
2. **并发持仓**：`INDEPENDENT` 允许每笔独立持有，H3/SMC 的重叠由策略本身决定，引擎不再强制单仓。
3. **双口径**：图表面板显示百分比收益；证据、台账与状态一律用 R 倍数。无止损的策略没有 R 口径，
   证据退回百分比并在 `extras.r_based=False` 标注。
4. **证据写入**：每策略一行，`hypothesis_id = strategy.hypothesis_id`；
   `baseline_* / lift / p_value / p_adjusted` 无对照时必须是 `None`；
   `train_mean/holdout_mean` 由 70/30 切分给出；spec 级历史留在 `trials.jsonl`。
5. **状态**：
   - `retired`：代码声明 `Lifecycle.RETIRED`
   - `failed`：最新 holdout 均值 ≤0，或最新证据为 `REJECTED`
   - `passed`：最新 holdout `n≥30`、均值 >0、CI 下界 >0（研究台晋级，不是 Tier A/B）
   - `draft`：无证据且无 trial
   - `pending`：其余（C / INSUFFICIENT / 证据过期）
6. **研究台接口**：`GET /api/research/strategies` 返回每个策略的状态、最新证据摘要与台账计数；
   状态由证据与台账推导，不在请求里重算统计。
7. **迁移验收**（旧语料已不存在，不做逐位复现）：
   - 检测器一致：策略发出的 `(entry_index, entry_price)` 与对应 `detect_*` 的 primary 事件逐条相等；
   - oracle 一致：引擎在随机帧上的 `(entry_index, exit_index, direction, r_net)` 与
     `episodes.build_episode` / `zone_entry.simulate_zone_trade` / `barriers.simulate_barrier` 相等；
   - 冻结基准：固定语料上 n / mean_r 作为回归基线。

## 二十九、S2 区间反转边界完整性修正（2026-11-03）

### 缺陷

`S2_RANGE_REVERSAL` 原先只要求“最近折点距 `range_low/high <= tolerance*a`”，但
`range_low/high` 由**包含当前折点**的窗口取极值。最新线段一旦跌破前低，`range_low`
就被新低刷新、距离恒为 0，于是趋势破位被当成区间下沿反转。

复现（ETHUSDT 15m，2026-10-30 04:30 UTC）：入场 `2246.19`，当前 LOW `2174.08` 的标签为
`LL`，已跌破前低 `2305.19`（更早已跌破 `2293.44`）；state 因 `HH + LL` 仍判为 `range`，
距离 0 触发做多，随后止损。修复前该品种 15 笔 S2 中 14 笔的当前折点均为 `LL/HH`。

### 修正

- 做多：最新 LOW 必须是 `HL / EQL`（`label != LL`）；
- 做空：最新 HIGH 必须是 `LH / EQH`（`label != HH`）；
- 等值不算突破；判定沿用 `epsilon_atr` 的标签口径，不新增参数。

### 影响

S2 的触发集合显著缩小，且被剔除的正是“追新极值”的样本。本文档中所有 S2 数字
（`n=1236 / 514`、lift、Tier 等）均由修正前规则生成，**只能作为历史记录，不能作为
当前 S2 规则的证据**；引用前必须用当前代码重跑 `evidence/setup_evidence.json`。
S1/S3 规则未改变。

## 三十、SMC1 LTH 尺度检验（2026-11-13）

动机：SMC1 的 2+2 分形 level 有 42% 在确认后 5 根内被扫（中位 8 根），不是“老高老低”；
用价格-only ATR ZigZag（k=3.5）把 level 尺度拉到中位 90+ 根，其余规则不变，检验
“尺度”是否是 SMC1 失败的原因。预注册见 `.memory/09-preregistration-smc-lth.md`。

注册口径（USDM，2024-07-28 ~ 2026-11-12，缓存实际起点）：

| 指标 | 值 |
| --- | --- |
| n / 对照 n | 1,583 / 846 |
| 净均值 / 中位 | **-0.237R** / -1.069R |
| 胜率 | 29.9% |
| 95% CI | [-0.299, -0.170] |
| lift / p_adj | +0.069 / 1.000 |
| train / holdout | -0.239 / -0.311 |
| 正品种 | 0 / 8 |
| median risk / cost | 1.08 ATR / 0.128R |

spot 稳健性（2018-01-01 ~ 2026-11-12，同 spec，只读，不进台账/M）：

| 指标 | 值 |
| --- | --- |
| n / 对照 n | 5,681 / 2,914 |
| 净均值 / 中位 | **-0.200R** / -1.047R |
| 胜率 | 31.3% |
| 95% CI | [-0.235, -0.166] |
| lift / p_adj | +0.082 / 0.060 |
| train / holdout | -0.228 / -0.227 |
| 正品种 | 0 / 8 |
| median risk / cost | 1.15 ATR / 0.103R |

结论：

1. **两个数据源都 REJECTED**：净均值 -0.20 ~ -0.24R，CI 整体在 0 以下，8 个品种无一为正。尺度假设不成立。
2. **尺度改善了标签信息**：同折点回踩对照的 lift 从 SMC1 2R 的 +0.022 提升到 +0.069/+0.082；
   spot 的 lift 名义显著（p=0.010），但 `M=6` 校正后 `p_adj=0.060 > 0.05`。lift 仍不能替代绝对净期望。
3. **不是成本问题**：spot 口径毛期望约 -0.097R（净 -0.200 + cost 0.103），零成本仍为负。
   与 SMC2 一致——失败在“结构位入场 + 固定括号”范式本身。
4. **处置**：按预注册决策规则，SMC 线结案；`smc-lth-v1` 记入 kill list，不再注册
   AlphaTrend、killzone、FVG、OB 变体。口径偏差：USDM 缓存起点 2024-07-28，spot 稳健性
   用于与 SMC1 证据对齐。

## 三十一、AlphaTrend 段 × FVG 回撤限价（2026-11-19）

预注册见 `.memory/19-preregistration-alpha-zigzag-fvg-pullback.md`，规则指纹
`9101bd9779cd31b5`。本节只固定评估口径，不重复规则。

**问题**：在 `alpha_breakout_flip(invert=1)` 的反转骨架上，把入场换成“已确认段第一个
同向 FVG 近端限价”、出场换成“回调段第一个反向 FVG 近端限价”，能否改善每笔净期望？

**四臂**：e0x0（base 对照）、e1x0（只优化入场）、e1x1（完整）、e0x1（退化对照）。
数据：8 个 spot majors、1h、2024-11-01 → 2026-11-01、150 天预热、14bp；
只统计窗口内入场的成交；train/holdout = 70/30。

**口径差异**：本策略无价格止损，`risk=None`，不报告 R；主指标为净百分比，
另报 MAE、持有根数、限价成交率、止盈可用率、止盈/信号出场比例。
`LimitFills` 的成交根不判止盈；跳空按限价成交（保守）。

**判据**：主臂 e1x1 必须为 `A`（n>=100、净均值>0、CI 下界>0、holdout>0、正品种>=5/8、
止盈可用率>25%）；exit 效应（e1x1−e1x0）`lift>0` 且 bootstrap CI 下界>0、
BH 校正 p<0.05；entry 效应（e1x0−e0x0）不得为负。任一不满足即按预注册结案，
不调参重开。报告只写 `.data/trade-review/`，不写 evidence、不写台账。

## 三十二、策略路径统计口径（L4.7，2026-12-17）

回测除结果分布外，另报过程分布。路径指标只做诊断，不参与收益计算，也不得在同一批样本上
据此调参后宣称有效。

### 单笔口径

| 指标 | 定义 |
| --- | --- |
| `mfe / mae` | 行情偏移：`[entry_index, exit_index]` 内 high/low 相对入场价的小数，`mfe ≥ 0`、`mae ≤ 0`；含入场根，只描述"行情走了多少" |
| `mfe_pct / mae_pct` | 持仓偏移百分比：与 `mfe_r/mae_r` 同一窗口（入场根下一根起算）与同一屏障截断，除以入场价；无止损时也可用 |
| `mfe_r / mae_r` | 持仓偏移：从入场根**下一根**到出场根的 high/low，按初始止损距离 R 归一；`mfe_r ≥ 0`、`mae_r ≤ 0`；无止损时为空 |
| 屏障截断 | `exit_kind=target` 时有利侧取 `exit_price`；`exit_kind=stop` 时不利侧取 `exit_price`；未触发侧保留 bar 级极值，作为上界 |
| `bars_to_mfe / bars_to_mae` | 极值相对入场根的下标差；持仓偏移窗口为空时为 0 |
| `path_shape` | `favorable_first / adverse_first / same_bar / favorable_only / adverse_only / flat`，按两个极值的先后判定 |
| `capture` | `r_net / mfe_r`，仅 `mfe_r > 0` |
| `giveback_r` | `mfe_r - r_net`，即从最大浮盈回吐到离场的 R |

### 聚合口径

- `path_unit`：全部成交都有止损时用 `r`；无止损或混合样本统一用 `pct`。
- `n_path`：进入路径统计的成交数，等于全部已平仓成交数（路径只要求入场与出场）。
- `r` 口径取 `mfe_r / mae_r / r_net`；`pct` 口径取 `mfe_pct / mae_pct / net`（持仓偏移百分比）。
- `mean/median/p90_mae`：取对应口径 `abs(mae_r)` 或 `abs(mae_pct)` 的**正热度**，避免负值分位数方向反转。
- `mean/median/p90_mfe`：正 MFE。
- 赢家/输家热度：`r_net > 0` / `r_net < 0`（`r` 口径）或 `net > 0` / `net < 0`（`pct` 口径）。
- `capture` 分位数只用 `mfe > 0` 的样本。
- `n_path < 30` 只展示散点，不画平滑线；单位由 `path_unit` 决定，不在同一张图里混用 R 与百分比。

### 不变式

1. 路径指标不得改变 `gross / net / r_net`，也不得改变出场顺序。
2. `mfe_r` 必须 ≥ `max(0, r_net)`（忽略成本与屏障截断时），否则视为口径 bug。
3. 入场根不计入持仓偏移；限价成交的入场根同样不计入，方向保守（低估而非高估）。
   无止损时单笔 `mfe_r/mae_r` 为空，聚合自动退回 `mfe/mae` 百分比口径，不补 0。
4. 帧末 `OpenPosition` 不进入路径分布；`MARK_OPEN` 的估值成交按 `ExitKind.OPEN`
   计入，与现有统计口径一致。

## 三十三、策略回测账户派生层口径（L4.7，2026-12-17）

回测展示引入 TradingView 式账户模拟（初始资金、每笔名义、多空杠杆与保证金），与
第二十七节的研究口径**双轨并存**：研究口径（1 单位名义、小数收益、算术加总）仍是
证据、台账与 tier 的唯一事实来源；账户层只是派生展示。设计见
`.memory/57-tradingview-backtest-alignment-design.md` 第四节。

### 配置（`AccountConfig`，请求级展示参数）

| 字段 | 默认 | 约束 | 说明 |
| --- | --- | --- | --- |
| `initial_capital` | 100000 U | > 0 | 初始资金 |
| `sizing` | `fixed_notional` | `fixed_notional` / `strategy_notional` | 每笔名义来源 |
| `order_notional` | 100000 U | > 0 | `fixed_notional` 的每笔名义 |
| `leverage_long` / `leverage_short` | 1x / 1x | `[1, 100]` | 多空杠杆 |

`pnl_u`：`fixed_notional` 为 `order_notional × net`；`strategy_notional` 为 `trade.pnl`
（`notional × net`，金字塔层名义即 U；未平仓 `open_positions.pnl_u` 同理用 `position.net`
与 `position.notional`）。`total_pnl = Σ pnl_u`；
`final_equity = initial_capital + total_pnl`；`total_return = total_pnl / initial_capital`。
概览另有账户口径 `pnl_breakdown`：已实现（排除 `exit_kind=open`）+ 未实现浮动（只按
`open_positions` 最后收盘净回报计一次）= 含浮动总损益；`MARK_OPEN` 下与 `total_pnl` 一致；
胜率/PF/平均 R/回撤/Tier 等研究统计口径不变。

### 曲线与回撤

- 逐根已实现权益：`equity_i = initial_capital + Σ_{exit_index <= i} pnl_u`（按 K 线收盘累计）。
- `peak_i = max(initial_capital, max_{j<=i} equity_j)`；`drawdown_i = equity_i - peak_i`（≤ 0）。
- `max_drawdown = min(drawdown_i)`；`max_drawdown_pct = max_drawdown / initial_capital`（负值）。
- 曲线按 K 线时间等距采样 ≤ 300 点，保留首尾（与 `equity_curve` 采样规则一致）。

### 保证金

- 第 i 根在场成交：`entry_index <= i < exit_index`（`exit_kind=open` 的估值成交在末根释放）。
- `margin_used_i = Σ 在场 notional_u / leverage(direction)`；`margin_utilization_i = margin_used_i / equity_i`（权益 ≤ 0 时为 `None`）。
- `avg_margin_used` 为全部 K 线均值（空仓为 0）；`margin_efficiency = total_pnl / avg_margin_used`（均值为 0 时 `None`）。
- `margin_calls` 为 `margin_used_i > 0 且 equity_i < margin_used_i` 的连续段数；`margin_call_bars` 为满足条件的根数；不模拟强制平仓，`total_liquidations = 0`。

### 不变式

1. 账户层只吃**已平仓成交**（含 `MARK_OPEN` 的 `exit_kind=open` 估值成交）；帧末 `open_positions` 不进入账户曲线与统计。
2. `AccountConfig` 与 `all_history` 不进入 `spec_hash`、台账与证据；`fee/slippage` 仍进入 `spec_hash`。
3. 引擎版本不递增（`_ENGINE_VERSION = "3"`），撮合、成交价与离场优先级不变。
4. 空帧/空成交返回零值与空曲线；无除零、无 NaN/Inf；同输入重复计算逐位一致。
5. 账户层计算全部在 `strategy/account.py` 纯函数中完成，`server/` 只做 DTO 映射。

## 三十四、策略回测展示分析口径（L4.7，2026-12-17）

与第三十三节配套的展示派生分析（`strategy/analytics.py`）：输入全量已平仓成交与行情帧，
不进入 `spec_hash`、台账与证据；完整定义见 `.memory/57-tradingview-backtest-alignment-design.md`
第 4.4–4.7 节。要点：

- 成交按 `(exit_time, entry_time, exit_index)` 排序并编号（1-based 全量序号）；截断只影响
  `trades` 返回条数，不影响任何分析结果。
- **分布**：直方图箱数 `min(30, max(10, ceil(sqrt(n))))`，范围 `[min(net), max(net)]` 等宽，
  全相等退化为单箱；预期 = `mean_net` / 平均 `pnl_u`；异常值 `|net - mean| > 2σ`（ddof=1，
  `n < 3` 或 `σ == 0` 记 0）；盈亏平衡点 `net == 0` 的笔数与占比。
- **连续**：`net > 0` / `net < 0` 分别计连胜/连败，`net == 0` 中断且不计数；`best/worst_trades`
  按 `net` 取前 5 / 后 5（并列按编号升序）。
- **时间形态**：按入场时间 UTC 分组（小时 0–23、星期 0=周一..6、月份 1–12），空桶保留；
  最佳项取净损益最大、并列取更小 key；无成交为 `None`；`avg_duration_seconds` 为持仓时长均值。
- **波动幅度**：单位取 `path_unit`（全有止损为 R，否则百分比）；聚合用 `max(0, mfe)` 与
  `|mae|` 热度；`ratio = mean_mfe / mean_mae`（分母 0 为 `None`）。
- **期刊**：UTC 日历日权益序列（无 K 线日前向填充，前值 ≤0 时收益记 0）；CAGR
  `(final/initial)^(365/days) - 1`（`days = max(1, 窗口秒数/86400)`，`final ≤ 0` 为 `None`）；
  夏普 `mean/std(ddof=1) × √365`（日收益数 <2 或 std=0 为 `None`）；Sortino
  `mean/downside × √365`（`downside = sqrt(mean(min(r,0)^2))`，为 0 时 `None`）；周期盈亏只
  返回有成交的周期，`return = pnl_u / 期初权益`，`favorable/adverse_excursion_u` 按
  `mfe_pct/mae_pct × notional_u` 求和。
- **基准**：`buy_hold_return = 首末收盘比 - 1`；`excess = strategy_return - buy_hold_return`；
  周期网格与期刊一致，基准周期盈亏按周期末收盘前向填充计算；相关性为整段周期收益的 Pearson
  （周期数 <3 或任一标准差为 0 → `None`）；曲线与账户权益曲线同采样点。
- **增长与衰退**：平仓时点事件序列（同时间合并，起点 `stats_start`/初始资金，终点
  `stats_end`/期末权益）；上升为涨势段、下降为回撤段，持平点并入当前段；幅度相对初始资金；
  平均持续时间与最大/平均/当前幅度在全部段上计算，返回的 `segments` 采样 ≤300。
- **不变式**：空帧返回空分析；空成交返回零值/空桶/`None`；同输入重复计算逐位一致；
  帧末 `open_positions` 不进入任何分析。

## 三十五、横截面评估口径（XS，2026-12-28）

契约见 `.memory/86-cross-section-domain.md`；首个落地 spec 见
`.memory/87-preregistration-xs-weekly-momentum.md`。

- **样本单位**：调仓期（期级），不是 Episode；不写三重屏障、不报 R。
- **收益口径**：`gross = mean(forward_long) − mean(forward_short)`；
  `net = gross − 2 × cost_per_leg`（每腿 14bp 往返）；
  资金费单列，覆盖不全时只做描述（不得冒充全样本净收益）。
- **对照**：同合格池、同等权、同成本的随机多空组合（每期 `control_draws` 组均值）；
  `excess = net − control_net`，仅描述，不参与判定。
- **切分**：按入场时间，`train < 2024-01-01 ≤ holdout`；同一 spec 的 holdout 只消费一次
  （重跑幂等写台账）。
- **CI 与 p**：时间块 bootstrap（块长 30 天，`n_boot=2000`，固定 seed）；p 为块单侧比例；
  BH 校正的 M 取该 `xs-*` family 的累计 distinct spec 数。
- **三态判定**（只看 holdout）：`SURVIVES` = 净均值 > 0 且 95% CI 下界 > 0 且 train 同号
  且 holdout 正年份 ≥ 2/3；`KILLED` = 其余；`INSUFFICIENT` = train 或 holdout 期数 < 100。
  映射：`SURVIVES→C`、`KILLED→REJECTED`、`INSUFFICIENT→INSUFFICIENT`。
- **报告必写**：`survivor-conditional`、资金费覆盖、成本拆解、分年表。
- **入口**：`evaluation/xs_weekly_report.py`（`WeeklyXsSpec` 指纹 `681810cfd7a73af9`）。

## 三十六、逐笔筹码峰探索探针（leg-chip-probe-v1，2026-12-29）

入口：`evaluation/leg_chip_probe.py`（只读本地缓存、只打印文本，不写 `evidence/` 或
`trials.jsonl`，不构成策略证据）。

- **样本**：`pipeline.build_dataset` 生成的 Episode（已判定）挂上「终点折点 = 当前折点」
  的已确认上一笔筹码（`build_leg_chips`，`leg-chip-distribution-v1`）；要求
  `leg.end_index == episode.pivot_index` 且 `leg.confirmed` 且
  `leg.known_index == episode.confirm_index`，天然满足 `known_at`。首个 Episode 无上一笔，跳过。
- **核心特征**：`poc_pos`、`avg_cost_pos`、`poc_share`、`top_peak_share`、`peak_count`、
  `entry_vs_poc_atr`、`chips_above_entry`、`poc_shift_atr`、`poc_in_prev_peak`、
  `top_peak_overlap`（位置类特征按该笔 bins 的 `[low, high]` 归一化；筹码占比按价格线性切分格子）。
- **Placebo**：同一笔同一批 bins，把 POC 换成「按品种/Episode/seed 哈希确定的随机价位」或
  「笔中点」，重算 `random_level_pos`、`entry_vs_random_atr`、`entry_vs_mid_atr` 同一张分位表。
- **统计**：每个特征按样本内分位数分桶（`q = min(quantiles, n)`，并列归入同桶，空桶保留），
  报桶内 `label_atr` 均值、`label_sign>0` 命中率、`r_net` 均值、`r_net>0` 胜率；顶-底差用按
  UTC 月份分块的时间块 bootstrap 95% CI（同月跨品种同进同出，`bootstrap_draws`、`seed` 可配）。
  `feature_summary` 给出分布与相对 `segment_bars`、`atr_pct` 的 Spearman 相关。
- **口径提醒**：`label_atr` 为无成本标签层，`r_net` 已扣 14bp 往返成本；探针未控制
  regime / 笔幅 / 时长，也未做多重比较校正，只能产出假设，不能当作验证结果。
- **测试**：`tests/test_leg_chip_probe.py`（插值、分桶、缺失/小样本、bootstrap 确定性、空帧、报告关键段落）。
- **定向稳健性（`--focus [feature]`，默认 `top_peak_share`）**：
  - `subgroup_spreads` 按年份/方向/regime/品种分组算各特征 Q1-Q5 顶-底差；
  - `threshold_lift` 按 `feature >= threshold` 二分组并做 UTC 月份时间块 bootstrap；
  - `controlled_difference` 用 OLS（特征高/低哑变量 + 峰数分类哑变量 + ATR%/段长五分位哑变量）
    估计条件差，同一时间块 bootstrap 给 CI；
  - `placebo_peak_share`：同一笔同一批 bin 权重用固定 seed 随机置换，按同一峰聚类口径重算
    最大峰占比，保留权重边际分布、破坏价格位置结构；
  - 报告附 `poc_pos` 负向 `r_net` 差的分方向/年份/品种复核与条件差。
- **首轮探索观察（usdm 4h 8 品种，2622 行；仅作假设，不进 evidence）**：
  - `top_peak_share` 顶-底 `r_net` 差 +0.277 CI [+0.079, +0.511]；阈值 0.5/0.7/0.8 的
    `r_net` CI 下界 >0（0.6 临界）；年份 6/7、方向 2/2、regime 6/6、品种 6/8 的
    `n>=30` 分组 `Δr_net > 0`；控制后 `Δlabel` CI 跨 0，控制后 `Δr_net` +0.171
    CI [+0.014, +0.322]；置换 placebo 的 `Δr_net` +0.058 CI [-0.123, +0.250]。
  - `poc_pos` 顶-底 `r_net` 差 -0.240 CI [-0.438, -0.036]；方向 2/2、年份 6/7、
    品种 5/8 组为负；控制后 `Δr_net` -0.102 CI [-0.256, +0.055] 跨 0。

## 三十七、挤压动量基率扫描（squeeze-momentum-scan-v1，2026-12-30）

入口：`evaluation/squeeze_momentum_report.py`（只读 `.data/klines/{market}`，写
`.data/trade-review/SQUEEZE_MOMENTUM_{market}_{interval}[_tag].md/.json`；不写 `evidence/`、
不追加 `trials.jsonl`、不进策略、不改前端）。探索计划 `.memory/91-squeeze-momentum-exploration-plan.md`。

- **冻结口径**（`ScanSpec`，指纹 `f001775d9d0b1304`）：BB 20 / **1.5**×总体标准差（对齐原 Pine
  脚本实际使用的 `kc_mult`）、KC 20 / 1.5×ATR20（TrueRange）、ATR 波动测量 14、窗 `k∈{3,5,10}` 根、
  长挤压 ≥8 根、`min_samples=30`、`min_breadth_n=10`、分段 2025 discovery / 2026 holdout；
  `fingerprint()` = 参数 JSON 的 sha256 前 16 位。`--bb-multiple 2.0` 走 `_bb2` 后缀，不覆盖默认报告。
  审查修复前旧默认 2.0（指纹 `af4b4621c0bab87f`）的历史报告保留在 `_bb2` 文件，不作为当前默认口径。
- **事件与格**：事件根 `i` 的 known_at 为第 `i` 根收盘（`build_facts` 逐点因果；`momentum`
  首个有限下标 38）；扫描/前向剔除最后一根未收盘 K 线，有效结果窗终点 `i+k < n-1`，ATR 类要求
  两端有限。状态画像 `runs` 只统计动量有效区间相关段。五族 × 3 窗 = 42 格：
  `squeeze_expansion`（挤压释放 / 持续≥8 根 → 未来 k 根 ATR14 上升，基线 = 同批有效 bar
  ATR14 上升率）、`squeeze_release_direction`（释放根动量 >0 / <0 → 未来 k 根涨 / 跌）、
  `squeeze_quadrant`（四态 → 顺动量方向涨 / 跌）、`squeeze_flip`（四色翻转：亮绿→深绿、
  深绿→亮绿、红→暗红、暗红→红）、`squeeze_zero_cross`（动量上穿 / 下穿零轴）。
  四态：亮绿 `val>0 且 >prev`、深绿 `val>0 且 ≤prev`、红 `val≤0 且 <prev`、暗红 `val≤0 且 ≥prev`
  （首根 prev=0，对齐 Pine `nz(val[1])`）。
- **统计**：`n / successes / rate / 95% Wilson（research.stats.wilson_interval）/ baseline_n /
  baseline_successes / baseline_rate / lift / lift Wald 95% CI（与 research/base_rates.py::lift_ci
  同式）/ breadth（单品种 n≥10 且命中率 > 该品种基线；`positive/eligible`）/ discovery_lift /
  holdout_lift（同年事件率 − 同年基线率）`；`n<30` → `INSUFFICIENT`，只留计数、派生字段全 None。
  **雷达候选** = OK + `lift_ci_low>0` + `breadth≥0.5` + 2025/2026 分段 lift 同正（描述性筛选，
  非验证、不进池）。
- **测试**：`tests/test_squeeze_momentum_report.py` 23 用例（四态规则、挤压段/释放事件及 NONE
  不算释放、Wald 区间公式、fingerprint、facts 与 `squeeze_momentum()`/`atr_series()` 对拍、
  未来数据变异因果性、10 根手工样本逐格计数、长挤压阈值、空样本、聚合 rate/Wilson/lift/广度/
  分段/雷达排序、INSUFFICIENT 隐藏概率、缺失基线/空 tally、Markdown 五段渲染、JSON 可序列化、
  CLI 落盘与 `_bb2` 命名、缺数据跳过）。
- **修复前首轮实跑**（旧 2.0 默认口径；当前 1.5 重跑结果见第四十章；spot/usdm × 4h/1h 各 8 品种，1d spot 7 品种缺 LINK、usdm 8 品种；
  六份报告均 42 格 OK、0 格 INSUFFICIENT；15m 缓存短且不齐，未跑、不解读）：
  - **状态画像**：动量有效区间内 ON 占比 28.0%–33.2%、NONE 恒 0%；每个数据集挤压段
    375–16680 段、已释放 375–16677 段、长挤压（≥8 根）161–7403 段；持续时长均值 8.1–9.6 根、
    中位 5–6、P90 19–22、最大 43（spot 1d）~115（spot 1h）。
  - **H1/H2 挤压释放 → ATR14 扩张（唯一全数据集稳定进雷达的族）**：k=5 普通释放 lift：
    spot 4h +6.9pp [+5.5, +8.3]、spot 1h +6.5 [+5.8, +7.3]、usdm 4h +6.5 [+4.9, +8.0]、
    usdm 1h +7.2 [+5.9, +8.5]、spot 1d +7.5 [+2.4, +12.7]、usdm 1d +3.7 [-1.4, +8.8]；
    长挤压（≥8 根）：+10.2 [+8.0, +12.3]、+7.6 [+6.5, +8.8]、+9.9 [+7.6, +12.3]、
    +7.6 [+5.6, +9.5]、+12.8 [+4.9, +20.6]、+11.4 [+3.1, +19.6]；k=3 与 k=10 同号
    （6 数据集 × 3 窗全部为正）；4h/1h 的 k=3/5 广度 8/8，k=10 除 usdm 1h 为 7/8 外均 8/8；
    spot 1d 长挤压 4/4（仅 4 个品种有 ≥10 个长释放事件）、usdm 1d 6/7；4h/1h 全部扩张格与
    全部长挤压格的 2025/2026 分段 lift 均为正（1d 普通释放 k=5 的 discovery 略负：
    spot -0.8pp、usdm -1.0pp，1d 长挤压仍两段同正）。**长挤压释放的 lift 在 6 个数据集的
    k=5 上全部大于普通释放**（"挤得越久，释放后波动扩张越强"）。
  - **H3 释放方向**：4h/1h 基本为 0 或负（spot 4h 动量为正→上涨 +0.2 [-1.7, +2.2]、
    动量为负→下跌 -2.9 [-4.9, -1.0]；usdm 4h -1.4 / -4.7；spot 1h -2.4 / -2.6；
    usdm 1h -1.6 / -0.5）；仅 spot 1d「动量为正→上涨」+9.0 [+1.6, +16.4]（n=172，k=5）
    进雷达，但 usdm 1d 同格仅 +1.2 [-6.2, +8.6]，不具跨数据集一致性。
  - **H4 四态方向**：4h/1h 四态"顺动量"格 lift 全为负或约 0：k=5 亮绿→上涨
    -1.0~-2.5pp（4h 广度 0/8，1h 广度 0–12%）、红→下跌 -0.8~-2.6pp（4h 广度 0/8）、
    深绿/暗红约 -0.9~-1.8pp；1d 反转为小幅顺向（spot 1d 亮绿 +2.5、暗红 +4.0；usdm 1d
    亮绿 +2.2、暗红 +2.6，暗红 3 窗均进雷达；深绿、红仍为负）。→ 方向性随周期变号，
    不具跨周期一致性；4h/1h 上更接近轻微均值回归（幅度 1–3pp）。
  - **H5 翻色**：4h/1h 上「动量转强·深绿→亮绿→上涨」-0.2~-3.2pp、「空头加速·暗红→红→下跌」
    -2.5~-5.4pp 全部为负（4 个 4h/1h 数据集、3 窗）；「动量转弱·亮绿→深绿→下跌」与
    「空头减速·红→暗红→上涨」小幅正（+0.1~+2.2pp），个别格进雷达（如 spot 4h/usdm 4h
    空头减速 k=3、usdm 1h 转弱 k=5/10），但跨数据集/窗口不稳定。
  - **H6 过零**：k=5 全部约 ±1pp 且 CI 多数跨 0（spot 4h +0.1/-1.0、usdm 4h +0.4/-1.1、
    spot 1h +0.2/+0.3、usdm 1h +1.1/+0.4）；仅 spot 1h k=10 两格进雷达，不具一致性。
  - **Stage 2 参数敏感性（修复前以 `--bb-multiple 1.5` 模拟原 Pine 口径，spot/usdm × 4h/1h；修复后默认即 1.5，Stage 2 改以 2.0 对照）**：ON 占比
    升至 58.3%–60.3%，挤压段中位 13 根（更长）；挤压释放→ATR14 扩张 lift **更高**：k=5 普通释放
    +8.4 / +11.5 / +12.1 / +7.0pp，长挤压 +9.5 / +13.3 / +14.4 / +7.6pp，广度均 8/8，
    2025/2026 同正；四态/翻色格与默认口径**逐值相同**（四态只依赖回归动量，不依赖 BB 倍数）→
    H1/H2 稳健且对参数不敏感，方向类结论（4h/1h 轻微反向）不变。
  - **阶段结论**：唯一通过 Stage 2 的雷达族是 `squeeze_expansion`（H1/H2，尤以长挤压 ≥8 根
    版本最强）；方向类 H3–H6 留在描述层、不进 Stage 3。下一步仅考虑把 `squeeze_expansion`
    入池（`BaseRateFamily` 新族 + `base-rate-v4` 契约升级 + 源报告白名单），方向类不预注册；
    Stage 4 未启动。
    **Stage 3 已落地（2026-12-30，见第三十八章）**：仅 `squeeze_expansion` 入池（36 格 / 31 候选），
    方向类 4 族未加进 `BaseRateFamily`、不入池。
- **复现**：

```bash
uv run python -m chart_pattern_recognition.evaluation.squeeze_momentum_report --market spot --intervals 4h,1h,1d
uv run python -m chart_pattern_recognition.evaluation.squeeze_momentum_report --market usdm --intervals 4h,1h,1d
uv run python -m chart_pattern_recognition.evaluation.squeeze_momentum_report --market spot --intervals 4h,1h --bb-multiple 1.5
uv run python -m chart_pattern_recognition.evaluation.squeeze_momentum_report --market usdm --intervals 4h,1h --bb-multiple 1.5
```

## 三十八、挤压动量入基率池（base-rate-v4，2026-12-30）

探索计划 `.memory/91-squeeze-momentum-exploration-plan.md` Stage 3。仅 `squeeze_expansion`
入池（H1/H2）；方向类 4 族（`squeeze_release_direction` / `squeeze_quadrant` /
`squeeze_flip` / `squeeze_zero_cross`）留在描述层、未加进 `BaseRateFamily`、不入池。

- **契约升级**：`research/base_rates.py` `BASE_RATE_VERSION = "base-rate-v4"`；`BaseRateFamily`
  末尾新增 `SQUEEZE_EXPANSION = "squeeze_expansion"`；其余字段与候选规则不变。
- **适配**（`evaluation/base_rate_report.py`，`cells_from_squeeze_expansion`）：
  - 白名单只收默认口径 `SQUEEZE_MOMENTUM_{market}_{interval}.json`（文件名 4 段）；带参数后缀的
    变体（`_bb2`、`_k3-5` 等）不读——`cell_id` 不含口径参数，默认与变体同名格会触发重复格错误。
  - 只收 `family == "squeeze_expansion"` 且 `status == "OK"`、`n >= min_samples` 的格；情况 / 结果 /
    测量窗沿用源报告标签（`挤压释放`、`挤压释放·持续≥8根`、`ATR14上升`、`未来{k}根`），校验
    `window == 未来{window_bars}根` 与 `rate == successes / n`。
  - 基线 = 源报告 `baseline_successes / baseline_n`（同周期全体结算窗口无条件 ATR14 上升率），
    逐格校验与 `baseline_rate` 一致；广度 = `positive_symbols / eligible_symbols`
    （`eligible_symbols == 0` 为 None），带入 `discovery_lift / holdout_lift`；`leave_one_out_lift`
    为 None（源报告已带广度与分段，不依赖 sidecar）。
  - Markdown 口径说明补「挤压动量：同周期全体结算窗口的无条件 ATR14 上升率」；族标题
    「挤压动量 · 释放后波动扩张（squeeze_expansion）」。
- **测试**：`tests/test_base_rates.py`（v4 版本断言 + `squeeze_expansion` round-trip）；
  `tests/test_base_rate_report.py` 新增 3 用例（只收可测扩张格、逐字段校验报错、默认报告白名单
  与 `_bb2`/`_k3-5` 变体排除 + 候选无 unchecked + 标题渲染）。
- **修复前重跑结果**（2026-12-30，旧 2.0 口径；修复后为 4616 格 / 99 候选、squeeze 33 候选，见第四十章）：

  旧记录：`.data/trade-review/BASE_RATES.md/.json`
  - 16 份源报告 → **4616 格**（达到门槛 4596、样本不足 20）、**候选 97 个且全部 `unchecked = ()`**。
    v3 的 4580 格 / 66 候选原样保留（structure_atlas 64、convergence_breakout 2）。
  - `squeeze_expansion` **36 格全 OK**（6 份默认口径报告 × 2 情况 × 3 窗），**31 个入候选**：
    4h/1h 两市场 24 格全入；spot 1d 5/6（普通释放·未来5根 discovery −0.8pp 落选）；usdm 1d 2/6
    （普通释放 3 格 lift 下限为负；长挤压·未来10根下限 −2.0pp 落选）。
  - 候选按 lift 下限降序，前 15 名均为 `squeeze_expansion`；第 1 名 spot 1d 长挤压·未来3根
    （n=158，57.0% vs 基线 39.0%，lift +17.9pp [+10.1, +25.7]，广度 100%，2025 +5.8 / 2026 +25.2）。
    1d 格样本量小（n=143–379、7–8 品种），属于稀疏候选，预注册前需按 Stage 4 另行冻结判据。
- **治理**：不写 evidence/trials、不进策略、不改前端；候选不自动转预注册；Stage 4 未启动。
- **复现**：

```bash
uv run python -m chart_pattern_recognition.evaluation.base_rate_report
```

## 三十九、挤压动量 Stage 4：唯一预注册与首轮前向（2026-12-30）

按 `.memory/91` Stage 4 与人工确认的方案，从 `base-rate-v4` 的 squeeze 候选里**只挑 1 格**做唯一
预注册；不做多格扫描式注册、不预注册其他相关 k / 周期 / 市场格、不自动转注册。

- **为什么不选候选榜首**：榜首 `spot 1d` 长挤压·未来3根（`d9093477c2926051`，n=158、7 品种）
  稀疏，holdout 分段 +25.2pp 主导，前向积累慢，且 31 个相关候选里挑榜首有选择偏差。
- **唯一预注册（审查修复后作废）**：`usdm 4h`、`挤压释放·持续≥8根`、`ATR14上升`、`未来5根`
  （`cell_id = cef37372b596e086`）；2026-12-30 声明 → `R-BASE-SQUEEZE-4H-LONG-001`，
  `spec_hash = 895d7a09fd420de1`；冻结判据 `frozen_at = 2026-12-30`、`min_forward_n = 100`、
  `min_breadth = 0.5`、`min_lift_ci_low = 0.0`；冻结基线沿用池里的 **42.02%**
  （n=118711，同 8 品种同周期所有有效 bar 的无条件 ATR14 上升率，不换）。
  草案与完整判据见 `.memory/92-preregistration-squeeze-usdm-4h-long-future5.md`；
  `spot 4h` 同格（`b9a09bed75eea51b`，n=2151，lift +10.2pp，下限 +8.0pp）只作跨市场复现背景。
- **前向实现**（`research/base_rate_forward.py`）：
  - `parse_frozen_definition(condition, window, outcome=...)` 新增挤压释放分支 →
    `FrozenSqueeze(long_min_bars, window_bars)`（`挤压释放` 任意持续 / `挤压释放·持续≥N根`；
    结果口径必须为 `ATR14上升`）。
  - `scan_squeeze_forward` / `collect_squeeze_forward` 按默认 `ScanSpec` 口径（指纹
    `f001775d9d0b1304`，不一致报错）：`build_facts()`（`squeeze_momentum()` + `atr_series(14)`）→
    `release_events()` 释放根 `index = run.end + 1` 与 `duration`；事件要求
    `momentum_start <= index < n-1-k`、释放根收盘时刻 `> frozen_at`、`duration >= long_min_bars`、
    窗口两端 ATR 有限；`up = atr[index+k] > atr[index]`；同品种按 `confirm_index` 升序、结果窗重叠
    跳过（复用泛型 `select_non_overlapping`）。
  - 样本 `SqueezeForwardSample`（10 字段）：`symbol, confirm_time, squeeze_start_index,
    confirm_index, entry_close, atr, end_time, end_atr, atr_change, up`（`confirm_time` / `end_time`
    分别为释放根 / 结果根的收盘时刻）；独立 append-only JSONL
    读写（`load_squeeze_samples` / `append_squeeze_samples`，按 `(symbol, confirm_time)` 去重，
    不改变结构图谱 `ForwardSample` 的 10 字段契约）。
  - `evaluate_forward` 两族共用判据容器；挤压释放的前向对照基线 = 同品种冻结后所有有效 bar
    `[start, n-1-k)` 且该 bar 收盘时刻 `> frozen_at` 的无条件 ATR14 上升率（按品种切分作为广度分母，
    不替换冻结基线）；报告 Markdown 的基线口径标签按 family 切换。
  - CLI `main` 按 `FrozenSqueeze` / `FrozenPattern` 分支选扫描器与 JSONL 读写，报告/证据/台账输出
    路径不变；`base-rate-forward-v1` 不变。
- **口径核对**（真实 4h 缓存、`frozen_at=0` 全历史）：8 品种原始长挤压释放 1784 条、非重叠接受
  1784 条（发现期无重叠跳过），前向对照基线 n=118711、up=49887、rate=0.4202390679886447，
  与 `SQUEEZE_MOMENTUM_usdm_4h.json` / 池格逐值一致；每品种基线 n 合计 118711。
- **声明与首轮前向**：
  - `base_rate_prereg` 追加 registry → `BASE_RATES_PREREGS.json` 共 2 条
    （`R-BASE-ATLAS-5M-001`、`R-BASE-SQUEEZE-4H-LONG-001`），未入 `trials.jsonl`。
  - `base_rate_forward --hypothesis-id R-BASE-SQUEEZE-4H-LONG-001` → **`pending n=0/100`**，
    无样本文件、无 evidence、台账仍 124 行；8 品种 4h 末端 2026-12-15 ~ 2026-12-29 08:00 UTC
    （ETH），早于冻结时刻，`n=0` 是预期。报告
    `.data/trade-review/BASE_RATE_FORWARD_R-BASE-SQUEEZE-4H-LONG-001.md/.json`。
- **测试**：`tests/test_base_rate_forward.py` 新增 8 个用例（挤压释放解析与非法文本、`FrozenSqueeze`
  长挤压过滤 + 基线计数、任意持续重叠跳过、冻结前过滤、`scan_squeeze_forward` 坏帧、JSONL 往返
  与 10 字段、`evaluate_forward` + evidence family + 报告标签、CLI pending 分支）；原 26 个结构图谱
  用例保持通过（合计 34）。
- **治理**：前向通过前不接前端、不进策略、不做回测；`REJECTED` 不换皮重测；不根据前向结果改判据。
- **复现**：

```bash
uv run python -m chart_pattern_recognition.evaluation.base_rate_prereg --cell-id cef37372b596e086 --hypothesis-id R-BASE-SQUEEZE-4H-LONG-001 --frozen-at 2026-12-30 --min-forward-n 100 --min-breadth 0.5 --min-lift-ci-low 0.0
uv run python -m chart_pattern_recognition.evaluation.base_rate_forward --hypothesis-id R-BASE-SQUEEZE-4H-LONG-001
```

## 四十、挤压动量代码审查修复（2026-12-30）

对挤压动量实现做 defect-first 审查后确认 5 项问题并修复（旧报告归档于
`.data/trade-review/_pre_review_squeeze/`，不删除历史）：

1. **BB 倍数口径（P1）**：原 Pine 脚本 `dev = multKC * stdev(source, length)`，声明的
   `mult=2.0` 是死参数；默认 `bb_mult / bb_multiple / bbMultiple` 统一改为 **1.5** 以逐值对齐
   原脚本，仍保留显式覆写（如 `--bb-multiple 2.0` 输出 `_bb2` 后缀）。
2. **未收盘末根（P1）**：`squeeze_momentum_report.tally_facts` 与
   `base_rate_forward.collect_squeeze_forward` 均以 `settled_end = n - 1` 为右边界，事件/基线的
   结果窗终点要求 `i + k < n - 1`；最后一根 K 线的价格、ATR、状态不再影响统计或前向样本。
3. **前端零轴状态点（P2）**：`squeezeRenderSpec` 不再只在状态切换根输出 marker，每个有效
   动量点都输出一个零轴圆点（状态色）；`frontends/chart/src/indicators.ts` 参数默认同步为 1.5。
4. **状态画像（P3）**：`tally_facts` 的 `runs` 只保留与动量有效区间相交的挤压段，
   `state_counts` 与 `momentum_bars` 同在 `[start, settled_end)` 口径。
5. **时间语义（P3）**：前向样本 `confirm_time` 改为释放根**收盘时刻**、`end_time` 改为结果根
   收盘时刻（`bar_close(interval, open_time)`）；事件与对照基线均按 `close_time > frozen_at`
   严格切分，避免冻结日当天亚日周期被误判为冻结前。`scan_squeeze_forward` /
   `collect_squeeze_forward` 新增 `interval` 参数，CLI 传入当前周期。

**默认指纹**：`ScanSpec().fingerprint() = f001775d9d0b1304`（旧 `af4b4621c0bab87f` 对应 2.0）。
**重跑结果**（修正后默认口径，全 6 份扫描报告）：

- 状态画像 ON 占比 53.5%–60.3%（旧 2.0 为 28.0%–33.2%），中位持续 13–14 根。
- `usdm 4h` 长挤压释放 k=5：`n=2615`，事件率 55.3%，基线 42.0%（n=118703），lift
  **+13.3pp**（Wald 95% CI [+11.3, +15.2]pp），广度 8/8；`spot 4h` 同格 n=3231，lift +14.4pp
  ([+12.7, +16.1]pp)；其余 4h/1h/1d 格见报告。
- 基率池重跑（`BASE_RATES.json`）：**4616 格 / 99 候选**，其中 `squeeze_expansion` 36 格全 OK、
  **33 个候选**（旧 2.0 为 97 / 31）。
- 12 币随机中小市值探索报告重跑：`n=2130`、up=1103、事件率 51.8%、基线 40.8%
  （n=96144）、lift **+11.0pp**（95% CI [+8.8, +13.1]pp）、广度 12/12（旧报告 n=1482 / 49.3% /
  +8.5pp / 11/12）。
- 旧预注册 `R-BASE-SQUEEZE-4H-LONG-001` 绑定旧 2.0 与旧时间语义，且尚无前向样本，标记为
  **作废**（registry 记录保留作历史，不用于前向判据或采样）；重新预注册需人工确认。
- **验证**：`uv run pytest -q` **4364 passed, 1 skipped**；`uv run pyright` 0 errors / 0 warnings；
  `uv run ruff check .` 通过；`npm test` 67 个前端测试文件全通过；`npm run build` 通过。

## 四十一、预注册作废/重开治理（base-rate-prereg-v1 生命周期，2026-12-30）

**问题**：旧 `R-BASE-SQUEEZE-4H-LONG-001` 仅存在于 registry 且已判定作废，但 `Preregistration`
没有生命周期字段，`base_rate_forward` 仍会按旧冻结基线与旧口径读取并采样；同时
`declare_preregistration` 对同 `cell_id` 一律拒绝，缺少“作废后换新 ID 重开”的正规路径。

**机制**（`research/base_rate_gate.py` + `evaluation/base_rate_prereg.py` +
`research/base_rate_forward.py`）：

- `Preregistration` 增加可选生命周期字段 `invalidated_at / invalidation_reason /
  superseded_by`，`is_active` 仅在未作废时为真；**这些字段不进入 `spec`，作废不改
  `spec_hash`**，旧记录缺字段时按 active 加载以兼容既有 registry。
- `invalidate_preregistration(registry, hypothesis_id, reason=..., superseded_by=...)`
  原位标记 void 并原子写回；同一条重复作废报 `GateError`。CLI 增加
  `base_rate_prereg --void <id> --reason ... [--superseded-by ...]`。
- `declare_preregistration`：`hypothesis_id` 永久唯一（作废记录也不得复用）；同一
  `cell_id` 仅在旧记录全部 void 后允许使用**新 hypothesis_id**重新声明；active 同
  definition 仍按原规则拒绝。
- `base_rate_forward`：读到 void 预注册立即打印作废原因并返回 1，不采样、不写报告/样本/
  evidence/台账；`build_evidence_record` 也拒绝 void 预注册，防止绕过 CLI 写证据。

**落地**：真实 `.data/trade-review/BASE_RATES_PREREGS.json` 已把
`R-BASE-SQUEEZE-4H-LONG-001` 原位标注为 void（`spec_hash` 仍为 `895d7a09fd420de1`，
`R-BASE-ATLAS-5M-001` 保持 active）。实际执行
`base_rate_forward --hypothesis-id R-BASE-SQUEEZE-4H-LONG-001` 返回 1，输出
`预注册已作废，禁止前向采样` 并附原因，未产生任何新文件；`evidence/trials.jsonl` 保持 124 行。

**重开规则**：旧 ID 永久退休；重新预注册需人工确认，必须换新 `hypothesis_id`（建议
`R-BASE-SQUEEZE-4H-LONG-002`）、按 1.5 修复后口径重跑 `BASE_RATES` 得到候选格、使用新
`frozen_at` 走标准 `base_rate_prereg` 声明；旧 2.0 记录与新 1.5 扫描结果不得混用。

**验证**：`uv run pytest -q tests/test_base_rate_gate.py tests/test_base_rate_forward.py
tests/test_base_rate_prereg.py` 56 passed；全量 `uv run pytest -q` **4370 passed, 1 skipped**；
`uv run pyright` 0 errors / 0 warnings；`uv run ruff check .` 通过。`evidence/trials.jsonl` 未触碰。

## 四十二、随机中小市值挤压探索报告脚本化（squeeze-midsmall-exploratory-v1，2026-12-30）

**目的**：把 `.data/trade-review/SQUEEZE_MOMENTUM_USDM_4H_MIDSMALL_RANDOM.md/.json` 的
手工随机探索变成可复现只读脚本：固定选币种子与市值快照日、复用现有挤压前向口径，并显式审计
选池排除项；不写 `evidence/`、不追加 `trials.jsonl`、不改预注册 registry、不进策略/前端。

**模块**（`evaluation/squeeze_midsmall_report.py`）：

- `select_universe`：取 `klines/{market}/*_{interval}.parquet` 与 `market_cap/*.parquet` 的
  symbol 并集；逐符号过滤（缺市值快照 / 缺行情 / bars < `min_bars` / 市值不在
  `[$50M, $1B)`）；池按 symbol 升序，按层顺序共用单个 `random.Random(seed)` 做 `sample`；
  配额不足抛 `SelectionError`；返回 `selected`、`pool_counts`、`exclusions`、
  `universe_count`、`as_of` 等审计信息。
- `build_report` / `build_symbol_analysis`：强制默认 `ScanSpec()` 指纹等于冻结值
  `f001775d9d0b1304`，使用 `FrozenSqueeze(long_min_bars=8, window_bars=5)` 与
  `collect_squeeze_forward(frozen_at=0)`；事件年取 `confirm_time` 的 UTC 年，基线年取
  `bar_close(interval, bar_time)` 的 UTC 年；lift CI 复用 `squeeze_momentum_report.lift_interval`；
  品种正口径为 `n >= 3` 且事件率 > 自身基线，广度分母为 `n > 0` 的品种数。
- `build_payload` / `render_markdown`：保留旧报告全部字段与 stem；JSON 仅在 `selection`
  下新增 `as_of`、`universe_count`、`exclusions` 审计字段，其余字段（含 `pooled`、`symbols`、
  `years`）与旧报告逐项精确一致。
- CLI：`uv run python -m chart_pattern_recognition.evaluation.squeeze_midsmall_report
  --data-dir .data --output-dir .data/trade-review --market usdm --interval 4h
  --seed 20261230 --min-bars 2190 --as-of 2026-12-18 --generated-on 2026-12-30`；
  `--ledger` 仅为边界声明参数，不会写入任何台账。

**复现结果**：12 币顺序、分层池大小（57 选 6 / 19 选 3 / 13 选 3）、`pooled n=2130`、
`up=1103`、`baseline_n=96144`、`baseline_up=39232`、lift `+11.0pp`（95% CI
[+8.8, +13.1]pp）、广度 `12/12`、`years=2020..2026` 全部与旧 JSON 精确一致；选池审计：
`universe_count=536`，排除 `insufficient_bars=120`、`missing_kline=109`、
`missing_market_cap=19`、`out_of_cap_range=199`。

**验证**：`tests/test_squeeze_midsmall_report.py` 8 passed（含真实缓存回归精确复现）；全量
`uv run pytest -q` **4378 passed, 1 skipped**；`uv run pyright` 0 errors / 0 warnings；
`uv run ruff check .` 通过；`evidence/trials.jsonl` 仍 124 行、哈希未变，
`BASE_RATES_PREREGS.json` 哈希未变。

## 四十三、重新预注册 R-BASE-SQUEEZE-4H-LONG-002 与前向基线（base-rate-prereg-v1，2026-12-30）

**背景**：`R-BASE-SQUEEZE-4H-LONG-001` 已因旧 BB 2.0 / 旧末根边界 / bar 开盘时间语义作废，
经人工确认按修复后 1.5 口径重开；旧 `hypothesis_id` 永久退休，旧记录保留为历史。

**候选格（`BASE_RATES.json`，`base-rate-v4`，修复后默认口径）**：

- `cell_id = cef37372b596e086`（`usdm 4h`，`挤压释放·持续≥8根 → ATR14上升 @ 未来5根`）；
- `n = 2615`，成功率 `55.30%`（1446/2615）；冻结基线 `42.02%`
  （`0.4202084193322831`，`baseline_n = 118703`）；
- lift `+13.28pp`，Wald 95% CI `[+11.35, +15.20]pp`，广度 `8/8`；
- 分段 lift：2025 `+14.20pp`、2026 `+12.41pp`；来源
  `.data/trade-review/SQUEEZE_MOMENTUM_usdm_4h.json`，`spec.fingerprint = f001775d9d0b1304`。

**新预注册**（`.memory/93-preregistration-squeeze-usdm-4h-long-future5-v2.md`）：

- `hypothesis_id = R-BASE-SQUEEZE-4H-LONG-002`，`frozen_at = 2026-12-31`，
  `spec_hash = 4b020dfa5928787c`；判据保持 `min_forward_n = 100`、`min_breadth = 0.5`、
  `min_lift_ci_low = 0.0`；
- 冻结定义：8 主流 `usdm 4h`、BB(20, 1.5) / KC(20, 1.5, TrueRange) / ATR14、连续 ON ≥8 根后的
  释放根、`confirm_time = bar_close("4h", time[index])`、`index + 5 < n - 1`、窗口 `ATR14上升`、
  非重叠结果窗；前向只接受 `close_time > 2026-12-31T00:00:00Z` 的事件；
- 旧 `R-BASE-SQUEEZE-4H-LONG-001` 保持 void（`spec_hash = 895d7a09fd420de1` 不变），
  `base_rate_forward --hypothesis-id R-BASE-SQUEEZE-4H-LONG-001` 仍返回 1；
- 首轮前向：`status = pending`，`n = 0/100`，数据末端 `2026-12-29T08:00:00+00:00`（早于冻结日，
  pending 为预期）；报告 `.data/trade-review/BASE_RATE_FORWARD_R-BASE-SQUEEZE-4H-LONG-002.md/.json`，
  未创建/追加样本 JSONL。

**边界**：前向通过前不接前端、不进策略、不做盈亏回测；`evidence/trials.jsonl` 保持 124 行
（哈希未变），`BASE_RATES.json` 与 `SQUEEZE_MOMENTUM_usdm_4h.json` 未改动。

**验证**：registry 三条记录（ATLAS-5M active、SQUEEZE-001 void、SQUEEZE-002 active）；
全量 `uv run pytest -q` **4378 passed, 1 skipped**；`uv run pyright` 0 errors / 0 warnings；
`uv run ruff check .` 通过；`evidence/trials.jsonl` 保持 124 行且哈希未变，
`BASE_RATES.json` 与 `SQUEEZE_MOMENTUM_usdm_4h.json` 哈希未变，旧 001 记录逐字段未改动。

## 四十四、基率前向采样接入常驻 jobs（base-rate-forward-v1，2026-12-30）

**背景**：`jobs._update_forward` 此前只调用 `perp_bos_forward.update(now, fetch=True)`，会顺带增量
刷新 8 主流 4h K 线，但不会调用基率预注册前向采样；`R-BASE-SQUEEZE-4H-LONG-002` 冻结后若只靠
手动 CLI，前向样本不会随 4h 收盘自动累积。

**实现**：

- `research/base_rate_forward.py` 新增 `ForwardUpdate`、`update_prereg(...)` 与
  `update_active(now, intervals=("4h",))`：
  - `update_prereg` 抽取原 CLI 的扫描（结构图谱 / 挤压释放）、append-only 样本、判据评估、报告写入
    与终态 evidence / 台账逻辑，返回结构化摘要；作废预注册拒绝、无可用 K 线抛 `RuntimeError`；
  - `update_active` 只自动处理 active 且区间在 `intervals` 内的预注册；void / 非当前 intervals
    （当时 `R-BASE-ATLAS-5M-001` 尚未在自动范围）返回 `skipped` 并说明原因；单个预注册失败返回
    `error`，不阻断其它记录；
  - CLI `main` 复用 `update_prereg`，原有 `--hypothesis-id/--registry/--kline-dir/--samples/
    --output-dir/--ledger/--evidence-dir` 行为与作废/未知 ID 返回码保持不变。
- `jobs._update_forward`：先执行现有 `perp_bos_forward.update(now, fetch=True)` 刷新 4h 缓存，
  再调用 `base_rate_forward.update_active(now=now)`；任务 detail 追加
  `base_rate=<id> <status> n=x/y +added`，有 error 时以 `perp_bos 已更新（...）；基率前向失败：...`
  标记任务失败，保留现有 4h 触发时刻、失败隔离、`runs.jsonl` 与 `heartbeat.json` 结构。
- 5m 预注册当时不在本次自动范围：jobs 现有缓存同步只覆盖 8 主流 4h；`R-BASE-ATLAS-5M-001` 当时
  继续手动运行，第四十五章已单独接入 5m 数据同步并扩展为自动采样。

**真实 registry 验证**：离线调用 `update_active(now=当前 UTC)`：
`R-BASE-SQUEEZE-4H-LONG-002` 返回 `pending n=0/100`，数据末端 `2026-12-29T08:00:00+00:00`，
新增样本 0、台账新增 0；旧 `R-BASE-SQUEEZE-4H-LONG-001` 与 5m `R-BASE-ATLAS-5M-001` 均为
`skipped`。报告 `.data/trade-review/BASE_RATE_FORWARD_R-BASE-SQUEEZE-4H-LONG-002.md/.json`
已更新 `generated_at`，未创建样本 JSONL、未写 evidence；`evidence/trials.jsonl` 保持 124 行
（SHA-256 `baa4be00...f5b1` 不变），`BASE_RATES_PREREGS.json` 哈希不变。

**验证**：`tests/test_base_rate_forward.py` 44 passed、`tests/test_jobs.py` 12 passed（新增覆盖
4h 处理 / 5m 跳过、重复运行样本不重复、作废跳过、单预注册错误隔离、终态 evidence 只写一次、
jobs 顺序与失败标记）；全量 `uv run pytest -q` **4386 passed, 1 skipped**；
`uv run pyright` 0 errors / 0 warnings；`uv run ruff check .` 通过。

## 四十五、5m 结构图谱基率前向接入自动采样（base-rate-forward-v1，2026-12-30）

**背景**：`jobs` 前向任务原先只刷新 4h 缓存并只调用 `update_active(now=now)`，5m 预注册
`R-BASE-ATLAS-5M-001` 始终被 `skipped`；本地 5m 缓存也落后于 4h 缓存，冻结定义只能靠手动 CLI
采样，无法随常驻任务自动累积。

**实现**：

- `jobs.refresh_base_rate_5m(now, *, cache_dir=DEFAULT_KLINE_CACHE_DIR, symbols=None)`：
  遍历冻结的 8 个品种，读取 `KlineStore` 中 5m 缓存；已有缓存从最后一根时间戳开始补，
  空缓存回看 30 天，复用 `market.quotes.load_ohlcv_range(..., cache_dir=.data/klines)` 增量补齐
  已收盘 5m K 线（`KlineStore` 仍负责去重、过滤未收盘与保留最新上限）；不直接访问网络以外的新
  数据源，不改变 `base_rate_forward` 只读本地缓存的契约。
- `jobs._update_forward` 顺序改为：`perp_bos_forward.update(now, fetch=True)` 刷新 4h 并更新 paper →
  `refresh_base_rate_5m(now)` 补齐 5m 缓存 → `base_rate_forward.update_active(now=now,
  intervals=("4h","5m"))` 同时采样 4h 与 5m 预注册；detail 增加 `klines_5m=<n> symbols`。
- 失败隔离：5m 缓存刷新失败时不阻断已就绪的 4h 采样，仍调用 `update_active(intervals=("4h",))`，
  随后以 `5m K 线刷新失败：...；仅完成 4h 采样：base_rate=...` 将 forward 标记为错误；单个预注册
  错误仍与既有逻辑一致标记 forward 失败；不写 `evidence/`、不追加 `trials.jsonl`、不改预注册判据。

**真实 registry 运行**：2026-12-30 对真实 `.data` 执行 `refresh_base_rate_5m(now)`，8 个冻结品种
5m 缓存末端均由旧位置补齐到 `2026-12-30T08:30:00+00:00`（每文件保持 200000 根上限）；
`update_active(now=now, intervals=("4h","5m"))` 返回 `R-BASE-ATLAS-5M-001 pending n=0/50`（不再
`skipped`）、`R-BASE-SQUEEZE-4H-LONG-002 pending n=0/100`、旧 001 `skipped`；两预注册均未产生前向
样本或台账，`evidence/trials.jsonl` 保持 124 行且 SHA-256 未变，
`BASE_RATES_PREREGS.json` 哈希未变。

**验证**：`tests/test_jobs.py` 15 passed（覆盖 4h→5m 刷新→4h/5m 采样顺序、5m 刷新失败后保留 4h
采样、从缓存末端/空缓存回看 30 天的参数）；全量 `uv run pytest -q` **4388 passed, 1 skipped**；
`uv run pyright` 0 errors / 0 warnings；`uv run ruff check .` 通过。
