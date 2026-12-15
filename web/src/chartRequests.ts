/** 图表与趋势 K 线请求的纯构造与身份校验。 */

import type { ChartQuery, TrendBarsQuery } from "./api";
import type { Instrument } from "./instrument";
import type { Market, TrendBarsResponse } from "./types";

export interface ChartIdentity {
  market: Market;
  symbol: string;
  interval: string;
}

export interface TrendParams {
  period: number;
  multiple: number;
}

export function buildChartQuery(
  instrument: Instrument,
  interval: string,
  limit: number,
  patternMinScore: number,
  start?: number,
): ChartQuery {
  const query: ChartQuery = {
    market: instrument.market,
    symbol: instrument.symbol,
    interval,
    limit,
    patternMinScore,
  };
  if (start !== undefined) {
    query.start = start;
  }
  return query;
}

export function buildTrendQuery(
  instrument: Instrument,
  interval: string,
  limit: number,
  params: TrendParams,
): TrendBarsQuery {
  return {
    market: instrument.market,
    symbol: instrument.symbol,
    interval,
    limit,
    atrPeriod: params.period,
    atrMultiple: params.multiple,
  };
}

export function isChartIdentityEqual(
  expected: ChartIdentity,
  actual: ChartIdentity,
): boolean {
  return (
    expected.market === actual.market &&
    expected.symbol === actual.symbol &&
    expected.interval === actual.interval
  );
}

export function chartIdentityMessage(
  expected: ChartIdentity,
  actual: ChartIdentity,
): string {
  return (
    `行情身份不一致：请求 ${expected.market}:${expected.symbol} ${expected.interval}，` +
    `返回 ${actual.market}:${actual.symbol} ${actual.interval}`
  );
}

export function assertChartIdentity(
  expected: ChartIdentity,
  actual: ChartIdentity,
): void {
  if (!isChartIdentityEqual(expected, actual)) {
    throw new Error(chartIdentityMessage(expected, actual));
  }
}

export function assertTrendInstrument(
  expected: { market: Market; symbol: string },
  actual: { market: Market; symbol: string },
): void {
  if (expected.market !== actual.market || expected.symbol !== actual.symbol) {
    throw new Error(
      `行情身份不一致：请求 ${expected.market}:${expected.symbol}，` +
        `返回 ${actual.market}:${actual.symbol}`,
    );
  }
}

export function trendScopeMatches(
  data: TrendBarsResponse | null,
  instrument: Instrument,
  interval: string,
  params: TrendParams,
): data is TrendBarsResponse {
  return (
    data !== null &&
    data.market === instrument.market &&
    data.symbol === instrument.symbol &&
    data.interval === interval &&
    data.atr_period === params.period &&
    Math.abs(data.atr_multiple - params.multiple) < 1e-9
  );
}
