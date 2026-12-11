/** 选区 Zigzag 折线段表：确认折点、跨界过滤与报告文案。 */

import type { RangeSelection } from "./rangeSelection.ts";
import type { Pivot } from "./types.ts";
import { buildZigzagLegs, formatZigzagStructure } from "./zigzagStructure.ts";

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

const PIVOTS: Pivot[] = [
  { time: 100, value: 10, kind: "low", confirmed: true, label: "LL" },
  { time: 200, value: 20, kind: "high", confirmed: true, label: "HH" },
  { time: 300, value: 15, kind: "low", confirmed: false, label: "HL" },
  { time: 400, value: 25, kind: "high", confirmed: true, label: "HH" },
];

function selection(startTime: number, coverEndTime: number): RangeSelection {
  return {
    startIndex: 0,
    endIndex: 0,
    startTime,
    endTime: coverEndTime - 1,
    coverEndTime,
    bars: 1,
    interval: "5m",
    highPrice: 30,
    lowPrice: 5,
  };
}

// 1. 只连接确认折点，未确认折点被跳过
{
  const legs = buildZigzagLegs(PIVOTS, selection(150, 350));
  assertEqual(legs.length, 2, "确认折点连成两条腿");
  assertEqual(legs[0]?.startTime, 100, "第一腿起点");
  assertEqual(legs[0]?.endTime, 200, "第一腿终点");
  assertEqual(legs[1]?.startTime, 200, "第二腿起点");
  assertEqual(legs[1]?.endTime, 400, "第二腿跨过未确认折点");
  assertEqual(legs[1]?.endPrice, 25, "第二腿终点价格");
}

// 2. 选区过滤：只保留与选区时间相交的腿（含跨界）
{
  const legs = buildZigzagLegs(PIVOTS, selection(250, 300));
  assertEqual(legs.length, 1, "左边界外的腿被丢弃");
  assertEqual(legs[0]?.startTime, 200, "保留跨左边界的一腿");
  const outside = buildZigzagLegs(PIVOTS, selection(500, 600));
  assertEqual(outside.length, 0, "选区在数据之后时为空");
}

// 3. 报告使用「折线段数 / Zigzag 折线段」文案
{
  const text = formatZigzagStructure(
    "ETHUSDT",
    "5m",
    selection(150, 350),
    PIVOTS,
    2,
  );
  assert(text.includes("折线段数: 2"), "报告段数文案");
  assert(text.includes("已确认 Zigzag 折线段"), "报告说明文案");
  assert(text.includes("1970-01-01 00:01"), "报告包含腿起点时间");
  assert(text.includes("1970-01-01 00:06"), "报告包含腿终点时间");
  assertEqual(
    formatZigzagStructure("ETHUSDT", "5m", selection(500, 600), PIVOTS, 2),
    "",
    "空选区返回空文本",
  );
}

console.log("zigzagStructure: 14 checks passed");
