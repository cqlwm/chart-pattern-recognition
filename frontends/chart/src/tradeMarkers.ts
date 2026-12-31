/** 交易台订单圆标：多/空/平/持 的颜色、方向与同 bar 堆叠。 */

import type { BacktestOpenPosition, BacktestTrade } from "./types.ts";

export type TradeBadgeGlyph = "B" | "S" | "C" | "H";
export type TradeBadgePlace = "above" | "below";

export interface TradeBadge {
  time: number;
  glyph: TradeBadgeGlyph;
  color: string;
  /** 相对 K 线 high/low 的绘制方向。 */
  place: TradeBadgePlace;
  /** 同 bar 同侧的堆叠序号，0 表示最靠近 K 线。 */
  stack: number;
}

export const LONG_COLOR = "#26a69a";
export const SHORT_COLOR = "#ef5350";
export const HOLDING_COLOR = "#f5a524";

export interface TradeBadgeSource {
  trades: readonly BacktestTrade[];
  openPositions: readonly BacktestOpenPosition[];
}

/**
 * 把交易 overlay 转成圆标规格。
 *
 * - 多单入场 B 在 K 线下方，空单入场 S 在上方；
 * - 平仓 C 与入场同色，画在相反一侧；
 * - 未平仓持仓 H（holding）用琥珀色，多单在上、空单在下；
 * - 只保留当前周期存在的 bar；同 bar 同侧按输入顺序堆叠。
 */
export function buildTradeBadges(
  source: TradeBadgeSource,
  barTimes: ReadonlySet<number>,
): TradeBadge[] {
  const badges: TradeBadge[] = [];
  const stacks = new Map<string, number>();

  const push = (
    time: number,
    glyph: TradeBadgeGlyph,
    color: string,
    place: TradeBadgePlace,
  ): void => {
    if (!barTimes.has(time)) {
      return;
    }
    const key = `${time}:${place}`;
    const stack = stacks.get(key) ?? 0;
    stacks.set(key, stack + 1);
    badges.push({ time, glyph, color, place, stack });
  };

  for (const trade of source.trades) {
    if (trade.exit_kind === "open") {
      continue;
    }
    const long = trade.direction >= 0;
    push(
      trade.entry_time,
      long ? "B" : "S",
      long ? LONG_COLOR : SHORT_COLOR,
      long ? "below" : "above",
    );
    push(
      trade.exit_time,
      "C",
      long ? LONG_COLOR : SHORT_COLOR,
      long ? "above" : "below",
    );
  }

  for (const position of source.openPositions) {
    const long = position.direction >= 0;
    push(
      position.entry_time,
      long ? "B" : "S",
      long ? LONG_COLOR : SHORT_COLOR,
      long ? "below" : "above",
    );
    push(
      position.last_time,
      "H",
      HOLDING_COLOR,
      long ? "above" : "below",
    );
  }

  return badges;
}
