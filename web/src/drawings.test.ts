/**
 * 绘图数据模型：三点仓位工具的规格、解析归一化与屏幕几何。
 *
 * 回归背景：仓位盒的右边界由止盈锚点决定，止损锚点只贡献价位；
 * 任何写入 localStorage 的旧数据或拖动结果都必须满足这条约束。
 */

import {
  DRAWING_TOOLS,
  drawingSegments,
  drawingToolSpec,
  isDrawingTool,
  isPositionTool,
  normalizeDrawing,
  normalizeDrawingPoints,
  parseDrawing,
  positionContainsPoint,
  positionGeometry,
  type Drawing,
  type DrawingPoint,
} from "./drawings.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`drawings: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(
      `drawings: ${label} 期望 ${String(expected)}，实际 ${String(actual)}`,
    );
  }
}

const BOUNDS = { width: 1000, height: 600 };

function point(time: number, price: number): DrawingPoint {
  return { time, price };
}

// 1. 工具目录自洽：每个工具的提示数量与所需锚点数一致
{
  for (const spec of DRAWING_TOOLS) {
    assertEqual(
      spec.hints.length,
      spec.points,
      `${spec.id} 提示数量`,
    );
  }
  assertEqual(drawingToolSpec("long-position").points, 3, "做多锚点数");
  assertEqual(drawingToolSpec("short-position").points, 3, "做空锚点数");
  assertEqual(drawingToolSpec("long-position").label, "做多仓位", "做多标签");
  assert(isDrawingTool("short-position"), "做空应被识别为绘图工具");
  assert(isPositionTool("long-position"), "做多是仓位工具");
  assert(!isPositionTool("measure"), "测量不是仓位工具");
}

// 2. 合法三点仓位可解析，非法点数被丢弃
{
  const raw = {
    id: "pos-1",
    tool: "long-position",
    points: [point(100, 100), point(200, 110), point(200, 95)],
    visibleIntervals: ["1h", "4h"],
  };
  const parsed = parseDrawing(raw);
  assert(parsed !== null, "合法仓位应被解析");
  if (parsed !== null) {
    assertEqual(parsed.tool, "long-position", "解析工具");
    assertEqual(parsed.points.length, 3, "解析锚点数");
    assertEqual(parsed.visibleIntervals?.length, 2, "可见周期");
  }
  assertEqual(
    parseDrawing({ ...raw, points: [point(100, 100), point(200, 110)] }),
    null,
    "两点仓位应被拒绝",
  );
  assertEqual(
    parseDrawing({ ...raw, points: [point(100, 100), point(200, 110), point(200, NaN)] }),
    null,
    "非有限价格应被拒绝",
  );
}

// 3. 止损时间跟随止盈：解析、局部归一化与原地归一化三条路径都必须生效
{
  const parsed = parseDrawing({
    id: "pos-2",
    tool: "short-position",
    points: [point(100, 100), point(300, 90), point(900, 105)],
    visibleIntervals: null,
  });
  assert(parsed !== null, "带错位止损的旧数据应被接受并纠正");
  assertEqual(parsed?.points[2]?.time, 300, "解析后止损时间对齐止盈");

  const source: DrawingPoint[] = [
    point(100, 100),
    point(300, 90),
    point(900, 105),
  ];
  const normalized = normalizeDrawingPoints("short-position", source);
  assertEqual(normalized[2]?.time, 300, "归一化后的止损时间");
  assertEqual(source[2]?.time, 900, "归一化不得修改入参");

  const drawing: Drawing = {
    id: "pos-3",
    tool: "long-position",
    points: source,
    visibleIntervals: null,
  };
  normalizeDrawing(drawing);
  assertEqual(drawing.points[2]?.time, 300, "原地归一化后的止损时间");

  const twoPoint = normalizeDrawingPoints("long-position", [
    point(100, 100),
    point(300, 110),
  ]);
  assertEqual(twoPoint.length, 2, "两点预览不补点");
}

// 4. 屏幕几何：左右边界来自入场与止盈，止损只贡献纵坐标
{
  const geometry = positionGeometry([
    { x: 100, y: 300 },
    { x: 400, y: 150 },
    { x: 400, y: 500 },
  ]);
  assert(geometry !== null, "三锚点应产出几何");
  if (geometry !== null) {
    assertEqual(geometry.left, 100, "左边界");
    assertEqual(geometry.right, 400, "右边界");
    assertEqual(geometry.entryY, 300, "入场线");
    assertEqual(geometry.targetRect.top, 150, "止盈区上沿取止盈线");
    assertEqual(geometry.targetRect.bottom, 300, "止盈区下沿取入场线");
    assertEqual(geometry.stopRect.top, 300, "止损区上沿取入场线");
    assertEqual(geometry.stopRect.bottom, 500, "止损区下沿取止损线");
  }
  assertEqual(positionGeometry([{ x: 0, y: 0 }]), null, "单锚点无几何");

  // 止盈被拖到入场左侧：左右边界交换，区域仍然非负
  const flipped = positionGeometry([
    { x: 400, y: 300 },
    { x: 100, y: 150 },
    { x: 100, y: 500 },
  ]);
  assert(flipped !== null, "反向拖拽仍应有几何");
  assertEqual(flipped?.left, 100, "反向时左边界取较小值");
  assertEqual(flipped?.right, 400, "反向时右边界取较大值");
}

// 5. 命中检测：盒体内部算命中，盒外不算
{
  const geometry = positionGeometry([
    { x: 100, y: 300 },
    { x: 400, y: 150 },
    { x: 400, y: 500 },
  ]);
  assert(geometry !== null, "命中检测需要几何");
  if (geometry !== null) {
    assert(positionContainsPoint(geometry, 250, 200), "止盈区内应命中");
    assert(positionContainsPoint(geometry, 250, 400), "止损区内应命中");
    assert(!positionContainsPoint(geometry, 50, 400), "盒体左侧不应命中");
    assert(!positionContainsPoint(geometry, 250, 100), "止盈区上方不应命中");
  }
}

// 6. 线段几何：三点盒画出上下边界、左右竖边与虚线入场线
{
  const drawing: Drawing = {
    id: "pos-4",
    tool: "long-position",
    points: [point(100, 300), point(400, 150), point(400, 500)],
    visibleIntervals: null,
  };
  const anchors = [
    { x: 100, y: 300 },
    { x: 400, y: 150 },
    { x: 400, y: 500 },
  ];
  const segments = drawingSegments(drawing, anchors, BOUNDS);
  assertEqual(segments.length, 5, "仓位盒线段数量");
  const dashed = segments.filter((segment) => segment.dashed === true);
  assertEqual(dashed.length, 1, "虚线只有入场线");
  assertEqual(dashed[0]?.a.y, 300, "虚线落在入场价");

  // 预览只落了入场与止盈时退化为引导线，用户能看到拖拽方向
  const preview = drawingSegments(drawing, anchors.slice(0, 2), BOUNDS);
  assertEqual(preview.length, 1, "两点预览引导线");
}
