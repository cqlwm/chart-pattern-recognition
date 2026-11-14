/**
 * 复盘叠加层：持仓区间背景带 + 入场/出场 + MAE/MFE 虚线。
 *
 * 用 series primitive 而不是 DOM 覆盖层，缩放/平移/容器尺寸变化都由
 * lightweight-charts 重绘，避免 autoSize 下 DOM 坐标与价格轴宽度漂移。
 */

import type {
  IChartApi,
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  SeriesAttachedParameter,
  Time,
  UTCTimestamp,
} from "lightweight-charts";
import type { CanvasRenderingTarget2D } from "fancy-canvas";

import { formatPrice } from "./priceFormat";
import type { ReviewSide } from "./types";

const BAND_FILL = "rgba(125, 211, 252, 0.07)";
const BAND_BORDER = "rgba(125, 211, 252, 0.28)";
const ENTRY_COLOR = "#7dd3fc";
const EXIT_COLOR = "#8b97a6";
const MFE_COLOR = "#26a69a";
const MAE_COLOR = "#ef5350";
const LABEL_BG = "rgba(7, 9, 13, 0.84)";
const LABEL_BORDER = "rgba(255, 255, 255, 0.10)";
const FONT_FAMILY = "'IBM Plex Mono', 'SFMono-Regular', Consolas, monospace";

export interface ReviewOverlay {
  entryTime: number;
  exitTime: number;
  entryPrice: number;
  exitPrice: number;
  side: ReviewSide;
  leverage: number;
  holdHours: number;
  pnl: number;
  mfePct: number | null;
  maePct: number | null;
}

class ReviewPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApi | null = null;
  private series: ISeriesApi<"Candlestick"> | null = null;
  private requestUpdate: (() => void) | null = null;
  private overlay: ReviewOverlay | null = null;
  private readonly backgroundRenderer: IPrimitivePaneRenderer;
  private readonly foregroundRenderer: IPrimitivePaneRenderer;
  private readonly views: readonly IPrimitivePaneView[];

  constructor(private readonly priceDigits: () => number) {
    this.backgroundRenderer = {
      draw: () => undefined,
      drawBackground: (target) => {
        this.paintBackground(target);
      },
    };
    this.foregroundRenderer = {
      draw: (target) => {
        this.paintForeground(target);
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
    this.series = param.series as ISeriesApi<"Candlestick">;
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

  setOverlay(overlay: ReviewOverlay | null): void {
    this.overlay = overlay;
    this.requestUpdate?.();
  }

  private timeToX(time: number): number | null {
    if (this.chart === null) {
      return null;
    }
    return this.chart.timeScale().timeToCoordinate(time as UTCTimestamp);
  }

  private priceToY(price: number): number | null {
    return this.series?.priceToCoordinate(price) ?? null;
  }

  private paintBackground(target: CanvasRenderingTarget2D): void {
    const overlay = this.overlay;
    if (overlay === null) {
      return;
    }
    const entryX = this.timeToX(overlay.entryTime);
    const exitX = this.timeToX(overlay.exitTime);
    if (entryX === null || exitX === null) {
      return;
    }
    target.useBitmapCoordinateSpace(
      ({ context, horizontalPixelRatio, bitmapSize }) => {
        const left = Math.min(entryX, exitX) * horizontalPixelRatio;
        const right = Math.max(entryX, exitX) * horizontalPixelRatio;
        const width = Math.max(1, right - left);
        context.fillStyle = BAND_FILL;
        context.fillRect(left, 0, width, bitmapSize.height);
        context.strokeStyle = BAND_BORDER;
        context.lineWidth = Math.max(1, horizontalPixelRatio);
        context.strokeRect(left, 0, width, bitmapSize.height);
      },
    );
  }

  private paintForeground(target: CanvasRenderingTarget2D): void {
    const overlay = this.overlay;
    if (overlay === null) {
      return;
    }
    const entryX = this.timeToX(overlay.entryTime);
    const exitX = this.timeToX(overlay.exitTime);
    const entryY = this.priceToY(overlay.entryPrice);
    const exitY = this.priceToY(overlay.exitPrice);
    if (entryX === null || exitX === null || entryY === null || exitY === null) {
      return;
    }

    target.useBitmapCoordinateSpace(
      ({ context, horizontalPixelRatio, verticalPixelRatio, bitmapSize }) => {
        const ratio = Math.max(horizontalPixelRatio, verticalPixelRatio);
        const left = Math.min(entryX, exitX) * horizontalPixelRatio;
        const right = Math.max(entryX, exitX) * horizontalPixelRatio;
        const entryPx = entryX * horizontalPixelRatio;
        const exitPx = exitX * horizontalPixelRatio;
        const entryPy = entryY * verticalPixelRatio;
        const exitPy = exitY * verticalPixelRatio;
        const lineWidth = Math.max(1, ratio);

        context.save();
        context.lineWidth = lineWidth;
        context.strokeStyle = ENTRY_COLOR;
        context.setLineDash([4 * ratio, 4 * ratio]);
        context.beginPath();
        context.moveTo(entryPx, 0);
        context.lineTo(entryPx, bitmapSize.height);
        context.stroke();
        context.strokeStyle = EXIT_COLOR;
        context.beginPath();
        context.moveTo(exitPx, 0);
        context.lineTo(exitPx, bitmapSize.height);
        context.stroke();

        context.setLineDash([4 * ratio, 4 * ratio]);
        context.strokeStyle = ENTRY_COLOR;
        context.beginPath();
        context.moveTo(left, entryPy);
        context.lineTo(right, entryPy);
        context.stroke();
        context.strokeStyle = EXIT_COLOR;
        context.beginPath();
        context.moveTo(left, exitPy);
        context.lineTo(right, exitPy);
        context.stroke();

        const direction = overlay.side === "LONG" ? 1 : -1;
        if (overlay.mfePct !== null) {
          const price =
            overlay.entryPrice * (1 + (direction * overlay.mfePct) / 100);
          this.drawLevel(
            context,
            price,
            left,
            right,
            MFE_COLOR,
            `MFE ${signedPercent(overlay.mfePct)}`,
            ratio,
            verticalPixelRatio,
            bitmapSize.width,
          );
        }
        if (overlay.maePct !== null) {
          const price =
            overlay.entryPrice * (1 + (direction * overlay.maePct) / 100);
          this.drawLevel(
            context,
            price,
            left,
            right,
            MAE_COLOR,
            `MAE ${signedPercent(overlay.maePct)}`,
            ratio,
            verticalPixelRatio,
            bitmapSize.width,
          );
        }

        const digits = this.priceDigits();
        this.drawLabel(
          context,
          `入 ${formatPrice(overlay.entryPrice, digits)}`,
          left + 6 * ratio,
          entryPy - 9 * ratio,
          ENTRY_COLOR,
          "left",
          ratio,
        );
        this.drawLabel(
          context,
          `出 ${formatPrice(overlay.exitPrice, digits)}`,
          right - 6 * ratio,
          exitPy + 15 * ratio,
          EXIT_COLOR,
          "right",
          ratio,
        );
        this.drawLabel(
          context,
          `${overlay.side === "LONG" ? "多" : "空"} ${overlay.leverage}x · ` +
            `${formatHold(overlay.holdHours)} · ${signedMoney(overlay.pnl)}`,
          left + 6 * ratio,
          16 * ratio,
          ENTRY_COLOR,
          "left",
          ratio,
        );

        context.fillStyle = ENTRY_COLOR;
        context.beginPath();
        context.arc(entryPx, entryPy, 3.2 * ratio, 0, Math.PI * 2);
        context.fill();
        context.fillStyle = EXIT_COLOR;
        context.fillRect(exitPx - 2.6 * ratio, exitPy - 2.6 * ratio, 5.2 * ratio, 5.2 * ratio);
        context.restore();
      },
    );
  }

  private drawLevel(
    context: CanvasRenderingContext2D,
    price: number,
    left: number,
    right: number,
    color: string,
    text: string,
    ratio: number,
    verticalPixelRatio: number,
    bitmapWidth: number,
  ): void {
    const y = this.priceToY(price);
    if (y === null) {
      return;
    }
    const py = y * verticalPixelRatio;
    context.strokeStyle = color;
    context.setLineDash([3 * ratio, 3 * ratio]);
    context.beginPath();
    context.moveTo(left, py);
    context.lineTo(right, py);
    context.stroke();
    this.drawLabel(
      context,
      text,
      Math.min(right - 6 * ratio, bitmapWidth - 6 * ratio),
      py - 8 * ratio,
      color,
      "right",
      ratio,
    );
  }

  private drawLabel(
    context: CanvasRenderingContext2D,
    text: string,
    x: number,
    y: number,
    color: string,
    anchor: "left" | "right",
    ratio: number,
  ): void {
    context.font = `${11 * ratio}px ${FONT_FAMILY}`;
    const width = context.measureText(text).width;
    const padding = 4 * ratio;
    const height = 15 * ratio;
    const left = anchor === "left" ? x : x - width - padding * 2;
    const top = y - height / 2;
    context.fillStyle = LABEL_BG;
    context.fillRect(left, top, width + padding * 2, height);
    context.strokeStyle = LABEL_BORDER;
    context.lineWidth = Math.max(1, ratio * 0.6);
    context.strokeRect(left, top, width + padding * 2, height);
    context.fillStyle = color;
    context.textBaseline = "middle";
    context.fillText(text, left + padding, y);
  }
}

/** 挂在主图蜡烛系列上的复盘叠加层。 */
export class ReviewLayer {
  private readonly primitive: ReviewPrimitive;

  constructor(candles: ISeriesApi<"Candlestick">, priceDigits: () => number) {
    this.primitive = new ReviewPrimitive(priceDigits);
    candles.attachPrimitive(this.primitive);
  }

  setOverlay(overlay: ReviewOverlay | null): void {
    this.primitive.setOverlay(overlay);
  }

  clear(): void {
    this.primitive.setOverlay(null);
  }
}

function signedPercent(value: number): string {
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(2)}%`;
}

function signedMoney(value: number): string {
  const sign = value > 0 ? "+" : "";
  return `${sign}${Math.round(value).toLocaleString("en-US")}`;
}

function formatHold(hours: number): string {
  if (hours < 1) {
    return `${Math.max(1, Math.round(hours * 60))}m`;
  }
  if (hours < 24) {
    return `${hours.toFixed(1)}h`;
  }
  return `${(hours / 24).toFixed(1)}d`;
}
