# 市场结构分析框架（MSF v1）

- **状态**：v1.7，2026-12-07；P0 已落地（`analysis/market_structure.py`），定义仍按 v1 冻结。证伪 atlas（预注册 42，`msf-atlas-v1`，指纹 `b971e65565016cef`）已执行：在“破位时已有可见结构”的 4h level 破位上扫 27 格，**0 格存活**（25 killed / 2 insufficient，最小 p_adj 0.72）。MSF 事实层维持描述层，`msf-falsify` family 关闭，不再枚举。三笔结构对 level BOS **无可用增量**（R-MSF-INCR-001），宽度压缩比也**无可观测正效应**（R-COMPRESSION-001）；4h level BOS 的方向审计显示**只有空边通过、spot 多头不成立**（R-BOS-DIR-001）；永续 + 资金费复核后空边仍为候选（R-PERP-BOS-001，不是 OOS）。已启动前向 paper（预注册 41）检验冻结后的新信号。本框架降级为事实/描述层，不再作为独立 edge 候选。
- **定位**：AlphaTrend Zigzag 折点上的市场结构事实层；目标是让“结构”可复现、可证伪、无前视。
- **不是**：缠论全实现、信号库、形态百科。
- **演进**：定义改动必须升版本并写入第十二节；未冻结的条目在“开放问题”里，不要先在代码里实现。

## 一、术语与符号

| 术语 | 定义 | 代码 |
| --- | --- | --- |
| 折点 | AlphaTrend 趋势段的极值点；`index` 是极值根，`confirm_index` 是下一段突破根（可知时刻） | `core/zigzag.py::ZigzagPivot` |
| 笔 | 相邻两个已确认折点之间的价格段；方向由终点折点类型决定 | `analysis/market_structure.py::Leg` / `build_raw_legs` |
| 笔序列 | 折点严格交替形成的笔列表 | 同 `build_raw_legs` 的输出序列 |
| 上升笔 / 下降笔 | 终点为 `HIGH` / `LOW` 的笔 | — |
| 摆动点 | **只指** 5 根分形 `Swing`，不用于 Zigzag 折点 | `swings.py::Swing` |
| 上升结构 | U-D-U 三笔窗口（形状）；是否趋势由 HH/HL 谓词决定 | `analysis/market_structure.py::Structure` / `build_structures` |
| 下降结构 | D-U-D 三笔窗口 | 同上 |
| 收敛 | 高点降低 + 低点抬高 | `range.py::RangeShape.CONTRACTING` |
| 扩散 | 高点抬高 + 低点降低 | `range.py::RangeShape.EXPANDING` |
| 中枢 / 重叠区 | 三笔的共同价格区 | `analysis/market_structure.py::Overlap` |
| 破坏 | 收盘越过结构高/低；BOS/CHoCH | `structure_breakout.py`（单折点）/ `market_structure.py::StructureBreak`（三笔结构） |
| 级别 | v1 用固定周期 + 笔幅度层代理，不做递归 | — |

符号：`P0, P1, P2, P3` 为连续四个折点；`H_i` 为高点，`L_i` 为低点；`U` = 上升笔，`D` = 下降笔；`eps` = 0.1 ATR（与 `pivot_label` 一致）。

> **命名区分（重要）**：本框架的“笔”是**原始折点腿**，不做最小腿长过滤/合并；
> 架构里 L3.5 的 `legs.py` 产出的是**量化腿**（过滤、合并、ATR 归一化），服务于
> `core/patterns.py` 与相似性匹配。两者不是同一个对象。任何结构统计必须声明用的是
> 原始笔还是量化腿。同理，本框架的 `StructureWindow` 不是 L3.6 `structure.py`
> 的相似性编码窗口。

## 二、因果与状态（最高优先级）

1. **任何对象必须带 `known_at`**。折点的 `index` 是极值根，不是可知时刻；用 `index` 做判断就是前视。
2. 笔的 `known_at` = 终点折点的 `confirm_index`；三笔结构的 `known_at` = 第三笔终点折点的 `confirm_index`。
3. 最后一笔、最后一个结构永远是 **provisional**；统计时排除，或显式标记 `status=provisional`。v1 不允许用 provisional 对象做信号判断。
4. 第 `i` 根只能吸收 `confirm_index < i` 的折点；与 `structure_events.py`、`swings.py` 的口径一致。
5. `reclaim`、MFE/MAE、未来收益都是**事后标签**，不是信号；可以用于分层，不能用于入场。

## 三、笔 Leg

| 字段 | 说明 |
| --- | --- |
| start_pivot / end_pivot | 起止折点；`start.index < end.index`，方向交替 |
| direction | `+1` 终点为 HIGH（上升笔），`-1` 终点为 LOW（下降笔） |
| start_index / end_index | 起止极值根 |
| known_at | `end_pivot.confirm_index` |
| amplitude_price | `abs(end.price - start.price)` |
| amplitude_atr | `amplitude_price / ATR[end_pivot.confirm_index]` |
| bars | `end.index - start.index` |
| slope_atr_per_bar | `amplitude_atr / max(bars, 1)` |
| efficiency | `amplitude_price / path_length`；`path_length` = 腿内逐根 `abs(close[i]-close[i-1])` 之和，P1 |
| end_label | 终点折点相对前一个同类折点的 `PivotLabel`（HH/HL/LH/LL/EQH/EQL/NA） |
| status | `confirmed` / `provisional` |

不变式：

- 笔与 `ZigzagSegment` 不是同一个东西：`ZigzagSegment` 从段首突破根开始，笔从折点极值根开始；`ZigzagSegment` 是交易/时间窗口，笔是价格摆动。
- 笔与 L3.5 量化腿不是同一个东西：笔不做最小腿长过滤和合并；量化腿会改变折点序列。结构研究默认用原始笔。
- 一笔走完 = 终点折点被确认；在确认之前，笔的终点可能移动。
- 笔序列中相邻笔方向严格交替；上升笔序列取第 0、2、4… 笔，下降笔序列取第 1、3、5… 笔。
- 同向笔的前驱是 **两笔之前**（`k-2`），不是上一笔（`k-1`）。

## 四、三笔结构 Structure

窗口：笔 `k, k+1, k+2`，折点 `P0→P1→P2→P3`。

- **结构方向 `direction`** = 第一笔方向：U-D-U 为 `+1`，D-U-D 为 `-1`。它只描述形状，
  不代表趋势方向。
- **形状趋势 `bias`** = `RISING +1 / FALLING -1 / CONVERGING/EXPANDING 0`；
  BOS/CHoCH 按它判定，见第六节。`direction` 与 `bias` 不是一回事：U-D-U 可以是
  RISING、FALLING、CONVERGING 或 EXPANDING。
- **结构高/低**：`structure_high=max(high_first, high_second)`、`structure_low=min(low_first, low_second)`；现有 `StructureWindow` 只存四个端点，高/低与 overlap 是本框架的派生字段。
- **known_at** = 第三笔终点折点的 `confirm_index`。
- **status** = 第三笔终点折点确认后为 `confirmed`，否则 `provisional`。

### 4.1 结构状态（v1 直接复用 `structure_stats.classify_window`）

`analysis/structure_stats.py` 已经实现四折点窗口分类。v1 复用它，**不重写**：

| `high_second - high_first` | `low_second - low_first` | `WindowShape` | 中文 |
| --- | --- | --- | --- |
| > 0 | > 0 | `RISING` | 上升 |
| < 0 | < 0 | `FALLING` | 下降 |
| < 0 | > 0 | `CONVERGING` | 收敛 |
| > 0 | < 0 | `EXPANDING` | 扩散 |
| 任一侧 = 0 | — | `None` | 不分类 |

注意：

- 三笔结构分类是**严格原始价格比较**，没有 ATR 容差；持平就不成类。`flat_atr=0.25`
  只用于 `measure_forward` 的未来结构，不用于当前窗口。
- 箱体（BOX）不在三笔结构里；`range.py::RangeShape` 才有 `BOX/MIXED`，那是区间
  形状，不是三笔结构。两套口径不要互换。
- `StructureWindow.confirm_index` 是末折点的 `confirm_index`，即 `known_at`。
- `structure_stats.scan_containments` **只扫 `EXPANDING` 窗口**（包含结构），已按
  “相邻窗口共享折点只保留首个不重叠事件”去重；事件研究直接用它，不要自己再数一遍。
  其余形状（RISING/FALLING/CONVERGING）没有等价扫描器，需要时另写并单测去重口径。

### 4.2 重叠 / 中枢候选

- 每条笔的价格区间 = `[min(start.price, end.price), max(...)]`。
- 三笔共同重叠区 = `[max(三条腿下沿), min(三条腿上沿)]`，仅当 `max < min` 严格成立；相等视为只接触，不构成重叠区。
- `overlap_ratio = overlap_width / (structure_high - structure_low)`；无重叠为 0。
- 重叠区是**中枢候选**；v1 只定义单窗口的重叠区，不定义中枢簇、中枢迁移、中枢级别（P2）。

## 五、区间 Range 与收敛/扩散

“收敛/扩散”在代码里有四套口径，v1 **不统一**，引用时必须写清是哪一种：

| 口径 | 对象 | 判定 | 枚举 |
| --- | --- | --- | --- |
| 三笔结构 | `structure_stats.classify_window` | 两个高点、两个低点的原始价格变化 | `RISING/FALLING/CONVERGING/EXPANDING`，持平不分类 |
| 区间形状 | `range.py::RangeShape` | 最近 2 个高点标签 + 2 个低点标签，0.1 ATR 容差 | `CONTRACTING/EXPANDING/BOX/MIXED/NONE` |
| 趋势速度 | `trend_speed.py::TrendShape` | 高低点分别对 log 价格回归，比较通道宽度首末变化 | `UPTREND/DOWNTREND/CONVERGING/EXPANDING/MIXED` |
| 宽度压缩比 | `compression.py::compression_ratio` | 短窗口（10 根）宽度 / 长窗口（40 根）宽度，严格在破位根之前 | 连续值；tight/loose 阈值属于研究 spec |

- 区间对象复用 `range.py::RangeContext`：上下边界、`width_atr`、触碰次数、位置（premium/discount/equilibrium）、`shape`。
- **标签 vs 拟合线 vs 宽度比**：`RangeShape` 是离散标签口径；对称三角形策略用的是拟合线（斜率 + 拟合误差）；`trend_speed` 是连续回归口径；`compression_ratio` 是纯宽度比。四者不是一回事，不能互相替代。
- **宽度压缩比的证据状态**：R-COMPRESSION-001（预注册 38）在全部 level 破位上检验 tight（≤0.5）vs loose，diff = −0.067R、CI [−0.156,+0.020]，判“无可观测压缩效应”。该口径不得再当正向过滤器引用；换窗口/阈值即新 spec。
- **“越来越”**：三笔结构只要求相邻两对同类折点；`RangeShape` 取最近 2 个标签；3 对以上单调收敛是 v2 候选，必须单独定义窗口、容差和最小幅度。

## 六、破坏 Break 与失败 Failure

### 6.1 两种破坏，不要混

| 类型 | level | 现有实现 |
| --- | --- | --- |
| **LevelBreak** | 最近一个已确认高点/低点 | `structure_breakout.py`（已用于 ETH/BTC 1h/4h 事件表） |
| **StructureBreak** | 三笔结构的 `structure_high` / `structure_low` | `market_structure.py::detect_structure_breakouts` |

- 收盘突破，影线不算；`buffer_atr` 要求越过 level 至少该 ATR 倍数。
- 顺势 = BOS，逆势 = CHoCH。“势”取**形状趋势 `bias`**（RISING=+1、FALLING=-1），
  不是第一笔方向；CONVERGING/EXPANDING 无趋势，按 `structure_breakout` 的约定记 BOS。
- 每个结构只认**首个**边界突破，之后消费；扫描区间为
  `[known_at, 下一个保留结构的 known_at)`，最后一个结构扫到数据末尾。
- 重叠的滚动窗口按“起点不早于上一个保留窗口的终点折点”去重（相邻保留窗口共享
  一个折点），避免同一段行情被嵌套结构重复计数。代价是部分窗口及其折点 level
  不进入结构突破层；单折点 level 突破仍由 `structure_breakout.py` 覆盖。
- `break_distance_atr = abs(close - level) / ATR`；`bars_since_known` 一并记录。
- `reclaim_within_bars`：突破后 `k` 根内收盘回到边界内（默认 3），是事后标签。
- 结构失败：RISING 窗口收盘跌破 `structure_low`，FALLING 窗口收盘突破 `structure_high`；与 `structure_health.py` 的 SHI 分级配合使用，SHI 是状态不是信号。
- **LevelBreak 的方向审计**（R-BOS-DIR-001）：4h BOS 多头 +0.093R、CI [−0.080,+0.257] 未通过；空头 +0.339R、CI [+0.124,+0.562] 通过全部判据。**4h level BOS 只能作为空边候选，spot 多头不成立**。
- **永续 + 资金费复核**（R-PERP-BOS-001）：USDT-M 4h BOS 空头毛 +0.348R、手续费 0.058、资金费 0.001，净 **+0.288R**，CI [+0.015,+0.540]，6 条判据全过；多头净 −0.030R，未通过。**空边在可执行成本下仍是候选，但同源价格、非 OOS，且 2026 已转负 −0.301R。**

## 七、级别 Degree（v1 的简化）

- v1 **固定周期**分析：30m 的结构就是 30m 的结构，不递归到更低周期，也不把 30m 三笔直接当 4h 一笔。
- 级别的代理 = 笔的 `amplitude_atr` 分层：`<4`、`4–6`、`6–9`、`9–14`、`≥14`，与 SHI / Fib 研究的分层一致。代码枚举 `LegDegree.MINOR/SMALL/MEDIUM/LARGE/MAJOR` 依次对应这五档。
- HTF/LTF 只做**显式门控**：例如 4h 结构方向 gate 30m 触发；不做“30m 笔聚合成 4h 笔”的隐式映射。
- 缠论的包含关系、5 根最低笔、递归级别、中枢迁移，v1 均不实现；本项目的“笔”是 AlphaTrend 趋势段腿，不是缠论笔。

## 八、代码映射

| 对象 | 代码 | 状态 |
| --- | --- | --- |
| 折点 | `core/zigzag.py` | 已有 |
| 标签 | `labels.py` | 已有 |
| 区间 / 形状 | `range.py` | 已有 |
| LevelBreak / BOS / CHoCH | `structure_breakout.py` | 已有 |
| LevelBreak 方向审计 | `evaluation/level_bos_direction_report.py` | 已实现；预注册 39，日志 R-BOS-DIR-001；**4h BOS 仅空边通过，spot 多头不成立** |
| 永续资金费审计 | `evaluation/perp_bos_funding_report.py` | 已实现；预注册 40，日志 R-PERP-BOS-001；**空头扣费后 +0.288R（候选），多头 −0.030R** |
| 前向 paper 台账 | `research/perp_bos_forward.py` | 已实现；预注册 41，日志 R-PERP-BOS-FWD-001；**冻结后 0 条，等新信号** |
| 结构健康度 SHI | `structure_health.py` | 已有 |
| 背离 | `divergence.py` | 已有；只接受 price-only `Swing` |
| 流动性池 / 扫单 | `liquidity.py`、`liquidity_sweep.py` | 已有 |
| 三笔结构 `StructureWindow` | `structure_stats.py::StructureWindow` | 已有；分类逻辑复用，不重写 |
| 结构事实 `Structure` | `market_structure.py::Structure` / `build_structures` | 已实现；补 `direction/bias/known_at/status/high/low/overlap` |
| 包含事件 / 前向结构 | `structure_stats.py` | 已有 |
| 原始笔 `Leg` | `market_structure.py::Leg` / `build_raw_legs` | 已实现 |
| 重叠区 / 中枢候选 | `market_structure.py::Overlap` | 已实现 |
| 结构突破 `StructureBreak` | `market_structure.py::StructureBreak` / `detect_structure_breakouts` | 已实现 |
| 结构突破事件表 | `evaluation/msf_break_report.py` | 已实现；预注册 35，日志 R-MSF-BREAK-001 |
| 结构增量检验 | `evaluation/msf_incremental_report.py` | 已实现；预注册 36，日志 R-MSF-INCR-001；**对 level BOS 无可用增量** |
| 回抽入场检验 | `evaluation/retest_report.py` / `analysis/retest.py` | 已实现；预注册 37，日志 R-RETEST-001；**回抽守住无改善** |
| 破位前压缩比 | `analysis/compression.py` | 已实现；10/40 宽度比，不含破位根 |
| 压缩增量检验 | `evaluation/compression_report.py` | 已实现；预注册 38，日志 R-COMPRESSION-001；**无可观测压缩效应** |
| 级别代理 `LegDegree` | `market_structure.py::leg_degree` | 已实现；挂在本框架的 `Leg` 上 |
| 证伪 atlas | `evaluation/msf_atlas.py` / `evaluation/msf_falsify_report.py` | 已实现；预注册 42，日志 R-MSF-FALSIFY-001；**0/27 格存活，事实层无增量** |

**命名区分**：L3.5 的 `legs.py`（量化腿）与 L3.6 的 `structure.py`（相似性编码）
都已规划，但**不是**本框架的原始笔 / 三笔结构。三笔结构复用
`structure_stats.py::StructureWindow`，不复制；新增的 Leg/Overlap/StructureBreak
放在 `analysis/market_structure.py`，避免与 L3.5/L3.6 混名。

**背离的硬约束**：AlphaTrend 的方向由 `mfi >= 50` 决定，在 AlphaTrend Zigzag 上判 MFI
背离是自指；要判背离，必须用 `price_zigzag` 的 price-only 折点（`divergence.py` 已按
这个口径实现）。

## 九、研究优先级

**P0（不做就无法因果研究；2026-12-06 已落地，API 见第八节）**

1. `Leg`：笔对象、`known_at`、幅度/时长/斜率、确认状态。
2. `Structure`：包装 `StructureWindow`，补 `direction/bias/known_at/status/structure_high/structure_low/overlap`。
3. `Overlap`：三笔重叠区、`overlap_ratio`。
4. `StructureBreak`：三笔结构边界的收盘突破，接 BOS/CHoCH；每个结构只取首个突破。
5. `Degree proxy`：固定周期 + 笔幅度分层（`LegDegree`）。

> **首个事件表结果（R-MSF-BREAK-001，2026-12-07）**：4h trend 主格通过预注册的
> 7 条判据（+0.250 净 R，block CI [+0.065,+0.446]），但与单折点 level 突破
> 86% 同根、收益集中在空边、spot 多头 CI 跨 0；**结构层相对 level 突破的增量
> 未证明**。不得把主格通过读成“结构有 edge”。详见 `.memory/05-research-log.md`
> 与 `.memory/35-preregistration-msf-structure-break.md`。

**P1（有帮助，但先有假设）**

- 笔的力度向量（幅度/斜率/时长/效率/量或 MFI）；相邻同向笔比较。
- 回撤比例：反向笔对前一笔的收复比例；必须控制笔幅度这个混杂变量。
- 背离：相邻同类折点的价格 vs 振荡器；只用 price-only 折点。
- 失败/假突破：`reclaim_within_bars`、结构失败、收敛失败。
- SHI 结构健康度：笔被反向段侵蚀的分级。
- 流动性池：等高等低、未扫折点。

**P2（只有具体假设需要时才做）**

- 5 笔 / 7 笔结构、嵌套结构、中枢簇、中枢迁移、盘整 vs 趋势、背驰、递归级别。
- 现有证据：三腿 U-D-U 延续 33.5% vs 基准 33.0%，D-U-D 31.7% vs 28.7%，
  没有独立 edge；`alpha_breakout_no_overlap` 的三线无重叠过滤器把均值做得更差。
  在加更多腿之前，先问“它对应什么机制”，否则只是重采样同一个零期望过程。

## 十、非目标与禁止

- 不做缠论全实现：不引入包含关系、5 根最低笔、递归级别、中枢迁移。
- 不把结构事实当交易信号；结构是状态，入场是另一层。
- 不在 AlphaTrend Zigzag 上算 MFI 背离（自指）。
- 不在同一批样本上调 `eps`、窗口、`buffer_atr`、`shape_min_labels` 救活；定义冻结，改动升版本。
- 不把重叠的三笔窗口当独立样本；事件研究要按 `known_at` 去重/聚簇，或用 episode 口径。
- 不用 `pivot.index` 代替 `confirm_index` 做任何“当时能看到”的判断。

## 十一、开放问题（v2 候选）

1. 笔幅度用 `ATR[pivot.index]` 还是 `ATR[confirm_index]`？v1 用 `confirm_index`，与 `Swing.amplitude_atr` 一致。
2. 三笔结构、区间形状、趋势速度三套收敛口径是否在 v2 统一？v1 保留三套，映射见第五节。
3. “越来越”是 2 对够，还是要 3 对以上单调？v2 再定。
4. 笔的起点用 `pivot.index` 还是 `ZigzagSegment.start_index`？v1 用 `pivot.index`；segment 是交易窗口，不是笔。
5. 滚动的三笔窗口如何计数？`structure_stats.scan_containments` 已按“首个不重叠事件”去重；其他形状是否沿用同一口径？
6. provisional 结构是否允许用于实时图表标注？v1 允许标注、禁止信号。
7. 三笔结构重叠区与 `alpha_breakout_no_overlap` 的“无重叠”是互补谓词，能否用 `overlap_ratio` 替代二值过滤器？需要单独预注册。
8. `structure_stats.WindowShape` 没有 `BOX/MIXED`；是否需要在 v2 增加，还是继续由 `range.RangeShape` 承担？
9. 滚动窗口去重把结构突破限定在固定分区，部分窗口（例如 2026-12-03 ETH 30m 的 1617.09 窗口）不会成为结构突破候选。v2 是否改为按 `known_at` 聚簇、允许更多候选？必须先预注册，不能在本样本上挑分区。
10. 级别代理目前挂在笔上；结构级别是否取三笔幅度中位数 / 最大值？v2 再定。
11. `Structure.bias` 把收敛/扩散的突破记为 BOS；是否应拆出独立的 `RANGE_BREAK` 类？在事件表里应至少按 `shape` 分层，不能只看 BOS/CHoCH。

## 十二、变更记录

| 版本 | 日期 | 变更 |
| --- | --- | --- |
| msf-v1 | 2026-12-06 | 初版：术语、Leg/Structure/Overlap/Break、因果、级别代理、P0/P1/P2、非目标与开放问题；与现有 `structure_stats` / `range` / `trend_speed` 对齐，`StructureWindow` 复用不重写 |
| msf-v1.1 | 2026-12-06 | P0 落地于 `analysis/market_structure.py`；新增 `Structure.bias`（RISING=+1 / FALLING=-1 / 收敛扩散=0）作为 BOS/CHoCH 判定口径（无趋势记 BOS）；明确结构突破的消费、有效期与滚动窗口去重规则 |
| msf-v1.2 | 2026-12-07 | R-MSF-BREAK-001 与 R-MSF-INCR-001 完成：4h trend 的正号与 level BOS 高度重叠（86% 同根）；以 level BOS 为基线的增量检验 diff=+0.007R、CI [−0.117,+0.127]，判“不确定/无可用增量”。本框架降级为事实与描述层，禁止再当独立信号源 |
| msf-v1.3 | 2026-12-07 | R-COMPRESSION-001 完成：新增第四套收敛口径“宽度压缩比”（10/40，不含破位根），tight vs loose 的 diff=−0.067R、CI [−0.156,+0.020]，判“无可观测压缩效应”。该口径与三笔结构、RangeShape、TrendShape 并列但不互换；不得再当正向过滤器引用 |
| msf-v1.4 | 2026-12-07 | R-BOS-DIR-001 完成：4h level BOS 多头 +0.093R、CI [−0.080,+0.257] 未通过；空头 +0.339R、CI [+0.124,+0.562] 通过 6 条判据。4h BOS 只能作为空边候选，spot 多头不成立；空头尚未计资金费，不能写成可交易 |
| msf-v1.5 | 2026-12-07 | R-PERP-BOS-001 完成：USDT-M 4h BOS 空头毛 +0.348R、手续费 0.058、资金费 0.001，净 +0.288R、CI [+0.015,+0.540]，6 条判据全过；多头净 −0.030R 未通过。空边在可执行成本下仍是候选，但同源价格、非 OOS，2026 −0.301R，不能写成 edge |
| msf-v1.6 | 2026-12-07 | 前向 paper 启动（预注册 41，`perp-bos-short-forward-v1`，指纹 `162388c84f89876e`）：冻结后只记录新信号，1 ATR/2 ATR/60 根/14bp + 真实资金费，台账 `.data/forward/perp_bos_short.jsonl`。首次运行 0 条（冻结后尚无已收盘 4h bar），不构成新证据 |
| msf-v1.7 | 2026-12-07 | 证伪 atlas 执行（预注册 42，`msf-atlas-v1`，指纹 `b971e65565016cef`）：4h level 破位（1,269 可用）按 27 个 MSF 状态格子扫描，BH-FDR + 同方向随机 + 层内置换；**0 SURVIVES / 25 KILLED / 2 INSUFFICIENT**，最小 p_adj 0.7219。`msf-falsify` family 关闭，事实层无观测增量；台账 global M 22→49 |
