/** 复盘周期策略：每笔交易默认自动周期，显式切换统一由图表驱动。 */

import { INTERVALS } from "./timeframes.ts";
import type { Interval } from "./timeframes.ts";

/** 自动周期的固定阶梯：持仓越久，默认周期越粗。 */
export function autoReviewInterval(holdHours: number): Interval {
  if (holdHours < 2) {
    return "5m";
  }
  if (holdHours < 12) {
    return "15m";
  }
  if (holdHours < 72) {
    return "1h";
  }
  return "4h";
}

/** 从该周期起，按 `INTERVALS` 顺序向更粗周期回退。 */
export function reviewIntervalCandidates(base: Interval): Interval[] {
  return INTERVALS.slice(INTERVALS.indexOf(base));
}
