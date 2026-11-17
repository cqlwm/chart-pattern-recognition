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
