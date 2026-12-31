/** 复盘队列排序：时间模式按最近优先展示，`index` 本身仍按时间正序编号。 */

import type { ReviewSort, ReviewTrade } from "./types.ts";

export function sortReviewTrades(
  trades: readonly ReviewTrade[],
  mode: ReviewSort,
): ReviewTrade[] {
  const sorted = [...trades];
  if (mode === "pnl_desc") {
    sorted.sort((left, right) => right.pnl - left.pnl);
  } else if (mode === "hold_desc") {
    sorted.sort((left, right) => right.hold_hours - left.hold_hours);
  } else {
    sorted.sort((left, right) => right.index - left.index);
  }
  return sorted;
}
