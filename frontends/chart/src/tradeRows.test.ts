/**
 * buildTradeRows 的零依赖断言脚本：交易清单必须把帧末未平仓持仓也列出来，
 * 同时不能和 MARK_OPEN 的估值成交重复。
 */

import { buildTradeRows, openPositionAsTrade } from "./tradeRows.ts";
import type { BacktestOpenPosition, BacktestTrade } from "./types.ts";

function closedTrade(overrides: Partial<BacktestTrade> = {}): BacktestTrade {
  return {
    number: 1,
    entry_time: 100,
    exit_time: 300,
    direction: 1,
    entry: 100,
    exit: 120,
    bars: 2,
    net: 0.2,
    pnl_u: 200,
    cumulative_net: 0.2,
    duration_seconds: 200,
    mfe: 0.25,
    mae: -0.05,
    mfe_pct: 0.24,
    mae_pct: -0.04,
    mfe_r: 2.5,
    mae_r: -0.5,
    r_net: 2.0,
    capture: 0.8,
    giveback_r: 0.5,
    bars_to_mfe: 2,
    bars_to_mae: 1,
    path_shape: "favorable_first",
    exit_kind: "target",
    ...overrides,
  };
}

function openPosition(
  overrides: Partial<BacktestOpenPosition> = {},
): BacktestOpenPosition {
  return {
    entry_time: 400,
    last_time: 600,
    direction: 1,
    entry: 110,
    last: 120,
    bars: 2,
    mfe: 0.1,
    mae: -0.02,
    net: 0.089,
    pnl_u: 89,
    ...overrides,
  };
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function assertCount(actual: number, expected: number, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${expected} 行，实际 ${actual}`);
  }
}

// 1. DROP 策略：已平仓成交之后补上一笔未平仓行
{
  const rows = buildTradeRows({
    trades: [closedTrade()],
    open_positions: [openPosition()],
  });
  assertCount(rows.length, 2, "DROP 合并未平仓");
  assertEqual(rows[1]?.number, 2, "未平仓行编号接在成交之后");
  assertEqual(rows[1]?.trade.exit_kind, "open", "未平仓行的 exit_kind");
  assertEqual(rows[1]?.trade.exit_time, 600, "未平仓用最后时间");
  assertEqual(rows[1]?.trade.exit, 120, "未平仓用最后价格");
  assertEqual(rows[1]?.trade.net, 0.089, "未平仓浮动净回报");
  assertEqual(rows[1]?.trade.pnl_u, 89, "未平仓浮动 U 盈亏");
}

// 2. MARK_OPEN：估值成交已在 trades 中，open_positions 不再重复追加
{
  const pseudo = closedTrade({
    entry_time: 400,
    exit_time: 600,
    direction: 1,
    entry: 110,
    exit: 120,
    bars: 2,
    net: 0.089,
    mfe: 0.1,
    mae: -0.02,
    exit_kind: "open",
  });
  const rows = buildTradeRows({
    trades: [closedTrade(), pseudo],
    open_positions: [openPosition()],
  });
  assertCount(rows.length, 2, "MARK_OPEN 不重复");
  assertEqual(rows[1]?.trade, pseudo, "保留 trades 中的估值成交对象");
}

// 3. 只有未平仓、没有已平仓成交时也要显示一行
{
  const rows = buildTradeRows({
    trades: [],
    open_positions: [openPosition()],
  });
  assertCount(rows.length, 1, "仅未平仓");
  assertEqual(rows[0]?.number, 1, "仅未平仓的行号");
}

// 4. 多笔未平仓按引擎顺序追加，编号连续
{
  const rows = buildTradeRows({
    trades: [closedTrade()],
    open_positions: [
      openPosition({ entry_time: 400, last_time: 600, direction: 1 }),
      openPosition({ entry_time: 500, last_time: 600, direction: -1, net: -0.01 }),
    ],
  });
  assertCount(rows.length, 3, "多笔未平仓");
  assertEqual(rows[1]?.number, 2, "第一笔未平仓行号");
  assertEqual(rows[2]?.number, 3, "第二笔未平仓行号");
  assertEqual(rows[2]?.trade.direction, -1, "第二笔未平仓方向");
}

// 5. 纯转换函数：last_time/last 映射到 exit_time/exit
{
  const trade = openPositionAsTrade(openPosition());
  assertEqual(trade.entry_time, 400, "转换入场时间");
  assertEqual(trade.exit_time, 600, "转换最后时间");
  assertEqual(trade.entry, 110, "转换入场价");
  assertEqual(trade.exit, 120, "转换最后价");
  assertEqual(trade.exit_kind, "open", "转换 exit_kind");
  assertEqual(trade.duration_seconds, 200, "转换持仓秒数");
  assertEqual(trade.pnl_u, 89, "转换浮动 U 盈亏");
}

// 6. 截断后沿用后端全量序号，未平仓行接在最后一条之后
{
  const rows = buildTradeRows({
    trades: [closedTrade({ number: 1999 })],
    open_positions: [openPosition()],
  });
  assertCount(rows.length, 2, "截断 + 未平仓行数");
  assertEqual(rows[0]?.number, 1999, "已平仓沿用全量序号");
  assertEqual(rows[1]?.number, 2000, "未平仓行序号接在最后一条之后");
  assertEqual(rows[1]?.trade.number, 2000, "伪成交同步编号");
}

console.log("tradeRows: 6 checks passed");
