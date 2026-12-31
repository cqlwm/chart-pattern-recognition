/**
 * mapTimeToX 的零依赖断言脚本：锁住跨周期锚点的横坐标换算。
 *
 * 回归背景：5m 画出的水平射线切到 15m 后，锚点时间不在 15m K 线上。
 * 旧实现把「小数逻辑索引」交给 lightweight-charts 的 logicalToCoordinate，
 * 该 API 对非整数索引直接返回 0，射线起点被画到最左侧。
 */

import { mapTimeToX } from "./timeAxis.ts";

const STEP = 900;
const SPACING = 10;
const BASE = 1_000_000;

const bars = [
  { time: BASE },
  { time: BASE + STEP },
  { time: BASE + STEP * 2 },
  { time: BASE + STEP * 3 },
];

/** 测试替身：第 i 根 K 线中心在 i * SPACING。 */
function barToX(asked: number[]): (time: number) => number | null {
  return (time) => {
    asked.push(time);
    const index = bars.findIndex((bar) => bar.time === time);
    return index < 0 ? null : index * SPACING;
  };
}

function assertClose(actual: number | null, expected: number, label: string): void {
  if (actual === null || Math.abs(actual - expected) > 1e-9) {
    throw new Error(`${label}: 期望 ${expected}，实际 ${String(actual)}`);
  }
}

function assertNull(actual: number | null, label: string): void {
  if (actual !== null) {
    throw new Error(`${label}: 期望 null，实际 ${String(actual)}`);
  }
}

// 1. 命中已有 K 线：直接取该 K 线坐标
{
  const asked: number[] = [];
  assertClose(
    mapTimeToX(BASE + STEP, bars, STEP, SPACING, barToX(asked)),
    SPACING,
    "命中 K 线",
  );
  assertClose(asked[0] ?? -1, BASE + STEP, "命中 K 线时传入底层的时间");
}

// 2. 回归：5m 的 10:35 落在 15m 的 10:30 K 线内，应落在该 K 线的 1/3 处，
//    而不是最左侧 0
{
  const asked: number[] = [];
  const x = mapTimeToX(
    BASE + STEP * 2 + 300,
    bars,
    STEP,
    SPACING,
    barToX(asked),
  );
  assertClose(x, SPACING * 2 + SPACING / 3, "小周期锚点落在大周期 K 线内");
  if (x === 0) {
    throw new Error("小周期锚点不得被画到最左侧");
  }
  assertClose(asked[0] ?? -1, BASE + STEP * 2, "锚点所属 K 线");
}

// 3. 右侧留白：以最后一根 K 线为参考，按根数外推
{
  const asked: number[] = [];
  assertClose(
    mapTimeToX(BASE + STEP * 4.5, bars, STEP, SPACING, barToX(asked)),
    SPACING * 3 + SPACING * 1.5,
    "右侧留白外推",
  );
  assertClose(asked[0] ?? -1, BASE + STEP * 3, "右侧留白的参考 K 线");
}

// 4. 早于首根：以第一根 K 线为参考，向左外推
{
  const asked: number[] = [];
  assertClose(
    mapTimeToX(BASE - STEP * 2, bars, STEP, SPACING, barToX(asked)),
    -SPACING * 2,
    "左侧外推",
  );
  assertClose(asked[0] ?? -1, BASE, "左侧外推的参考 K 线");
}

// 5. 数据中间有缺口：以缺口前最后一根 K 线为参考，不假设连续
{
  const gapped = [{ time: BASE }, { time: BASE + STEP }, { time: BASE + STEP * 4 }];
  const asked: number[] = [];
  const x = mapTimeToX(
    BASE + STEP * 2,
    gapped,
    STEP,
    SPACING,
    (time) => {
      asked.push(time);
      const index = gapped.findIndex((bar) => bar.time === time);
      return index < 0 ? null : index * SPACING;
    },
  );
  assertClose(x, SPACING * 2, "缺口内的时间");
  assertClose(asked[0] ?? -1, BASE + STEP, "缺口内的参考 K 线");
}

// 6. 空数据 / 非法步长 / 非法间距 / 底层无法换算
{
  assertNull(mapTimeToX(BASE, [], STEP, SPACING, () => 0), "空数据");
  assertNull(mapTimeToX(BASE, bars, 0, SPACING, () => 0), "步长为 0");
  assertNull(mapTimeToX(BASE, bars, STEP, 0, () => 0), "间距为 0");
  assertNull(
    mapTimeToX(BASE, bars, STEP, SPACING, () => null),
    "底层时间不存在",
  );
}

console.log("timeAxis: 6 checks passed");
