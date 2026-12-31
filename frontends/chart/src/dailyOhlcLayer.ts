/** 日内日线 OHLC 价位图层：每个 UTC 自然日画四条水平虚线。 */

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

import {
  buildDailyOhlcLevels,
  dailyOhlcSegments,
  type DailyOhlcLevel,
} from "./dailyOhlc.ts";
import { mapTimeToX } from "./timeAxis.ts";
import type { Bar, DailyOhlcBar } from "./types.ts";

/** 虚线节拍（CSS 像素）；绘制时按像素比缩放。 */
const DASH_PATTERN: readonly number[] = [5, 4];

class DailyOhlcPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApiBase<Time> | null = null;
  private series: ISeriesApi<"Candlestick", Time> | null = null;
  private requestUpdate: (() => void) | null = null;
  private bars: readonly Bar[] = [];
  private stepSeconds = 0;
  private levels: readonly DailyOhlcLevel[] = [];
  private visible = false;
  private readonly renderer: IPrimitivePaneRenderer;
  private readonly views: readonly IPrimitivePaneView[];

  constructor() {
    this.renderer = {
      draw: (target) => {
        if (this.visible) {
          this.paint(target);
        }
      },
    };
    this.views = [{ zOrder: () => "top", renderer: () => this.renderer }];
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.chart = param.chart;
    this.series = param.series as ISeriesApi<"Candlestick", Time>;
    this.requestUpdate = param.requestUpdate;
  }

  detached(): void {
    this.chart = null;
    this.series = null;
    this.requestUpdate = null;
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this.views;
  }

  setData(bars: readonly DailyOhlcBar[], interval: string): void {
    this.levels = buildDailyOhlcLevels(bars, interval);
    this.requestUpdate?.();
  }

  setTimeAxis(bars: readonly Bar[], stepSeconds: number): void {
    this.bars = bars;
    this.stepSeconds = stepSeconds;
    this.requestUpdate?.();
  }

  setVisible(visible: boolean): void {
    this.visible = visible;
    this.requestUpdate?.();
  }

  clear(): void {
    this.levels = [];
    this.requestUpdate?.();
  }

  private paint(target: CanvasRenderingTarget2D): void {
    const chart = this.chart;
    const series = this.series;
    if (chart === null || series === null || this.levels.length === 0) {
      return;
    }
    const timeScale = chart.timeScale();
    const viewportWidth = timeScale.width();
    if (viewportWidth <= 0) {
      return;
    }
    const barSpacing = timeScale.options().barSpacing;
    if (!Number.isFinite(barSpacing) || barSpacing <= 0) {
      return;
    }
    const range = timeScale.getVisibleRange();
    const from =
      range !== null && typeof range.from === "number" ? range.from : null;
    const to =
      range !== null && typeof range.to === "number" ? range.to : null;
    const levels =
      from === null || to === null
        ? this.levels
        : this.levels.filter(
            (level) => level.dayEnd > from && level.dayStart < to,
          );
    if (levels.length === 0) {
      return;
    }
    const lastBar = this.bars.at(-1);
    const lastBoundary =
      lastBar === undefined ? null : lastBar.time + this.stepSeconds;
    const priceToY = (price: number): number | null =>
      series.priceToCoordinate(price);

    target.useBitmapCoordinateSpace(
      ({ context, bitmapSize, horizontalPixelRatio, verticalPixelRatio }) => {
        context.lineWidth = Math.max(1, Math.round(horizontalPixelRatio));
        context.setLineDash(
          DASH_PATTERN.map((value) => value * horizontalPixelRatio),
        );
        context.lineCap = "butt";

        for (const level of levels) {
          const endBoundary =
            lastBoundary === null
              ? level.dayEnd
              : Math.min(level.dayEnd, lastBoundary);
          const startX = this.timeToX(level.dayStart);
          const endX = this.timeToX(endBoundary);
          if (startX === null || endX === null) {
            continue;
          }
          // mapTimeToX 落在 K 线中心，减去半根宽度覆盖该自然日的整段 K 线。
          const left = Math.min(startX, endX) - barSpacing / 2;
          const right = Math.max(startX, endX) - barSpacing / 2;
          if (right < 0 || left > viewportWidth) {
            continue;
          }
          const bitmapLeft = left * horizontalPixelRatio;
          const bitmapRight = right * horizontalPixelRatio;
          for (const segment of dailyOhlcSegments(level)) {
            const y = priceToY(segment.price);
            if (y === null) {
              continue;
            }
            const bitmapY = y * verticalPixelRatio;
            if (bitmapY < 0 || bitmapY > bitmapSize.height) {
              continue;
            }
            context.strokeStyle = segment.color;
            context.beginPath();
            context.moveTo(bitmapLeft, bitmapY);
            context.lineTo(bitmapRight, bitmapY);
            context.stroke();
          }
        }
      },
    );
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

/** 日内日线 OHLC 图层入口；由 `ChartView` 持有并按指标实例显隐。 */
export class DailyOhlcLayer {
  private readonly primitive = new DailyOhlcPrimitive();

  constructor(candles: ISeriesApi<"Candlestick">) {
    candles.attachPrimitive(this.primitive);
  }

  setData(bars: readonly DailyOhlcBar[], interval: string): void {
    this.primitive.setData(bars, interval);
  }

  setTimeAxis(bars: readonly Bar[], stepSeconds: number): void {
    this.primitive.setTimeAxis(bars, stepSeconds);
  }

  setVisible(visible: boolean): void {
    this.primitive.setVisible(visible);
  }

  clear(): void {
    this.primitive.clear();
  }
}
