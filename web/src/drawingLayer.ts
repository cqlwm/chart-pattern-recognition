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
  drawingSegments,
  projectDrawingPoints,
  type Drawing,
  type DrawingProjection,
  type ScreenBounds,
} from "./drawings";
import {
  measureLabelLines,
  measureStats,
  type MeasureStats,
} from "./measure";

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

interface MeasureAnnotation {
  stats: MeasureStats;
  /** 价差方向：决定填充色与标签颜色。 */
  up: boolean;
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

    context.strokeStyle = color;
    context.lineWidth = Math.max(
      1,
      LINE_WIDTH * Math.max(horizontalPixelRatio, verticalPixelRatio),
    );
    context.setLineDash(
      dashed
        ? [5 * horizontalPixelRatio, 4 * horizontalPixelRatio]
        : [],
    );
    context.beginPath();
    for (const segment of segments) {
      context.moveTo(
        segment.a.x * horizontalPixelRatio,
        segment.a.y * verticalPixelRatio,
      );
      context.lineTo(
        segment.b.x * horizontalPixelRatio,
        segment.b.y * verticalPixelRatio,
      );
    }
    context.stroke();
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

    if (!selected) {
      return;
    }
    context.fillStyle = HANDLE_FILL;
    context.strokeStyle = HANDLE_STROKE;
    context.lineWidth = Math.max(1, 1.5 * horizontalPixelRatio);
    for (const anchor of anchors) {
      context.beginPath();
      context.arc(
        anchor.x * horizontalPixelRatio,
        anchor.y * verticalPixelRatio,
        HANDLE_RADIUS * horizontalPixelRatio,
        0,
        Math.PI * 2,
      );
      context.fill();
      context.stroke();
    }
  }

  private measureOf(drawing: Drawing): MeasureAnnotation | null {
    if (drawing.tool !== "measure") {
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
