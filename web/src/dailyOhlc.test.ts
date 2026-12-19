/** 日内日线 OHLC：UTC 自然日拆分、涨跌方向与配色纯逻辑。 */

import {
  DAILY_OHLC_DOWN_COLOR,
  DAILY_OHLC_FLAT_COLOR,
  DAILY_OHLC_HIGH_LOW_COLOR,
  DAILY_OHLC_UP_COLOR,
  SECONDS_PER_DAY,
  buildDailyOhlcLevels,
  dailyDirection,
  dailyOhlcSegments,
  isIntradayInterval,
} from "./dailyOhlc.ts";
import type { DailyOhlcBar } from "./types.ts";

function assert(condition: boolean, label: string): void {
  if (!condition) {
    throw new Error(label);
  }
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function assertDeepEqual(actual: unknown, expected: unknown, label: string): void {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(
      `${label}: 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`,
    );
  }
}

const DAY_START = 1_699_920_000; // 2023-11-14 00:00 UTC

// 1. 仅日内周期启用
{
  for (const interval of [
    "1m",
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
  ]) {
    assert(isIntradayInterval(interval), `${interval} 属于日内周期`);
  }
  for (const interval of ["1d", "3d", "1w", "1M", "bogus", ""]) {
    assert(!isIntradayInterval(interval), `${interval} 不是日内周期`);
  }
}

// 2. 非日内周期不生成价位
{
  const bar: DailyOhlcBar = {
    time: DAY_START,
    open: 100,
    high: 110,
    low: 90,
    close: 105,
  };
  assertEqual(buildDailyOhlcLevels([bar], "1d").length, 0, "1d 不绘制");
  assertEqual(buildDailyOhlcLevels([bar], "4h").length, 1, "4h 绘制");
}

// 3. UTC 自然日归一、排序与涨跌方向
{
  const bars: DailyOhlcBar[] = [
    {
      time: DAY_START + SECONDS_PER_DAY + 3600,
      open: 110,
      high: 115,
      low: 104,
      close: 105,
    },
    { time: DAY_START, open: 100, high: 112, low: 98, close: 108 },
    {
      time: DAY_START + 2 * SECONDS_PER_DAY,
      open: 105,
      high: 106,
      low: 101,
      close: 105,
    },
  ];
  assert(
    (bars[0]?.time ?? 0) - DAY_START === SECONDS_PER_DAY + 3600,
    "夹具第二根未对齐到 00:00，验证归一化",
  );
  const levels = buildDailyOhlcLevels(bars, "1h");
  assertEqual(levels.length, 3, "三天各一条");
  assertEqual(levels[0]?.dayStart, DAY_START, "dayStart 归一到 UTC 00:00");
  assertEqual(
    levels[0]?.dayEnd,
    DAY_START + SECONDS_PER_DAY,
    "dayEnd 为下一自然日 00:00",
  );
  assertDeepEqual(
    levels.map((level) => level.direction),
    ["up", "down", "flat"],
    "涨跌方向",
  );
}

// 4. 配色规则：开收盘按涨跌，最高最低统一灰色
{
  const { up, down, flat } = (() => {
    const levels = buildDailyOhlcLevels(
      [
        { time: DAY_START, open: 100, high: 112, low: 98, close: 108 },
        {
          time: DAY_START + SECONDS_PER_DAY,
          open: 110,
          high: 115,
          low: 104,
          close: 105,
        },
        {
          time: DAY_START + 2 * SECONDS_PER_DAY,
          open: 105,
          high: 106,
          low: 101,
          close: 105,
        },
      ],
      "15m",
    );
    return { up: levels[0], down: levels[1], flat: levels[2] };
  })();
  if (up === undefined || down === undefined || flat === undefined) {
    throw new Error("dailyOhlc: 夹具必须产生三条价位");
  }

  const upSegments = dailyOhlcSegments(up);
  assertDeepEqual(
    upSegments.map((segment) => segment.kind),
    ["high", "low", "open", "close"],
    "绘制顺序",
  );
  assertEqual(upSegments[0]?.color, DAILY_OHLC_HIGH_LOW_COLOR, "最高价灰色");
  assertEqual(upSegments[1]?.color, DAILY_OHLC_HIGH_LOW_COLOR, "最低价灰色");
  assertEqual(upSegments[2]?.color, DAILY_OHLC_UP_COLOR, "上涨开盘绿色");
  assertEqual(upSegments[3]?.color, DAILY_OHLC_UP_COLOR, "上涨收盘绿色");

  const downSegments = dailyOhlcSegments(down);
  assertEqual(downSegments[0]?.color, DAILY_OHLC_HIGH_LOW_COLOR, "下跌最高价仍灰色");
  assertEqual(downSegments[1]?.color, DAILY_OHLC_HIGH_LOW_COLOR, "下跌最低价仍灰色");
  assertEqual(downSegments[2]?.color, DAILY_OHLC_DOWN_COLOR, "下跌开盘红色");
  assertEqual(downSegments[3]?.color, DAILY_OHLC_DOWN_COLOR, "下跌收盘红色");

  const flatSegments = dailyOhlcSegments(flat);
  assertEqual(flatSegments[2]?.color, DAILY_OHLC_FLAT_COLOR, "平盘开盘灰色");
  assertEqual(flatSegments[3]?.color, DAILY_OHLC_FLAT_COLOR, "平盘收盘灰色");
  assert(
    new Set<string>([DAILY_OHLC_UP_COLOR, DAILY_OHLC_DOWN_COLOR]).size === 2,
    "涨跌颜色必须不同",
  );
}

// 5. dailyDirection 边界
{
  assertEqual(dailyDirection(100, 100), "flat", "平盘");
  assertEqual(dailyDirection(100, 100.01), "up", "微涨");
  assertEqual(dailyDirection(100, 99.99), "down", "微跌");
}

console.log("dailyOhlc: 39 checks passed");
