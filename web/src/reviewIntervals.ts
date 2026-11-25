/** 复盘周期：显式选择 Binance 全部周期，自动模式保留持仓时长阶梯。 */

import { INTERVALS } from "./timeframes.ts";
import type { Interval } from "./timeframes.ts";

export type ReviewIntervalChoice = "auto" | Interval;

/** 自动模式的固定阶梯：持仓越久，默认与回退周期越粗。 */
const AUTO_LADDER: readonly Interval[] = ["5m", "15m", "1h", "4h"];

/**
 * 复盘可用的回退阶梯。
 *
 * 显式选择时从该周期起，按 `INTERVALS` 顺序向更粗周期回退；自动模式仍用
 * 固定阶梯，避免把 1m 当作长持仓的兜底。
 */
export function reviewIntervalCandidates(
  base: ReviewIntervalChoice,
): Interval[] {
  if (base === "auto") {
    return [...AUTO_LADDER];
  }
  return INTERVALS.slice(INTERVALS.indexOf(base));
}

/** 解析本地存储/下拉框的值；非法值回退到自动。 */
export function parseReviewInterval(value: string): ReviewIntervalChoice {
  if (value === "auto") {
    return "auto";
  }
  return (INTERVALS as readonly string[]).includes(value)
    ? (value as Interval)
    : "auto";
}
