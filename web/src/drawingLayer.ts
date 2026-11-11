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

const DEFAULT_COLOR = "#7dd3fc";
const SELECTED_COLOR = "#f0f3f6";
const DRAFT_COLOR = "rgba(125, 211, 252, 0.62)";
const HANDLE_FILL = "#0b1016";
const HANDLE_STROKE = "#7dd3fc";
const LINE_WIDTH = 1.5;
const HANDLE_RADIUS = 4;

export interface DrawingRenderState {
  drawings: readonly Drawing[];
  selectedId: string | null;
  draft: Drawing | null;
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
