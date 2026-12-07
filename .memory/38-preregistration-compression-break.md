# 预注册：破位前区间压缩的增量检验 v1

**冻结时间**：2026-12-07
**规则指纹**：`f87a9dec6d7d598c`（`compression-break-v1`；参数串见文末，改动任一参数即变）
**研究编号**：`R-COMPRESSION-001`
**统计族**：`compression_break`
**上游**：`.memory/34-market-structure-framework.md`（msf-v1.2）、
`.memory/35-preregistration-msf-structure-break.md`（R-MSF-BREAK-001）、
`.memory/37-preregistration-retest-entry.md`（R-RETEST-001）
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）

---

## 一、问题

R-STRUCTURE-BREAK-001 与 R-RETEST-001 已否定“破位收盘追单”和“首次回抽守住”
在成本后的 edge；MSF 三笔结构也没有增量。用户对“区间收敛 / 扩散”的定义提供了
另一个未检验的条件：**破位前的区间是否在压缩**。

> 同样是 level 破位，发生在**压缩区间**之后的破位，前向净 R 是否高于发生在
> **扩张区间**之后的破位？

这是**条件选择检验**，不是新入场规则。基线、方向、止损/目标、成本都相同，
唯一变化是按破位前的压缩比把事件分成 tight / loose 两组。

**主假设**：

> 在 1h + 4h 的全部 level 破位中，tight 组（压缩比 ≤ 0.5）的净 R 均值
> 高于 loose 组（压缩比 > 0.5），差值 ≥ +0.10R，且在分层置换与时间块
> bootstrap 下都显著。

**为什么不用结构折点回抽**：可行性计数显示，破位后第一个反向 Zigzag 折点的
确认滞后中位 26–45 根；4h 在 20/30/40 根窗口的 fill 率只有 0.2%/2.7%/9.2%，
等确认再入场已经太晚，配对检验会欠样本。压缩比是破位根**之前**就可观测的
状态，1h/4h 都有足够样本，因此先检验它；结构折点回抽留作独立预注册。

## 二、定义（不得再改）

| 项 | 取值 |
| --- | --- |
| 市场 | Binance spot（不含资金费） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、BNBUSDT、XRPUSDT、DOGEUSDT、ADAUSDT、LINKUSDT |
| 周期 | 1h、4h |
| 区间 | 各品种全部缓存历史 |
| 折点 | `zigzag_indicator`；`atr_multiple=1.0`、`period=8` |
| 基线事件 | `structure_breakout.detect_structure_breaks` 的**全部** level 破位（BOS + CHoCH）；`buffer_atr=0` |
| 压缩比 | `width(high/low, [i−10, i−1]) / width(high/low, [i−40, i−1])`，`width = max(high) − min(low)`；**不含破位根 i** |
| tight | 压缩比 ≤ 0.5 |
| loose | 压缩比 > 0.5 |
| 历史要求 | `i >= 40` 且长窗口宽度 > 0；不满足的事件剔除 |
| 入场 | 破位根收盘价 |
| 止损 / 目标 | 1 ATR / 2 ATR，ATR(8) 取破位根 |
| 时间屏障 | 1h 200 根、4h 60 根 |
| 成本 | 14bp 往返（taker 5bp ×2 + 滑点 2bp ×2） |
| 分层 | interval × symbol × year × direction × kind × break_distance 二桶（<0.5 / ≥0.5 ATR） |

**样本量（2026-12-07 仅计数，未算收益）**：

| 周期 | 全部事件 | tight | loose | tight 占比 | 压缩比中位 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1h | 4244 | 1328 | 2916 | 31.3% | 0.619 |
| 4h | 1277 | 419 | 858 | 32.8% | 0.600 |

1h 每品种 tight 154–186；4h 每品种 40–69。压缩比与 break_distance 的相关
只有 −0.026（1h）/−0.044（4h），不是同一个变量。

## 三、主估计与推断

**估计量**：`diff = mean(R | tight) − mean(R | loose)`，在全部可用事件上按事件
等权；分层只用于置换与描述，不改变合并均值差。

**推断 1：分层标签置换**

1. 在每个层内随机重排 tight/loose 标签，保持该层 tight 数量不变；
2. 重算 `diff`；重复 5000 次，`seed=20261210`；
3. 单侧 p = `(1 + #{perm_diff >= observed_diff}) / (1 + 5000)`。

**推断 2：时间块 bootstrap**

1. 按破位根归入时间块（1h 200 根、4h 60 根）；
2. 在每个 interval 内对有放回抽块，收集块内全部事件，重算 `diff`；
3. 重复 2000 次，`seed=20261211`；
4. 单侧 p = `(1 + #{boot_diff <= 0}) / (1 + 2000)`；
5. 95% CI 取 2.5/97.5 分位。

**随机对照**：tight 组对同方向随机入场（5×）的超额，CI 用两样本独立近似；
只用于可交易性，不用于主效应。

## 四、主判据（事先写死）

### 4.1 压缩效应

1. `n_tight ≥ 300` 且 `n_loose ≥ 300`；
2. `diff ≥ +0.10R`；
3. 分层置换单侧 p < 0.05；
4. 时间块 bootstrap 单侧 p < 0.05，且 95% CI 下界 > 0；
5. 1h 与 4h 的 `diff` 都 > 0；
6. BOS 与 CHoCH 的 `diff` 都 > 0；
7. 8 个品种中至少 6 个 `diff > 0`（每品种每臂 ≥ 20 才计入）。

### 4.2 tight 组的可交易性

1. `mean(R_tight) > 0`；
2. tight 的 block bootstrap 95% CI 下界 > 0；
3. tight 对同方向随机入场的超额 95% CI 下界 > 0。

### 4.3 三态结论（两套，分别判定）

**压缩效应**：

- **支持压缩效应**：4.1 的 1–7 全满足；
- **无可观测压缩效应**：`diff` 的 95% CI 上界 < +0.10R；
- **不确定**：其余情况。

**可交易性**：

- **支持可交易**：4.2 的 1–3 全满足；
- **无可观测 edge**：tight 的 95% CI 上界 < 0；
- **不确定**：其余情况。

**总判定**：只有“压缩效应支持”且“tight 可交易性支持”同时成立，才写成**候选**；
任一为“不确定”都不得写成 edge。

## 五、次检验与描述（不作确认性结论）

1. 三分位：1h 用 0.511 / 0.723，4h 用 0.500 / 0.709，比较 tight33 与 loose67；
   阈值只由压缩比分布决定，不看收益；三分位只作描述，不作 gate；
2. 压缩比与净 R 的 Spearman 秩相关，按周期分块 bootstrap；
3. 分 interval / kind / symbol / year / direction / break_distance 的描述表；
4. 压缩比与 break_distance 的相关与交叉表；
5. 剔除 BTC/ETH、剔除 2020/2022 的敏感性；
6. 2023 前后分半；
7. tight 组用结构止损（破位前最近反向折点 ± 0.1 ATR）替代 1 ATR 的诊断；
8. tight 组与 loose 组的 ATR、break_distance、lag 分布对比。

次检验出现正号只能写成“下一轮预注册的线索”，不得并入主结论。

## 六、检验力与解释边界（事先写死）

- 以每笔 R 的 SD ≈ 1.5–1.7R 估算，1h `n_t≈1300 / n_l≈2900` 对 `diff=0.10R`
  的检验力约 80–90%；4h `n_t≈420 / n_l≈860` 约 30–45%。
- 主检验是 1h + 4h 合并；4h 单独不显著不能单独否定。
- `p ≥ 0.05` 不能解释为“压缩没有作用”，只能说明“没检测到较大差异”。
- tight 不是随机分配：压缩区间可能同时伴随低波动、趋势酝酿、流动性变化；
  分层只能控制 symbol/year/direction/kind/break_distance，不能控制全部混杂。
- 5m `is_breakout` 的压缩诊断（`ALPHA_BREAKOUT_STRUCTURE.md`）中 tight 略差，
  但那是 5m、不同事件、不同持有期；本轮不能拿它当证据，也不能被它阻止。
- spot 无资金费、8 个存活品种，存在幸存者偏差；结论不外推到永续。

## 七、禁止事项（改了即违规）

1. 更换特征窗口（10/40）、把破位根算进窗口、更换 0.5 阈值；
2. 更换基线事件（例如只用 BOS 或只用 CHoCH）、更换 barrier/成本/时间屏障；
3. 看到结果后追加过滤（MSF、回抽、reclaim、bars_since_known、方向、ATR 分位）；
4. 把 4h 单独的正号写成主结论，或把压缩效应的正号直接写成“可交易”；
5. 用 `pivot.index` 代替 `confirm_index`；
6. 把 spot 结果外推到永续而不补资金费；
7. 把“无可观测压缩效应”写成“压缩无效”或“破位无效”；
8. 把三分位或 Spearman 的正号当主结论。

## 八、已知偏差（事先写死）

1. **压缩不是随机分配**：tight 与 loose 的波动率、趋势、流动性可能不同；
   分层只控制有限的协变量。
2. **break_distance 只分二桶**：压缩比与 break_distance 相关很弱，但仍有残余
    confounding；二桶不能完全匹配。
3. **前向窗口重叠**：同一时间块内多笔事件结果相关；block bootstrap 只部分校正。
4. **早期事件被剔除**：`i < 40` 的破位没有压缩比；这会让 2017 年样本偏少。
5. **0.5 阈值是事先选择的**，不是最优阈值；换阈值就是新 spec。
6. **压缩比是区间宽度的比值**，不是拟合线斜率或 R²；三角形/楔形的“收敛”
   可能不被它捕捉。
7. **随机对照是全局同方向**，不匹配局部波动率；只用于可交易性辅助。

## 九、执行与产物

```bash
# 预注册冻结后执行
uv run python -m chart_pattern_recognition.evaluation.compression_report

# 三重验证
uv run pytest && uv run pyright && uv run ruff check .
```

产物：`.data/trade-review/COMPRESSION_BREAK.md/.json`。

## 十、当前状态（回填，不改上文）

- 2026-12-07：预注册冻结，随后执行；产物
  `.data/trade-review/COMPRESSION_BREAK.md/.json`，代码
  `evaluation/compression_report.py`（与 `analysis/compression.py`，共 28 项单测）。

**主结果**：

| 项 | 数值 |
| --- | --- |
| 事件 / tight / loose | 5521 / 1747 / 3774（tight 31.6%） |
| diff | **−0.067R**，95% CI [−0.156,+0.020] |
| 分层置换 p | 0.897 |
| 时间块 bootstrap p | 0.931 |
| tight R | −0.040，CI [−0.113,+0.038] |
| loose R | +0.027 |
| tight vs 随机 | 随机 −0.126，超额 +0.086 [+0.012,+0.160] |
| 分周期 diff | 1h −0.079；4h −0.041 |
| 分类型 diff | BOS −0.046；CHoCH −0.077 |
| 品种广度 | 2/8（ETH、SOL 为正） |
| 2023 前 / 后 diff | −0.080 / −0.057 |
| 压缩比与净 R Spearman | +0.052（描述性） |

**判定**：

1. 压缩效应：**无可观测压缩效应**。`diff` 的 95% CI 上界 +0.020 < +0.10R，
   大于 SESOI 的正效应被排除；点估计方向为负。
2. tight 可交易性：**不确定**。tight 均值 −0.040，CI [−0.113,+0.038] 跨 0；
   优于同方向随机（超额 CI 下界 +0.012），但绝对净 R 未转正。
3. 总判定：**不是候选**。
4. 4h 的 tight / loose 都为正（+0.115 / +0.156），但 tight 反而更低，说明
   “压缩后破位更好”不成立；1h 两组都为负。分年 2023 +0.134，但 2024 −0.163、
   2026 −0.195，没有跨期一致性。

**执行中的口径修正（记录在案）**：初版 `evaluate` 把单臂分层（只有 tight 或只有
loose）整层剔除，4h 只剩 780 个事件，与第三节“合并均值差使用全部可用事件”
不符。已改为：主估计用全部 5521 个事件；分层置换中单臂层固定标签不洗牌，
并报告可置换覆盖率（88.4%）。该修正改变了 diff 数值（由剔除样本的版本改为
全样本），属于执行错误修正，不是事后调参；修正后主结论不变（仍为无正效应）。

**运行备注**：0.5 阈值、10/40 窗口、屏障、成本、分层维度均未改动；
没有追加任何事后过滤。`COMPRESSION_BREAK.md` 的分年表可直接复核
2023 前后分半。

## 十一、规则指纹参数串

```text
compression-break-v1|base=level_break_all|intervals=1h,4h|symbols=8|feature=pre_range_10_40|exclude_break_bar=1|tight=<=0.5|stop=1.0|target=2.0|horizon=200/60|fee=0.0014|strata=interval,symbol,year,dir,kind,brk0.5|perm=5000|boot=2000|seed=20261210|sesoi=0.10|min_arm=300|breadth=6|split=2023-01-01
```
