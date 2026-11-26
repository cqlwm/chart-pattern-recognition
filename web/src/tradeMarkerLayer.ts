/**
 * 交易台订单圆标图层：B / S / C / H 画在 canvas 上，文字位于圆内。
 *
 * 内置 series marker 的 text 只能画在图形外侧，无法满足「字母在圆内」；
 * 这里用 series primitive 自行绘制，并复用 `buildTradeBadges` 的纯规格。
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

import { buildTradeBadges, type TradeBadge } from "./tradeMarkers.ts";
import type { Bar, BacktestOpenPosition, BacktestTrade } from "./types.ts";

const RADIUS = 4.5;
const OFFSET = 3;
const GAP = 2;
const RING_COLOR = "rgba(7, 9, 13, 0.88)";
const TEXT_COLOR = "#ffffff";
const FONT_FAMILY =
  "'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif";

export interface TradeMarkerOverlay {
  trades: readonly BacktestTrade[];
  openPositions: readonly BacktestOpenPosition[];
  visible: boolean;
}

class TradeMarkerPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApi | null = null;
  private series: ISeriesApi<"Candlestick"> | null = null;
  private requestUpdate: (() => void) | null = null;
  private overlay: TradeMarkerOverlay | null = null;
  private barsByTime = new Map<number, Bar>();
  private badges: readonly TradeBadge[] = [];
  private readonly views: readonly IPrimitivePaneView[];
  private readonly renderer: IPrimitivePaneRenderer;

  constructor() {
    this.renderer = {
      draw: (target) => this.paint(target),
    };
    this.views = [
      {
        zOrder: () => "top",
        renderer: () => this.renderer,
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

  setOverlay(overlay: TradeMarkerOverlay | null): void {
    this.overlay = overlay;
    this.rebuild();
  }

  setBars(bars: readonly Bar[]): void {
    this.barsByTime = new Map(bars.map((bar) => [bar.time, bar]));
    this.rebuild();
  }

  private rebuild(): void {
    const overlay = this.overlay;
    if (overlay === null || !overlay.visible || this.barsByTime.size === 0) {
      this.badges = [];
    } else {
      this.badges = buildTradeBadges(
        overlay,
        new Set(this.barsByTime.keys()),
      );
    }
    this.requestUpdate?.();
  }

  private paint(target: CanvasRenderingTarget2D): void {
    const chart = this.chart;
    const series = this.series;
    if (chart === null || series === null || this.badges.length === 0) {
      return;
    }
    target.useBitmapCoordinateSpace(
      ({ context, bitmapSize, horizontalPixelRatio, verticalPixelRatio }) => {
        const ratio = Math.max(horizontalPixelRatio, verticalPixelRatio);
        const radius = RADIUS * ratio;
        const offset = OFFSET * ratio;
        const gap = GAP * ratio;
        context.font = `700 ${7 * ratio}px ${FONT_FAMILY}`;
        context.textAlign = "center";
        context.textBaseline = "middle";
        context.lineWidth = Math.max(1, ratio);
        context.strokeStyle = RING_COLOR;

        for (const badge of this.badges) {
          const x = chart
            .timeScale()
            .timeToCoordinate(badge.time as UTCTimestamp);
          if (x === null) {
            continue;
          }
          const bar = this.barsByTime.get(badge.time);
          if (bar === undefined) {
            continue;
          }
          const anchor = series.priceToCoordinate(
            badge.place === "below" ? bar.low : bar.high,
          );
          if (anchor === null) {
            continue;
          }
          const centerX = x * horizontalPixelRatio;
          if (centerX < -radius * 2 || centerX > bitmapSize.width + radius * 2) {
            continue;
          }
          const direction = badge.place === "below" ? 1 : -1;
          const centerY =
            anchor * verticalPixelRatio +
            direction * (radius + offset + badge.stack * (radius * 2 + gap));
          const clampedY = Math.min(
            Math.max(centerY, radius + 1),
            bitmapSize.height - radius - 1,
          );

          context.beginPath();
          context.arc(centerX, clampedY, radius, 0, Math.PI * 2);
          context.fillStyle = badge.color;
          context.fill();
          context.stroke();
          context.fillStyle = TEXT_COLOR;
          context.fillText(badge.glyph, centerX, clampedY + 0.5 * ratio);
        }
      },
    );
  }
}

/** 挂在主图蜡烛系列上的交易台订单圆标图层。 */
export class TradeMarkerLayer {
  private readonly primitive = new TradeMarkerPrimitive();

  constructor(candles: ISeriesApi<"Candlestick">) {
    candles.attachPrimitive(this.primitive);
  }

  setOverlay(overlay: TradeMarkerOverlay | null): void {
    this.primitive.setOverlay(overlay);
  }

  setBars(bars: readonly Bar[]): void {
    this.primitive.setBars(bars);
  }
}
