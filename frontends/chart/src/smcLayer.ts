/** SMC 结构标注层：dealing range 色带、BOS/CHoCH 线、未扫流动性虚线。 */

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

import type { SmcData, SmcStructureEvent } from "./types";

const PREMIUM_COLOR = "rgba(239, 83, 80, 0.09)";
const DISCOUNT_COLOR = "rgba(38, 166, 154, 0.09)";
const EQUILIBRIUM_COLOR = "rgba(214, 221, 231, 0.45)";
const BULLISH_COLOR = "#3fb950";
const BEARISH_COLOR = "#ef5350";
const LIQUIDITY_HIGH_COLOR = "rgba(240, 185, 11, 0.6)";
const LIQUIDITY_LOW_COLOR = "rgba(88, 166, 255, 0.6)";
const TEXT_COLOR = "#d6dde7";
const FONT_FAMILY =
  "'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif";
const LABEL_MIN_BAR_SPACING = 4;

class SmcPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApiBase<Time> | null = null;
  private series: ISeriesApi<"Candlestick", Time> | null = null;
  private requestUpdate: (() => void) | null = null;
  private data: SmcData | null = null;
  private lastBarTime: number | null = null;
  private visible = true;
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

  setData(data: SmcData | null, lastBarTime: number | null): void {
    this.data = data;
    this.lastBarTime = lastBarTime;
    this.requestUpdate?.();
  }

  setVisible(visible: boolean): void {
    this.visible = visible;
    this.requestUpdate?.();
  }

  private paintBackground(target: CanvasRenderingTarget2D): void {
    const range = this.data?.dealing_range;
    if (range === undefined || range === null) {
      return;
    }
    const left = this.timeToX(range.start_time);
    const right = this.timeToX(range.end_time);
    const yHigh = this.priceToY(range.high);
    const yLow = this.priceToY(range.low);
    const yEquilibrium = this.priceToY(range.equilibrium);
    if (
      left === null ||
      right === null ||
      yHigh === null ||
      yLow === null ||
      yEquilibrium === null
    ) {
      return;
    }

    target.useBitmapCoordinateSpace(
      ({ context, horizontalPixelRatio, verticalPixelRatio }) => {
        const x = Math.min(left, right) * horizontalPixelRatio;
        const width = Math.max(1, Math.abs(right - left) * horizontalPixelRatio);
        const premiumTop = yHigh * verticalPixelRatio;
        const premiumBottom = yEquilibrium * verticalPixelRatio;
        const discountTop = yEquilibrium * verticalPixelRatio;
        const discountBottom = yLow * verticalPixelRatio;

        context.fillStyle = PREMIUM_COLOR;
        context.fillRect(
          x,
          Math.min(premiumTop, premiumBottom),
          width,
          Math.max(1, Math.abs(premiumBottom - premiumTop)),
        );
        context.fillStyle = DISCOUNT_COLOR;
        context.fillRect(
          x,
          Math.min(discountTop, discountBottom),
          width,
          Math.max(1, Math.abs(discountBottom - discountTop)),
        );

        context.strokeStyle = EQUILIBRIUM_COLOR;
        context.lineWidth = Math.max(1, horizontalPixelRatio);
        context.setLineDash([4 * horizontalPixelRatio, 3 * horizontalPixelRatio]);
        context.beginPath();
        context.moveTo(x, yEquilibrium * verticalPixelRatio);
        context.lineTo(x + width, yEquilibrium * verticalPixelRatio);
        context.stroke();
        context.setLineDash([]);
      },
    );
  }

  private paintForeground(target: CanvasRenderingTarget2D): void {
    const data = this.data;
    if (data === null) {
      return;
    }
    const barSpacing = this.chart?.timeScale().options().barSpacing ?? 0;
    const showLabels = barSpacing >= LABEL_MIN_BAR_SPACING;
    const viewportWidth = this.chart?.timeScale().width() ?? 0;

    target.useBitmapCoordinateSpace(
      ({ context, horizontalPixelRatio, verticalPixelRatio }) => {
        context.lineWidth = Math.max(1, horizontalPixelRatio);
        context.font = `${Math.round(11 * verticalPixelRatio)}px ${FONT_FAMILY}`;
        context.textBaseline = "middle";

        for (const event of data.structure) {
          this.paintStructureEvent(
            context,
            event,
            horizontalPixelRatio,
            verticalPixelRatio,
            viewportWidth,
            showLabels,
          );
        }
        for (const pool of data.liquidity) {
          this.paintLiquidity(
            context,
            pool,
            horizontalPixelRatio,
            verticalPixelRatio,
            viewportWidth,
            showLabels,
          );
        }
        context.setLineDash([]);
      },
    );
  }

  private paintStructureEvent(
    context: CanvasRenderingContext2D,
    event: SmcStructureEvent,
    horizontalPixelRatio: number,
    verticalPixelRatio: number,
    viewportWidth: number,
    showLabels: boolean,
  ): void {
    const startX = this.timeToX(event.level_time);
    const endX = this.timeToX(event.time);
    const startY = this.priceToY(event.level_price);
    const endY = this.priceToY(event.break_price);
    if (startX === null || endX === null || startY === null || endY === null) {
      return;
    }

    const color = event.direction === "bearish" ? BEARISH_COLOR : BULLISH_COLOR;
    context.strokeStyle = color;
    context.fillStyle = color;
    context.setLineDash(
      event.kind === "choch"
        ? [5 * horizontalPixelRatio, 4 * horizontalPixelRatio]
        : [],
    );
    context.beginPath();
    context.moveTo(startX * horizontalPixelRatio, startY * verticalPixelRatio);
    context.lineTo(endX * horizontalPixelRatio, endY * verticalPixelRatio);
    context.stroke();

    if (!showLabels || endX < -40 || endX > viewportWidth + 40) {
      return;
    }
    const label = event.kind === "choch" ? "CHoCH" : "BOS";
    context.fillStyle = TEXT_COLOR;
    context.fillText(
      label,
      (endX + 4) * horizontalPixelRatio,
      (endY - 8) * verticalPixelRatio,
    );
    context.fillStyle = color;
    context.beginPath();
    context.arc(
      endX * horizontalPixelRatio,
      endY * verticalPixelRatio,
      2 * horizontalPixelRatio,
      0,
      Math.PI * 2,
    );
    context.fill();
  }

  private paintLiquidity(
    context: CanvasRenderingContext2D,
    pool: SmcData["liquidity"][number],
    horizontalPixelRatio: number,
    verticalPixelRatio: number,
    viewportWidth: number,
    showLabels: boolean,
  ): void {
    const endTime = pool.swept_time ?? this.lastBarTime;
    const startX = this.timeToX(pool.confirm_time);
    const endX = endTime === null ? null : this.timeToX(endTime);
    const y = this.priceToY(pool.price);
    if (startX === null || endX === null || y === null) {
      return;
    }
    if (endX < -40 || startX > viewportWidth + 40) {
      return;
    }

    const color =
      pool.kind === "equal_highs" || pool.kind === "swing_high"
        ? LIQUIDITY_HIGH_COLOR
        : LIQUIDITY_LOW_COLOR;
    context.strokeStyle = color;
    context.setLineDash([2 * horizontalPixelRatio, 4 * horizontalPixelRatio]);
    context.beginPath();
    context.moveTo(startX * horizontalPixelRatio, y * verticalPixelRatio);
    context.lineTo(endX * horizontalPixelRatio, y * verticalPixelRatio);
    context.stroke();

    if (!showLabels || pool.member_count < 2) {
      return;
    }
    const label = pool.kind === "equal_highs" ? "EQH" : "EQL";
    context.fillStyle = TEXT_COLOR;
    context.textAlign = "right";
    context.fillText(
      label,
      (endX - 4) * horizontalPixelRatio,
      (y - 6) * verticalPixelRatio,
    );
    context.textAlign = "start";
  }

  private timeToX(time: number): number | null {
    return this.chart?.timeScale().timeToCoordinate(time as UTCTimestamp) ?? null;
  }

  private priceToY(price: number): number | null {
    return this.series?.priceToCoordinate(price) ?? null;
  }
}

/** 图表 SMC 标注入口；数据由 `/api/chart` 的 `smc` 字段提供。 */
export class SmcLayer {
  private readonly primitive = new SmcPrimitive();

  constructor(candles: ISeriesApi<"Candlestick">) {
    candles.attachPrimitive(this.primitive);
  }

  setData(data: SmcData | null, lastBarTime: number | null): void {
    this.primitive.setData(data, lastBarTime);
  }

  setVisible(visible: boolean): void {
    this.primitive.setVisible(visible);
  }

  clear(): void {
    this.primitive.setData(null, null);
  }
}
