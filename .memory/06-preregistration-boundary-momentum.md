# 预注册：边界动量 v1

**冻结时间**：2026-11-02
**规则指纹**：`spec_hash = d1edbb64b06b2035`（由 `evaluation/boundary_momentum.py::spec_hash()` 生成，
任何参数改动都会改变指纹，旧指纹作废）
**对应日志**：`.memory/05-research-log.md` 第 2.7 节

---

## 一、假设

> 区间边界被触及时，价格倾向于**继续朝边界方向**运行（突破），而不是回到区间内部（回归）。

这是探索阶段的结论：S2（区间反转）在 15m/1h/4h 三档的超额均为负，反向后的超额为正且
跨周期一致。本预注册把反向规则固定下来，用**前向样本**检验它是否成立。

## 二、规则（不得再改）

| 项 | 取值 |
| --- | --- |
| 周期 | 1h |
| 品种 | BTC / ETH / SOL / BNB / XRP / DOGE / ADA / LINK（USDT 永续） |
| 触发 | 与 `analysis/setups.py` 的 S2 同一判定：结构为 range、区间宽度 ≥ `min_width_atr`、最近确认折点距边界 ≤ `boundary_tolerance_atr` |
| 方向 | S2 的**反向**：下沿确认低点 → 做空；上沿确认高点 → 做多 |
| 入场价 | 触发根收盘价 |
| 止损 | 入场价 ∓ 4×入场 ATR |
| 止盈 | 入场价 ± 8×入场 ATR（2R） |
| 时间屏障 | 200 根 1h（约 8.3 天），按屏障收盘价出场 |
| 同根双触 | 按止损成交（保守） |
| 成本 | 手续费 0.05% + 滑点 0.02%（双边），永续资金费按真实结算点累积 |
| 仓位 | 每笔固定风险 1R（不滚动复利） |

**样本起点**：只接受 `confirm_time ≥ 2026-11-02 00:00 UTC`（epoch 1793577600）的信号。
此前的全部信号属于探索段，不得以任何形式计入前向统计。

## 三、判据（事先写死）

前向样本达到 **n ≥ 200 笔已判定**后判定一次，三项同时满足才算通过：

1. **绝对期望**：块重采样（块长 = 中位持仓）95% CI 的下界 **> 0**；
2. **超额**：与"同品种、同方向、同期随机入场 + 同屏障"的对照相比，差值 CI 下界 **> 0**；
3. **稳健性**：8 个品种中 **≥ 5 个**为正，且季度均值中 **≥ 2/3** 为正。

判定结果只有三种：

- **通过**：三项全满足 → 允许进入 paper（仍不给资金，只做纸面执行）；
- **不确定**：n 已达标但至少一项不满足且不触发下面的否证条件 → 延长到 n ≥ 400 再判一次，**只判一次**；
- **否决**：见第四节。

## 四、否证与提前终止

出现以下任一情况，立即终止，不再延长样本：

| 条件 | 说明 |
| --- | --- |
| 前 100 笔已判定样本均值 < −0.10R | 方向假设被推翻 |
| 前 100 笔中目标命中率 < 10% | 8 ATR 目标在该波动环境下不可达 |
| 连续 3 个季度均值为负 | 衰减已确认 |
| 数据缺口 > 5%（缓存缺 K 线） | 样本不可信，先修数据 |

终止后只能在 `.memory/05-research-log.md` 追加"否决"记录，**不得**在同一段数据上改参数重试。

## 五、禁止事项（改了即违规，需新版本号）

1. 调整 4 ATR / 8 ATR / 200 根中的任何一个；
2. 更换周期或品种集合；
3. 追加任何过滤条件（趋势、波动率、触碰次数、成交量……）；
4. 在看到前向结果后改变出场方式（例如改成追踪止损）；
5. 把探索段（2026-11-02 之前）的样本混入统计。

## 六、记录方式

```bash
# 1) 更新行情缓存（缺 K 线时执行；已覆盖则跳过）
# 注意：规则表口径是 USDT 永续，必须注入 futures fetch_page；
# load_history 默认走现货，直接调用会违反品种口径（2026-11-03 修正此复现片段）。
uv run python - <<'PY'
from chart_pattern_recognition.evaluation.history import load_history
from chart_pattern_recognition.server.binance import Market, fetch_klines

def futures_page(symbol, interval, start_ms, end_ms, limit):
    return fetch_klines(symbol, interval, limit,
                        start_time=start_ms, end_time=end_ms,
                        market=Market.FUTURES)

for s in ("BTCUSDT","ETHUSDT","SOLUSDT","BNBUSDT","XRPUSDT","DOGEUSDT","ADAUSDT","LINKUSDT"):
    load_history(s, "1h", "2026-10-01", "2026-12-31", fetch_page=futures_page)
PY

# 2) 扫描并更新账本（幂等，可重复执行）
uv run python -m chart_pattern_recognition.evaluation.boundary_momentum
```

账本：`.data/trade-review/BOUNDARY_MOMENTUM_LEDGER.jsonl`（按 `symbol:confirm_time` 幂等）。
每次运行只追加新信号、只更新未判定记录的状态，不会重复计数。

## 七、当前状态

- 已判定前向样本：**0**
- 2026-11-03：前向管道启动。修正复现片段的数据口径（现货 → USDT 永续，
  仅数据准备修正，spec 指纹不变）；永续 1h 缓存覆盖 2026-10-01 起；
  账本第 1 笔：DOGEUSDT 做空（confirm 2026-11-03 13:00 UTC，入场 0.07509，
  止损 0.077209，目标 0.070851），status=open。
- 下一次判定：n ≥ 200 时执行 `summarize()`，结果写入 `.memory/05-research-log.md`；
  提前否决线见第四节（前 100 笔均值 < −0.10R / 目标命中率 < 10% 等）。
