/** 序数轴映射与刻度格式化：确保合成日期不会泄漏到界面。 */

import {
  formatTrendTick,
  formatTrendTimeLabel,
  fromSyntheticTime,
  toSyntheticTime,
  TREND_SYNTHETIC_EPOCH,
  TREND_SYNTHETIC_STEP,
} from "./trendAxis.ts";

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

assertEqual(toSyntheticTime(0), TREND_SYNTHETIC_EPOCH, "第 0 段");
assertEqual(
  toSyntheticTime(3),
  TREND_SYNTHETIC_EPOCH + 3 * TREND_SYNTHETIC_STEP,
  "第 3 段等距",
);
assertEqual(fromSyntheticTime(toSyntheticTime(128)), 128, "序号往返");
assertEqual(fromSyntheticTime(TREND_SYNTHETIC_EPOCH - 1), null, "早于原点");
assertEqual(
  fromSyntheticTime(TREND_SYNTHETIC_EPOCH + 1),
  null,
  "未对齐的合成时间",
);
assertEqual(
  fromSyntheticTime({ year: 2026, month: 1, day: 1 }),
  null,
  "BusinessDay 不参与序数映射",
);
assertEqual(formatTrendTick(toSyntheticTime(12)), "#12", "刻度只显示段号");
assertEqual(formatTrendTick({ year: 2026, month: 1, day: 1 }), "", "非序数刻度为空");
assertEqual(
  formatTrendTimeLabel(toSyntheticTime(42)),
  "段 #42",
  "十字光标标签",
);
assert(
  !formatTrendTick(toSyntheticTime(7)).includes("2000"),
  "不得泄漏合成日期",
);

console.log("trendAxis: 10 checks passed");
