# 预注册：MSF 三笔结构突破事件表 v1

**冻结时间**：2026-12-06
**规则指纹**：`099fd21d4604bfa3`（`msf-break-v1`；参数串见文末，改动任一参数即变）
**研究编号**：`R-MSF-BREAK-001`
**统计族**：`msf_structure_break`
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）
**对应框架**：`.memory/34-market-structure-framework.md`（`msf-v1.1`）

---

## 一、问题

MSF v1.1 的三笔结构给出两个边界：`structure_high` / `structure_low`。价格收盘越过
边界后，是否比**同方向随机入场**、**折点确认根 flip 入场**有更高的前向净 R？

这是对“结构突破有方向信息”的第一次可证伪检验。它不检验“结构形状是否预测方向”，
也不检验“回抽入场更好”；后者必须另立预注册。

**主假设（唯一确认性假设）**：

> 4h、`trend` 组（`bias != 0` 且突破方向 == `bias`）的结构突破，在 8 个 spot 品种
> 合并后，净 R 均值 > 0，且高于同方向随机对照；分半（2017–2022 / 2023–2026）
> 都为正。

选择 4h 的理由：1h 的单折点 level 突破在成本后已失败（R-STRUCTURE-BREAK-001），
4h 是同一族里唯一值得再检验的周期；这是**先验**选择，不是看了本信号收益后挑的。

**次假设（探索性，不作确认性结论）**：

- 1h `trend` 组；
- 4h / 1h 的 `range` 组（`bias == 0`，按约定记 BOS）与 `counter` 组（CHoCH）；
- 形状（RISING/FALLING/CONVERGING/EXPANDING）、方向（多/空）、破位距离、确认滞后、
  `overlap_ratio`、`LegDegree`、reclaim、分年、分品种的层内差异。

## 二、口径（不得再改）

| 项 | 取值 |
| --- | --- |
| 市场 | Binance spot（与既有事件表一致，不含资金费） |
| 品种 | BTCUSDT、ETHUSDT、SOLUSDT、BNBUSDT、XRPUSDT、DOGEUSDT、ADAUSDT、LINKUSDT |
| 周期 | 1h、4h |
| 区间 | 各品种全部缓存历史；不做日期截断（分半另算） |
| 折点 | `zigzag_indicator`；AlphaTrend `atr_multiple=1.0`、`period=8` |
| 结构 | `build_structures`；`classify_window` 四类；provisional 丢弃 |
| 事件 | `detect_structure_breakouts` 的首个边界收盘突破；`buffer_atr=0`、`reclaim_bars=3` |
| 去重 | 起点不早于上一个保留窗口终点折点；相邻结构有效期不重叠 |
| 分组 | `trend`：`bias != 0` 且 `direction == bias`；`counter`：`bias != 0` 且反向；`range`：`bias == 0` |
| 入场 | 突破根**收盘价**；不追单、不加仓、不移动止损 |
| 屏障 | 1 ATR 止损 / 2 ATR 目标 / 1h 200 根 / 4h 60 根 |
| 成本 | 14bp 往返（taker 5bp ×2 + 滑点 2bp ×2），按入场价折算成 R |
| 对照 1 | 同品种、同周期、同方向随机入场；事件时间范围外扩 2000 根内均匀取点；5 倍事件数；同屏障 |
| 对照 2 | 折点确认根 flip 入场（LOW 做多 / HIGH 做空）；同屏障 |
| 主 CI | `block_bootstrap_ci`，块长 = 时间屏障（1h 200 根 / 4h 60 根），seed=7 |
| 分半 | discovery：≤ 2022-12-31；validation：≥ 2023-01-01 |
| 最小样本 | 主格 n ≥ 100；分层 n ≥ 30 才展示均值，否则 INSUFFICIENT |

## 三、主判据（事先写死，全部满足才算通过）

`4h × trend` 合并 8 品种：

1. `n >= 100`；
2. 事件净 R 的 block 95% CI 下界 > 0；
3. 相对随机对照的超额 95% CI 下界 > 0；
4. discovery 与 validation 两个半段的均值都 > 0；
5. 去掉最好的 5 笔后均值仍 > 0；
6. 8 个品种中至少 5 个品种均值为正（每品种 n ≥ 10 才参与计数）。

通过 → 记为**候选**，不写策略、不上 paper/live；必须另立预注册做真正 OOS 或
前向 paper。任一条不满足 → **不成立**，不得回调参数、加过滤或换品种救活。

## 四、次判据（探索性）

- 只报 `n`、均值、block CI、超额；`n < 30` 标 INSUFFICIENT。
- 次格里出现正号，只能写成“值得下一轮预注册检验”，不能写成结论。
- 形状/方向/破位距离/overlap/degree 的分层不得用来重定义主格；主格始终是全体
  `4h trend`。

## 五、禁止事项（改了即违规）

1. 更换事件定义（例如改回“折点确认入场”、加回抽过滤、改 `buffer_atr`）；
2. 修改屏障、成本、时间屏障、随机对照比例或 seed；
3. 看到结果后按 `overlap_ratio`、`LegDegree`、`break_distance_atr`、`bars_since_known`
   加过滤器救活主格；
4. 在 8 个品种/2 个周期里挑最好的一个当结论；
5. 把 `range` 组（`bias=0`）与 `trend` 组合并后重报主格；
6. 用 `pivot.index` 代替 `confirm_index`；
7. 把 spot 结果外推到永续而不补资金费。

## 六、已知偏差（事先写死）

1. **条件样本**：三笔窗口只在结构完成后可知；它排除了“一路不回头”的强趋势段，
   结果受 regime 影响，必须分半看。
2. **窗口分区依赖起点**：去重从第一个折点开始，部分窗口（如 1617.09）不进入事件表；
   这是 `msf-v1.1` 的口径，不在本轮修改。
3. **前向窗口重叠**：相邻事件的 200/60 根结果窗口可能重叠；block CI 只部分校正，
   有效样本小于 n。
4. **spot 无资金费**：永续结果需另算资金费，不能直接引用本表。
5. **追单入场**：突破根收盘已是追单，MFE 可能已在突破前发生；本表只回答“突破后
   是否还有剩余信息”，不回答“最优入场”。
6. **多品种历史长度不一**：SOL/DOGE 等起始晚，分半年份的样本量差异大。

## 七、记录方式

```bash
# 事实层单测（已有）
uv run pytest tests/test_market_structure.py

# 事件表
uv run python -m chart_pattern_recognition.evaluation.msf_break_report

# 三重验证
uv run pytest && uv run pyright && uv run ruff check .
```

产物：`.data/trade-review/MSF_STRUCTURE_BREAK.md/.json`。

## 八、当前状态（回填，不回改上文）

- 2026-12-06：预注册冻结，尚未计算任何收益。
- 2026-12-07 首次执行：8 品种 spot 1h/4h 全缓存历史；报告
  `.data/trade-review/MSF_STRUCTURE_BREAK.md/.json`；日志 `R-MSF-BREAK-001`。

### 8.1 主表（品种合并，净 R）

| 周期 | 组 | n | 净 R [block CI] | 随机 R | 超额(随机) |
| --- | --- | ---: | --- | ---: | --- |
| 1h | trend | 1031 | −0.018 [−0.116,+0.084] | −0.148 | +0.129 [+0.033,+0.226] |
| 1h | range | 847 | +0.041 [−0.072,+0.146] | −0.155 | +0.196 [+0.088,+0.303] |
| 1h | counter | 396 | −0.017 [−0.165,+0.118] | −0.155 | +0.137 [−0.018,+0.292] |
| 4h | trend | 300 | +0.250 [+0.065,+0.446] | −0.018 | +0.267 [+0.084,+0.451] |
| 4h | range | 263 | +0.160 [−0.021,+0.349] | −0.056 | +0.216 [+0.022,+0.410] |
| 4h | counter | 126 | −0.004 [−0.238,+0.249] | +0.063 | −0.067 [−0.342,+0.208] |

### 8.2 主判据（4h × trend）

| 判据 | 结果 | 数值 |
| --- | --- | --- |
| n>=100 | PASS | 300 |
| block CI | PASS | low +0.065 |
| excess vs random | PASS | low +0.084 |
| discovery | PASS | +0.277 |
| validation | PASS | +0.220 |
| drop top 5 | PASS | +0.220 |
| symbol breadth | PASS | 7/8 |

**预注册结论：通过（候选，不是 edge 证明）。**

### 8.3 事后诊断（不属于预注册判据，不回改主格）

1. **与单折点 level 突破高度重叠**：4h trend 的 300 个事件中，258 个（86%）与
   `structure_breakout.py` 的 level 突破**同一根**，275 个（92%）在 ±2 根内。
   其中 239 个重叠 level BOS、19 个重叠 level CHoCH。同口径下 4h level BOS
   n=586、+0.206；CHoCH n=691、+0.089；全 level 突破 n=1277、+0.143。
   → 主格的超额主要来自“level 突破 + 方向/去重选择”，**没有证明三笔结构本身有增量**。
2. **MSF 独有事件**（同根不重叠）42 个，均值 +0.372，但只作线索：BTC +0.928(n=9)、
   ETH +0.816(n=8)、LINK +0.959(n=3)、XRP +0.446(n=8)、ADA −0.036(n=3)、
   BNB −0.310(n=4)、DOGE −0.450(n=5)、SOL −1.056(n=2)；样本小且方向不一致。
3. **正收益集中在空边**：4h trend 多单 n=168、+0.132、block CI [−0.093,+0.356]，
   超额 CI [−0.030,+0.425]（跨 0）；空单 n=132、+0.399、block CI [+0.105,+0.674]，
   超额 CI [+0.131,+0.656]。spot 不能直接做空，**spot 多头版本不成立**。
4. **1h 不稳健**：trend 2017–2022 +0.120，2023–2026 −0.125；不能作为候选。
5. **4h trend 分年**：2021 −0.241（n=30）、2026 −0.113（n=37）为负；2024 +0.391
   但 n=29 标 INSUFFICIENT。剔除 BTC/ETH 后 +0.221（n=209）；剔除 2020/2022 后
   +0.185（n=219），不是靠单一两年撑起。
6. **4h range** 绝对均值 +0.160 的 CI 跨 0，只有超额 CI 过 0；次格，不作结论。

### 8.4 最终判定

- 预注册主格通过，但**不构成可交易 edge**：对 level 突破无增量、空边依赖、
  spot 多头不成立。
- 不得据此写策略、上 paper/live 或写成“结构突破有 edge”。下一轮必须新建预注册：
  **MSF trend break vs level BOS 的增量检验**，要求多空对称、匹配时间和方向，
  并使用未参与本轮的数据（真正 OOS 或前向 paper）。

## 九、规则指纹参数串

```text
msf-break-v1|msf-v1.1|symbols=BTC,ETH,SOL,BNB,XRP,DOGE,ADA,LINK|intervals=1h,4h|stop=1.0|target=2.0|horizon=200/60|fee=0.0014|control_ratio=5|seed=20261207|trend=bias!=0&dir==bias|dedupe=nonoverlap|min_n=100|split=2023-01-01
```
