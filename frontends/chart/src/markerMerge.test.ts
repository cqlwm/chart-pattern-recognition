/** marker 合并：形态时间让位、跨实例去重、同根反向保留、时间排序。 */

import type { SeriesMarker, Time, UTCTimestamp } from "lightweight-charts";

import { mergeMarkers, type MarkerGroup } from "./markerMerge.ts";

function marker(time: number, text: string, position: "aboveBar" | "belowBar" = "aboveBar"): SeriesMarker<Time> {
  return {
    time: time as UTCTimestamp,
    position,
    shape: "circle",
    color: "#ffffff",
    text,
  };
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

// 1. 折点 marker 在形态时间让位；破线 marker 不让位
{
  const groups: MarkerGroup[] = [
    {
      id: "z",
      markers: [marker(100, "pivot"), marker(200, "pivot")],
      yieldToPatterns: true,
    },
    {
      id: "c",
      markers: [marker(200, "多", "belowBar")],
      yieldToPatterns: false,
    },
  ];
  const merged = mergeMarkers(groups, new Set([200]));
  assertDeepEqual(
    merged.map((item) => item.text),
    ["pivot", "多"],
    "折点让位但破线保留",
  );
}

// 2. 跨实例相同 marker 只留一个
{
  const groups: MarkerGroup[] = [
    { id: "a", markers: [marker(100, "pivot")], yieldToPatterns: true },
    { id: "b", markers: [marker(100, "pivot")], yieldToPatterns: true },
  ];
  assertEqual(mergeMarkers(groups, new Set()).length, 1, "重复 marker 去重");
}

// 3. 同根同向不同颜色保留各自（不同参数的两种结构）
{
  const green: SeriesMarker<Time> = {
    ...marker(100, "pivot"),
    color: "#3fb950",
  };
  const red: SeriesMarker<Time> = {
    ...marker(100, "pivot"),
    color: "#ff7b72",
  };
  const merged = mergeMarkers(
    [
      { id: "a", markers: [green], yieldToPatterns: true },
      { id: "b", markers: [red], yieldToPatterns: true },
    ],
    new Set(),
  );
  assertEqual(merged.length, 2, "颜色不同视为不同 marker");
}

// 4. 同根一多一空都保留，并按时间稳定排序
{
  const groups: MarkerGroup[] = [
    {
      id: "c",
      markers: [marker(300, "空"), marker(100, "多", "belowBar")],
      yieldToPatterns: false,
    },
    { id: "a", markers: [marker(200, "pivot")], yieldToPatterns: true },
  ];
  const merged = mergeMarkers(groups, new Set());
  assertDeepEqual(
    merged.map((item) => [Number(item.time), item.text]),
    [
      [100, "多"],
      [200, "pivot"],
      [300, "空"],
    ],
    "排序与同根保留",
  );
}

// 5. 空输入
{
  assertDeepEqual(mergeMarkers([], new Set()), [], "空组");
  assertDeepEqual(
    mergeMarkers([{ id: "x", markers: [], yieldToPatterns: true }], new Set()),
    [],
    "空 marker",
  );
}

console.log("markerMerge: 8 checks passed");
