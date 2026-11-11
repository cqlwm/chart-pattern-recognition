# 预注册：Zigzag 趋势线 v1

**冻结时间**：2026-11-10  
**规则指纹**：`spec_hash = 748a9a74ecf7c6db`（由
`evaluation/trendline_report.py::spec_hash()` 生成，任何参数或样本范围改动都会改变指纹，
旧指纹作废）  
**对应模块**：`analysis/trendline.py` + `evaluation/trendline_report.py`

---

## 一、假设

只用**已确认**的 AlphaTrend Zigzag 折点画两点趋势线，检验两个独立假设：

1. **TL_RETEST（顺势回踩）**  
   上升支撑线被回踩且收盘守住后，价格继续向上的概率高于随机入场；  
   下降压力线被回踩且收盘守住后，价格继续向下的概率高于随机入场。

2. **TL_BREAK（趋势线突破）**  
   上升支撑线被收盘有效跌破后，价格继续向下的概率高于随机入场；  
   下降压力线被收盘有效突破后，价格继续向上的概率高于随机入场。

两个假设分开统计，不合并、不互相救。

## 二、规则（不得再改）

| 项 | 取值 |
| --- | --- |
| 品种 | BTC / ETH / SOL / BNB / XRP / DOGE / ADA / LINK（USDT 永续） |
| 周期 | 1h、4h |
| 样本区间 | 2025-01-01 00:00 UTC ~ 2026-11-01 00:00 UTC |
| 折点来源 | `zigzag_indicator` 默认 AlphaTrend（period=8, atr_multiple=1.0） |
| 折点口径 | 只使用 `confirmed=True` 且 `confirm_index <= as_of` 的折点 |
| 趋势线 | 最近两个同类已确认折点；支撑 = LOW-LOW，压力 = HIGH-HIGH |
| 线方向 | 只保留顺势线：支撑斜率 > 0，压力斜率 < 0 |
| 锚点跨度 | 5 ~ 300 根 |
| 线上可知 | 第二锚点确认后 `valid_from = second.confirm_index`；最长有效 120 根 |
| 最新线 | 同角色只保留最新一条线；新同类折点确认后替换旧线 |
| 回踩触发 | 前一根收盘在线内侧；当前根触及线 ±0.25 ATR 且收盘回到内侧 |
| 突破触发 | 前一根收盘在线内侧；当前根收盘越过线 0.25 ATR |
| 事件优先级 | 突破优先于回踩；同一条线的同类事件只触发一次 |
| 入场价 | 事件根收盘价 |
| 止损 | 入场价 ∓ 1×入场 ATR |
| 目标 | 2R / 3R 分别统计 |
| 时间屏障 | 200 根，按屏障收盘价出场 |
| 同根双触 | 按止损成交（保守） |
| 成本 | 单边手续费 0.05% + 单边滑点 0.02%（往返 14bp） |
| 对照 | 同品种/周期/方向，每个事件 5 个随机入场；排除事件 ±20 根；固定 seed=20261110 |
| 切分 | 按事件时间 70% train / 30% holdout |

## 三、判据（事先写死）

每个假设 × 每个 R 倍数单独判定。已判定样本达到 **n ≥ 200** 后判定一次，以下条件同时满足才算通过：

1. **绝对期望**：净均值 R **> 0**；
2. **置信区间**：按 7 天时间块的 95% CI 下界 **> 0**；
3. **超额**：事件净均值 − 同品种/周期/方向随机入场净均值 **> 0**；
4. **时间稳健**：train 均值 > 0 且 holdout 均值 > 0；
5. **品种广度**：8 个品种中 **≥ 5 个**净均值为正。

判定结果只有三种：

- **PASS**：五项全满足 → 允许进入 paper（仍不给资金）；
- **INSUFFICIENT**：n < 200 或数据覆盖不足 → 只报样本不足，不下结论；
- **FAIL**：n 达标但至少一项不满足 → 停止，不进入策略化。

## 四、否证与提前终止

出现以下任一情况，立即终止该假设，不再延长样本：

| 条件 | 说明 |
| --- | --- |
| 已判定 n ≥ 100 且净均值 < −0.10R | 方向假设被推翻 |
| 已判定 n ≥ 100 且目标命中率 < 10% | 目标在该波动环境下不可达 |
| train 与 holdout 均值符号相反且均超过 ±0.10R | 不稳定，视为未验证 |
| 数据缺口导致覆盖品种 < 8 或周期缺失 | 样本不可信，先补数据 |

终止后只能在 `.memory/05-research-log.md` 追加“否决”记录，**不得**在同一段数据上改参数重试。

## 五、禁止事项（改了即违规，需新版本号）

1. 调整锚点跨度、120 根有效期、0.25 ATR 触碰/突破缓冲中的任何一个；
2. 更换品种、周期或样本区间；
3. 追加趋势过滤、波动率过滤、成交量过滤、触碰次数过滤等任何条件；
4. 在看到结果后改变止损/目标/时间屏障；
5. 把 2025-01-01 之前的样本混入统计；
6. 用同一段数据反复调参后仍复用 `trendline-v1` 指纹。

## 六、记录方式

```bash
# 1) 补齐 8 品种 1h/4h 缓存（幂等；已覆盖则只补缺口）
uv run python - <<'PY'
import pandas as pd
from chart_pattern_recognition.evaluation.history import load_history
from chart_pattern_recognition.instruments import Instrument, Market

symbols = ("BTCUSDT","ETHUSDT","SOLUSDT","BNBUSDT","XRPUSDT","DOGEUSDT","ADAUSDT","LINKUSDT")
start = pd.Timestamp("2025-01-01", tz="UTC")
end = pd.Timestamp("2026-11-01", tz="UTC")
for symbol in symbols:
    for interval in ("1h", "4h"):
        load_history(Instrument(Market.USDM, symbol), interval, start, end)
PY

# 2) 扫描并写诊断报告（幂等，可重复执行）
uv run python -m chart_pattern_recognition.evaluation.trendline_report
```

输出：`.data/trade-review/TRENDLINE.md` 与 `.data/trade-review/TRENDLINE.json`。
不写 `evidence/`、不追加台账、不改变 Tier。

## 七、当前状态

- 2026-11-10：规则冻结，指纹 `748a9a74ecf7c6db`。
- 2026-11-10：补齐 8 品种 1h/4h 缓存（每品种 16057 根 1h、4015 根 4h，
  2025-01-01 ~ 2026-11-01 UTC），完整样本首次判定。

| 假设 | 目标 | n | 均值 R | 95% CI | 事件−对照 | train / holdout | 品种正/总 | 判定 |
| --- | ---: | ---: | ---: | --- | ---: | --- | ---: | --- |
| `TL_RETEST` | 2R | 1227 | −0.156 | [−0.246, −0.065] | +0.015 | −0.136 / −0.203 | 1/8 | FAIL |
| `TL_RETEST` | 3R | 1227 | −0.182 | [−0.290, −0.068] | −0.048 | −0.137 / −0.287 | 1/8 | FAIL |
| `TL_BREAK` | 2R | 1154 | −0.077 | [−0.173, +0.023] | +0.077 | −0.021 / −0.208 | 3/8 | FAIL |
| `TL_BREAK` | 3R | 1154 | −0.016 | [−0.141, +0.120] | +0.122 | +0.071 / −0.219 | 4/8 | FAIL |

**结论**：两个假设均 FAIL。`TL_RETEST` 的置信区间整体在 0 以下，直接证伪；
`TL_BREAK` 相对随机入场有 +0.08 ~ +0.12R 的增量，但绝对期望仍 ≤0、holdout 为负、
品种广度不足，不能覆盖成本，不进入 paper/live。按预注册停止，不调参重试；
若要继续，必须换一个独立假设并重新预注册（例如趋势线 × 高周期趋势过滤），
不能修改 `trendline-v1` 的任何一个参数。
