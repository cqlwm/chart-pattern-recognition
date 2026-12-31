/** 请求构造与身份校验：错误文案与边界值。 */

import {
  assertChartIdentity,
  assertTrendInstrument,
  buildChartQuery,
  buildTrendQuery,
  isChartIdentityEqual,
  trendScopeMatches,
} from "./chartRequests.ts";
import type { TrendBarsResponse } from "./types.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`chartRequests: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

const instrument = { market: "spot" as const, symbol: "BTCUSDT" };

{
  const query = buildChartQuery(instrument, "1h", 1000, 0.55);
  assertEqual(query.market, "spot", "market");
  assertEqual(query.symbol, "BTCUSDT", "symbol");
  assertEqual(query.interval, "1h", "interval");
  assertEqual(query.limit, 1000, "limit");
  assertEqual(query.patternMinScore, 0.55, "patternMinScore");
  assertEqual(query.start, undefined, "未给 start 时不应写入");
}

{
  const query = buildChartQuery(instrument, "4h", 500, 0.3, 1_700_000_000);
  assertEqual(query.start, 1_700_000_000, "start 应透传");
}

{
  const query = buildTrendQuery(instrument, "15m", 1000, {
    period: 8,
    multiple: 1.5,
  });
  assertEqual(query.market, "spot", "趋势 market");
  assertEqual(query.atrPeriod, 8, "趋势 period");
  assertEqual(query.atrMultiple, 1.5, "趋势 multiple");
  assertEqual(query.interval, "15m", "趋势 interval");
}

{
  const expected = { market: "spot" as const, symbol: "BTCUSDT", interval: "1h" };
  assert(
    isChartIdentityEqual(expected, { ...expected }),
    "完全相同的身份应匹配",
  );
  assert(
    !isChartIdentityEqual(expected, { ...expected, interval: "4h" }),
    "周期不同应不匹配",
  );
  assertChartIdentity(expected, { ...expected });
  let message = "";
  try {
    assertChartIdentity(expected, {
      market: "usdm",
      symbol: "ETHUSDT",
      interval: "4h",
    });
  } catch (error) {
    message = error instanceof Error ? error.message : String(error);
  }
  assertEqual(
    message,
    "行情身份不一致：请求 spot:BTCUSDT 1h，返回 usdm:ETHUSDT 4h",
    "图表身份错误文案",
  );
}

{
  assertTrendInstrument(
    { market: "spot", symbol: "BTCUSDT" },
    { market: "spot", symbol: "BTCUSDT" },
  );
  let message = "";
  try {
    assertTrendInstrument(
      { market: "spot", symbol: "BTCUSDT" },
      { market: "usdm", symbol: "ETHUSDT" },
    );
  } catch (error) {
    message = error instanceof Error ? error.message : String(error);
  }
  assertEqual(
    message,
    "行情身份不一致：请求 spot:BTCUSDT，返回 usdm:ETHUSDT",
    "趋势身份错误文案",
  );
}

function trendData(overrides: Partial<TrendBarsResponse>): TrendBarsResponse {
  return {
    symbol: "BTCUSDT",
    interval: "1h",
    market: "spot",
    atr_period: 8,
    atr_multiple: 1,
    generated_at: 0,
    warmup_bars: 0,
    bars: [],
    stale: false,
    last_bar_time: null,
    data_age_seconds: null,
    warning: null,
    ...overrides,
  };
}

{
  const params = { period: 8, multiple: 1 };
  assert(
    trendScopeMatches(trendData({}), instrument, "1h", params),
    "同标的同周期同参数应匹配",
  );
  assert(
    !trendScopeMatches(trendData({}), instrument, "4h", params),
    "周期不同应不匹配",
  );
  assert(
    !trendScopeMatches(trendData({}), instrument, "1h", {
      period: 10,
      multiple: 1,
    }),
    "period 不同应不匹配",
  );
  assert(
    trendScopeMatches(trendData({ atr_multiple: 1 + 1e-10 }), instrument, "1h", params),
    "atr_multiple 1e-9 内视为相同",
  );
  assert(
    !trendScopeMatches(trendData({ atr_multiple: 1.001 }), instrument, "1h", params),
    "atr_multiple 超出容差应不匹配",
  );
  assert(
    !trendScopeMatches(null, instrument, "1h", params),
    "null 数据应不匹配",
  );
}
