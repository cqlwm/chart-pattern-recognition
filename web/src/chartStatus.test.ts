/** 图表状态文案：每面板/趋势图各自计算根数、折点、形态与缓存提示。 */

import {
  timeChartStatus,
  trendChartStatus,
} from "./chartStatus.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`chartStatus: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

const time = timeChartStatus({
  bars: [{}, {}, {}],
  pivots: [{}, {}],
  patterns: [{}],
  stale: false,
} as never);
assertEqual(time.text, "3 根 · 2 折点 · 1 形态", "时间图汇总根数/折点/形态");
assertEqual(time.tone, "ok", "正常数据为普通态");

const staleTime = timeChartStatus({
  bars: [{}],
  pivots: [],
  patterns: [],
  stale: true,
} as never);
assertEqual(staleTime.text, "缓存数据", "时间图缓存数据覆盖计数");
assertEqual(staleTime.tone, "error", "缓存数据为错误态");

const emptyTime = timeChartStatus({
  bars: [],
  pivots: [],
  patterns: [],
  stale: false,
} as never);
assertEqual(emptyTime.text, "0 根 · 0 折点 · 0 形态", "空数据仍输出计数");

const trend = trendChartStatus({
  warmup_bars: 5,
  bars: [{ is_complete: true }, { is_complete: false }],
  stale: false,
} as never);
assertEqual(trend.text, "2 段 · 1 完成", "趋势图汇总段数与完成数");
assertEqual(trend.tone, "ok", "趋势正常数据为普通态");

const warmup = trendChartStatus({
  warmup_bars: 5,
  bars: [],
  stale: false,
} as never);
assertEqual(warmup.text, "预热中 · 前 5 根", "无段时显示预热进度");

const staleTrend = trendChartStatus({
  warmup_bars: 0,
  bars: [],
  stale: true,
} as never);
assertEqual(staleTrend.text, "缓存数据", "趋势缓存数据覆盖计数");
assertEqual(staleTrend.tone, "error", "趋势缓存数据为错误态");