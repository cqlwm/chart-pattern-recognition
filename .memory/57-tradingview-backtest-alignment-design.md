# TradingView 策略回测对齐设计（双口径 + 结果抽屉重组）

> 依据：`.memory/56-tradingview-strategy-tester-features.md`（功能采集）
> 状态：已完成。M1（账户派生层）、M2（交易分析统计）、M3（前端概览重组）、M4（前端交易分析与设置）、M5（文档同步与回归验证）全部实施并通过回归。
> 关联：`01-system-architecture.md` L4.7 / `02-domain-model.md` StrategyTrade·BacktestRun·API DTO /
> `03-coding-design.md` 前端模块 / `04-evaluation.md` 第二十七、三十二节

## 一、目标与边界

### 1.1 已确认的四项决策

| 议题 | 决策 |
| --- | --- |
| 资金口径 | **双口径**：研究口径（1 单位名义 + 百分比/R 算术加总）保持不变；新增**账户模拟派生层**（初始资金、每笔名义、多空杠杆、保证金），USDT 金额 / 回撤金额 / CAGR / 夏普 / 基准 / 保证金使用等由该层派生 |
| 经纪商模拟器 | **保留现有成本模型 + 账户层加杠杆/保证金**：单边百分比 fee/slippage、收盘成交不变；账户层支持初始资金、每笔名义、多空杠杆与保证金使用率；不复刻 K 线精度（4/40 tick）、执行延迟、限价单执行模式、脚本执行时点、佣金三种类型 |
| 范围边界 | **不纳入**策略库（TradingView 内置 23 个策略）与策略警报 |
| 界面结构 | **按 TradingView 结构重组结果抽屉**：表现/回撤视图 + 摘要卡 + 所有指标（明细/期刊/基准/保证金使用/增长与衰退）+ 交易分析（分布/连续/时间形态/波动幅度）；保留交易清单、路径、研究记录页签 |

### 1.2 明确不做 / 暂缓

| 项 | 决策 | 理由 |
| --- | --- | --- |
| 策略库（内置 23 个策略） | 不做 | 本项目策略必须按预注册流程进入注册表 |
| 策略警报 | 不做 | 项目无告警系统 |
| K 线精度 4/40 tick、订单执行延迟、限价单执行/请求价格、脚本执行时点、标记号、佣金按份/固定 USDT | 不做 | 与收盘撮合引擎及现有成本模型冲突，收益有限 |
| 通用「金字塔式」策略属性 | 不做 | 已有 `PyramidPlan` 策略语义；账户层用 `strategy_notional` 展示其层名义 |
| 「利润和亏损」按信号维度 | 不做 | 本项目策略只有多/空方向信号，无命名信号 id；只做按方向（两侧/多头/空头） |
| 强制平仓（总清算量） | 不模拟 | 总清算量固定 0；追加保证金只做统计提示 |
| 复利仓位（percent_of_equity） | 暂缓 | v1 账户层支持 `fixed_notional` 与 `strategy_notional`；复利留后续 |
| 样式 / 可见范围页签 | 不复制 | 沿用现有指标与策略参数弹窗 |
| 付费墙 | 不适用 | 本项目功能全部开放 |

## 二、对齐原则（不变式）

1. **研究口径是唯一事实来源**：`net / r_net / total_net / max_drawdown / BacktestStats / equity` 的计算与现有测试逐位不变；账户层是纯派生，不参与 `spec_hash`、台账、证据、tier 判定。
2. **账户参数是展示参数**：`initial_capital / order_notional / sizing / leverage_long / leverage_short` 与 `marker_start/marker_end` 同级，不进入 `spec_hash`；`fee/slippage` 仍按现有规则进入 `spec_hash`。
3. **引擎版本不递增**：`_ENGINE_VERSION` 仍为 `3`，不改撮合、成交价与离场优先级。
4. **统计只用已平仓成交**（含 `exit_kind=open` 的 `MARK_OPEN` 估值成交）；帧末 `open_positions` 不进入统计、账户曲线、回撤、分布、连续、时间形态与基准。
5. **时间一律 UTC+0**：时间形态按 UTC 日历（小时 0–23、周一=0、月份 1–12）。
6. **边界安全**：空样本 / 单笔 / 零方差 / 不足周期必须返回 `null` 或空数组，不抛错、不产生 NaN/Inf。
7. **纯函数、可内存测试**：新计算不触网、不读盘；单测总耗时保持 < 1 秒。

## 三、功能对齐矩阵

### 3.1 报告参数条

| TradingView 功能 | 决策 | 落点 | 说明 |
| --- | --- | --- | --- |
| 测试期（日期范围） | 适配 | `settingsDialog` + `BacktestRequest.all_history` | 默认=最近 5000 根；过去 7/30/90/365 天=以最新已收盘 K 线时间为锚换算 `start/end`（UTC 日期）；可用图表范围=已加载图表首末 K 线日期；整个历史=`all_history=true` 读取缓存连续语料；自定义=`start/end` 日期输入 |
| 初始资金 | 采纳（账户层） | `AccountConfig.initial_capital` | 默认 100,000 U；仅展示派生，不影响台账 |
| K线精度 | 不做 | — | 引擎收盘撮合，无 tick 级重建 |
| 脚本执行 | 不做 | — | 同上 |
| 设置 | 保留并扩展 | `settingsDialog` | 现有回测窗口/口径/成本 + 新增测试期与账户参数 |
| 添加警报 | 不做 | — | 无告警系统 |

### 3.2 表现 / 回撤

| TradingView 功能 | 决策 | 落点 | 说明 |
| --- | --- | --- | --- |
| 表现 / 回撤页签 | 采纳 | 结果抽屉「概览」子切换 | 默认表现 |
| `$` / `%` 切换 | 采纳 | 同上 | `$`=账户口径 USDT；`%`=账户口径相对初始资金百分比（`fixed_notional` 且每笔名义=初始资金时与 `total_net` 完全一致） |
| 累计损益曲线 | 采纳（适配） | `analytics.account.equity_curve` | 逐根已实现权益（不含浮动，与现有 `equity` 口径一致），按 K 线时间采样 ≤300 点 |
| 买入和持有 | 采纳 | `analytics.benchmark.curves` | `close(t)/close(0)-1`，同窗口同初始资金 |
| 追加保证金 | 采纳（适配） | `analytics.account.margin_calls` / `margin_curve` | 权益 < 已用保证金的连续段计数 |
| 回撤曲线 | 采纳 | `analytics.account.drawdown_curve` | `equity - peak`（U），% 相对初始资金 |
| 摘要卡 4 个 | 采纳（双口径） | `metrics` + `analytics.account` | 总损益（研究 % + 账户 U）、最大回撤（研究 % + 账户 U）、盈利交易（胜率 + 胜/总）、盈利因子 |

### 3.3 所有指标

| TradingView 功能 | 决策 | 落点 | 说明 |
| --- | --- | --- | --- |
| 明细：毛利润 / 毛亏损 / 盈利因子 / 手续费成本 | 采纳 | 「明细」子页签 | 毛利润/毛亏损同时给研究 % 与账户 U；手续费与滑点分开列（本项目成本模型） |
| 明细：利润和亏损（按信号 / 按方向） | 适配 | 「明细」子页签 | 只做按方向：两侧 / 多头 / 空头 |
| 明细：成本归因、结果分布（现有） | 保留 | 「明细」子页签 | 保留现有「价格毛收益 − 手续费 − 滑点 = 净损益」与「盈利单净额 / 亏损单净额」 |
| 期刊：CAGR、总回报、夏普、Sortino | 采纳（新口径） | `analytics.periodical` | 基于账户权益日收益序列，见 4.6 |
| 期刊：每日盈亏（日/周/季/年） | 采纳 | `analytics.periodical.periods` | 周期已实现盈亏 + 4 序列，见 4.6 |
| 期刊：已实现利润 / 已实现亏损 / 有利波动 / 不利波动 | 采纳（新口径） | 同上 | 见 4.6 |
| 基准：策略回报 / 买入持有回报 / 策略表现优异 / 相关性 | 采纳 | `analytics.benchmark` | 见 4.7 |
| 基准：策略 vs 基准（日/周/季/年） | 采纳 | `analytics.benchmark.periods` | 见 4.7 |
| 保证金使用：保证金效率 / 已用平均保证金 / 追加保证金 / 总清算量 / 保证金利用率 | 采纳（适配） | `analytics.account` | 见 4.2 |
| 增长与衰退：平均涨势/回撤持续时间、最大回撤、占初始资本%、交替图、增长期/衰退期比较 | 采纳 | `analytics.growth_decline` | 见 4.5 |

### 3.4 交易分析

| TradingView 功能 | 决策 | 落点 | 说明 |
| --- | --- | --- | --- |
| 分布：预期 / 异常值损益 / 最大盈亏 / 收益分配直方图 / 胜率 / 盈亏笔数 / 盈亏平衡点 / 平均盈亏 | 采纳（新口径） | `analytics.trade_analysis.distribution` | 见 4.4 |
| 连续：最长/平均连胜连败、连胜和连败图、涨幅榜/跌幅榜 | 采纳 | `analytics.trade_analysis.streaks` | 见 4.4 |
| 时间形态：最佳入场时间/日期/月份、平均持仓时长、按小时/日/月统计 | 采纳 | `analytics.trade_analysis.time_patterns` | UTC，见 4.4 |
| 波动幅度：最大/平均有利不利偏差、比值、交易波动 | 采纳（复用路径统计） | `analytics.trade_analysis.excursions` + 现有 `PathPanel` | 复用 `path.py` 口径，见 4.4 |
| 更多（页签溢出） | 不做 | — | 仅 TV 溢出折叠入口 |

### 3.5 其他

| TradingView 功能 | 决策 | 落点 | 说明 |
| --- | --- | --- | --- |
| 管理策略菜单（设置/下载/添加策略） | 适配 | 现有设置与添加策略；新增下载 | 新增导出交易清单 CSV、导出策略报告 JSON（前端生成，无付费门槛） |
| 策略库 | 不做 | — | 预注册约束 |
| 策略属性 / 输入 / 样式 / 可见范围 | 适配 | 现有策略参数弹窗 + 设置弹窗 | 输入=策略参数；属性=回测窗口/成本/测试期/账户参数 |

## 四、数据与口径设计

### 4.1 双口径定义

| 口径 | 用途 | 定义 | 单位 |
| --- | --- | --- | --- |
| 研究口径（现有，不变） | 证据、台账、tier、统计 | `net = direction*(exit/entry-1) - 2*(fee+slippage)`；固定 1 单位名义算术加总；`total_net = Σ net`；`max_drawdown` 为累计净收益最大回撤（负小数）；R 口径 `r_net` | 小数（0.01 = 1%） |
| 账户口径（新增派生） | 展示：USDT 金额、权益/回撤曲线、CAGR/夏普/基准/保证金 | 初始资金 + 逐笔名义盈亏；v1 不复利（`fixed_notional` / `strategy_notional`） | USDT |

### 4.2 账户模拟派生层（`AccountConfig`）

字段（请求级展示参数，不进 `spec_hash`）：

| 字段 | 类型 / 默认 | 约束 | 说明 |
| --- | --- | --- | --- |
| `initial_capital` | float / `100_000.0` | > 0 | 初始资金（U） |
| `sizing` | `fixed_notional` / `strategy_notional` | 枚举 | 每笔名义来源 |
| `order_notional` | float / `100_000.0` | > 0 | `fixed_notional` 时每笔名义（U）；默认等于初始资金（单笔全仓、不复利） |
| `leverage_long` | float / `1.0` | `[1, 100]` | 多头杠杆 |
| `leverage_short` | float / `1.0` | `[1, 100]` | 空头杠杆 |

每笔 U 盈亏：

- `fixed_notional`：`pnl_u = order_notional × net`
- `strategy_notional`：`pnl_u = trade.pnl`（`= trade.notional × net`；金字塔策略层名义即 U；普通策略 `notional=1` 时即 1 U/单位）
- `total_pnl = Σ pnl_u`；`final_equity = initial_capital + total_pnl`；`total_return = total_pnl / initial_capital`

权益 / 回撤曲线（逐根已实现，按 `exit_time` 排序；同时间平仓合并）：

- 第 i 根收盘权益：`equity_i = initial_capital + Σ_{exit_index <= i} pnl_u`
- `peak_i = max(initial_capital, max_{j<=i} equity_j)`
- `drawdown_i = equity_i - peak_i`（≤ 0，U）；`drawdown_pct_i = drawdown_i / initial_capital`
- `max_drawdown = min(drawdown_i)`（负值，U）；`max_drawdown_pct = max_drawdown / initial_capital`（与 TV 0.14% 口径一致：相对初始资金）
- 曲线按 K 线下标等距采样 ≤ 300 点，保留首尾点（与现有 `equity_curve` 采样规则一致）

保证金：

- 第 i 根在场成交：`entry_index <= i < exit_index`（`exit_kind=open` 的估值成交在末根视为已平）
- `margin_used_i = Σ_{在场} notional_u / leverage(direction)`；`notional_u` 取 `order_notional`（fixed）或 `trade.notional`（strategy）
- `margin_utilization_i = margin_used_i / equity_i`（`equity_i > 0`，否则 `null`）
- `avg_margin_used = mean(margin_used_i)`（全部回测 K 线，空仓为 0）
- `margin_efficiency = total_pnl / avg_margin_used`（`avg_margin_used == 0` → `null`）
- `margin_calls`：`equity_i < margin_used_i`（利用率 > 100%）的**连续段个数**；`margin_call_bars`：满足条件的 K 线根数
- `total_liquidations = 0`（不模拟强平）
- 曲线：`margin_curve`（已用保证金 U）、`margin_utilization_curve`（比率或 null），同采样规则

### 4.3 曲线与基准

- 买入持有：`buy_hold_return = close_last / close_first - 1`（统计窗口首末收盘）；`buy_hold_pnl = initial_capital × buy_hold_return`
- 逐根基准曲线：`benchmark_equity_i = initial_capital × close_i / close_first`；`benchmark_pnl_i = benchmark_equity_i - initial_capital`
- `excess_return = strategy_total_return - buy_hold_return`（策略表现优异）
- 相关性、周期序列见 4.7

### 4.4 交易分析口径

输入为**全量已平仓成交**（截断前），排序 `(exit_time, entry_time, exit_index)`；`number` 为排序后的 1-based 全量序号（与交易清单一致）。

**分布（Distribution）**

- 直方图：对 `net`（小数）分箱；箱数 `k = min(30, max(10, ceil(sqrt(n))))`；范围 `[min(net), max(net)]` 等宽；返回 `bin_width` 与 `bins[{lower, upper, all, long, short}]`；`n=0` → 空数组，`n=1` → 单箱
- 预期：`expectancy_pct = mean_net`（现有），`expectancy_u = mean(pnl_u)`
- 异常值损益：`|net - mean_net| > 2 × std(net)`（样本标准差 ddof=1；`n < 3` 或 `std == 0` → 0）；`outlier_pnl_pct = Σ net`、`outlier_pnl_u = Σ pnl_u`（仅异常成交）
- 最大盈利 / 最大亏损：`largest_win / largest_loss`（现有小数）+ 对应 U 值
- 胜率：`win_rate`；盈利 `wins`；亏损 `losses`；盈亏平衡点 `break_even = n - wins - losses`（`net == 0`）；各给占比
- 平均盈利 / 平均亏损：`avg_win / avg_loss`（现有；`avg_loss` 为正幅度，展示带负号）

**连续（Streaks）**

- 胜负按 `net > 0` / `net < 0`；`net == 0` 中断连胜/连败且不计数
- `longest_win_streak / longest_loss_streak`、`avg_win_streak / avg_loss_streak`（各自连续段长度均值）
- `runs[{kind: "win"|"loss", length, start_trade, end_trade}]`（图：连胜和连败）
- `best_trades / worst_trades`：按 `net` 取前 5 / 后 5，含 `number / entry_time / direction / net / pnl_u`

**时间形态（Time patterns）**

- 按 `entry_time`（UTC）分组：小时 0–23、星期 0=周一..6=周日、月份 1–12
- 每组：`{key, n, net, wins, losses, win_rate}`
- `best_entry_hour / best_entry_weekday / best_entry_month` = 净损益合计最大的组（并列取更小 key；无成交 → null）
- `avg_duration_seconds = mean(exit_time - entry_time)`；`avg_bars` 复用现有

**波动幅度（Excursions）**

- 复用 `path.py` 与现有路径字段，单位由 `path_unit` 决定（全部有止损为 `r`，否则 `pct`）
- `max_mfe / max_mae`：各成交对应口径的最大有利 / 最大不利（MAE 取绝对热度）
- `mean_mfe / mean_mae`：现有 `mean_mfe / mean_mae`；`ratio = mean_mfe / mean_mae`（分母 0 → null）
- `points[{number, net, mfe, mae}]`（按成交顺序；`pct` 用 `mfe_pct/mae_pct`，`r` 用 `mfe_r/mae_r`）：前端画「净利润 / 净亏损 / 有利波动 / 不利波动」
- 现有「路径」页签保留（散点、滚动中位数+IQR、形态分布）；波动幅度子页签只做汇总与简单图

### 4.5 增长与衰退

- 事件序列：起点 `(stats_start_time, initial_capital)` → 每个平仓时点 `(exit_time, 平仓后权益)`（同时间合并）→ 终点 `(stats_end_time, final_equity)`（若最后事件早于结束）
- 分段：相邻事件权益上升 → 涨势段（growth），下降 → 回撤段（decline），持平点并入当前段；首段方向由第一个非零变动决定
- 每段：`{kind, start_time, end_time, duration_seconds, amplitude_u, amplitude_pct = amplitude_u / initial_capital}`
- `avg_growth_duration_seconds / avg_decline_duration_seconds`：全部已识别段的均值（无段 → null）
- `max_drawdown / max_drawdown_pct`：同 4.2（`max_drawdown_pct` 即「最大回撤额占初始资本的百分比」）
- `current_kind / current_amplitude_pct`：最后一段状态与幅度
- 比较：`growth_max_pct / growth_avg_pct / growth_current_pct`；`decline_max_pct / decline_avg_pct`
- 图：事件序列（采样 ≤300 点）画「增长与衰退交替出现」

### 4.6 期刊（Periodical）

- 账户权益日序列：按 UTC 日历日取当日最后一根 K 线的 `equity`（无 K 线日前向填充）；起点为统计窗口首日的 `initial_capital`
- 总回报：`account.total_return`
- CAGR：`days = max(1, (stats_end - stats_start) / 86400)`；`final <= 0` 或 `days <= 0` → null；`(final / initial) ^ (365 / days) - 1`
- 夏普：日收益 `r_d = E_d / E_{d-1} - 1`（连续日历日，无交易为 0）；`mean(r_d) / std(r_d) × sqrt(365)`（样本标准差 ddof=1；`len < 2` 或 `std == 0` → null；无风险利率 0）
- Sortino：`mean(r_d) / sqrt(mean(min(r_d, 0)^2)) × sqrt(365)`；下行偏差为 0 → null
- 周期盈亏（`daily / weekly / quarterly / yearly`）：
  - 周期键：`YYYY-MM-DD`；`YYYY-Www`（ISO 周，周一开始）；`YYYY-Qn`；`YYYY`
  - 每周期：`{period, pnl_u, return, realized_profit_u, realized_loss_u, favorable_excursion_u, adverse_excursion_u}`
  - `pnl_u` = 周期内平仓成交 `pnl_u` 之和；`return = pnl_u / 期初权益`
  - `realized_profit_u = Σ max(pnl_u, 0)`；`realized_loss_u = Σ min(pnl_u, 0)`
  - `favorable_excursion_u = Σ mfe_pct × notional_u`；`adverse_excursion_u = Σ mae_pct × notional_u`（按平仓时间归属周期，与盈亏一致）
  - 只返回有成交的周期，不补零

### 4.7 基准（Benchmark）

- 策略回报 = `account.total_return`；买入持有回报 = `buy_hold_return`；策略表现优异 = 差值
- 周期序列（日/周/季/年）：与 4.6 同一周期网格；`{period, strategy_return, benchmark_return, strategy_pnl_u, benchmark_pnl_u}`
- 相关性：各粒度 `Pearson(strategy_returns, benchmark_returns)`；`len < 3` 或任一标准差为 0 → null
- 曲线：与 `equity_curve` 同采样点 `{time, strategy_pnl_u, benchmark_pnl_u}`

### 4.8 交易清单与导出

- `BacktestTradeDTO` 增补：`number`（1-based 全量时序序号）、`pnl_u`（账户口径单笔 U 盈亏）、`cumulative_net`（研究口径累计净收益，小数）、`duration_seconds`（`exit_time - entry_time`）
- 前端交易清单列：编号、方向、入场时间、入场价、出场时间、出场价、净收益 %、U 盈亏、累计净收益 %、MFE、MAE、持仓时长、复制
- `buildTradeRows` 改用 `trade.number`（兼容 2000 笔截断）
- 导出交易清单 CSV：前端按当前 run 生成（UTF-8 BOM，含全部列），Blob 下载；文件名 `{strategy}_{symbol}_{interval}_{start}_{end}_trades.csv`
- 导出策略报告 JSON：前端生成（strategy / window / params / metrics / analytics / trades），Blob 下载
- 无付费门槛

## 五、接口设计

### 5.1 `BacktestRequest` 增补

```python
class AccountConfigDTO(BaseModel):
    initial_capital: float = Field(default=100_000.0, gt=0.0)
    sizing: Literal["fixed_notional", "strategy_notional"] = "fixed_notional"
    order_notional: float = Field(default=100_000.0, gt=0.0)
    leverage_long: float = Field(default=1.0, ge=1.0, le=100.0)
    leverage_short: float = Field(default=1.0, ge=1.0, le=100.0)

class BacktestRequest(BaseModel):
    ...  # 现有字段不变
    account: AccountConfigDTO = AccountConfigDTO()
    all_history: bool = False
```

- `account` 不进入 `spec_hash`；`all_history=True` 与 `start/end` 互斥（422）；`all_history` 实际使用的数据范围仍进入 `spec_hash`（`data_start/data_end`）
- `all_history=True`：`windows.load_backtest_frame` 读取 `KlineStore` 缓存该 `(instrument, interval)` 全量已收盘 K 线，用 `continuous_start` 裁掉头部缺口，不触发 Binance 拉取；缓存为空 → 404；不足 `_MIN_BARS` → 422

### 5.2 `BacktestResponse` 增补

```python
class CurvePointDTO(BaseModel):
    time: int      # UTC 秒（K 线时间）
    value: float

class AccountAnalyticsDTO(BaseModel):
    initial_capital: float
    sizing: Literal["fixed_notional", "strategy_notional"]
    order_notional: float
    leverage_long: float
    leverage_short: float
    final_equity: float
    total_pnl: float
    total_return: float
    max_drawdown: float          # ≤0，U
    max_drawdown_pct: float      # ≤0，相对初始资金
    avg_margin_used: float
    margin_efficiency: float | None
    margin_calls: int
    margin_call_bars: int
    total_liquidations: int      # 恒 0
    equity_curve: list[CurvePointDTO]
    drawdown_curve: list[CurvePointDTO]
    margin_curve: list[CurvePointDTO]
    margin_utilization_curve: list[CurvePointDTO]

class BenchmarkPointDTO(BaseModel):
    time: int
    strategy_pnl_u: float
    benchmark_pnl_u: float

class BenchmarkPeriodDTO(BaseModel):
    period: str
    strategy_return: float
    benchmark_return: float
    strategy_pnl_u: float
    benchmark_pnl_u: float

class BenchmarkDTO(BaseModel):
    strategy_return: float
    buy_hold_return: float
    excess_return: float
    correlation: dict[str, float | None]       # daily / weekly / quarterly / yearly
    curves: list[BenchmarkPointDTO]
    periods: dict[str, list[BenchmarkPeriodDTO]]

class PeriodStatsDTO(BaseModel):
    period: str
    pnl_u: float
    return_: float  # JSON 名 "return"
    realized_profit_u: float
    realized_loss_u: float
    favorable_excursion_u: float
    adverse_excursion_u: float

class PeriodicalDTO(BaseModel):
    cagr: float | None
    total_return: float
    sharpe: float | None
    sortino: float | None
    periods: dict[str, list[PeriodStatsDTO]]

class GrowthSegmentDTO(BaseModel):
    kind: Literal["growth", "decline"]
    start_time: int
    end_time: int
    duration_seconds: float
    amplitude_u: float
    amplitude_pct: float

class GrowthDeclineDTO(BaseModel):
    avg_growth_duration_seconds: float | None
    avg_decline_duration_seconds: float | None
    max_drawdown: float
    max_drawdown_pct: float
    current_kind: Literal["growth", "decline"] | None
    current_amplitude_pct: float | None
    growth_max_pct: float | None
    growth_avg_pct: float | None
    growth_current_pct: float | None
    decline_max_pct: float | None
    decline_avg_pct: float | None
    segments: list[GrowthSegmentDTO]

class DistributionBinDTO(BaseModel):
    lower: float
    upper: float
    all: int
    long: int
    short: int

class DistributionDTO(BaseModel):
    bin_width: float
    bins: list[DistributionBinDTO]
    expectancy_pct: float
    expectancy_u: float
    outlier_pnl_pct: float
    outlier_pnl_u: float
    break_even: int
    break_even_share: float

class TradeBriefDTO(BaseModel):
    number: int
    entry_time: int
    direction: int
    net: float
    pnl_u: float

class StreakRunDTO(BaseModel):
    kind: Literal["win", "loss"]
    length: int
    start_trade: int
    end_trade: int

class StreaksDTO(BaseModel):
    longest_win: int
    longest_loss: int
    avg_win: float | None
    avg_loss: float | None
    runs: list[StreakRunDTO]
    best_trades: list[TradeBriefDTO]
    worst_trades: list[TradeBriefDTO]

class TimeBucketDTO(BaseModel):
    key: int
    n: int
    net: float
    wins: int
    losses: int
    win_rate: float

class TimePatternsDTO(BaseModel):
    best_entry_hour: int | None
    best_entry_weekday: int | None
    best_entry_month: int | None
    avg_duration_seconds: float
    by_hour: list[TimeBucketDTO]
    by_weekday: list[TimeBucketDTO]
    by_month: list[TimeBucketDTO]

class ExcursionPointDTO(BaseModel):
    number: int
    net: float
    mfe: float
    mae: float

class ExcursionsDTO(BaseModel):
    unit: PathUnit
    max_mfe: float | None
    max_mae: float | None
    mean_mfe: float | None
    mean_mae: float | None
    ratio: float | None
    points: list[ExcursionPointDTO]

class TradeAnalysisDTO(BaseModel):
    distribution: DistributionDTO
    streaks: StreaksDTO
    time_patterns: TimePatternsDTO
    excursions: ExcursionsDTO

class BacktestAnalyticsDTO(BaseModel):
    account: AccountAnalyticsDTO
    benchmark: BenchmarkDTO
    periodical: PeriodicalDTO
    growth_decline: GrowthDeclineDTO
    trade_analysis: TradeAnalysisDTO
```

`BacktestTradeDTO` 增补：`number: int`、`pnl_u: float`、`cumulative_net: float`、`duration_seconds: int`。

`BacktestResponse` 增补：`analytics: BacktestAnalyticsDTO`。

### 5.3 边界与错误

- 账户参数非法 → Pydantic 422；`all_history` 与 `start/end` 同给 → 422
- 空成交：`analytics` 返回零值 / 空数组 / null（`cagr/sharpe/sortino/correlation/ratio/avg_*` 等为 null），不抛错
- 现有 `metrics`、`equity`、`trades` 字段与语义不变（仅增补字段）
- `trades_truncated=True` 时 `analytics` 仍按全量成交计算，`number` 与全量序号一致

## 六、模块设计

### 6.1 后端

| 模块 | 变更 |
| --- | --- |
| `strategy/account.py`（新） | `AccountConfig`（校验）、`AccountCurve`、`trade_pnl_u(trade, config)`、`build_account_curve(trades, frame, config)`：权益/回撤/保证金纯计算 |
| `strategy/analytics.py`（新） | `BacktestAnalytics` 及子结构；`build_analytics(trades, frame, stats, account, config)`：分布 / 连续 / 时间形态 / 波动幅度 / 期刊 / 基准 / 增长与衰退；复用 `stats.py`、`path.py`，全部纯函数 |
| `strategy/service.py` | `BacktestQuery` 增 `account`、`all_history`；`run_query` 在 `_trade_rows` 截断前用全量 `outcome.trades` 计算 `account_curve` 与 `analytics`；`BacktestRun` 增 `analytics`；`spec_payload` 不加入账户参数 |
| `strategy/__init__.py` | 导出新类型 |
| `server/strategy_schemas.py` | 新增 DTO；`BacktestRequest` / `BacktestResponse` / `BacktestTradeDTO` 扩展 |
| `server/backtest_presenters.py` | `analytics` 与交易清单增补字段映射 |
| `server/research_api.py` | 传递 `account` 与 `all_history` |
| `server/windows.py` | `load_backtest_frame` 支持 `all_history`（读 `KlineStore` 缓存 + `continuous_start`，不触网） |

### 6.2 前端

| 模块 | 变更 |
| --- | --- |
| `frontends/chart/src/types.ts` | 新增 analytics 类型与请求字段 |
| `frontends/chart/src/strategyModel.ts` | `ActiveStrategy` 增 `account`（initialCapital / sizing / orderNotional / leverageLong / leverageShort）与测试期字段（`rangeMode` / `rangeStart` / `rangeEnd`） |
| `frontends/chart/src/prefs.ts` | 持久化新字段；旧缓存缺失时回默认 |
| `frontends/chart/src/settingsDialog.ts` | 新增「测试期」选择与「账户模拟」输入 |
| `frontends/chart/src/backtestMetrics.ts`（新） | 纯函数：DTO → 展示行与格式化（U、%、比率、时长）；分布/周期数据处理；单测覆盖 |
| `frontends/chart/src/backtestCharts.ts`（新） | 纯 SVG 渲染：权益+基准曲线、回撤曲线、保证金利用率、收益分布直方图、连胜连败图、时间形态柱状图、增长衰退图、周期盈亏柱状图 |
| `frontends/chart/src/strategyResults.ts` | 重组概览（表现/回撤 + 摘要卡 + 所有指标 5 子页签）；新增交易分析页签（4 子页签）；交易清单增列与导出；保留路径/研究记录 |
| `frontends/chart/src/resultsPanel.ts` / `main.ts` / `index.html` | 新 DOM 容器与事件绑定 |
| `frontends/chart/src/style.css` | 新面板样式 |
| `frontends/chart/src/tradeRows.ts` | 编号改用 `trade.number` |
| `frontends/chart/src/tradeReport.ts` | 复制文本增补账户口径字段（可选） |

### 6.3 实现阶段需同步的文档

- `01-system-architecture.md`：L4.7 模块表、前端策略抽屉章节
- `02-domain-model.md`：`StrategyTrade` / `BacktestRun` / API DTO 表
- `03-coding-design.md`：前端新模块与纯函数边界
- `04-evaluation.md`：新增「策略回测展示口径（账户派生层）」一节（含 4.2~4.7 全部公式）

## 七、前端信息架构（对齐 TradingView）

```
结果抽屉
├─ 顶部：策略名 · 窗口 · 徽章 · [概览][交易清单][交易分析][路径][研究记录] · 展开 · 关闭
├─ 概览
│  ├─ 子切换：表现 / 回撤 · $ / % · 图例（累计损益 / 买入和持有 / 追加保证金）
│  ├─ 主图：权益曲线（+ 买入持有）/ 回撤曲线
│  ├─ 摘要卡：总损益（% + U）· 最大回撤（% + U）· 盈利交易（胜率 + 胜/总）· 盈利因子
│  └─ 所有指标
│     ├─ 明细：毛利润、毛亏损、盈利因子、手续费成本、滑点成本、利润和亏损（两侧/多头/空头）、成本归因、结果分布
│     ├─ 期刊：CAGR、总回报、夏普、Sortino、每日盈亏（日/周/季/年）+ 4 序列图
│     ├─ 基准：策略回报、买入持有回报、策略表现优异、相关性、策略 vs 基准（日/周/季/年）+ 曲线
│     ├─ 保证金使用：保证金效率、已用平均保证金、追加保证金、总清算量、保证金利用率图
│     └─ 增长与衰退：平均涨势/回撤持续时间、最大回撤、占初始资本 %、交替图、增长期/衰退期比较
├─ 交易清单：表格（编号/方向/时间/价格/净收益 %/U 盈亏/累计净收益 %/MFE/MAE/持仓时长/复制）+ 导出 CSV + 导出报告 JSON
├─ 交易分析：分布 / 连续 / 时间形态 / 波动幅度
├─ 路径（现有 PathPanel：散点、滚动中位数 + IQR、形态分布）
└─ 研究记录（现有）
```

- 所有金额按账户口径（U）展示，百分比按研究口径（小数 × 100）；同一卡片内两口径同时给出时，主值研究口径、副值账户口径
- 空样本：图表显示「样本不足」占位；`n_path < 30` 的既有约束不变
- 研究口径的「成本归因」「结果分布」保留在「明细」子页签，不因对齐 TradingView 而丢弃

## 八、测试设计（TDD）

### 8.1 后端

- `tests/test_strategy_account.py`
  - 固定名义 / 策略名义的 U 盈亏与累计权益
  - 回撤曲线与最大回撤（峰谷、跨多笔）
  - 保证金使用（多空杠杆分别、并发持仓、空仓根为 0）、保证金效率、追加保证金段计数
  - 边界：空交易、单笔、杠杆 = 1、`order_notional` 极值、权益 ≤ 0 时利用率 null
- `tests/test_strategy_analytics.py`
  - 分布：分箱（空 / 单笔 / 多笔）、多空分桶、预期、异常值（2σ、n<3、std=0）、盈亏平衡点
  - 连续：最长/平均连胜连败、净零中断、涨幅榜/跌幅榜、截断序号一致
  - 时间形态：UTC 小时/星期/月份分桶、最佳项并列取小、平均时长
  - 波动幅度：`r` / `pct` 口径切换、`ratio` 分母 0
  - 期刊：CAGR（final ≤ 0、days 边界）、夏普/Sortino（样本不足、零方差）、周期分组（日/周/季/年、空周期不补零）
  - 基准：买入持有回报、超额、相关性（不足/零方差）、周期序列
  - 增长与衰退：分段、平均持续时间、当前状态、幅度口径、平盘点并入
  - 不变量：`open_positions` 不影响 analytics；全量成交计算不受 `trades` 截断影响；重复调用同输入同输出（幂等）
- `tests/test_backtest_api_analytics.py`
  - 默认账户参数回显；非法账户参数 422；`all_history` 与 `start/end` 互斥 422
  - `account` 变化不改变 `spec_hash`；`fee/slippage` 变化仍改变 `spec_hash`
  - 响应 DTO 字段完整；空交易响应不抛错
- 回归：现有 `tests/test_strategy_*.py` 全绿；`_ENGINE_VERSION` 仍为 `"3"`；现有 `metrics` 逐字段不变

### 8.2 前端

- 新增 `frontends/chart/src/backtestMetrics.test.ts`、`frontends/chart/src/backtestCharts.test.ts`；更新 `tradeRows.test.ts`
- `npm run typecheck`、`npm test`、`npm run build` 全通过

### 8.3 必测场景对应

| 场景 | 覆盖 |
| --- | --- |
| 正常路径 | 多笔成交的账户权益 / 分布 / 连续 / 时间形态 / 期刊 / 基准 / 增长衰退 |
| 边界条件 | 空样本、单笔、零方差、`n<3`、杠杆 1、`days=1` |
| 隔离机制 | 账户参数不影响研究口径与 `spec_hash`；`open_positions` 不进入统计 |
| 幂等性 | 同输入重复计算逐位一致 |
| 空值/零值 | 空数组、null、0 分母 |

## 九、实施分期

| 阶段 | 内容 | 退出标准 |
| --- | --- | --- |
| M1 账户派生层 | `strategy/account.py` + 单测；`BacktestQuery` / `BacktestRun` 接入；`all_history` 窗口；DTO 与 presenter | 账户层测试全绿；现有测试不回归 |
| M2 交易分析统计 | `strategy/analytics.py`（分布/连续/时间形态/波动幅度/期刊/基准/增长与衰退）+ 单测；DTO 全量；API 测试 | analytics 测试全绿；`pytest` / `pyright` / `ruff` 全通过 |
| M3 前端概览重组 | 表现/回撤视图、摘要卡、所有指标 5 子页签、`backtestCharts.ts` / `backtestMetrics.ts` | 前端测试、typecheck、build 通过 |
| M4 前端交易分析与设置 | 交易分析 4 子页签；交易清单增列与 CSV/JSON 导出；设置弹窗（测试期/账户参数）+ 持久化 | 同上；浏览器手工验证通过 |
| M5 文档与回归 | 同步 01/02/03/04 文档；全量 `pytest` / `pyright` / `ruff` / `npm test` / `npm run build` | 全部通过 |

## 十、默认取值（如需调整请指出）

| 项 | 默认值 | 说明 |
| --- | --- | --- |
| 初始资金 | 100,000 U | 可在设置弹窗修改并持久化 |
| 每笔名义 | 100,000 U（= 初始资金） | `fixed_notional` 下单笔全仓、不复利；此时 `$` 与 `%` 完全成比例 |
| 多空杠杆 | 1x / 1x | 账户层保证金按名义 / 杠杆计算 |
| 测试期 | 最近 5000 根 | 与现有默认一致 |
| 异常值口径 | `|net - mean| > 2σ` | TradingView 未公开公式，按此显式口径实现并写入文档 |
| CAGR 年化 | 365 天 | 加密市场 24/7；`days = max(1, 窗口天数)` |
| 夏普 / Sortino | 日收益 × √365，无风险利率 0 | 连续 UTC 日历日，无交易日收益为 0 |
| 相关性 | Pearson（日/周/季/年周期收益） | 样本 < 3 或零方差 → null |
