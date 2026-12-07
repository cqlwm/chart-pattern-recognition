# 预注册：MSF 三笔结构对 level BOS 的增量检验 v1

**冻结时间**：2026-12-07
**规则指纹**：`76af0b47210da30d`（`msf-incr-v1`；参数串见文末，改动任一参数即变）
**研究编号**：`R-MSF-INCR-001`
**统计族**：`msf_incremental`
**上游**：`.memory/34-market-structure-framework.md`（msf-v1.1）、
`.memory/35-preregistration-msf-structure-break.md`（R-MSF-BREAK-001）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）

---

## 一、问题

R-MSF-BREAK-001 发现：4h trend 结构突破的 86% 与单折点 level 突破**同一根**，
因此“结构突破有正 R”不能证明**三笔结构层**有增量。本轮只问一个问题：

> 在**同一批 level BOS 事件**里，被 MSF trend 条件命中的事件，前向净 R 是否
> 高于未被命中的事件？

这是**条件选择检验**，不是策略回测。基线固定为 `structure_breakout.py` 的 level BOS；
MSF 只作为一个已知于当根的二元条件，不改变入场、止损、目标或时间屏障。

**主假设**：

> 在 1h + 4h 的 level BOS 合并样本中，MSF trend 条件命中的事件净 R 均值
> 高于未命中的事件，差值 ≥ +0.10R，且在分层置换与时间块 bootstrap 下都显著。

**为什么以 level BOS 为单元**：MSF trend 事件本身就是 level BOS 的子集；直接比较
两个事件集会把“样本组成不同”误读成“结构有增量”。固定基线后，处理组与控制组
只差一个条件，才是增量检验。

## 二、定义（不得再改）

| 项 | 取值 |
| --- | --- |
| 市场 | Binance spot（不含资金费） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、BNBUSDT、XRPUSDT、DOGEUSDT、ADAUSDT、LINKUSDT |
| 周期 | 1h、4h（主检验合并；分周期为次检验） |
| 区间 | 各品种全部缓存历史 |
| 折点 | `zigzag_indicator`；AlphaTrend `atr_multiple=1.0`、`period=8` |
| 基线事件 | `structure_breakout.detect_structure_breaks` 的 `kind == BOS` 事件；`buffer_atr=0` |
| 处理（treated） | 同一根、同方向、且存在 MSF trend 事件，其 `level_price` 与 level BOS 的 `level_price` 差 ≤ 0.1 ATR |
| MSF trend | `market_structure.detect_structure_breakouts` 中 `bias != 0` 且 `direction == bias` 的事件 |
| 控制（control） | 同一批 level BOS 中不满足处理条件的事件 |
| 入场 | level BOS 突破根收盘价（与 R-STRUCTURE-BREAK-001 一致） |
| 屏障 | 1 ATR 止损 / 2 ATR 目标 / 1h 200 根 / 4h 60 根 |
| 成本 | 14bp 往返（taker 5bp ×2 + 滑点 2bp ×2），按入场价折算成 R |
| 分层 | interval × symbol × year × direction × break_distance 二桶（<0.5 / ≥0.5 ATR） |
| 可用单元 | 处理组与控制组都非空、且该层至少 2 个事件；不满足的层整层剔除 |
| 覆盖率 | 可用层事件数 / 全部 level BOS 事件数；主检验要求 ≥ 80% |

样本量（2026-12-07 仅计数，未算收益）：4h level BOS 586（treated 239 / control 347）；
1h level BOS 1967（treated 803 / control 1164）；二桶分层后预计可用约 2332 个事件。

## 三、主估计与推断

**估计量**：`diff = mean(R | treated) − mean(R | control)`，在全部可用层上按事件
加权（等价于合并样本的差值）。

**推断 1：分层置换检验**

1. 在每个层内随机重排 treated/control 标签，保持该层处理组数量不变；
2. 重算 `diff`；重复 5000 次，`seed=20261207`；
3. 单侧 p = `(1 + #{perm_diff >= observed_diff}) / (1 + 5000)`。

**推断 2：时间块 bootstrap**

1. 每个事件按周期归入时间块（1h 200 根、4h 60 根）；
2. 在每个 interval 内对有放回抽块，收集块内全部事件（两组一起），重算 `diff`；
3. 重复 2000 次，`seed=20261208`；
4. 单侧 p = `(1 + #{boot_diff <= 0}) / (1 + 2000)`；
5. 95% CI 取 `diff` 的 2.5/97.5 分位，仅作效应量展示。

**为什么两个都要**：置换检验在层内交换标签，控制 symbol/year/direction/破位强度；
块 bootstrap 保留时间聚集，防止同一段行情被当成独立样本。两者都过才认。

## 四、主判据（事先写死，全部满足才算“支持增量”）

1. 覆盖率 ≥ 80%；
2. `n_treated ≥ 500` 且 `n_control ≥ 500`；
3. 分层置换单侧 p < 0.05；
4. 时间块 bootstrap 单侧 p < 0.05；
5. `diff ≥ +0.10R`；
6. 1h 与 4h 的分周期 `diff` 都 > 0；
7. 8 个品种中至少 6 个品种的 `diff` > 0（每品种 treated/control 各 ≥ 10 才计入）。

**三态结论（必须按顺序判定）**：

- **支持增量**：1–7 全满足；
- **无可观测增量**：95% CI 上界 < +0.10R（即使 p 不显著，也可说“大于 0.10R 的增量
  被排除”）；
- **不确定**：其余情况（样本不足、方向不一致、CI 跨 SESOI）。

> 本轮不设“结构无效”的强结论。样本量只能排除**较大**增量（约 ≥0.2R），
> 不能排除 +0.05R 级别的小增量。

## 五、次检验（探索性，不作确认性结论）

1. 4h 单独、1h 单独的分层置换；
2. 处理改为 MSF `range` 条件（`bias == 0`），其余不变；
3. MSF trend 事件中**不在** level BOS 里的子集（预计 ~60 个），与同方向随机对照；
4. 最近邻匹配：每个 treated 在同 symbol × year × direction 内匹配 break_distance
   最接近的 control，比较配对差；
5. 剔除 BTC/ETH、剔除 2020/2022 的敏感性；
6. 分年、分品种、分方向、分破位距离的描述表。

次检验出现正号只能写成“下一轮预注册的线索”，不得并入主结论。

## 六、检验力与解释边界（事先写死）

- 以每笔 R 的 SD ≈ 1.5–1.7 估算，主样本 `n_t≈950 / n_c≈1350` 对 `diff=0.10R`
  的检验力只有约 40–55%；对 `diff=0.20R` 约 85–95%。
- 因此 **p ≥ 0.05 不能解释为“结构没有增量”**；只能说明“没有检测到较大增量”。
- 若 95% CI 上界 < +0.10R，才允许写“无可观测增量”；否则写“不确定”。
- 两个 interval 方向相反时，合并估计无解释意义，直接判“不确定”。

## 七、禁止事项（改了即违规）

1. 更换基线（例如用 MSF 事件本身当基线）、更换处理定义或 0.1 ATR 匹配容差；
2. 修改屏障、成本、时间屏障、分层维度、置换/ bootstrap 次数或 seed；
3. 看到结果后追加过滤（overlap、degree、reclaim、bars_since_known、方向）；
4. 把 4h 单独的正号写成主结论，或把 1h/4h 合并后的正号写成“结构有效”；
5. 用 `pivot.index` 代替 `confirm_index`；
6. 把 spot 结果外推到永续而不补资金费；
7. 把“无可观测增量”写成“结构无效”或“level 突破无效”。

## 八、已知偏差（事先写死）

1. **处理不是随机分配**：置换检验只检验“同一层内条件是否选中更好的事件”，
   不是因果证明；未观测混杂（波动率、流动性、新闻）仍可能存在。
2. **共享折点**：基线 level BOS 与 MSF 条件来自同一套折点，二者不独立；
   本轮估计的是“条件增量”，不是两个独立信号的组合增益。
3. **窗口分区依赖起点**：MSF 去重从第一个折点开始，部分结构不进入 treated；
   这些事件留在 control，会低估结构条件的效果。
4. **前向窗口重叠**：同一时间块内多笔事件的结果相关；块 bootstrap 只部分校正。
5. **spot 无资金费**、8 个存活品种，存在幸存者偏差；结论不外推到其他市场。
6. **SESOI 0.10R 是经济意义阈值**，不是统计阈值；改变它必须另立预注册。

## 九、执行与产物

```bash
# 预注册冻结后执行
uv run python -m chart_pattern_recognition.evaluation.msf_incremental_report

# 三重验证
uv run pytest && uv run pyright && uv run ruff check .
```

产物：`.data/trade-review/MSF_INCREMENTAL.md/.json`。

## 十、当前状态（回填，不改上文）

- 2026-12-07：预注册冻结，尚未计算任何收益。
- 2026-12-07：已按本文件执行，产物 `.data/trade-review/MSF_INCREMENTAL.md/.json`。

**执行结果**：

| 项 | 结果 |
| --- | --- |
| level BOS | 2553 |
| 可用事件 / 覆盖率 | 2336 / 91.5% |
| treated | 941，均值 +0.026R |
| control | 1395，均值 +0.019R |
| diff | **+0.007R** |
| 分层置换 | p = 0.436 |
| 时间块 bootstrap | p = 0.459，95% CI [−0.117, +0.127] |
| 分周期 | 1h −0.006，4h +0.032 |
| 品种广度 | 4/8 为正（BTC/BNB/XRP/LINK） |

**主判据**：覆盖率、样本量两项 PASS；置换 p、bootstrap p、diff≥+0.10R、
两个周期都 >0、品种广度 5 项 FAIL。

**三态判定：不确定（inconclusive）**。原因不是样本不足，而是 95% CI 上界
+0.127 略高于 SESOI +0.10，且 1h/4h 方向相反；按本文件第二节，不能写成
“无可观测增量”（那要求 CI 上界 < +0.10）。

**实质解读（不改变三态）**：点估计 +0.007R 基本为零；数据可排除 ≥0.13R 的
增量，但不能排除 +0.05～+0.10R 的小增量。MSF trend 条件没有表现出可用的
选择增量，R-MSF-BREAK-001 的 4h trend 正号主要是 level BOS 基线本身的性质。

## 十一、规则指纹参数串

```text
msf-incr-v1|msf-v1.1|base=level_bos|intervals=1h,4h|symbols=8|stop=1.0|target=2.0|horizon=200/60|fee=0.0014|treat=msf_trend_same_bar_dir_level<=0.1atr|strata=interval,symbol,year,dir,brk0.5|perm=5000|boot=2000|seed=20261207|sesoi=0.10|min_t=500|min_c=500|coverage=0.80|split=2023-01-01
```
