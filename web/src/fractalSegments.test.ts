/** 分型线段原型：全局特征序列分型 + 顶底交替连接。 */

import type { ChanlunBi } from "./types.ts";
import {
  buildFractalSegments,
  selectExtremePoints,
  type FractalPoint,
} from "./fractalSegments.ts";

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

const DOWN_PRICES = [
  1698.48, 1663.46, 1687.31, 1656.22, 1684.4, 1637.38, 1670.97, 1480.0,
  1625.28, 1564.19, 1665.0, 1534.68, 1597.87, 1300.0, 1419.6, 1378.24,
  1424.1, 1243.2, 1341.4, 1273.13, 1379.36, 1300.16, 1350.53, 1312.65,
  1454.21, 1407.91, 1464.74, 1435.11, 1462.5, 1416.83, 1518.35, 1437.7,
  1485.15, 1441.57, 1476.39,
];

const UP_PRICES = [
  1357.64, 1419.6, 1378.24, 1424.1, 1243.2, 1341.4, 1273.13, 1379.36,
  1300.16, 1350.53, 1312.65, 1454.21, 1407.91, 1464.74, 1435.11, 1462.5,
  1416.83, 1518.35, 1437.7, 1485.15, 1441.57, 1476.39, 1423.8, 1457.38,
  1433.0, 1455.21, 1438.66, 1467.2, 1407.0, 1448.23, 1402.65, 1541.74,
  1493.01, 1517.78, 1464.02,
];

function bisFromPrices(prices: readonly number[]): ChanlunBi[] {
  const bis: ChanlunBi[] = [];
  for (let index = 1; index < prices.length; index += 1) {
    const start = prices[index - 1];
    const end = prices[index];
    if (start === undefined || end === undefined) {
      continue;
    }
    bis.push({
      start_time: (index - 1) * 10,
      end_time: index * 10,
      start_price: start,
      end_price: end,
      direction: end > start ? "up" : "down",
      confirmed: true,
      known_time: null,
    });
  }
  return bis;
}

// 1. 下降案例：从第一个底分型开始，顶底交替
{
  const segments = buildFractalSegments(bisFromPrices(DOWN_PRICES));
  assertEqual(segments.length, 3, "下降案例段数");
  const first = segments[0];
  assert(first?.direction === "up", "第一段向上");
  assert(first?.startKind === "bottom", "第一段起点为底");
  assert(Math.abs((first?.startPrice ?? 0) - 1480) < 1e-6, "第一段起点价");
  assert(Math.abs((first?.endPrice ?? 0) - 1665) < 1e-6, "第一段终点价");
  assert(segments[1]?.direction === "down", "第二段向下");
  assert(Math.abs((segments[1]?.endPrice ?? 0) - 1243.2) < 1e-6, "第二段终点价");
  assert(segments[2]?.direction === "up", "第三段向上");
  assert(Math.abs((segments[2]?.endPrice ?? 0) - 1464.74) < 1e-6, "第三段终点价");
}

// 2. 上升案例：连续同类分型取最高的顶
{
  const segments = buildFractalSegments(bisFromPrices(UP_PRICES));
  assertEqual(segments.length, 3, "上升案例段数");
  const first = segments[0];
  assert(first?.direction === "up", "第一段向上");
  assert(Math.abs((first?.startPrice ?? 0) - 1243.2) < 1e-6, "起点为 1243.2");
  assert(Math.abs((first?.endPrice ?? 0) - 1518.35) < 1e-6, "保留最后一个顶");
  assert(segments[1]?.direction === "down", "第二段向下");
  assert(Math.abs((segments[1]?.endPrice ?? 0) - 1402.65) < 1e-6, "第二段终点");
  assert(segments[2]?.direction === "up", "第三段向上");
  assert(Math.abs((segments[2]?.endPrice ?? 0) - 1541.74) < 1e-6, "第三段终点");
}

// 3. 未确认笔不参与；不足 3 笔返回空
{
  const insufficient = bisFromPrices([10, 20, 15, 25, 18]).slice(0, 2);
  assertEqual(buildFractalSegments(insufficient).length, 0, "不足 3 笔为空");
  const unconfirmed = bisFromPrices([10, 20, 15, 25, 18, 22, 16]).map(
    (bi) => ({ ...bi, confirmed: false, known_time: null }),
  );
  assertEqual(
    buildFractalSegments(unconfirmed).length,
    0,
    "未确认笔全部忽略",
  );
}

// 4. 连续同类分型：底取最低、顶取最高、同价取较晚
{
  const points: FractalPoint[] = [
    { time: 1, price: 100, kind: "top" },
    { time: 2, price: 50, kind: "bottom" },
    { time: 3, price: 55, kind: "bottom" },
    { time: 4, price: 80, kind: "top" },
  ];
  const selected = selectExtremePoints(points);
  assertEqual(selected.length, 3, "连续底合并数量");
  assertEqual(selected[1]?.price, 50, "底取最低");

  const tops = selectExtremePoints([
    { time: 1, price: 50, kind: "bottom" },
    { time: 2, price: 90, kind: "top" },
    { time: 3, price: 80, kind: "top" },
    { time: 4, price: 40, kind: "bottom" },
  ]);
  assertEqual(tops[1]?.price, 90, "顶取最高");

  const tie = selectExtremePoints([
    { time: 1, price: 50, kind: "bottom" },
    { time: 2, price: 50, kind: "bottom" },
  ]);
  assertEqual(tie[0]?.time, 2, "同价取较晚");
}

console.log("fractalSegments: 24 checks passed");
