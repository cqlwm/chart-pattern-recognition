/** 交易时段标注层：ICT killzone 背景带 + 最近亚洲区间高低点。 */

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
  clipSessionWindows,
  intradaySessionWindows,
  latestWindow,
  sessionHighLow,
  type SessionKind,
  type SessionRange,
  type SessionWindow,
} from "./sessions";
import { mapTimeToX } from "./timeAxis";
import type { Bar } from "./types";

const SESSION_FILLS: Readonly<Record<SessionKind, string>> = {
  asia: "rgba(88, 166, 255, 0.06)",
  london: "rgba(240, 185, 11, 0.05)",
  new_york: "rgba(38, 166, 154, 0.07)",
  london_close: "rgba(174, 184, 197, 0.03)",
};

const ASIA_HIGH_COLOR = "rgba(240, 185, 11, 0.65)";
const ASIA_LOW_COLOR = "rgba(88, 166, 255, 0.65)";
const TEXT_COLOR = "#d6dde7";
const FONT_FAMILY =
  "'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif";
const LABEL_MIN_WIDTH = 34;

class SessionPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApiBase<Time> | null = null;
  private series: ISeriesApi<"Candlestick", Time> | null = null;
  private requestUpdate: (() => void) | null = null;
  private bars: readonly Bar[] = [];
  private stepSeconds = 0;
  private windows: readonly SessionWindow[] = [];
  private asiaWindow: SessionWindow | null = null;
  private asiaRange: SessionRange | null = null;
  private visible = true;
  private showAsiaRange = true;
  private readonly backgroundRenderer: IPrimitivePaneRenderer;
  private readonly foregroundRenderer: IPrimitivePaneRenderer;
  private readonly views: readonly IPrimitivePaneView[];

  constructor() {
    this.backgroundRenderer = {
      draw: () => undefined,
      drawBackground: (target) => {
        if (this.visible) {
          this.paintBackground(target);
        }
      },
    };
    this.foregroundRenderer = {
      draw: (target) => {
        if (this.visible) {
          this.paintForeground(target);
        }
      },
    };
    this.views = [
      {
        zOrder: () => "bottom",
        renderer: () => this.backgroundRenderer,
      },
      {
        zOrder: () => "top",
        renderer: () => this.foregroundRenderer,
      },
    ];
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

  setData(bars: readonly Bar[], stepSeconds: number): void {
    this.bars = bars;
    this.stepSeconds = stepSeconds;
    const first = bars[0];
    const last = bars.at(-1);
    if (first === undefined || last === undefined) {
      this.windows = [];
      this.asiaWindow = null;
      this.asiaRange = null;
    } else {
      this.windows = intradaySessionWindows(first.time, last.time, stepSeconds);
      this.asiaWindow = latestWindow(this.windows, "asia", last.time);
      this.asiaRange =
        this.asiaWindow === null
          ? null
          : sessionHighLow(bars, this.asiaWindow);
    }
    this.requestUpdate?.();
  }

  setVisible(visible: boolean): void {
    this.visible = visible;
    this.requestUpdate?.();
  }

  setShowAsiaRange(show: boolean): void {
    this.showAsiaRange = show;
    this.requestUpdate?.();
  }

  private paintBackground(target: CanvasRenderingTarget2D): void {
    const windows = this.windowsInView();
    if (windows.length === 0) {
      return;
    }
    const viewportWidth = this.chart?.timeScale().width() ?? 0;
    if (viewportWidth <= 0) {
      return;
    }
    target.useBitmapCoordinateSpace(
      ({ context, bitmapSize, horizontalPixelRatio }) => {
        for (const window of windows) {
          const span = this.clampedSpan(window, viewportWidth);
          if (span === null) {
            continue;
          }
          context.fillStyle = SESSION_FILLS[window.kind];
          context.fillRect(
            span.left * horizontalPixelRatio,
            0,
            span.width * horizontalPixelRatio,
            bitmapSize.height,
          );
        }
      },
    );
  }

  private paintForeground(target: CanvasRenderingTarget2D): void {
    const chart = this.chart;
    const series = this.series;
    if (chart === null || series === null) {
      return;
    }
    const viewportWidth = chart.timeScale().width();
    if (viewportWidth <= 0) {
      return;
    }
    const windows = this.windowsInView();

    target.useBitmapCoordinateSpace(
      ({ context, bitmapSize, horizontalPixelRatio, verticalPixelRatio }) => {
        context.font = `${Math.round(11 * verticalPixelRatio)}px ${FONT_FAMILY}`;
        context.textAlign = "left";
        context.textBaseline = "bottom";
        context.fillStyle = TEXT_COLOR;
        for (const window of windows) {
          const span = this.clampedSpan(window, viewportWidth);
          if (span === null || span.width < LABEL_MIN_WIDTH) {
            continue;
          }
          context.fillText(
            window.label,
            (span.left + 4) * horizontalPixelRatio,
            bitmapSize.height - 6 * verticalPixelRatio,
          );
        }

        if (!this.showAsiaRange || this.asiaRange === null) {
          return;
        }
        const last = this.bars.at(-1);
        const startX =
          this.asiaWindow === null
            ? null
            : this.timeToX(this.asiaWindow.startTime);
        const endX = last === undefined ? null : this.timeToX(last.time);
        const highY = series.priceToCoordinate(this.asiaRange.high);
        const lowY = series.priceToCoordinate(this.asiaRange.low);
        if (startX === null || endX === null || highY === null || lowY === null) {
          return;
        }
        if (Math.max(startX, endX) < -40 || Math.min(startX, endX) > viewportWidth + 40) {
          return;
        }

        context.lineWidth = Math.max(1, horizontalPixelRatio);
        context.setLineDash([
          3 * horizontalPixelRatio,
          3 * horizontalPixelRatio,
        ]);
        context.strokeStyle = ASIA_HIGH_COLOR;
        this.strokeHorizontal(
          context,
          startX,
          endX,
          highY,
          horizontalPixelRatio,
          verticalPixelRatio,
        );
        context.strokeStyle = ASIA_LOW_COLOR;
        this.strokeHorizontal(
          context,
          startX,
          endX,
          lowY,
          horizontalPixelRatio,
          verticalPixelRatio,
        );
        context.setLineDash([]);

        const labelX = Math.min(
          Math.max(endX, 8),
          viewportWidth - 8,
        );
        context.fillStyle = TEXT_COLOR;
        context.textAlign = "right";
        context.textBaseline = "bottom";
        context.fillText(
          "亚洲高",
          (labelX - 4) * horizontalPixelRatio,
          (highY - 4) * verticalPixelRatio,
        );
        context.textBaseline = "top";
        context.fillText(
          "亚洲低",
          (labelX - 4) * horizontalPixelRatio,
          (lowY + 4) * verticalPixelRatio,
        );
        context.textAlign = "left";
      },
    );
  }

  private strokeHorizontal(
    context: CanvasRenderingContext2D,
    startX: number,
    endX: number,
    y: number,
    horizontalPixelRatio: number,
    verticalPixelRatio: number,
  ): void {
    context.beginPath();
    context.moveTo(startX * horizontalPixelRatio, y * verticalPixelRatio);
    context.lineTo(endX * horizontalPixelRatio, y * verticalPixelRatio);
    context.stroke();
  }

  private clampedSpan(
    window: SessionWindow,
    viewportWidth: number,
  ): { left: number; width: number } | null {
    const start = this.timeToX(window.startTime);
    const end = this.timeToX(window.endTime);
    if (start === null || end === null) {
      return null;
    }
    const left = Math.max(0, Math.min(start, end));
    const right = Math.min(viewportWidth, Math.max(start, end));
    if (right <= left) {
      return null;
    }
    return { left, width: right - left };
  }

  /** 当前视口内的窗口；视口未知时退回全量，避免整层消失。 */
  private windowsInView(): readonly SessionWindow[] {
    if (this.windows.length === 0) {
      return this.windows;
    }
    const range = this.chart?.timeScale().getVisibleRange();
    if (range === null || range === undefined) {
      return this.windows;
    }
    if (typeof range.from !== "number" || typeof range.to !== "number") {
      return this.windows;
    }
    return clipSessionWindows(this.windows, range.from, range.to);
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

/** 图表交易时段入口；时区固定为纽约，数据由前端从 K 线时间推导。 */
export class SessionLayer {
  private readonly primitive = new SessionPrimitive();

  constructor(candles: ISeriesApi<"Candlestick">) {
    candles.attachPrimitive(this.primitive);
  }

  setData(bars: readonly Bar[], stepSeconds: number): void {
    this.primitive.setData(bars, stepSeconds);
  }

  setVisible(visible: boolean): void {
    this.primitive.setVisible(visible);
  }

  setShowAsiaRange(show: boolean): void {
    this.primitive.setShowAsiaRange(show);
  }

  clear(): void {
    this.primitive.setData([], 0);
  }
}
