/** 绘图工具定义、数据模型与屏幕几何计算。 */

import {
  FIB_EDGE_COLOR,
  FIB_KEY_COLOR,
  FIB_MINOR_COLOR,
  fibLevels,
} from "./fib.ts";
import { INTERVALS, type Interval } from "./timeframes.ts";

export type DrawingTool =
  | "measure"
  | "fib-retracement"
  | "long-position"
  | "short-position"
  | "trend-line"
  | "ray"
  | "extended-line"
  | "horizontal-ray"
  | "horizontal-line"
  | "vertical-line"
  | "cross-line"
  | "arrow"
  | "rectangle";

/** 仓位工具：三点定义「入场 / 止盈 / 止损」的盈亏盒。 */
export type PositionTool = "long-position" | "short-position";

export type DrawingMode = DrawingTool | "cursor";

export interface DrawingPoint {
  /** UTC 秒；允许落在已加载数据之外，渲染时按周期外推。 */
  time: number;
  price: number;
}

export interface Drawing {
  id: string;
  tool: DrawingTool;
  points: DrawingPoint[];
  /** null 表示全部周期可见；数组表示只在列出的周期显示。 */
  visibleIntervals: Interval[] | null;
}

export interface DrawingToolSpec {
  id: DrawingTool;
  label: string;
  /** 需要几个锚点：单点一次单击完成，三点工具逐次单击。 */
  points: 1 | 2 | 3;
  /** 已落点数为 index 时显示的提示；index 等于 points 时不会再出现。 */
  hints: readonly string[];
}

const ONE_POINT_HINT = "单击确定位置 · Esc 取消";
const TWIN_HINTS = [
  "单击起点，移动鼠标，再次单击完成 · Esc 取消",
  "移动鼠标预览，再次单击完成 · Esc 取消",
] as const;
const POSITION_HINTS = [
  "单击确定入场价与左边界 · Esc 取消",
  "移动鼠标，再次单击确定止盈位（同时定右边界）",
  "移动鼠标，第三次单击确定止损位 · Esc 取消",
] as const;

export const DRAWING_TOOLS: readonly DrawingToolSpec[] = [
  {
    id: "long-position",
    label: "做多仓位",
    points: 3,
    hints: POSITION_HINTS,
  },
  {
    id: "short-position",
    label: "做空仓位",
    points: 3,
    hints: POSITION_HINTS,
  },
  {
    id: "measure",
    label: "测量",
    points: 2,
    hints: TWIN_HINTS,
  },
  {
    id: "fib-retracement",
    label: "斐波那契回撤",
    points: 2,
    hints: [
      "单击确定 100% 锚点（起点），移动鼠标预览 · Esc 取消",
      "再次单击确定 0% 锚点并完成 · Esc 取消",
    ],
  },
  {
    id: "trend-line",
    label: "线段",
    points: 2,
    hints: TWIN_HINTS,
  },
  {
    id: "ray",
    label: "射线",
    points: 2,
    hints: TWIN_HINTS,
  },
  {
    id: "extended-line",
    label: "延长线",
    points: 2,
    hints: TWIN_HINTS,
  },
  {
    id: "horizontal-ray",
    label: "水平射线",
    points: 1,
    hints: [ONE_POINT_HINT],
  },
  {
    id: "horizontal-line",
    label: "水平线",
    points: 1,
    hints: [ONE_POINT_HINT],
  },
  {
    id: "vertical-line",
    label: "垂直线",
    points: 1,
    hints: [ONE_POINT_HINT],
  },
  {
    id: "cross-line",
    label: "十字线",
    points: 1,
    hints: [ONE_POINT_HINT],
  },
  {
    id: "arrow",
    label: "箭头",
    points: 2,
    hints: TWIN_HINTS,
  },
  {
    id: "rectangle",
    label: "矩形",
    points: 2,
    hints: TWIN_HINTS,
  },
];

const TOOL_BY_ID = new Map<DrawingTool, DrawingToolSpec>(
  DRAWING_TOOLS.map((spec) => [spec.id, spec]),
);

export function drawingToolSpec(tool: DrawingTool): DrawingToolSpec {
  const spec = TOOL_BY_ID.get(tool);
  if (spec === undefined) {
    throw new Error(`未知绘图工具：${tool}`);
  }
  return spec;
}

export function isDrawingTool(value: unknown): value is DrawingTool {
  return typeof value === "string" && TOOL_BY_ID.has(value as DrawingTool);
}

export function isPositionTool(tool: DrawingTool): tool is PositionTool {
  return tool === "long-position" || tool === "short-position";
}

/**
 * 仓位工具的止损只取价位：右边界由止盈锚点的时间决定，止损时间始终跟随它，
 * 否则拖动止盈把右边界拉走时会留下一个歪斜的盒子。
 */
export function normalizeDrawingPoints(
  tool: DrawingTool,
  points: readonly DrawingPoint[],
): DrawingPoint[] {
  const copied = points.map((point) => ({ ...point }));
  if (!isPositionTool(tool) || copied.length < 3) {
    return copied;
  }
  const target = copied[1];
  const stop = copied[2];
  if (target === undefined || stop === undefined) {
    return copied;
  }
  if (stop.time !== target.time) {
    copied[2] = { time: target.time, price: stop.price };
  }
  return copied;
}

/** 原地归一化，供拖动等直接修改锚点的路径使用。 */
export function normalizeDrawing(drawing: Drawing): void {
  const normalized = normalizeDrawingPoints(drawing.tool, drawing.points);
  drawing.points = normalized;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isDrawingPoint(value: unknown): value is DrawingPoint {
  return (
    isRecord(value) &&
    typeof value["time"] === "number" &&
    Number.isFinite(value["time"]) &&
    typeof value["price"] === "number" &&
    Number.isFinite(value["price"])
  );
}

export function isInterval(value: unknown): value is Interval {
  return (
    typeof value === "string" &&
    (INTERVALS as readonly string[]).includes(value)
  );
}

/**
 * 归一化可见周期：缺省 / 非法 / 空集合按「全部周期」处理；
 * 全选也折叠成 null，后续新增周期时自动继承可见性。
 */
export function normalizeVisibleIntervals(
  value: unknown,
): Interval[] | null {
  if (!Array.isArray(value)) {
    return null;
  }
  const selected = new Set<Interval>();
  for (const item of value) {
    if (isInterval(item)) {
      selected.add(item);
    }
  }
  if (selected.size === 0 || selected.size === INTERVALS.length) {
    return null;
  }
  return INTERVALS.filter((interval) => selected.has(interval));
}

export function isDrawingVisibleOn(drawing: Drawing, interval: string): boolean {
  return (
    drawing.visibleIntervals === null ||
    drawing.visibleIntervals.some((item) => item === interval)
  );
}

/** 读取 localStorage 时逐条校验，损坏的绘图直接丢弃。 */
export function parseDrawing(value: unknown): Drawing | null {
  if (!isRecord(value)) {
    return null;
  }
  const { id, tool, points } = value;
  if (typeof id !== "string" || id === "" || !isDrawingTool(tool)) {
    return null;
  }
  if (!Array.isArray(points) || points.length !== drawingToolSpec(tool).points) {
    return null;
  }
  const parsedPoints: DrawingPoint[] = [];
  for (const point of points) {
    if (!isDrawingPoint(point)) {
      return null;
    }
    parsedPoints.push({ time: point.time, price: point.price });
  }
  return {
    id,
    tool,
    points: normalizeDrawingPoints(tool, parsedPoints),
    visibleIntervals: normalizeVisibleIntervals(value["visibleIntervals"]),
  };
}

export interface ScreenPoint {
  x: number;
  y: number;
}

export interface ScreenSegment {
  a: ScreenPoint;
  b: ScreenPoint;
  /** 以虚线绘制；仓位工具的入场线用它区别于止盈/止损边界。 */
  dashed?: boolean;
  /** 线宽覆盖；缺省用默认绘图线宽。 */
  width?: number;
  /** 颜色覆盖；斐波那契按级别区分关键位与普通位。 */
  color?: string;
}

export interface ScreenRect {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

export interface ScreenBounds {
  width: number;
  height: number;
}

/** 仓位盒的屏幕几何：左边界取入场锚点、右边界取止盈锚点，止损锚点只贡献纵坐标。 */
export interface PositionGeometry {
  entryY: number;
  targetY: number;
  stopY: number;
  left: number;
  right: number;
  /** 入场 → 止盈之间的区域（止盈区）。 */
  targetRect: ScreenRect;
  /** 入场 → 止损之间的区域（止损区）。 */
  stopRect: ScreenRect;
}

function bandRect(left: number, right: number, fromY: number, toY: number): ScreenRect {
  return {
    left,
    right,
    top: Math.min(fromY, toY),
    bottom: Math.max(fromY, toY),
  };
}

export function positionGeometry(
  anchors: readonly ScreenPoint[],
): PositionGeometry | null {
  const entry = anchors[0];
  const target = anchors[1];
  const stop = anchors[2];
  if (entry === undefined || target === undefined || stop === undefined) {
    return null;
  }
  const left = Math.min(entry.x, target.x);
  const right = Math.max(entry.x, target.x);
  return {
    entryY: entry.y,
    targetY: target.y,
    stopY: stop.y,
    left,
    right,
    targetRect: bandRect(left, right, entry.y, target.y),
    stopRect: bandRect(left, right, entry.y, stop.y),
  };
}

/** 命中检测用：点落在止盈区或止损区内即视为命中盒体。 */
export function positionContainsPoint(
  geometry: PositionGeometry,
  x: number,
  y: number,
): boolean {
  for (const rect of [geometry.targetRect, geometry.stopRect]) {
    if (
      x >= rect.left &&
      x <= rect.right &&
      y >= rect.top &&
      y <= rect.bottom
    ) {
      return true;
    }
  }
  return false;
}

export interface DrawingProjection {
  timeToX: (time: number) => number | null;
  priceToY: (price: number) => number | null;
}

/** 把锚点换算成主图像素坐标；任一锚点无法换算时返回 null。 */
export function projectDrawingPoints(
  drawing: Drawing,
  projection: DrawingProjection,
): ScreenPoint[] | null {
  const result: ScreenPoint[] = [];
  for (const point of drawing.points) {
    const x = projection.timeToX(point.time);
    const y = projection.priceToY(point.price);
    if (x === null || y === null) {
      return null;
    }
    result.push({ x, y });
  }
  return result;
}

export interface FibLevelGeometry {
  ratio: number;
  price: number;
  key: boolean;
  /** 级别线的屏幕 y。 */
  y: number;
}

/**
 * 级别线的价格与屏幕位置：0% 在第二锚点、100% 在第一锚点，
 * 纵向按同一比例在两条锚点 y 之间插值。
 */
export function fibGeometry(
  drawing: Drawing,
  anchors: readonly ScreenPoint[],
): FibLevelGeometry[] | null {
  const start = anchors[0];
  const end = anchors[1];
  if (start === undefined || end === undefined) {
    return null;
  }
  const levels = fibLevels(drawing.points);
  if (levels.length === 0) {
    return null;
  }
  return levels.map((level) => ({
    ratio: level.ratio,
    price: level.price,
    key: level.key,
    y: end.y + (start.y - end.y) * level.ratio,
  }));
}

/** 水平腿没有可用的价格区间，画七条重合线只会变成一团噪声。 */
function isFlatFib(drawing: Drawing): boolean {
  const start = drawing.points[0];
  const end = drawing.points[1];
  return start !== undefined && end !== undefined && start.price === end.price;
}

/**
 * 可拖动手柄的坐标来源：x 取自 anchors[xAnchor]，y 取自 anchors[yAnchor]。
 * 大多数工具两者指向同一锚点；矩形与仓位工具用交叉组合派生更多手柄。
 */
export interface DrawingHandle {
  xAnchor: number;
  yAnchor: number;
}

/**
 * 选中绘图后可拖动的手柄。
 *
 * 矩形只保存两个对角锚点，另外两个角通过交叉组合锚点坐标得到；
 * 仓位工具由「入场时间 / 止盈时间」两条时间边界与「止盈价 / 止损价 / 入场价」
 * 三条价格线组合出四角与入场线两端，共六个手柄。两者都不扩展数据模型。
 */
export function drawingHandles(drawing: Drawing): readonly DrawingHandle[] {
  if (drawing.tool === "rectangle" && drawing.points.length === 2) {
    return [
      { xAnchor: 0, yAnchor: 0 },
      { xAnchor: 1, yAnchor: 1 },
      { xAnchor: 0, yAnchor: 1 },
      { xAnchor: 1, yAnchor: 0 },
    ];
  }
  if (isPositionTool(drawing.tool) && drawing.points.length === 3) {
    return [
      { xAnchor: 0, yAnchor: 1 },
      { xAnchor: 1, yAnchor: 1 },
      { xAnchor: 0, yAnchor: 2 },
      { xAnchor: 1, yAnchor: 2 },
      { xAnchor: 0, yAnchor: 0 },
      { xAnchor: 1, yAnchor: 0 },
    ];
  }
  return drawing.points.map((_, index) => ({
    xAnchor: index,
    yAnchor: index,
  }));
}

/** 手柄的屏幕坐标；任一来源锚点缺失时返回 null。 */
export function drawingHandlePoints(
  drawing: Drawing,
  anchors: readonly ScreenPoint[],
): ScreenPoint[] | null {
  const result: ScreenPoint[] = [];
  for (const handle of drawingHandles(drawing)) {
    const xSource = anchors[handle.xAnchor];
    const ySource = anchors[handle.yAnchor];
    if (xSource === undefined || ySource === undefined) {
      return null;
    }
    result.push({ x: xSource.x, y: ySource.y });
  }
  return result;
}

/**
 * 拖动手柄：时间与价格分别写回它引用的锚点。
 * 组合手柄（矩形的隐式角、仓位的四角与入场线端）因此只改动被引用的坐标，
 * 其余边界保持不动；仓位工具的止损时间由 normalizeDrawing 跟随止盈。
 */
export function moveDrawingHandle(
  drawing: Drawing,
  handleIndex: number,
  point: DrawingPoint,
): void {
  const handle = drawingHandles(drawing)[handleIndex];
  if (handle === undefined) {
    return;
  }
  const xAnchor = drawing.points[handle.xAnchor];
  const yAnchor = drawing.points[handle.yAnchor];
  if (xAnchor === undefined || yAnchor === undefined) {
    return;
  }
  xAnchor.time = point.time;
  yAnchor.price = point.price;
}

type LineSpan = "segment" | "ray" | "line";

/**
 * Liang–Barsky：把参数直线裁剪到主图矩形。
 * `segment` 保留两点之间，`ray` 从起点单向延伸，`line` 双向无限延伸。
 */
function clipLine(
  origin: ScreenPoint,
  direction: ScreenPoint,
  bounds: ScreenBounds,
  span: LineSpan,
): ScreenSegment | null {
  if (direction.x === 0 && direction.y === 0) {
    return null;
  }
  let enter = span === "line" ? Number.NEGATIVE_INFINITY : 0;
  let exit = span === "segment" ? 1 : Number.POSITIVE_INFINITY;
  const constraints: Array<[number, number]> = [
    [-direction.x, origin.x],
    [direction.x, bounds.width - origin.x],
    [-direction.y, origin.y],
    [direction.y, bounds.height - origin.y],
  ];
  for (const [p, q] of constraints) {
    if (p === 0) {
      if (q < 0) {
        return null;
      }
      continue;
    }
    const ratio = q / p;
    if (p < 0) {
      if (ratio > exit) {
        return null;
      }
      enter = Math.max(enter, ratio);
    } else {
      if (ratio < enter) {
        return null;
      }
      exit = Math.min(exit, ratio);
    }
  }
  if (enter > exit) {
    return null;
  }
  const at = (t: number): ScreenPoint => ({
    x: origin.x + direction.x * t,
    y: origin.y + direction.y * t,
  });
  return { a: at(enter), b: at(exit) };
}

function throughPoints(
  p0: ScreenPoint,
  p1: ScreenPoint | undefined,
  bounds: ScreenBounds,
  span: LineSpan,
): ScreenSegment | null {
  if (p1 === undefined) {
    return null;
  }
  return clipLine(
    p0,
    { x: p1.x - p0.x, y: p1.y - p0.y },
    bounds,
    span,
  );
}

/** 绘图在屏幕上的线段集合；渲染与命中检测共用这一份几何。 */
export function drawingSegments(
  drawing: Drawing,
  anchors: readonly ScreenPoint[],
  bounds: ScreenBounds,
): ScreenSegment[] {
  const p0 = anchors[0];
  if (p0 === undefined) {
    return [];
  }
  const segments: ScreenSegment[] = [];
  switch (drawing.tool) {
    case "long-position":
    case "short-position": {
      // 尚未落完三个锚点时退化为「入场 → 光标」引导线，保证预览有反馈。
      const geometry = positionGeometry(anchors);
      if (geometry === null) {
        const guide = throughPoints(p0, anchors[1], bounds, "segment");
        if (guide !== null) {
          segments.push(guide);
        }
        break;
      }
      const top = Math.min(geometry.targetY, geometry.stopY);
      const bottom = Math.max(geometry.targetY, geometry.stopY);
      segments.push(
        {
          a: { x: geometry.left, y: geometry.targetY },
          b: { x: geometry.right, y: geometry.targetY },
        },
        {
          a: { x: geometry.left, y: geometry.stopY },
          b: { x: geometry.right, y: geometry.stopY },
        },
        {
          a: { x: geometry.left, y: top },
          b: { x: geometry.left, y: bottom },
        },
        {
          a: { x: geometry.right, y: top },
          b: { x: geometry.right, y: bottom },
        },
        {
          a: { x: geometry.left, y: geometry.entryY },
          b: { x: geometry.right, y: geometry.entryY },
          dashed: true,
        },
      );
      break;
    }
    case "trend-line": {
      const segment = throughPoints(p0, anchors[1], bounds, "segment");
      if (segment !== null) {
        segments.push(segment);
      }
      break;
    }
    case "ray": {
      const segment = throughPoints(p0, anchors[1], bounds, "ray");
      if (segment !== null) {
        segments.push(segment);
      }
      break;
    }
    case "extended-line": {
      const segment = throughPoints(p0, anchors[1], bounds, "line");
      if (segment !== null) {
        segments.push(segment);
      }
      break;
    }
    case "horizontal-ray": {
      const segment = clipLine(p0, { x: 1, y: 0 }, bounds, "ray");
      if (segment !== null) {
        segments.push(segment);
      }
      break;
    }
    case "horizontal-line": {
      const segment = clipLine(p0, { x: 1, y: 0 }, bounds, "line");
      if (segment !== null) {
        segments.push(segment);
      }
      break;
    }
    case "vertical-line": {
      const segment = clipLine(p0, { x: 0, y: 1 }, bounds, "line");
      if (segment !== null) {
        segments.push(segment);
      }
      break;
    }
    case "cross-line": {
      const horizontal = clipLine(p0, { x: 1, y: 0 }, bounds, "line");
      if (horizontal !== null) {
        segments.push(horizontal);
      }
      const vertical = clipLine(p0, { x: 0, y: 1 }, bounds, "line");
      if (vertical !== null) {
        segments.push(vertical);
      }
      break;
    }
    case "arrow": {
      const segment = throughPoints(p0, anchors[1], bounds, "segment");
      if (segment !== null) {
        segments.push(segment);
      }
      break;
    }
    case "fib-retracement": {
      const p1 = anchors[1];
      const geometry = fibGeometry(drawing, anchors);
      if (p1 === undefined || geometry === null) {
        break;
      }
      if (!isFlatFib(drawing)) {
        const left = Math.min(p0.x, p1.x);
        for (const level of geometry) {
          const edge = level.ratio === 0 || level.ratio === 1;
          segments.push({
            a: { x: left, y: level.y },
            b: { x: bounds.width, y: level.y },
            width: level.key ? 2 : edge ? 1.4 : 1,
            color: level.key
              ? FIB_KEY_COLOR
              : edge
                ? FIB_EDGE_COLOR
                : FIB_MINOR_COLOR,
          });
        }
      }
      segments.push({ a: p0, b: p1, dashed: true });
      break;
    }
    case "measure":
    case "rectangle": {
      const p1 = anchors[1];
      if (p1 === undefined) {
        break;
      }
      const left = Math.min(p0.x, p1.x);
      const right = Math.max(p0.x, p1.x);
      const top = Math.min(p0.y, p1.y);
      const bottom = Math.max(p0.y, p1.y);
      segments.push(
        { a: { x: left, y: top }, b: { x: right, y: top } },
        { a: { x: right, y: top }, b: { x: right, y: bottom } },
        { a: { x: right, y: bottom }, b: { x: left, y: bottom } },
        { a: { x: left, y: bottom }, b: { x: left, y: top } },
      );
      break;
    }
  }
  return segments;
}

export function distanceToSegment(
  x: number,
  y: number,
  segment: ScreenSegment,
): number {
  const dx = segment.b.x - segment.a.x;
  const dy = segment.b.y - segment.a.y;
  const lengthSquared = dx * dx + dy * dy;
  if (lengthSquared === 0) {
    return Math.hypot(x - segment.a.x, y - segment.a.y);
  }
  const t = Math.max(
    0,
    Math.min(
      1,
      ((x - segment.a.x) * dx + (y - segment.a.y) * dy) / lengthSquared,
    ),
  );
  return Math.hypot(
    x - (segment.a.x + t * dx),
    y - (segment.a.y + t * dy),
  );
}

/** 箭头两侧的翼尖坐标；起终点重合时返回 null。 */
export function arrowHeadPoints(
  anchors: readonly ScreenPoint[],
): [ScreenPoint, ScreenPoint] | null {
  const start = anchors[0];
  const end = anchors[1];
  if (start === undefined || end === undefined) {
    return null;
  }
  const dx = end.x - start.x;
  const dy = end.y - start.y;
  const length = Math.hypot(dx, dy);
  if (length < 1) {
    return null;
  }
  const angle = Math.atan2(dy, dx);
  const size = 9;
  const spread = Math.PI / 6;
  return [
    {
      x: end.x - size * Math.cos(angle - spread),
      y: end.y - size * Math.sin(angle - spread),
    },
    {
      x: end.x - size * Math.cos(angle + spread),
      y: end.y - size * Math.sin(angle + spread),
    },
  ];
}
