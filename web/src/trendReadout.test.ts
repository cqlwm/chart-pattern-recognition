/** 趋势 K 线读数格式化：时间、段长、OHLCV 与状态。 */

import {
  formatDuration,
  formatTimestamp,
  formatTrendReadout,
  formatVolume,
} from "./trendReadout.ts";
import type { TrendBar } from "./types.ts";

function assert(condition: boolean, label: string): void {
  if (!condition) {
    throw new Error(label);
  }
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function bar(overrides: Partial<TrendBar> = {}): TrendBar {
  return {
    index: 128,
    start_time: Date.UTC(2026, 1, 3, 8, 0) / 1000,
    end_time: Date.UTC(2026, 1, 5, 12, 0) / 1000,
    bar_count: 37,
    duration_sec: 37 * 3600,
    open: 100,
    high: 110,
    low: 95,
    close: 105,
    volume: 12_300_000,
    direction: "up",
    is_complete: true,
    has_gap: false,
    start_bar_index: 4210,
    end_bar_index: 4246,
    ...overrides,
  };
}

assertEqual(formatDuration(0), "0s", "0 秒");
assertEqual(formatDuration(59), "59s", "不足 1 分钟");
assertEqual(formatDuration(60), "1m", "1 分钟");
assertEqual(formatDuration(3600), "1h", "1 小时");
assertEqual(formatDuration(37 * 3600), "1d 13h", "37 小时");
assertEqual(formatDuration(49 * 3600), "2d 1h", "跨两天");
assertEqual(formatVolume(999), "999", "千以下");
assertEqual(formatVolume(12_300_000), "12.30M", "百万");
assertEqual(formatVolume(2_000_000_000), "2.00B", "十亿");
assertEqual(
  formatTimestamp(Date.UTC(2026, 1, 3, 8, 0) / 1000),
  "2026-02-03 08:00 UTC",
  "UTC 时间",
);

const text = formatTrendReadout(bar(), 2);
assert(text.includes("#128"), "段号");
assert(text.includes("2026-02-03 08:00 UTC → 2026-02-05 12:00 UTC"), "起止时间");
assert(text.includes("37根 / 1d 13h"), "根数与时长");
assert(text.includes("O 100.00"), "开盘价");
assert(text.includes("H 110.00"), "最高价");
assert(text.includes("L 95.00"), "最低价");
assert(text.includes("C 105.00"), "收盘价");
assert(text.includes("涨跌幅 +5.00%"), "涨跌幅以开盘价为基准");
assert(text.includes("振幅 15.00%"), "振幅以开盘价为基准");
assert(text.includes("V 12.30M"), "成交量");
assert(text.includes("完成"), "完成状态");
assert(!text.includes("未完成"), "完成段不得显示未完成");

const live = formatTrendReadout(
  bar({ is_complete: false, has_gap: true }),
  4,
);
assert(live.includes("未完成 · 缺口"), "未完成段与缺口");
assert(live.includes("O 100.0000"), "精度跟随 K 线");

const noOpen = formatTrendReadout(bar({ open: 0 }), 2);
assert(!noOpen.includes("涨跌幅"), "开盘价无效时不计算涨跌幅");
assert(!noOpen.includes("振幅"), "开盘价无效时不计算振幅");

console.log("trendReadout: 26 checks passed");
