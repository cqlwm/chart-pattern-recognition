/** 绘图渲染层：所有图形由一个 series primitive 统一绘制在主图最上层。 */

import type { CanvasRenderingTarget2D } from "fancy-canvas";
import type {
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  SeriesAttachedParameter,
  Time,
} from "lightweight-charts";

import {
  arrowHeadPoints,
  drawingHandlePoints,
  drawingSegments,
  fibGeometry,
  isPositionTool,
  positionGeometry,
  projectDrawingPoints,
  type Drawing,
  type DrawingProjection,
  type FibLevelGeometry,
  type PositionGeometry,
  type ScreenBounds,
  type ScreenRect,
} from "./drawings";
import {
  FIB_EDGE_COLOR,
  FIB_KEY_COLOR,
  FIB_MINOR_COLOR,
  FIB_ZONE,
  fibChipPlan,
  fibRatioLabel,
} from "./fib";
import {
  measureLabelLines,
  measureStats,
  type MeasureStats,
} from "./measure";
import {
  positionLabels,
  positionLabelsFit,
  type PositionLabels,
} from "./positionTool";
import { formatPrice } from "./priceFormat";

const DEFAULT_COLOR = "#7dd3fc";
const SELECTED_COLOR = "#f0f3f6";
const DRAFT_COLOR = "rgba(125, 211, 252, 0.62)";
const HANDLE_FILL = "#0b1016";
const HANDLE_STROKE = "#7dd3fc";
const LINE_WIDTH = 1.5;
const HANDLE_RADIUS = 4;

const MEASURE_UP = "#3fb950";
const MEASURE_DOWN = "#ef5350";
const MEASURE_FILL_UP = "rgba(63, 185, 80, 0.10)";
const MEASURE_FILL_DOWN = "rgba(239, 83, 80, 0.10)";
const MEASURE_LABEL_BG = "rgba(11, 16, 22, 0.94)";
const MEASURE_LABEL_MUTED = "#aeb8c5";

/** 仓位工具沿用测量工具的红绿语义：止盈区绿、止损区红。 */
const POSITION_TARGET = "#3fb950";
const POSITION_STOP = "#ef5350";
const POSITION_TARGET_FILL = "rgba(63, 185, 80, 0.14)";
const POSITION_STOP_FILL = "rgba(239, 83, 80, 0.14)";

/** 斐波那契：黄金区间淡填充；级别线配色由 fib.ts 统一提供。 */
const FIB_ZONE_FILL = "rgba(245, 165, 36, 0.10)";

interface MeasureAnnotation {
  stats: MeasureStats;
  /** 价差方向：决定填充色与标签颜色。 */
  up: boolean;
}

/** 标签胶囊的度量：先量尺寸再决定落点，避免贴边时被裁掉。 */
interface ChipMetrics {
  width: number;
  height: number;
  lineHeight: number;
  padX: number;
  padY: number;
}

export interface DrawingRenderState {
  drawings: readonly Drawing[];
  selectedId: string | null;
  draft: Drawing | null;
  /** 当前周期步长（秒），测量标签据此换算 K 线根数。 */
  stepSeconds: number;
  /** 主图价格小数位，测量标签与价格轴保持一致。 */
  priceDigits: number;
}

class DrawingsPrimitive implements ISeriesPrimitive<Time> {
  private readonly projection: DrawingProjection;
  private readonly renderer: IPrimitivePaneRenderer;
  private readonly views: readonly IPrimitivePaneView[];
  private requestUpdate: (() => void) | null = null;
  private state: DrawingRenderState = {
    drawings: [],
    selectedId: null,
    draft: null,
    stepSeconds: 3600,
    priceDigits: 2,
  };
  private visible = true;

  constructor(projection: DrawingProjection) {
    this.projection = projection;
    this.renderer = {
      draw: (target) => {
        if (this.visible) {
          this.paint(target);
        }
      },
    };
    this.views = [
      {
        zOrder: () => "top",
        renderer: () => this.renderer,
      },
    ];
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.requestUpdate = param.requestUpdate;
  }

  detached(): void {
    this.requestUpdate = null;
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this.views;
  }

  setState(state: DrawingRenderState): void {
    this.state = state;
    this.requestUpdate?.();
  }

  setVisible(visible: boolean): void {
    this.visible = visible;
    this.requestUpdate?.();
  }

  private paint(target: CanvasRenderingTarget2D): void {
    const { drawings, selectedId, draft } = this.state;
    target.useBitmapCoordinateSpace(
      ({ context, horizontalPixelRatio, verticalPixelRatio, mediaSize }) => {
        const bounds: ScreenBounds = {
          width: mediaSize.width,
          height: mediaSize.height,
        };
        context.lineCap = "round";
        context.lineJoin = "round";

        for (const drawing of drawings) {
          const anchors = projectDrawingPoints(drawing, this.projection);
          if (anchors === null) {
            continue;
          }
          const selected = drawing.id === selectedId;
          this.paintDrawing(
            context,
            drawing,
            anchors,
            bounds,
            selected ? SELECTED_COLOR : DEFAULT_COLOR,
            selected,
            horizontalPixelRatio,
            verticalPixelRatio,
            false,
          );
        }

        if (draft !== null) {
          const anchors = projectDrawingPoints(draft, this.projection);
          if (anchors !== null) {
            this.paintDrawing(
              context,
              draft,
              anchors,
              bounds,
              DRAFT_COLOR,
              false,
              horizontalPixelRatio,
              verticalPixelRatio,
              true,
            );
          }
        }
        context.setLineDash([]);
      },
    );
  }

  private paintDrawing(
    context: CanvasRenderingContext2D,
    drawing: Drawing,
    anchors: readonly { x: number; y: number }[],
    bounds: ScreenBounds,
    color: string,
    selected: boolean,
    horizontalPixelRatio: number,
    verticalPixelRatio: number,
    dashed: boolean,
  ): void {
    const segments = drawingSegments(drawing, anchors, bounds);
    if (segments.length === 0) {
      return;
    }

    const measure = this.measureOf(drawing);
    if (measure !== null) {
      this.paintMeasureFill(
        context,
        anchors,
        measure,
        horizontalPixelRatio,
        verticalPixelRatio,
      );
    }

    const position = isPositionTool(drawing.tool)
      ? positionGeometry(anchors)
      : null;
    if (position !== null) {
      this.paintPositionFills(
        context,
        position,
        horizontalPixelRatio,
        verticalPixelRatio,
      );
    }

    const fib =
      drawing.tool === "fib-retracement"
        ? fibGeometry(drawing, anchors)
        : null;
    if (fib !== null) {
      this.paintFibZone(
        context,
        anchors,
        fib,
        bounds,
        horizontalPixelRatio,
        verticalPixelRatio,
      );
    }

    for (const segment of segments) {
      // 斐波那契按级别着色；草稿态统一用半透明色，避免预览过于抢眼。
      context.strokeStyle = dashed ? color : segment.color ?? color;
      context.lineWidth = Math.max(
        1,
        (segment.width ?? LINE_WIDTH) *
          Math.max(horizontalPixelRatio, verticalPixelRatio),
      );
      context.setLineDash(
        dashed || segment.dashed === true
          ? [5 * horizontalPixelRatio, 4 * horizontalPixelRatio]
          : [],
      );
      context.beginPath();
      context.moveTo(
        segment.a.x * horizontalPixelRatio,
        segment.a.y * verticalPixelRatio,
      );
      context.lineTo(
        segment.b.x * horizontalPixelRatio,
        segment.b.y * verticalPixelRatio,
      );
      context.stroke();
    }
    context.setLineDash([]);

    if (drawing.tool === "arrow") {
      const head = arrowHeadPoints(anchors);
      const end = anchors[1];
      if (head !== null && end !== undefined) {
        context.beginPath();
        context.moveTo(
          head[0].x * horizontalPixelRatio,
          head[0].y * verticalPixelRatio,
        );
        context.lineTo(
          end.x * horizontalPixelRatio,
          end.y * verticalPixelRatio,
        );
        context.lineTo(
          head[1].x * horizontalPixelRatio,
          head[1].y * verticalPixelRatio,
        );
        context.stroke();
      }
    }

    if (measure !== null) {
      this.paintMeasureLabel(
        context,
        anchors,
        measure,
        bounds,
        horizontalPixelRatio,
        verticalPixelRatio,
      );
    }

    if (position !== null) {
      this.paintPositionLabels(
        context,
        drawing,
        position,
        bounds,
        horizontalPixelRatio,
        verticalPixelRatio,
        selected,
      );
    }

    if (fib !== null) {
      this.paintFibLabels(
        context,
        drawing,
        anchors,
        bounds,
        horizontalPixelRatio,
        verticalPixelRatio,
        selected,
        dashed,
      );
    }

    if (!selected) {
      return;
    }
    // 组合手柄（矩形四角、仓位四角与入场线两端）都按同一套定义投影。
    const handles = drawingHandlePoints(drawing, anchors);
    if (handles === null) {
      return;
    }
    context.fillStyle = HANDLE_FILL;
    context.strokeStyle = HANDLE_STROKE;
    context.lineWidth = Math.max(1, 1.5 * horizontalPixelRatio);
    for (const handle of handles) {
      context.beginPath();
      context.arc(
        handle.x * horizontalPixelRatio,
        handle.y * verticalPixelRatio,
        HANDLE_RADIUS * horizontalPixelRatio,
        0,
        Math.PI * 2,
      );
      context.fill();
      context.stroke();
    }
  }

  /** 止盈区与止损区分别填充半透明红绿，边框仍由 drawingSegments 统一描边。 */
  private paintPositionFills(
    context: CanvasRenderingContext2D,
    geometry: PositionGeometry,
    horizontalPixelRatio: number,
    verticalPixelRatio: number,
  ): void {
    const fill = (rect: ScreenRect, color: string): void => {
      const width = (rect.right - rect.left) * horizontalPixelRatio;
      const height = (rect.bottom - rect.top) * verticalPixelRatio;
      if (width <= 0 || height <= 0) {
        return;
      }
      context.fillStyle = color;
      context.fillRect(
        rect.left * horizontalPixelRatio,
        rect.top * verticalPixelRatio,
        width,
        height,
      );
    };
    fill(geometry.targetRect, POSITION_TARGET_FILL);
    fill(geometry.stopRect, POSITION_STOP_FILL);
  }

  /** 0.5–0.618 之间淡填充，形成黄金区间。 */
  private paintFibZone(
    context: CanvasRenderingContext2D,
    anchors: readonly { x: number; y: number }[],
    levels: readonly FibLevelGeometry[],
    bounds: ScreenBounds,
    horizontalPixelRatio: number,
    verticalPixelRatio: number,
  ): void {
    const start = anchors[0];
    const end = anchors[1];
    const low = levels.find((level) => level.ratio === FIB_ZONE[0]);
    const high = levels.find((level) => level.ratio === FIB_ZONE[1]);
    if (
      start === undefined ||
      end === undefined ||
      low === undefined ||
      high === undefined
    ) {
      return;
    }
    const left = Math.min(start.x, end.x);
    const width = bounds.width - left;
    const top = Math.min(low.y, high.y);
    const height = Math.abs(high.y - low.y);
    if (width <= 0 || height <= 0) {
      return;
    }
    context.fillStyle = FIB_ZONE_FILL;
    context.fillRect(
      left * horizontalPixelRatio,
      top * verticalPixelRatio,
      width * horizontalPixelRatio,
      height * verticalPixelRatio,
    );
  }

  /**
   * 级别标签贴在右缘：比例在左、价格右对齐。
   * 选中时全量显示；未选中且互相遮挡时按「关键位 → 0/1 → 隐藏」逐级降级。
   */
  private paintFibLabels(
    context: CanvasRenderingContext2D,
    drawing: Drawing,
    anchors: readonly { x: number; y: number }[],
    bounds: ScreenBounds,
    horizontalPixelRatio: number,
    verticalPixelRatio: number,
    selected: boolean,
    draft: boolean,
  ): void {
    const levels = fibGeometry(drawing, anchors);
    if (levels === null) {
      return;
    }
    const scale = Math.max(horizontalPixelRatio, verticalPixelRatio);
    const fontSize = 11 * scale;
    const padX = 6 * scale;
    const padY = 3 * scale;
    const gap = 8 * scale;
    const margin = 6 * scale;
    const maxY = bounds.height * verticalPixelRatio - 4 * scale;

    context.save();
    context.font = `500 ${fontSize}px "IBM Plex Sans", -apple-system, "PingFang SC", sans-serif`;
    context.textAlign = "left";
    context.textBaseline = "top";

    const chips = levels.map((level) => {
      const ratioLabel = fibRatioLabel(level.ratio);
      const price = formatPrice(level.price, this.state.priceDigits);
      const width =
        context.measureText(ratioLabel).width +
        gap +
        context.measureText(price).width +
        padX * 2;
      const height = fontSize + padY * 2;
      const top = Math.max(
        4 * scale,
        Math.min(maxY - height, level.y * verticalPixelRatio - height / 2),
      );
      const edge = level.ratio === 0 || level.ratio === 1;
      return {
        ratio: level.ratio,
        ratioLabel,
        price,
        key: level.key,
        width,
        height,
        top,
        bottom: top + height,
        color: draft
          ? DRAFT_COLOR
          : level.key
            ? FIB_KEY_COLOR
            : edge
              ? FIB_EDGE_COLOR
              : FIB_MINOR_COLOR,
      };
    });

    const visible = fibChipPlan(
      chips,
      bounds.width * horizontalPixelRatio,
      margin,
      selected,
    );
    const right = bounds.width * horizontalPixelRatio - margin;
    for (const chip of visible) {
      const left = right - chip.width;
      context.beginPath();
      context.roundRect(left, chip.top, chip.width, chip.height, 4 * scale);
      context.fillStyle = MEASURE_LABEL_BG;
      context.fill();
      context.strokeStyle = chip.color;
      context.lineWidth = Math.max(1, horizontalPixelRatio);
      context.stroke();

      context.fillStyle = chip.color;
      context.textAlign = "left";
      context.fillText(chip.ratioLabel, left + padX, chip.top + padY);
      context.textAlign = "right";
      context.fillText(chip.price, left + chip.width - padX, chip.top + padY);
    }
    context.restore();
  }

  /**
   * 价位标签嵌在自己那条价格线上并右对齐：标签垂直居中于价格线，
   * 近不透明的底色把线挡住，视觉上文字成为线的一部分。
   * 止盈贴止盈线（做多时是上沿、做空时是下沿），止损贴止损线，
   * 入场与盈亏比贴中间的入场线。
   *
   * 盒体容纳不下全部标签（宽度不足或纵向重叠）时默认隐藏，
   * 选中该绘图时仍完整显示，便于拖动时读数。
   */
  private paintPositionLabels(
    context: CanvasRenderingContext2D,
    drawing: Drawing,
    geometry: PositionGeometry,
    bounds: ScreenBounds,
    horizontalPixelRatio: number,
    verticalPixelRatio: number,
    selected: boolean,
  ): void {
    const labels: PositionLabels | null = positionLabels(
      drawing.points,
      this.state.priceDigits,
    );
    if (labels === null) {
      return;
    }
    const scale = Math.max(horizontalPixelRatio, verticalPixelRatio);
    const margin = 6 * scale;
    const maxY = bounds.height * verticalPixelRatio - 4 * scale;
    const topFor = (lineY: number, height: number): number =>
      Math.max(
        4 * scale,
        Math.min(maxY - height, lineY * verticalPixelRatio - height / 2),
      );

    const chips = [
      {
        lines: [labels.target],
        color: POSITION_TARGET,
        center: geometry.targetY,
      },
      {
        lines: [labels.stop],
        color: POSITION_STOP,
        center: geometry.stopY,
      },
      {
        lines: [labels.entry, labels.ratio],
        color: MEASURE_LABEL_MUTED,
        center: geometry.entryY,
      },
    ].map((chip) => {
      const metrics = this.chipMetrics(context, chip.lines, scale);
      const top = topFor(chip.center, metrics.height);
      return { ...chip, metrics, top };
    });

    const fits = positionLabelsFit(
      chips.map((chip) => ({
        width: chip.metrics.width,
        top: chip.top,
        bottom: chip.top + chip.metrics.height,
      })),
      (geometry.right - geometry.left) * horizontalPixelRatio,
      margin,
    );
    if (!fits && !selected) {
      return;
    }

    context.save();
    context.textAlign = "left";
    context.textBaseline = "top";
    const right = geometry.right * horizontalPixelRatio - margin;
    for (const chip of chips) {
      this.drawChip(
        context,
        chip.lines,
        chip.metrics,
        right - chip.metrics.width,
        chip.top,
        chip.color,
        bounds,
        horizontalPixelRatio,
        verticalPixelRatio,
      );
    }
    context.restore();
  }

  private chipMetrics(
    context: CanvasRenderingContext2D,
    lines: readonly string[],
    scale: number,
  ): ChipMetrics {
    const fontSize = 11 * scale;
    const lineHeight = 14 * scale;
    const padX = 6 * scale;
    const padY = 3 * scale;
    context.font = `500 ${fontSize}px "IBM Plex Sans", -apple-system, "PingFang SC", sans-serif`;
    const textWidth = Math.max(
      ...lines.map((line) => context.measureText(line).width),
    );
    return {
      width: textWidth + padX * 2,
      height: padY * 2 + (lines.length - 1) * lineHeight + fontSize,
      lineHeight,
      padX,
      padY,
    };
  }

  private drawChip(
    context: CanvasRenderingContext2D,
    lines: readonly string[],
    metrics: ChipMetrics,
    x: number,
    y: number,
    color: string,
    bounds: ScreenBounds,
    horizontalPixelRatio: number,
    verticalPixelRatio: number,
  ): void {
    const scale = Math.max(horizontalPixelRatio, verticalPixelRatio);
    const maxX = bounds.width * horizontalPixelRatio - 4 * scale;
    const maxY = bounds.height * verticalPixelRatio - 4 * scale;
    const left = Math.max(
      4 * scale,
      Math.min(maxX - metrics.width, x),
    );
    const top = Math.max(4 * scale, Math.min(maxY - metrics.height, y));

    context.beginPath();
    context.roundRect(left, top, metrics.width, metrics.height, 4 * scale);
    context.fillStyle = MEASURE_LABEL_BG;
    context.fill();
    context.strokeStyle = color;
    context.lineWidth = Math.max(1, horizontalPixelRatio);
    context.stroke();

    context.fillStyle = color;
    lines.forEach((line, index) => {
      context.fillText(
        line,
        left + metrics.padX,
        top + metrics.padY + index * metrics.lineHeight,
      );
    });
  }

  private measureOf(drawing: Drawing): MeasureAnnotation | null {    if (drawing.tool !== "measure") {
      return null;
    }
    const from = drawing.points[0];
    const to = drawing.points[1];
    if (from === undefined || to === undefined) {
      return null;
    }
    const stats = measureStats(from, to, this.state.stepSeconds);
    return { stats, up: stats.priceDelta >= 0 };
  }

  /** 测量区间按价差方向填充半透明底色，矩形边框仍由 drawingSegments 绘制。 */
  private paintMeasureFill(
    context: CanvasRenderingContext2D,
    anchors: readonly { x: number; y: number }[],
    measure: MeasureAnnotation,
    horizontalPixelRatio: number,
    verticalPixelRatio: number,
  ): void {
    const from = anchors[0];
    const to = anchors[1];
    if (from === undefined || to === undefined) {
      return;
    }
    context.fillStyle = measure.up ? MEASURE_FILL_UP : MEASURE_FILL_DOWN;
    context.fillRect(
      Math.min(from.x, to.x) * horizontalPixelRatio,
      Math.min(from.y, to.y) * verticalPixelRatio,
      Math.abs(to.x - from.x) * horizontalPixelRatio,
      Math.abs(to.y - from.y) * verticalPixelRatio,
    );
  }

  /** 标签贴在终点附近：优先右上，越界时翻转到左侧或下方。 */
  private paintMeasureLabel(
    context: CanvasRenderingContext2D,
    anchors: readonly { x: number; y: number }[],
    measure: MeasureAnnotation,
    bounds: ScreenBounds,
    horizontalPixelRatio: number,
    verticalPixelRatio: number,
  ): void {
    const anchor = anchors[1] ?? anchors[0];
    if (anchor === undefined) {
      return;
    }
    const scale = Math.max(horizontalPixelRatio, verticalPixelRatio);
    const lines = measureLabelLines(measure.stats, this.state.priceDigits);
    const fontSize = 11 * scale;
    const lineHeight = 15 * scale;
    const padX = 8 * scale;
    const padY = 6 * scale;
    const margin = 12 * scale;

    context.save();
    context.font = `500 ${fontSize}px "IBM Plex Sans", -apple-system, "PingFang SC", sans-serif`;
    context.textAlign = "left";
    context.textBaseline = "top";
    const textWidth = Math.max(
      ...lines.map((line) => context.measureText(line).width),
    );
    const boxWidth = textWidth + padX * 2;
    const boxHeight = padY * 2 + (lines.length - 1) * lineHeight + fontSize;
    const maxX = bounds.width * horizontalPixelRatio - 4 * scale;
    const maxY = bounds.height * verticalPixelRatio - 4 * scale;
    const anchorX = anchor.x * horizontalPixelRatio;
    const anchorY = anchor.y * verticalPixelRatio;

    let x = anchorX + margin;
    let y = anchorY - boxHeight - margin;
    if (x + boxWidth > maxX) {
      x = anchorX - boxWidth - margin;
    }
    if (y < 4 * scale) {
      y = anchorY + margin;
    }
    x = Math.max(4 * scale, Math.min(maxX - boxWidth, x));
    y = Math.max(4 * scale, Math.min(maxY - boxHeight, y));

    context.beginPath();
    context.roundRect(x, y, boxWidth, boxHeight, 4 * scale);
    context.fillStyle = MEASURE_LABEL_BG;
    context.fill();
    context.strokeStyle = measure.up ? MEASURE_UP : MEASURE_DOWN;
    context.lineWidth = Math.max(1, horizontalPixelRatio);
    context.stroke();

    lines.forEach((line, index) => {
      context.fillStyle =
        index === 0
          ? MEASURE_LABEL_MUTED
          : measure.up
            ? MEASURE_UP
            : MEASURE_DOWN;
      context.fillText(line, x + padX, y + padY + index * lineHeight);
    });
    context.restore();
  }
}

/** 把绘图状态同步给 primitive；绘制发生在 lightweight-charts 的重绘帧里。 */
export class DrawingLayer {
  private readonly primitive: DrawingsPrimitive;

  constructor(
    candles: ISeriesApi<"Candlestick">,
    projection: DrawingProjection,
  ) {
    this.primitive = new DrawingsPrimitive(projection);
    candles.attachPrimitive(this.primitive);
  }

  setState(state: DrawingRenderState): void {
    this.primitive.setState(state);
  }

  setVisible(visible: boolean): void {
    this.primitive.setVisible(visible);
  }
}
