/** 结构健康度背景带：按 SHI 等级给每根 K 线着色；只做标注，不产生信号。 */

import type {
  IChartApiBase,
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  SeriesAttachedParameter,
  Time,
  UTCTimestamp,
} from "lightweight-charts";
import type { CanvasRenderingTarget2D } from "fancy-canvas";

import { mapTimeToX } from "./timeAxis.ts";
import type { Bar, StructureGrade, StructureHealthPoint } from "./types.ts";

const GRADE_FILLS: Readonly<Record<StructureGrade, string | null>> = {
  pending: null,
  invalid: "rgba(139, 148, 169, 0.05)",
  healthy: "rgba(63, 185, 80, 0.07)",
  watch: "rgba(240, 185, 11, 0.07)",
  alert: "rgba(255, 123, 114, 0.09)",
  failed: "rgba(218, 54, 51, 0.12)",
};

class StructureHealthPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApiBase<Time> | null = null;
  private bars: readonly Bar[] = [];
  private points: readonly StructureHealthPoint[] = [];
  private stepSeconds = 0;
  private visible = false;
  private requestUpdate: (() => void) | null = null;
  private readonly renderer: IPrimitivePaneRenderer;
  private readonly views: readonly IPrimitivePaneView[];

  constructor() {
    this.renderer = {
      draw: () => undefined,
      drawBackground: (target) => {
        if (this.visible) {
          this.paint(target);
        }
      },
    };
    this.views = [{ zOrder: () => "bottom", renderer: () => this.renderer }];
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

  setData(
    bars: readonly Bar[],
    points: readonly StructureHealthPoint[],
    stepSeconds: number,
  ): void {
    this.bars = bars;
    this.points = points;
    this.stepSeconds = stepSeconds;
    this.requestUpdate?.();
  }

  setVisible(visible: boolean): void {
    this.visible = visible;
    this.requestUpdate?.();
  }

  private paint(target: CanvasRenderingTarget2D): void {
    const chart = this.chart;
    if (chart === null || this.bars.length === 0) {
      return;
    }
    const viewportWidth = chart.timeScale().width();
    if (viewportWidth <= 0) {
      return;
    }
    const spacing = chart.timeScale().options().barSpacing;
    if (!Number.isFinite(spacing) || spacing <= 0) {
      return;
    }
    const range = chart.timeScale().getVisibleRange();
    const from =
      range !== null && typeof range.from === "number" ? range.from : null;
    const to = range !== null && typeof range.to === "number" ? range.to : null;
    const start = this.indexAtOrAfter(from);
    const end = this.indexAtOrBefore(to);
    if (end < start) {
      return;
    }

    target.useBitmapCoordinateSpace(
      ({ context, bitmapSize, horizontalPixelRatio }) => {
        for (let index = start; index <= end; index += 1) {
          const point = this.points[index];
          if (point === undefined) {
            continue;
          }
          const fill = GRADE_FILLS[point.grade];
          if (fill === null) {
            continue;
          }
          const x = this.timeToX(point.time);
          if (x === null || x < -spacing || x > viewportWidth + spacing) {
            continue;
          }
          context.fillStyle = fill;
          context.fillRect(
            (x - spacing / 2) * horizontalPixelRatio,
            0,
            spacing * horizontalPixelRatio,
            bitmapSize.height,
          );
        }
      },
    );
  }

  private indexAtOrAfter(time: number | null): number {
    if (time === null) {
      return 0;
    }
    let low = 0;
    let high = this.points.length - 1;
    while (low < high) {
      const mid = Math.floor((low + high) / 2);
      const point = this.points[mid];
      if (point !== undefined && point.time < time) {
        low = mid + 1;
      } else {
        high = mid;
      }
    }
    return low;
  }

  private indexAtOrBefore(time: number | null): number {
    if (time === null) {
      return this.points.length - 1;
    }
    let low = 0;
    let high = this.points.length - 1;
    while (low < high) {
      const mid = Math.ceil((low + high) / 2);
      const point = this.points[mid];
      if (point !== undefined && point.time <= time) {
        low = mid;
      } else {
        high = mid - 1;
      }
    }
    return low;
  }

  private timeToX(time: number): number | null {
    const chart = this.chart;
    if (chart === null || this.bars.length === 0 || this.stepSeconds <= 0) {
      return null;
    }
    return mapTimeToX(
      time,
      this.bars,
      this.stepSeconds,
      chart.timeScale().options().barSpacing,
      (barTime) =>
        chart.timeScale().timeToCoordinate(barTime as UTCTimestamp),
    );
  }
}

/** 结构健康度图层入口。 */
export class StructureHealthLayer {
  private readonly primitive = new StructureHealthPrimitive();

  constructor(candles: ISeriesApi<"Candlestick">) {
    candles.attachPrimitive(this.primitive);
  }

  setData(
    bars: readonly Bar[],
    points: readonly StructureHealthPoint[],
    stepSeconds: number,
  ): void {
    this.primitive.setData(bars, points, stepSeconds);
  }

  setVisible(visible: boolean): void {
    this.primitive.setVisible(visible);
  }

  clear(): void {
    this.primitive.setData([], [], 0);
  }
}
