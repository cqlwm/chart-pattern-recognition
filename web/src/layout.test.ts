/** 多图布局纯逻辑：锁住布局档位、单元格数量与默认周期阶梯。 */

import {
  LAYOUTS,
  defaultPaneIntervals,
  isLayoutId,
  layoutCellCount,
  normalizeLayout,
} from "./layout.ts";

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function assertDeepEqual<T>(actual: readonly T[], expected: readonly T[], label: string): void {
  if (
    actual.length !== expected.length ||
    actual.some((item, index) => item !== expected[index])
  ) {
    throw new Error(
      `${label}: 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`,
    );
  }
}

// 1. 布局档位与单元格数量
{
  assertEqual(layoutCellCount("1x1"), 1, "1x1 单元格");
  assertEqual(layoutCellCount("2x1"), 2, "2x1 单元格");
  assertEqual(layoutCellCount("1x2"), 2, "1x2 单元格");
  assertEqual(layoutCellCount("2x2"), 4, "2x2 单元格");
  assertEqual(LAYOUTS["2x2"].columns, 2, "2x2 列数");
  assertEqual(LAYOUTS["2x2"].rows, 2, "2x2 行数");
  assertEqual(LAYOUTS["2x1"].columns, 2, "2x1 列数");
  assertEqual(LAYOUTS["1x2"].rows, 2, "1x2 行数");
}

// 2. 非法值归一化
{
  assertEqual(isLayoutId("2x2"), true, "合法布局");
  assertEqual(isLayoutId("3x3"), false, "非法布局");
  assertEqual(normalizeLayout("3x3"), "1x1", "非法布局回退单图");
  assertEqual(normalizeLayout(null), "1x1", "null 回退单图");
  assertEqual(normalizeLayout("2x1"), "2x1", "合法布局原样返回");
}

// 3. 默认周期阶梯：1h 的四宫格默认 4h / 1h / 15m / 5m
{
  assertDeepEqual(
    defaultPaneIntervals("1h", 4),
    ["4h", "1h", "15m", "5m"],
    "1h 四宫格默认周期",
  );
  assertDeepEqual(
    defaultPaneIntervals("1h", 2),
    ["4h", "1h"],
    "1h 双面板默认周期",
  );
}

// 4. 活动周期靠近边界时仍生成数量正确且不重复的周期
{
  const first = defaultPaneIntervals("1m", 4);
  assertEqual(first.length, 4, "1m 四宫格数量");
  assertEqual(new Set(first).size, 4, "1m 四宫格周期不重复");
  assertEqual(first.includes("1m"), true, "1m 四宫格保留活动周期");

  const last = defaultPaneIntervals("1M", 4);
  assertEqual(last.length, 4, "1M 四宫格数量");
  assertEqual(new Set(last).size, 4, "1M 四宫格周期不重复");
  assertEqual(last.includes("1M"), true, "1M 四宫格保留活动周期");
}

// 5. 单图只返回活动周期
{
  assertDeepEqual(defaultPaneIntervals("15m", 1), ["15m"], "单图默认周期");
}
