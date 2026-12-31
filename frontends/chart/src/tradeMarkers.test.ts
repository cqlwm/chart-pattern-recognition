/**
 * 交易台圆标：多/空/平/持 的颜色、方向与同 bar 堆叠。
 *
 * 回归背景：交易台标记曾与回测策略共用「箭头 + 外侧文字」，无法区分
 * 做多/做空与开平仓；现在统一转成圆内字样规格，由 canvas 图层绘制。
 */

import {
  HOLDING_COLOR,
  LONG_COLOR,
  SHORT_COLOR,
  buildTradeBadges,
  type TradeBadge,
} from "./tradeMarkers.ts";
import type { BacktestOpenPosition, BacktestTrade } from "./types.ts";

const BAR_TIMES = new Set([100, 200, 300, 400, 500]);

function trade(overrides: Partial<BacktestTrade> = {}): BacktestTrade {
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
    entry_time: 200,
    last_time: 400,
    direction: 1,
    entry: 110,
    last: 120,
    bars: 2,
    mfe: 0.1,
    mae: -0.02,
    net: 0.09,
    pnl_u: 9_000,
    ...overrides,
  };
}

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`tradeMarkers: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  if (actual !== expected) {
    throw new Error(
      `tradeMarkers: ${message}: 期望 ${String(expected)}，实际 ${String(actual)}`,
    );
  }
}

function find(
  badges: readonly TradeBadge[],
  time: number,
  glyph: TradeBadge["glyph"],
): TradeBadge | undefined {
  return badges.find((badge) => badge.time === time && badge.glyph === glyph);
}

// 1. 多头：B 在下、C 在上，同色
{
  const badges = buildTradeBadges(
    { trades: [trade()], openPositions: [] },
    BAR_TIMES,
  );
  assertEqual(badges.length, 2, "多头已平仓应有两枚圆标");
  const entry = find(badges, 100, "B");
  const exit = find(badges, 300, "C");
  if (entry === undefined || exit === undefined) {
    throw new Error("tradeMarkers: 缺少多头入场或平仓圆标");
  }
  assertEqual(entry.place, "below", "多头入场在 K 线下方");
  assertEqual(entry.color, LONG_COLOR, "多头入场绿色");
  assertEqual(exit.place, "above", "多头平仓在 K 线上方");
  assertEqual(exit.color, LONG_COLOR, "多头平仓与入场同色");
  assertEqual(entry.stack, 0, "单枚圆标不堆叠");
}

// 2. 空头镜像：S 在上、C 在下，红色
{
  const badges = buildTradeBadges(
    { trades: [trade({ direction: -1 })], openPositions: [] },
    BAR_TIMES,
  );
  const entry = find(badges, 100, "S");
  const exit = find(badges, 300, "C");
  if (entry === undefined || exit === undefined) {
    throw new Error("tradeMarkers: 缺少空头入场或平仓圆标");
  }
  assertEqual(entry.place, "above", "空头入场在 K 线上方");
  assertEqual(entry.color, SHORT_COLOR, "空头入场红色");
  assertEqual(exit.place, "below", "空头平仓在 K 线下方");
  assertEqual(exit.color, SHORT_COLOR, "空头平仓与入场同色");
}

// 3. 未平仓：入场 B + 最后一根 H（holding）
{
  const badges = buildTradeBadges(
    { trades: [], openPositions: [openPosition()] },
    BAR_TIMES,
  );
  const entry = find(badges, 200, "B");
  const holding = find(badges, 400, "H");
  if (entry === undefined || holding === undefined) {
    throw new Error("tradeMarkers: 缺少未平仓入场或持仓圆标");
  }
  assertEqual(entry.color, LONG_COLOR, "未平仓入场沿用多头颜色");
  assertEqual(holding.color, HOLDING_COLOR, "持仓标记为琥珀色");
  assertEqual(holding.place, "above", "多头持仓标记在上方");
}

// 4. exit_kind=open 的成交只是估值，不画平仓圆标
{
  const badges = buildTradeBadges(
    {
      trades: [trade({ exit_kind: "open" })],
      openPositions: [openPosition()],
    },
    BAR_TIMES,
  );
  assertEqual(find(badges, 300, "C"), undefined, "不得伪造成平仓圆标");
}

// 5. 时间不在当前周期 K 线上时跳过
{
  const badges = buildTradeBadges(
    { trades: [trade({ entry_time: 50 })], openPositions: [] },
    BAR_TIMES,
  );
  assertEqual(find(badges, 50, "B"), undefined, "窗口外入场不绘制");
  assert(find(badges, 300, "C") !== undefined, "窗口内平仓仍绘制");
}

// 6. 同 bar 同侧按输入顺序堆叠
{
  const badges = buildTradeBadges(
    {
      trades: [trade(), trade({ exit_time: 400 })],
      openPositions: [],
    },
    BAR_TIMES,
  );
  const entries = badges.filter(
    (badge) => badge.time === 100 && badge.glyph === "B",
  );
  assertEqual(entries.length, 2, "同一根 K 线应有两枚多头入场圆标");
  assertEqual(entries[0]?.stack, 0, "第一枚堆叠序号为 0");
  assertEqual(entries[1]?.stack, 1, "第二枚堆叠序号为 1");
}

console.log("tradeMarkers: 19 checks passed");
