/** 复盘队列排序：时间模式最近优先，编号仍为时间正序。 */

import { sortReviewTrades } from "./reviewSort.ts";
import type { ReviewTrade } from "./types.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`reviewSort: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

function trade(index: number, pnl: number, holdHours: number): ReviewTrade {
  return {
    id: `t${index}`,
    index,
    symbol: "BTCUSDT",
    side: "LONG",
    leverage: 5,
    opened: index * 1000,
    closed: index * 1000 + 1,
    entry_px: 100,
    exit_px: 101,
    qty: 1,
    notional: 100,
    pnl,
    price_pnl_pct: 1,
    roi_pct: 1,
    hold_hours: holdHours,
    open_month: "2026-12",
    concurrent_notional: 100,
    size_percentile: 0.5,
    fill_count: 0,
    fill_coverage: "NONE",
    annotation: {
      trade_id: `t${index}`,
      reviewed: false,
      skipped: false,
      process: null,
      note: "",
      updated: null,
      status: "PENDING",
    },
  };
}

const input = [trade(1, 10, 2), trade(2, -5, 8), trade(3, 30, 1)];

{
  const sorted = sortReviewTrades(input, "index");
  assertEqual(sorted[0]?.index, 3, "按时间应最近的一笔在最前");
  assertEqual(sorted[1]?.index, 2, "按时间应由新到旧排列");
  assertEqual(sorted[2]?.index, 1, "最旧的一笔应在末尾");
}

{
  const sorted = sortReviewTrades(input, "pnl_desc");
  assertEqual(sorted[0]?.index, 3, "盈亏降序：最高盈亏在前");
  assertEqual(sorted[1]?.index, 1, "盈亏降序：中间盈亏居中");
  assertEqual(sorted[2]?.index, 2, "盈亏降序：亏损在末尾");
}

{
  const sorted = sortReviewTrades(input, "hold_desc");
  assertEqual(sorted[0]?.index, 2, "持仓降序：最长持仓在前");
  assertEqual(sorted[2]?.index, 3, "持仓降序：最短持仓在末尾");
}

{
  assertEqual(
    input.map((item) => item.index).join(","),
    "1,2,3",
    "排序不得修改入参数组，避免调用方数据被意外重排",
  );
}

console.log("reviewSort: 9 checks passed");
