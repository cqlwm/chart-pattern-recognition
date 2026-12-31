/** 日内日线 OHLC 价位：UTC 自然日拆分、涨跌方向与配色的纯逻辑。 */

import { INTERVALS, intervalSeconds, type Interval } from "./timeframes.ts";
import type { DailyOhlcBar } from "./types.ts";

export const SECONDS_PER_DAY = 86_400;
export const DAILY_OHLC_UP_COLOR = "#26a69a";
export const DAILY_OHLC_DOWN_COLOR = "#ef5350";
export const DAILY_OHLC_FLAT_COLOR = "#8b949e";
export const DAILY_OHLC_HIGH_LOW_COLOR = "#8b949e";

export type DailyDirection = "up" | "down" | "flat";

export interface DailyOhlcLevel {
  /** UTC 自然日 00:00（秒）。 */
  dayStart: number;
  /** 下一 UTC 自然日 00:00（秒）。 */
  dayEnd: number;
  open: number;
  high: number;
  low: number;
  close: number;
  direction: DailyDirection;
}

export interface DailyOhlcSegment {
  kind: "high" | "low" | "open" | "close";
  price: number;
  color: string;
}

/** 仅日内周期（周期秒数小于 1 天）启用日线价位叠加。 */
export function isIntradayInterval(interval: string): boolean {
  return (
    INTERVALS.includes(interval as Interval) &&
    intervalSeconds(interval) < SECONDS_PER_DAY
  );
}

/** 日线涨跌方向：收 > 开为涨、收 < 开为跌、相等为平盘。 */
export function dailyDirection(open: number, close: number): DailyDirection {
  if (close > open) {
    return "up";
  }
  if (close < open) {
    return "down";
  }
  return "flat";
}

/**
 * 把日线 OHLC 拆成按 UTC 自然日排序的价位描述。
 * 非日内周期直接返回空数组（1d 及以上不绘制）。
 */
export function buildDailyOhlcLevels(
  bars: readonly DailyOhlcBar[],
  interval: string,
): DailyOhlcLevel[] {
  if (!isIntradayInterval(interval)) {
    return [];
  }
  return bars
    .map((bar) => {
      const dayStart =
        Math.floor(bar.time / SECONDS_PER_DAY) * SECONDS_PER_DAY;
      return {
        dayStart,
        dayEnd: dayStart + SECONDS_PER_DAY,
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
        direction: dailyDirection(bar.open, bar.close),
      };
    })
    .sort((left, right) => left.dayStart - right.dayStart);
}

/** 一个自然日要画的四条水平价位：最高/最低统一灰色，开/收按日线涨跌着色。 */
export function dailyOhlcSegments(level: DailyOhlcLevel): DailyOhlcSegment[] {
  const openCloseColor =
    level.direction === "up"
      ? DAILY_OHLC_UP_COLOR
      : level.direction === "down"
        ? DAILY_OHLC_DOWN_COLOR
        : DAILY_OHLC_FLAT_COLOR;
  return [
    { kind: "high", price: level.high, color: DAILY_OHLC_HIGH_LOW_COLOR },
    { kind: "low", price: level.low, color: DAILY_OHLC_HIGH_LOW_COLOR },
    { kind: "open", price: level.open, color: openCloseColor },
    { kind: "close", price: level.close, color: openCloseColor },
  ];
}
