/** 跨周期浮窗的全高时间选区带；主图二维矩形由 SelectionOverlay 负责。 */

import {
  type IChartApiBase,
  type IPrimitivePaneRenderer,
  type IPrimitivePaneView,
  type ISeriesApi,
  type ISeriesPrimitive,
  type Logical,
  type SeriesAttachedParameter,
  type Time,
} from "lightweight-charts";
import type { CanvasRenderingTarget2D } from "fancy-canvas";

const FILL = "rgba(56, 189, 248, 0.10)";
const BORDER = "rgba(56, 189, 248, 0.58)";

class SelectionPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApiBase<Time> | null = null;
  private requestUpdate: (() => void) | null = null;
  private from = -1;
  private to = -1;
  private readonly renderer: IPrimitivePaneRenderer;
  private readonly views: readonly IPrimitivePaneView[];

  constructor() {
    this.renderer = {
      draw: () => undefined,
      drawBackground: (target) => {
        this.paint(target);
      },
    };
    this.views = [
      {
        zOrder: () => "bottom",
        renderer: () => this.renderer,
      },
    ];
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.chart = param.chart;
    this.requestUpdate = param.requestUpdate;
  }

  detached(): void {
    this.chart = null;
    this.requestUpdate = null;
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this.views;
  }

  setRange(from: number, to: number): void {
    this.from = from;
    this.to = to;
    this.requestUpdate?.();
  }

  clear(): void {
    this.from = -1;
    this.to = -1;
    this.requestUpdate?.();
  }

  private paint(target: CanvasRenderingTarget2D): void {
    if (this.chart === null || this.from < 0 || this.to < this.from) {
      return;
    }
    const timeScale = this.chart.timeScale();
    const left = timeScale.logicalToCoordinate((this.from - 0.5) as Logical);
    const right = timeScale.logicalToCoordinate((this.to + 0.5) as Logical);
    if (left === null || right === null) {
      return;
    }
    target.useBitmapCoordinateSpace(
      ({ context, horizontalPixelRatio, bitmapSize }) => {
        const leftPx = left * horizontalPixelRatio;
        const widthPx = Math.max(1, (right - left) * horizontalPixelRatio);
        context.fillStyle = FILL;
        context.fillRect(leftPx, 0, widthPx, bitmapSize.height);
        context.strokeStyle = BORDER;
        context.lineWidth = Math.max(1, horizontalPixelRatio);
        context.strokeRect(leftPx, 0, widthPx, bitmapSize.height);
      },
    );
  }
}

export class SelectionLayer {
  private readonly primitive = new SelectionPrimitive();

  constructor(candles: ISeriesApi<"Candlestick">) {
    candles.attachPrimitive(this.primitive);
  }

  setRange(from: number, to: number): void {
    this.primitive.setRange(from, to);
  }

  clear(): void {
    this.primitive.clear();
  }
}
