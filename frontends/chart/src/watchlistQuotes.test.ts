/** watchlistQuotes 的零依赖断言脚本。 */

import type { TickerQuote } from "./api.ts";
import type { Instrument } from "./instrument.ts";
import { groupWatchlist, quotesByKey } from "./watchlistQuotes.ts";

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

const spotEth: Instrument = { market: "spot", symbol: "ETHUSDT" };
const spotBtc: Instrument = { market: "spot", symbol: "BTCUSDT" };
const usdmBtc: Instrument = { market: "usdm", symbol: "BTCUSDT" };
const coinmBtc: Instrument = { market: "coinm", symbol: "BTCUSD_PERP" };

{
  const groups = groupWatchlist([spotEth, usdmBtc, spotBtc, coinmBtc]);

  assertEqual(groups.length, 2, "只保留现货与 U 本位");
  assertEqual(groups[0]?.market, "spot", "首次出现的市场排前");
  assertEqual(groups[0]?.instruments.length, 2, "现货分组");
  assertEqual(groups[1]?.market, "usdm", "U 本位分组");
  assertEqual(groups[1]?.instruments.length, 1, "U 本位分组");
}

{
  const tickers: TickerQuote[] = [
    { symbol: "ETHUSDT", price: 3000, change: -0.015 },
    { symbol: "BTCUSDT", price: 50000, change: 0.02 },
  ];
  const quotes = quotesByKey([spotEth, usdmBtc], tickers);

  assertEqual(
    quotes.get("binance:spot:ETHUSDT")?.price,
    3000,
    "现货价格映射",
  );
  assertEqual(
    quotes.get("binance:spot:ETHUSDT")?.change,
    -0.015,
    "涨跌幅保持小数",
  );
  assertEqual(
    quotes.get("binance:usdm:BTCUSDT")?.price,
    50000,
    "永续按市场 key 映射",
  );
}

{
  const quotes = quotesByKey(
    [spotEth],
    [{ symbol: "BTCUSDT", price: 50000, change: 0.02 }],
  );

  assertEqual(quotes.size, 0, "缺失品种不生成行情");
}

{
  const groups = groupWatchlist([]);

  assertEqual(groups.length, 0, "空列表不产生分组");
}

console.log("watchlistQuotes: checks passed");
