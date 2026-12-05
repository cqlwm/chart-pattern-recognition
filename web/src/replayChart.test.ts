/** 回放裁剪：游标之前保留、之后清空；时间定位按「不晚于 t 的最后一根」。 */

import { barIndexAtTime, sliceChartForReplay } from "./replayChart.ts";
import type { ChartResponse } from "./types";

function assertEqual(actual: unknown, expected: unknown, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`);
  }
}

const bars = [0, 1, 2, 3, 4].map((i) => ({
  time: 1000 + i * 60,
  open: 10,
  high: 11,
  low: 9,
  close: 10,
}));

const data = {
  symbol: "BTCUSDT",
  interval: "1h",
  market: "spot",
  bars,
  pivots: [{ time: 1300, price: 10, kind: "low", label: "HL", confirm_time: 1400 }],
  patterns: [{ name: "double_top", time: 1200, confirmed_at: 1300 }],
  smc: {
    version: "v1",
    as_of_time: 1240,
    structure: [{ time: 1200 }],
    dealing_range: { low: 1, high: 2 },
    liquidity: [{ price: 10 }],
  },
  trend_speed: { shape: "uptrend" },
  stale: false,
  last_bar_time: 1240,
  data_age_seconds: 0,
  warning: null,
} as unknown as ChartResponse;

// 1. 只保留游标及以前的 K 线
{
  const sliced = sliceChartForReplay(data, 2);
  assertEqual(sliced.bars.length, 3, "第 2 根及以前共 3 根");
  assertEqual(sliced.bars.at(-1)?.time, 1120, "末根时间");
  assertEqual(sliced.symbol, "BTCUSDT", "标的不变");
}

// 2. 带未来信息的结构一律清空，只留 K 线
{
  const sliced = sliceChartForReplay(data, 2);
  assertEqual(sliced.pivots.length, 0, "折点清空");
  assertEqual(sliced.patterns.length, 0, "形态清空");
  assertEqual(sliced.smc.structure.length, 0, "SMC 结构清空");
  assertEqual(sliced.smc.dealing_range, null, "成交区间清空");
  assertEqual(sliced.smc.as_of_time, 1120, "SMC 截止时间跟随游标");
  assertEqual(sliced.trend_speed, null, "趋势速度清空");
}

// 3. 越界夹紧
{
  assertEqual(sliceChartForReplay(data, 99).bars.length, 5, "超过末根按末根");
  assertEqual(sliceChartForReplay(data, -5).bars.length, 1, "负下标按首根");
}

// 4. 时间定位
{
  assertEqual(barIndexAtTime(bars, 1000), 0, "恰好首根");
  assertEqual(barIndexAtTime(bars, 1120), 2, "恰好命中");
  assertEqual(barIndexAtTime(bars, 1149), 2, "落在两根之间取前一根");
  assertEqual(barIndexAtTime(bars, 900), 0, "早于首根取 0");
  assertEqual(barIndexAtTime(bars, 5000), 4, "晚于末根取末根");
}

console.log("replayChart.test.ts: all assertions passed");
