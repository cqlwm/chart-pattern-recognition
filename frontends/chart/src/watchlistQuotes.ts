/** 自选批量行情的纯展示逻辑：按市场分组、把 ticker 映射到仪表 key。 */

import type { TickerQuote } from "./api.ts";
import {
  instrumentKey,
  isSupportedMarket,
  type Instrument,
} from "./instrument.ts";

export interface WatchQuote {
  price: number;
  change: number;
}

export interface WatchGroup {
  market: "spot" | "usdm";
  instruments: Instrument[];
}

/** 按市场分组，保持首次出现顺序；币本位不进入自选行情。 */
export function groupWatchlist(items: readonly Instrument[]): WatchGroup[] {
  const groups: WatchGroup[] = [];
  for (const instrument of items) {
    const market = instrument.market;
    if (!isSupportedMarket(market)) {
      continue;
    }
    let group = groups.find((item) => item.market === market);
    if (group === undefined) {
      group = { market, instruments: [] };
      groups.push(group);
    }
    group.instruments.push(instrument);
  }
  return groups;
}

/** 按 instrumentKey 映射 ticker；Map 中缺失表示该品种没有行情。 */
export function quotesByKey(
  instruments: readonly Instrument[],
  tickers: readonly TickerQuote[],
): Map<string, WatchQuote> {
  const bySymbol = new Map(tickers.map((ticker) => [ticker.symbol, ticker]));
  const result = new Map<string, WatchQuote>();
  for (const instrument of instruments) {
    const ticker = bySymbol.get(instrument.symbol);
    if (ticker !== undefined) {
      result.set(instrumentKey(instrument), {
        price: ticker.price,
        change: ticker.change,
      });
    }
  }
  return result;
}
