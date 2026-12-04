# 预注册：日线偏向 × 5m 结构入场 v1

**冻结时间**：2026-12-04
**规则指纹**：`876ff3ea179e9195`
（对下列冻结参数与规则取规范化 JSON 的 SHA-256 前 16 位；任何参数改动都会改变指纹，旧指纹作废）
**假设编号**：`DAILY_BIAS_TREND_PULLBACK` / `DAILY_BIAS_COUNTERTREND_RETEST`
**对应日志**：`.memory/05-research-log.md`（验证完成后追加）

---

## 一、假设

> 前一个完整 UTC 日 K 的实体方向对当日方向有弱预测力；把它作为方向许可，
> 再叠加 5m Zigzag 结构、EMA200 / LH·HL 关键位与 AlphaTrend 重新同向确认，
> 可以在扣除 14bp 往返成本后获得正净期望。

两条分支是两个独立假设，必须分开统计，不得合并后宣称同一个结论：

1. **顺势回踩**：日偏向与 Zigzag 结构同向时，价格回抽 EMA200 后 AlphaTrend
   重新同向且收盘越过 `alpha_value`，趋势延续。
2. **逆势转折**：日偏向与 Zigzag 结构反向时，结构第一次出现 LH/HL，价格回抽
   该折点后 AlphaTrend 重新同向且收盘越过 `alpha_value`，趋势转折。

> 这是探索性假设。项目已有结论：AlphaTrend 单独翻转胜率约 31.4%，5m 成本/R
> 很高；本策略的价值在于结构过滤，不保证盈利。

## 二、冻结规则（不得再改）

### 2.1 共同口径

| 项 | 取值 |
| --- | --- |
| 执行周期 | 5m |
| 偏向周期 | 1d（HTF，`htf_minutes=1440`） |
| 市场 | Binance USDT 永续（`Market.USDM`） |
| 日偏向 | 前一个**已收盘 UTC 日 K**：`close > open → +1`，`close < open → -1`，平盘 `0` |
| 日 K 可知性 | 日 K 的 `open_time + 86400 <= 当前 5m bar 时间` 才可用；当日日 K 不参与 |
| AlphaTrend | `zigzag_indicator`，`atr_period=8`、`atr_multiple=1.0` |
| 结构状态 | `structure_state_series`，`epsilon_atr=0.1` |
| 折点标签 | `confirmed_labels`，`epsilon_atr=0.1`；只使用 `confirm_index` |
| 止损/止盈 | 结构关键位 ± `stop_buffer_atr × ATR`，止盈取满足 `min_rr` 的最近已确认对侧折点 |
| 风险约束 | `min_risk_atr=0.5`、`max_risk_atr=6.0`；超出直接跳过。5m 结构止损天然落在 4–6 ATR，3 ATR 会把全部事件过滤掉；6 ATR 是让规则可执行的校准值，理由见第八节 |
| 出场 | 止损/止盈屏障；日偏向不再等于持仓方向时下一根收盘平仓 |
| 持仓 | `SINGLE`，`MARK_OPEN` |
| 同一根多空冲突 | 整根放弃（策略层保证只按当日偏向出单） |
| 成本 | 单边 0.05% 手续费 + 0.02% 滑点，往返 14bp |

### 2.2 顺势回踩（`daily_bias_trend_pullback`）

| 参数 | 值 |
| --- | --- |
| `ema_period` | 200 |
| `retest_bars` | 48（4 小时） |
| `ema_tolerance_atr` | 0.25 |
| `stop_buffer_atr` | 0.5 |
| `min_risk_atr` | 0.5 |
| `max_risk_atr` | 6.0 |
| `min_rr` | 1.5 |
| `key_level_lookback` | 12 |

**做空**：

1. `bias = -1`，结构状态 `DOWNTREND`（最近确认 HIGH=LH、LOW=LL）；
2. 过去 `retest_bars` 根内（含当根）出现 `high >= EMA200 - 0.25 × ATR`；
3. 当根 `is_breakout = True` 且 `trend < 0`；
4. 当根 `close < alpha_value` 且 `close < EMA200`；
5. 止损 = `max(回抽窗口最高 high, 最近已确认 HIGH) + 0.5 × ATR`，并满足
   `entry + 0.5 × ATR <= stop <= entry + 6.0 × ATR`；
6. 止盈 = 最近 12 个已确认 HIGH/LOW 中，低于入场价且距离 `>= 1.5R` 的最近 LOW；
   找不到则跳过。

**做多**：镜像（`bias=+1`、`UPTREND`、`low <= EMA200 + 0.25×ATR`、`bull_flip`、
`close > alpha_value`、`close > EMA200`；止损取 `min(回抽窗口最低 low, 最近确认 LOW) - 0.5×ATR`；
止盈取满足 `>=1.5R` 的最近 HIGH）。

### 2.3 逆势转折（`daily_bias_countertrend_retest`）

| 参数 | 值 |
| --- | --- |
| `retest_bars` | 288（24 小时） |
| `retest_tolerance_atr` | 0.25 |
| `invalidation_buffer_atr` | 1.0 |
| `stop_buffer_atr` | 0.5 |
| `min_risk_atr` | 0.5 |
| `max_risk_atr` | 6.0 |
| `min_rr` | 1.5 |
| `key_level_lookback` | 12 |

**做空**：

1. `bias = -1`；
2. 此前结构为 `UPTREND`：上一个确认 HIGH 标签 `HH`、最近确认 LOW 标签 `HL`；
3. 新的 HIGH 折点确认标签为 `LH`，确认根记为 `c`；
4. 在 `(c, c + retest_bars]` 内出现 `high >= LH - 0.25 × ATR` 的回抽；
5. 回抽后出现 `is_breakout = True` 且 `trend < 0`，且 `close < alpha_value`、`close < LH`；
6. 若回抽前任一收盘 `> LH + 1.0 × ATR`，该 setup 作废；
7. 止损 = `max(LH + 0.5 × ATR, entry + 0.5 × ATR)`，上限 `entry + 6.0 × ATR`；
8. 止盈 = 最近 12 个已确认折点中，低于入场价且距离 `>= 1.5R` 的最近 LOW；
   找不到则跳过。

**做多**：镜像（此前 `DOWNTREND`：上一个确认 LOW 标签 `LL`、最近确认 HIGH 标签 `LH`；
新的 LOW 标签 `HL`；回抽 `low <= HL + 0.25×ATR`；`bull_flip`、`close > alpha_value`、
`close > HL`；止损取 `min(HL - 0.5×ATR, entry - 0.5×ATR)`；收盘 `< HL - 1.0×ATR` 时
setup 作废；止盈取满足 `>=1.5R` 的最近 HIGH）。

> `LH`/`HL` 只提供结构上下文与关键位，入场触发必须是 AlphaTrend 翻转 + 收盘越过
> `alpha_value`，不得把折点确认根本身当信号。

## 三、独立验证集

1. **市场**：Binance USDT 永续（`Market.USDM`）。
2. **品种**：BTC / SOL / BNB / XRP / DOGE / ADA / LINK / LTC，共 8 个。
   **ETHUSDT 已用于实现冒烟，排除在独立验证之外**；不得用 ETH 替代缺失品种。
3. **周期**：5m；日线偏向使用同品种 1d。
4. **窗口**：2024-11-01 00:00 UTC → 2026-11-30 23:59 UTC；数据缺失的品种记
   `INSUFFICIENT`，不得用其他品种替代。
5. **切分**：按时间 70/30，前 70% 为 train，后 30% 为 holdout；holdout 只允许
   在参数冻结后运行一次。
6. **成本**：14bp 往返；同时报告 `cost/R` 中位数。

### 2.4 设计校准与污染声明

第一版草稿使用 `max_risk_atr=3.0`、逆势窗口 48 根、失效缓冲 0.5 ATR。2026-12-04
在 ETHUSDT USDM 5m（2026-07-26 → 2026-12-03）做实现冒烟时，两条分支均为 0 笔：
顺势分支的 33/40 个候选全部被 3 ATR 风险上限过滤，逆势分支的回抽/失效时序也无法
产生触发。这说明规则不可执行，而不是发现了 edge。随后只做了三项让规则可执行的
校准：`max_risk_atr` 3.0 → 6.0、逆势 `retest_bars` 48 → 288、新增
`invalidation_buffer_atr=1.0`。ETHUSDT 因此被排除出独立验证；本文件冻结后，
不得再根据任何验证品种的结果改动参数。冒烟结果不计入样本、不写入证据、不作为
调参依据。

## 四、判据（事先写死）

每条分支分别判定，全部满足才算通过：

1. 已平仓交易数 `n >= 200`；
2. block bootstrap（5m 数据按 30 天块重采样）95% CI 下界 `> 0`；
3. 8 个品种中至少 5 个净均值为正；
4. train 与 holdout 净均值同号；
5. `cost/R` 中位数 `< 0.15`。

任一不满足 → 该分支否决，写研究日志，6 个月内不得在同一 5m 窗口重开；
不得用换周期、换品种、加过滤器或调参数来挽救。

## 五、否证与提前终止

- 前 100 笔净均值 `< -0.10R` → 提前否决；
- 目标命中率 `< 10%` → 记 `REJECTED` 并停止；
- 连续 3 个月净均值为负 → 记 `REJECTED`；
- 数据缺口 `> 5%` → 该品种 `INSUFFICIENT`，不参与广度判定；
- `n < 200` 时只报描述，不判定，不得用扩大窗口以外的方式凑样本。

## 六、禁止事项（改了即违规，需新版本号）

1. 看到 holdout 结果后改 `retest_bars`、容忍度、止损倍数、`min_rr` 或目标规则；
2. 把 5m 失败后改跑 15m/1h/4h 并宣称同一假设；
3. 追加任何过滤条件（EMA 斜率、波动率、成交量、时段、资金费……）；
4. 把两条分支合并统计后宣称整体有效；
5. 用 `pivot.index` 代替 `confirm_index` 提前入场；
6. 把日线偏向改成“前日收盘 vs 前收”或加入最小实体阈值后复用本指纹。

## 七、记录方式

```bash
# 单品种冒烟（不写台账；需先补齐该品种 5m 与 1d 缓存）
uv run python - <<'PY'
from datetime import UTC, datetime
from chart_pattern_recognition.instruments import Instrument, Market
from chart_pattern_recognition.strategy.data import load_corpus
from chart_pattern_recognition.strategy.service import BacktestQuery, run_query

start = datetime(2025, 1, 1, tzinfo=UTC)
end = datetime(2025, 12, 31, tzinfo=UTC)
instrument = Instrument(Market.USDM, "BTCUSDT")
frame = load_corpus(instrument, "5m", start=start, end=end)
htf = load_corpus(instrument, "1d", start=start, end=end)
run = run_query(
    BacktestQuery(
        strategy_id="daily_bias_trend_pullback",
        instrument=instrument,
        interval="5m",
        segment="full",
    ),
    frame=frame,
    htf_frame=htf,
)
print(run.stats.n, run.stats.mean_net, run.stats.mean_r)
PY
```

正式验证通过 `POST /api/backtest` 或 `strategy/service.py`，按品种 × 分支分别
`segment=train`，冻结后对每个分支各跑一次 `segment=holdout` 并写台账。

## 八、当前状态

- **2026-12-04**：规则与参数冻结（指纹 `876ff3ea179e9195`）；两个策略已实现、
  注册并通过单元/集成/类型/Lint 验证。
- **实现冒烟（不计入验证）**：ETHUSDT USDM 5m、2026-07-26 → 2026-12-03，
  `daily_bias_trend_pullback` n=29、净均值 −0.00186（−0.411R）；
  `daily_bias_countertrend_retest` n=10、净均值 −0.00047（−0.159R）。
  只用于确认策略可运行；ETHUSDT 已排除出独立验证，结果不得作为证据或调参依据。
- 待办：补齐 BTC/SOL/BNB/XRP/DOGE/ADA/LINK/LTC 的 5m + 1d 缓存 → train 回测
  → 冻结结果 → holdout 一次 → 按第四节判据判定。
