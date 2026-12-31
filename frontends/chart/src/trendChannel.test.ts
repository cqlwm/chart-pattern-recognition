/** trendChannel 展示纯函数的零依赖断言脚本：线端点展开与破线 marker。 */

import {
  CHANNEL_COLORS,
  buildChannelMarkers,
  channelLinePoints,
  latestChannelLines,
} from "./trendChannel.ts";
import type {
  Bar,
  StudyChannelLine,
  TrendChannelBreak,
} from "./types.ts";

function bar(time: number): Bar {
  return { time, open: 100, high: 101, low: 99, close: 100, volume: 1 };
}

function line(overrides: Partial<StudyChannelLine> = {}): StudyChannelLine {
  return {
    role: "lower",
    first_time: 200,
    first_value: 110,
    second_time: 300,
    second_value: 120,
    valid_from_time: 300,
    valid_until_time: null,
    draw_end_time: 500,
    draw_end_value: 140,
    ...overrides,
  };
}

function channelBreak(
  overrides: Partial<TrendChannelBreak> = {},
): TrendChannelBreak {
  return {
    time: 300,
    break_time: 300,
    side: "short",
    role: "lower",
    trigger: "break",
    price: 95,
    line_price: 100,
    first_time: 100,
    second_time: 200,
    ...overrides,
  };
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function assertDeepEqual(
  actual: readonly number[],
  expected: readonly number[],
  label: string,
): void {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(
      `${label}: 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`,
    );
  }
}

const BARS = [100, 200, 300, 400, 500].map(bar);

// 1. 两点线按 bar index 展开，覆盖首锚点到最后一根
{
  const points = channelLinePoints(line(), BARS);
  assertDeepEqual(
    points.map((point) => point.time),
    [200, 300, 400, 500],
    "线的时间范围",
  );
  assertDeepEqual(
    points.map((point) => point.value),
    [110, 120, 130, 140],
    "线的逐根取值",
  );
}

// 2. 首锚点不在窗口内时不画（避免用外推伪造历史）
{
  const points = channelLinePoints(line({ first_time: 50 }), BARS);
  assertEqual(points.length, 0, "缺失首锚点");
}

// 3. 单根线仍返回一个点
{
  const points = channelLinePoints(
    line({
      first_time: 300,
      second_time: 300,
      valid_from_time: 300,
      draw_end_time: 300,
      first_value: 123,
      second_value: 123,
      draw_end_value: 123,
    }),
    BARS,
  );
  assertEqual(points.length, 1, "零跨度线");
  assertEqual(points[0]?.value, 123, "零跨度线取值");
}

// 4. 历史线止于 valid_until 对应的 draw_end，不延伸到当前
{
  const points = channelLinePoints(
    line({
      valid_until_time: 400,
      draw_end_time: 400,
      draw_end_value: 130,
    }),
    BARS,
  );
  assertDeepEqual(
    points.map((point) => point.time),
    [200, 300, 400],
    "历史线时间范围",
  );
  assertDeepEqual(
    points.map((point) => point.value),
    [110, 120, 130],
    "历史线取值",
  );
}

// 5. 最近 N 条线只按角色截断并保持 valid_from 顺序
{
  const lines: StudyChannelLine[] = [
    line({ first_time: 100, second_time: 200, valid_from_time: 200, draw_end_time: 300 }),
    line({ first_time: 200, second_time: 300, valid_from_time: 300, draw_end_time: 400 }),
    line({ role: "upper", first_time: 150, second_time: 250, valid_from_time: 250, draw_end_time: 500 }),
  ];
  assertDeepEqual(
    latestChannelLines(lines, "lower", 1).map((item) => item.first_time),
    [200],
    "最近一条下沿",
  );
  assertDeepEqual(
    latestChannelLines(lines, "lower", 2).map((item) => item.first_time),
    [100, 200],
    "最近两条下沿",
  );
  assertDeepEqual(
    latestChannelLines(lines, "upper", 1).map((item) => item.first_time),
    [150],
    "最近一条上沿",
  );
  assertEqual(latestChannelLines(lines, "lower", 0).length, 0, "N=0");
}

// 4. 破线 marker：方向、位置、颜色、文案，且过滤窗口外与重复项
{
  const markers = buildChannelMarkers(
    [
      channelBreak(),
      channelBreak({ time: 300, side: "short" }),
      channelBreak({ time: 400, side: "long", role: "upper", price: 150 }),
      channelBreak({ time: 999 }),
    ],
    new Set([100, 200, 300, 400, 500]),
  );

  assertEqual(markers.length, 2, "marker 数量");
  const short = markers[0];
  const long = markers[1];
  if (short === undefined || long === undefined) {
    throw new Error("应同时有空头与多头 marker");
  }
  assertEqual(Number(short.time), 300, "空头 marker 时间");
  assertEqual(short.position, "aboveBar", "空头位置");
  assertEqual(short.shape, "arrowDown", "空头形状");
  assertEqual(short.color, "#ef5350", "空头颜色");
  assertEqual(short.text, "空", "空头文案");

  assertEqual(Number(long.time), 400, "多头 marker 时间");
  assertEqual(long.position, "belowBar", "多头位置");
  assertEqual(long.shape, "arrowUp", "多头形状");
  assertEqual(long.color, "#26a69a", "多头颜色");
  assertEqual(long.text, "多", "多头文案");
}

// 5. 上下沿颜色区分
{
  assertEqual(CHANNEL_COLORS.upper, "#f97316", "上沿颜色");
  assertEqual(CHANNEL_COLORS.lower, "#2dd4bf", "下沿颜色");
  assertEqual(buildChannelMarkers([], new Set()).length, 0, "空事件");
}

console.log("trendChannel: 31 checks passed");
