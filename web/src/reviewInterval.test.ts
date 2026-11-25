/**
 * 复盘周期清单：与主图/交易台共用 Binance 全部周期。
 *
 * 回归背景：复盘面板曾硬编码 5m/15m/1h/4h，选择其他周期时 `indexOf` 返回 -1，
 * 回退阶梯会从 5m 重新开始，等于忽略用户选择。
 */

import {
  parseReviewInterval,
  reviewIntervalCandidates,
} from "./reviewIntervals.ts";
import { INTERVALS } from "./timeframes.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`reviewInterval: ${message}`);
  }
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
assertSequence(
  reviewIntervalCandidates("auto"),
  ["5m", "15m", "1h", "4h"],
  "自动模式保留原有的持仓时长阶梯",
);

assert(
  parseReviewInterval("1M") === "1M",
  "自动周期之外必须接受 Binance 全部周期",
);
assert(
  parseReviewInterval("auto") === "auto",
  "自动周期应原样保留",
);
assert(
  parseReviewInterval("2M") === "auto",
  "本地存储中的非法周期应回退到自动",
);
