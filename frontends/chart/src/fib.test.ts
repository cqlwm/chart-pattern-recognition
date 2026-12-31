/**
 * 斐波那契回撤：级别价格、比例文案、屏幕几何与标签降级。
 *
 * 回归背景：0% 固定在第二锚点、100% 在第一锚点；
 * 水平腿（两锚点同价）不得画出七条完全重合的级别线。
 */

import {
  DRAWING_TOOLS,
  drawingSegments,
  drawingToolSpec,
  fibGeometry,
  isDrawingTool,
  parseDrawing,
  type Drawing,
  type DrawingPoint,
} from "./drawings.ts";
import {
  FIB_EDGE_COLOR,
  FIB_KEY_COLOR,
  FIB_MINOR_COLOR,
  FIB_RATIOS,
  fibChipPlan,
  fibLevels,
  fibRatioLabel,
  type FibChipBand,
} from "./fib.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`fib: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(
      `fib: ${label} 期望 ${String(expected)}，实际 ${String(actual)}`,
    );
  }
}

function assertClose(
  actual: number | undefined,
  expected: number,
  label: string,
): void {
  if (actual === undefined || Math.abs(actual - expected) > 1e-9) {
    throw new Error(
      `fib: ${label} 期望 ${expected}，实际 ${String(actual)}`,
    );
  }
}

function point(time: number, price: number): DrawingPoint {
  return { time, price };
}

function fibDrawing(points: DrawingPoint[]): Drawing {
  return {
    id: "fib-1",
    tool: "fib-retracement",
    points,
    visibleIntervals: null,
  };
}

function band(ratio: number, key: boolean, top: number): FibChipBand {
  return { ratio, key, width: 80, top, bottom: top + 20 };
}

// 1. 工具目录：两点锚定，提示数量与锚点一致
{
  const spec = drawingToolSpec("fib-retracement");
  assertEqual(spec.points, 2, "锚点数");
  assertEqual(spec.hints.length, 2, "提示数量");
  assert(isDrawingTool("fib-retracement"), "应被识别为绘图工具");
  assert(
    DRAWING_TOOLS.some((item) => item.id === "fib-retracement"),
    "工具目录应包含斐波那契回撤",
  );
}

// 2. 上涨腿：0% 在第二锚点，100% 在第一锚点
{
  const levels = fibLevels([point(0, 100), point(1, 200)]);
  assertEqual(levels.length, FIB_RATIOS.length, "级别数量");
  const priceAt = (ratio: number): number | undefined =>
    levels.find((level) => level.ratio === ratio)?.price;
  assertEqual(priceAt(0), 200, "0% 落在第二锚点");
  assertEqual(priceAt(1), 100, "100% 落在第一锚点");
  assertEqual(priceAt(0.5), 150, "0.5 回撤一半");
  assertClose(priceAt(0.236), 176.4, "0.236 价格");
  assertClose(priceAt(0.382), 161.8, "0.382 价格");
  assertClose(priceAt(0.618), 138.2, "0.618 价格");
  assertClose(priceAt(0.786), 121.4, "0.786 价格");
}

// 3. 下跌腿：方向翻转后级别仍然正确
{
  const levels = fibLevels([point(0, 200), point(1, 100)]);
  const priceAt = (ratio: number): number | undefined =>
    levels.find((level) => level.ratio === ratio)?.price;
  assertEqual(priceAt(0), 100, "0% 落在第二锚点");
  assertEqual(priceAt(1), 200, "100% 落在第一锚点");
  assertEqual(priceAt(0.5), 150, "0.5 回撤一半");
  assertClose(priceAt(0.618), 161.8, "0.618 价格");
}

// 4. 锚点不足时不产生级别（空值边界）
{
  assertEqual(fibLevels([]).length, 0, "空锚点");
  assertEqual(fibLevels([point(0, 100)]).length, 0, "单锚点");
}

// 5. 比例文案：0/1 不带小数，其余去掉末尾 0
{
  assertEqual(fibRatioLabel(0), "0", "0 文案");
  assertEqual(fibRatioLabel(1), "1", "1 文案");
  assertEqual(fibRatioLabel(0.5), "0.5", "0.5 文案");
  assertEqual(fibRatioLabel(0.236), "0.236", "0.236 文案");
  assertEqual(fibRatioLabel(0.382), "0.382", "0.382 文案");
  assertEqual(fibRatioLabel(0.618), "0.618", "0.618 文案");
  assertEqual(fibRatioLabel(0.786), "0.786", "0.786 文案");
}

// 6. 屏幕几何：价格插值映射到锚点的纵向位置
{
  const geometry = fibGeometry(fibDrawing([point(0, 100), point(1, 200)]), [
    { x: 100, y: 400 },
    { x: 300, y: 100 },
  ]);
  assert(geometry !== null, "两点锚点应有几何");
  if (geometry !== null) {
    assertEqual(geometry.length, FIB_RATIOS.length, "几何级别数");
    assertEqual(geometry[0]?.y, 100, "0% 在第二锚点 y");
    assertEqual(geometry[3]?.y, 250, "0.5 在纵向中点");
    assertEqual(geometry[6]?.y, 400, "100% 在第一锚点 y");
    assertEqual(geometry[2]?.key, true, "0.382 是关键位");
    assertEqual(geometry[1]?.key, false, "0.236 不是关键位");
    assertEqual(geometry[0]?.price, 200, "0% 价格来自第二锚点");
  }
  assertEqual(
    fibGeometry(fibDrawing([point(0, 100)]), [{ x: 0, y: 0 }]),
    null,
    "单锚点几何",
  );
}

// 7. 线段：七条级别线向右延伸到视口边缘，外加一条测量腿
{
  const segments = drawingSegments(
    fibDrawing([point(100, 100), point(200, 200)]),
    [
      { x: 400, y: 300 },
      { x: 120, y: 80 },
    ],
    { width: 1000, height: 600 },
  );
  assertEqual(segments.length, 8, "七条级别线 + 一条测量腿");
  const levels = segments.filter((segment) => segment.dashed !== true);
  assertEqual(levels.length, 7, "级别线数量");
  for (const segment of levels) {
    assertEqual(segment.a.x, 120, "级别线从左侧锚点开始");
    assertEqual(segment.b.x, 1000, "级别线延伸到视口右缘");
    assertEqual(segment.a.y, segment.b.y, "级别线保持水平");
  }
  assertEqual(levels[2]?.width, 2, "关键位线宽");
  assertEqual(levels[1]?.width, 1, "辅助位线宽");
  assertEqual(levels[2]?.color, FIB_KEY_COLOR, "关键位颜色");
  assertEqual(levels[1]?.color, FIB_MINOR_COLOR, "辅助位颜色");
  assertEqual(levels[0]?.color, FIB_EDGE_COLOR, "边缘位颜色");
  const leg = segments.find((segment) => segment.dashed === true);
  assert(leg !== undefined, "应有测量腿");
  if (leg !== undefined) {
    assertEqual(leg.a.x, 400, "测量腿起点 x");
    assertEqual(leg.b.x, 120, "测量腿终点 x");
  }
}

// 8. 水平腿：两锚点同价时不叠加七条重合线
{
  const segments = drawingSegments(
    fibDrawing([point(0, 100), point(100, 100)]),
    [
      { x: 100, y: 200 },
      { x: 200, y: 200 },
    ],
    { width: 800, height: 400 },
  );
  assertEqual(segments.length, 1, "水平腿只保留测量腿");
  assertEqual(segments[0]?.dashed, true, "测量腿为虚线");
}

// 9. 标签降级：全量 → 关键位 → 边缘位 → 隐藏，选中态始终全量
{
  const spaced = [
    band(0, false, 0),
    band(0.236, false, 30),
    band(0.382, true, 60),
    band(0.5, true, 90),
    band(0.618, true, 120),
    band(0.786, false, 150),
    band(1, false, 180),
  ];
  assertEqual(fibChipPlan(spaced, 400, 6, false).length, 7, "空间足够全量");

  const crowded = [
    band(0, false, 0),
    band(0.236, false, 10),
    band(0.382, true, 30),
    band(0.5, true, 50),
    band(0.618, true, 70),
    band(0.786, false, 90),
    band(1, false, 110),
  ];
  const reduced = fibChipPlan(crowded, 400, 6, false);
  assertEqual(reduced.length, 5, "拥挤时保留 0/1 与关键位");
  assert(
    reduced.every((item) => item.key || item.ratio === 0 || item.ratio === 1),
    "降级集合只含关键位与边缘位",
  );

  const tighter = [
    band(0, false, 0),
    band(0.236, false, 10),
    band(0.382, true, 20),
    band(0.5, true, 15),
    band(0.618, true, 30),
    band(0.786, false, 60),
    band(1, false, 120),
  ];
  const edges = fibChipPlan(tighter, 400, 6, false);
  assertEqual(edges.length, 2, "更拥挤时只保留 0/1");

  const wide = spaced.map((item) => ({ ...item, width: 500 }));
  assertEqual(fibChipPlan(wide, 300, 6, false).length, 0, "宽度不足时隐藏");
  assertEqual(fibChipPlan(crowded, 400, 6, true).length, 7, "选中态强制全量");
  assertEqual(fibChipPlan(wide, 300, 6, true).length, 7, "选中态忽略宽度");
}

// 10. 持久化：两点绘图可解析，缺锚点被拒绝
{
  const parsed = parseDrawing({
    id: "fib-1",
    tool: "fib-retracement",
    points: [point(0, 100), point(10, 200)],
    visibleIntervals: null,
  });
  assert(parsed !== null, "合法斐波那契绘图应被解析");
  if (parsed !== null) {
    assertEqual(parsed.tool, "fib-retracement", "解析工具");
    assertEqual(parsed.points.length, 2, "解析锚点数");
  }
  assertEqual(
    parseDrawing({
      id: "fib-2",
      tool: "fib-retracement",
      points: [point(0, 100)],
      visibleIntervals: null,
    }),
    null,
    "缺锚点应被拒绝",
  );
}

console.log("fib.test.ts passed");
