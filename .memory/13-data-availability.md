# Binance 衍生品数据可用性（BTCUSDT）

生成时间：2026-11-17 08:17:27 UTC

只读探测：每个端点取一小段样本，不写行情库、不做分页。`status=error` 表示端点不可用或参数不对；`auth_required` 表示需要 API key。

| 名称 | 类别 | 状态 | HTTP | 记录数 | 时间范围（UTC） | 字段 | 说明 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| funding_rate | funding | ok | 200 | 500 | 2026-06-04 00:00 → 2026-11-17 08:00 | fundingRate, fundingTime, markPrice, rateType, symbol | 全历史可翻页；实测单次 500 条 |
| open_interest_hist | positioning | ok | 200 | 500 | 2026-10-27 13:00 → 2026-11-17 08:00 | CMCCirculatingSupply, sumOpenInterest, sumOpenInterestValue, symbol, timestamp | 仅最近 30 天；500 条/次 |
| basis | basis | ok | 200 | 500 | 2026-10-27 12:00 → 2026-11-17 07:00 | annualizedBasisRate, basis, basisRate, contractType, futuresPrice, indexPrice, pair, timestamp | 仅最近 30 天 |
| premium_index_klines | basis | ok | 200 | 100 | 2026-11-13 05:00 → 2026-11-17 08:00 | open_time, open, high, low, close, volume, close_time, quote_volume, trades, taker_buy_base, taker_buy_quote, ignore | premium index K 线；全历史可翻页；用于重建 basis/premium |
| global_long_short | positioning | ok | 200 | 500 | 2026-10-27 13:00 → 2026-11-17 08:00 | longAccount, longShortRatio, shortAccount, symbol, timestamp | 仅最近 30 天 |
| taker_buy_sell | flow | ok | 200 | 500 | 2026-10-27 12:00 → 2026-11-17 07:00 | buySellRatio, buyVol, sellVol, timestamp | 仅最近 30 天 |
| agg_trades | flow | ok | 200 | 100 | 2026-11-17 08:17 → 2026-11-17 08:17 | T, a, f, l, m, nq, p, q | REST 最大回看 48 小时 |
| force_orders | liquidations | auth_required | — | 0 | — | — | USER_DATA：仅自己的强平单，不是全市场；错误：需要签名请求（data_probe 未实现签名） |

## 已知限制

- OI / basis / long-short / taker：仅最近 30 天，500 条/次；要多年历史必须自建每日快照或买数据。
- aggTrades：REST 最大回看 48 小时（2026-08-13 起）；历史逐笔需要自建采集或第三方数据。
- 市场级爆仓：只有 WebSocket `!forceOrder@arr`；`forceOrders` 是 USER_DATA，仅自己的强平单，`allForceOrders` 已停止维护。
- funding / klines / premiumIndexKlines：可翻页拉全历史；funding 实测单次 500 条（limit=1000）。
- 多年度 forced-flow 回测：funding + 价格 + premium/basis 可回补；OI / long-short / 爆仓 / aggTrades 只能前向采集或买历史数据。

## 行情语料已知缺陷（`load_corpus`）

### 1. `BTCUSDT` 4h 只返回 1 根（2026-12-04 发现）

| 项 | 事实 |
| --- | --- |
| 原始文件 | `.data/klines/usdm/BTCUSDT_4h.parquet`，5,002 根，2024-07-28 20:00 → 2026-11-14 20:00 |
| 空洞 1 | 2026-11-09 00:00 → 2026-11-14 04:00（124h ≈ 31 根缺失） |
| 空洞 2 | 2026-11-14 04:00 → 2026-11-14 20:00（16h，应为 4h） |
| `load_corpus` 返回 | **1 根**（2026-11-14 20:00），无异常、无告警 |
| 根因 | `strategy/data.py::load_corpus` 调 `continuous_start`，把起点后移到**最后一个空洞之后**；该空洞之后只剩 1 根 |

影响：任何跨 `BTCUSDT` 4h 的研究会被静默截断成 1 根，表现为"信号数 0"而非报错。
本轮 4h 门控诊断因此排除 BTC，只用 7 品种。

**发现方式**：跑 `alpha_trend_indicator` 4h 门控时 BTC 的 n=0，回溯才发现语料为空。

**未修复**。修法有两个方向，需先定语义：(a) 补数据（回填 31 根 + 4 根）；(b) 让
`load_corpus` 在裁剪后剩余比例过低时抛 `CorpusNotFoundError` 而不是静默返回 1 行。
倾向 (a) + (b) 都做，但这会改变现有调用方的行为，需单独评估。
