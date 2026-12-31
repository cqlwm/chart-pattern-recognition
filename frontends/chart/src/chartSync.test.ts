/** 跨周期十字光标/时间轴换算：锁住时间窗口换算与最近 K 线吸附。 */

import {
  HISTORY_PAGE_BARS,
  earlierHistoryStart,
  historyExtends,
  nearestBarIndex,
  resolveVisibleWindow,
  type BarWindow,
} from "./chartSync.ts";

const STEP = 100;
const TIMES = [100, 200, 300, 400, 500];

function assertClose(actual: number, expected: number, label: string): void {
  if (Math.abs(actual - expected) > 1e-9) {
    throw new Error(`${label}: 期望 ${expected}，实际 ${actual}`);
  }
}

function assertNull(actual: unknown, label: string): void {
  if (actual !== null) {
    throw new Error(`${label}: 期望 null，实际 ${JSON.stringify(actual)}`);
  }
}

// 1. 由可见逻辑区间换算时间窗口
{
  const window = resolveVisibleWindow({ from: 1, to: 3 }, TIMES, STEP);
  if (window === null) {
    throw new Error("正常窗口不应为 null");
  }
  assertClose(window.fromTime, 200, "窗口起点");
  assertClose(window.toTime, 400, "窗口终点");
}

// 2. 小数逻辑索引按相邻 K 线插值
{
  const window = resolveVisibleWindow({ from: 1.5, to: 2.5 }, TIMES, STEP);
  if (window === null) {
    throw new Error("小数索引应能换算");
  }
  assertClose(window.fromTime, 250, "小数起点");
  assertClose(window.toTime, 350, "小数终点");
}

// 3. 右侧留白按周期步长外推，仍属于有效时间窗口
{
  const window = resolveVisibleWindow({ from: 2, to: 4 }, TIMES, STEP);
  if (window === null) {
    throw new Error("留白窗口应能换算");
  }
  assertClose(window.fromTime, 300, "留白起点");
  assertClose(window.toTime, 500, "留白终点");
}

// 4. 左侧留白按周期步长外推
{
  const window = resolveVisibleWindow({ from: -1.5, to: 1 }, TIMES, STEP);
  if (window === null) {
    throw new Error("左侧留白应能换算");
  }
  assertClose(window.fromTime, -50, "左侧留白起点");
  assertClose(window.toTime, 200, "左侧留白终点");
}

// 5. 空数据或倒置窗口返回 null
{
  assertNull(resolveVisibleWindow({ from: 0, to: 1 }, [], STEP), "空数据");
  const inverted: BarWindow = { from: 3, to: 1 };
  assertNull(resolveVisibleWindow(inverted, TIMES, STEP), "倒置窗口");
}

// 6. 十字光标时间吸附到最近 K 线
{
  assertClose(nearestBarIndex(160, TIMES) ?? -1, 1, "命中中间");
  assertClose(nearestBarIndex(150, TIMES) ?? -1, 0, "等距时取前一根");
  assertClose(nearestBarIndex(149, TIMES) ?? -1, 0, "靠左吸附");
  assertClose(nearestBarIndex(151, TIMES) ?? -1, 1, "靠右吸附");
  assertClose(nearestBarIndex(50, TIMES) ?? -1, 0, "早于首根吸附首根");
  assertClose(nearestBarIndex(900, TIMES) ?? -1, 4, "晚于末根吸附末根");
}

// 7. 空数组不吸附
{
  assertNull(nearestBarIndex(100, []), "空数据吸附");
}

// 8. 加载更多：每次向前扩展固定 1000 根
{
  assertEqual(HISTORY_PAGE_BARS, 1000, "每次加载根数");
  assertClose(
    earlierHistoryStart(10_000, STEP),
    10_000 - HISTORY_PAGE_BARS * STEP,
    "更早窗口起点",
  );
}

// 9. 只有返回了更早的首根才算扩展成功，避免到底后反复请求
{
  assertEqual(historyExtends(10_000, 9_000), true, "更早首根");
  assertEqual(historyExtends(10_000, 10_000), false, "首根未变化");
  assertEqual(historyExtends(10_000, undefined), false, "没有返回数据");
  assertEqual(historyExtends(10_000, 11_000), false, "首根反而更晚");
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}
