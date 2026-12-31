/**
 * 复盘周期策略：自动周期按持仓时长分级，显式周期从所选周期向更粗回退。
 *
 * 回归背景：复盘面板曾硬编码 5m/15m/1h/4h，选择其他周期时 `indexOf` 返回 -1，
 * 回退阶梯会从 5m 重新开始，等于忽略用户选择。
 */

import {
  autoReviewInterval,
  reviewIntervalCandidates,
} from "./reviewIntervals.ts";
import { INTERVALS } from "./timeframes.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`reviewInterval: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

function assertSequence(
  actual: readonly string[],
  expected: readonly string[],
  message: string,
): void {
  assert(
    actual.join(",") === expected.join(","),
    `${message}；期望 ${expected.join(",")}，实际 ${actual.join(",")}`,
  );
}

for (const interval of INTERVALS) {
  const candidates = reviewIntervalCandidates(interval);
  assert(
    candidates[0] === interval,
    `显式选择 ${interval} 时应从该周期开始回退`,
  );
  assert(
    candidates.length === INTERVALS.length - INTERVALS.indexOf(interval),
    `${interval} 之后应覆盖全部更粗周期`,
  );
}

assertSequence(
  reviewIntervalCandidates("3m"),
  [
    "3m",
    "5m",
    "15m",
    "30m",
    "1h",
    "2h",
    "4h",
    "6h",
    "8h",
    "12h",
    "1d",
    "3d",
    "1w",
    "1M",
  ],
  "3m 的回退阶梯应沿用 Binance 周期顺序",
);
assertSequence(
  reviewIntervalCandidates("1M"),
  ["1M"],
  "月线没有更粗的回退周期",
);

assertEqual(autoReviewInterval(0), "5m", "刚开仓的短持仓应使用 5m");
assertEqual(autoReviewInterval(1.99), "5m", "2 小时以内应使用 5m");
assertEqual(autoReviewInterval(2), "15m", "恰好 2 小时应切到 15m");
assertEqual(autoReviewInterval(11.9), "15m", "12 小时以内应使用 15m");
assertEqual(autoReviewInterval(12), "1h", "恰好 12 小时应切到 1h");
assertEqual(autoReviewInterval(71.9), "1h", "72 小时以内应使用 1h");
assertEqual(autoReviewInterval(72), "4h", "恰好 72 小时应切到 4h");
assertEqual(autoReviewInterval(240), "4h", "超长持仓应使用 4h");

console.log("reviewInterval: 38 checks passed");
