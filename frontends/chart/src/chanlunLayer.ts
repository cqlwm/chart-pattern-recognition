/** 缠论中枢图层：每个指标实例一个 primitive，绘制 [ZD, ZG] 区间矩形。 */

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

import type { ChanlunZhongshu } from "./types.ts";

const DEFAULT_STROKE = "rgba(232, 121, 249, 0.55)";
const DEFAULT_FILL = "rgba(232, 121, 249, 0.08)";

class ChanlunPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApiBase<Time> | null = null;
  private series: ISeriesApi<"Candlestick", Time> | null = null;
  private requestUpdate: (() => void) | null = null;
  private zhongshus: readonly ChanlunZhongshu[] = [];
  private strokeColor = DEFAULT_STROKE;
  private fillColor = DEFAULT_FILL;
  private readonly renderer: IPrimitivePaneRenderer;
  private readonly views: readonly IPrimitivePaneView[];

  constructor() {
    this.renderer = {
      draw: () => undefined,
      drawBackground: (target) => {
        this.paint(target);
      },
    };
    this.views = [{ zOrder: () => "bottom", renderer: () => this.renderer }];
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

  setData(zhongshus: readonly ChanlunZhongshu[]): void {
    this.zhongshus = zhongshus;
    this.requestUpdate?.();
  }

  setStyle(strokeColor: string, fillColor: string): void {
    this.strokeColor = strokeColor;
    this.fillColor = fillColor;
    this.requestUpdate?.();
  }

  private paint(target: CanvasRenderingTarget2D): void {
    const chart = this.chart;
    const series = this.series;
    if (chart === null || series === null || this.zhongshus.length === 0) {
      return;
    }
    const timeScale = chart.timeScale();
    const priceToY = (price: number): number | null =>
      series.priceToCoordinate(price);
    target.useBitmapCoordinateSpace(
      ({ context, horizontalPixelRatio, verticalPixelRatio }) => {
        context.lineWidth = Math.max(1, Math.round(horizontalPixelRatio));
        context.setLineDash([]);
        for (const zhongshu of this.zhongshus) {
          const left = timeScale.timeToCoordinate(
            zhongshu.start_time as UTCTimestamp,
          );
          const right = timeScale.timeToCoordinate(
            zhongshu.end_time as UTCTimestamp,
          );
          const top = priceToY(zhongshu.zg);
          const bottom = priceToY(zhongshu.zd);
          if (left === null || right === null || top === null || bottom === null) {
            continue;
          }
          const x = Math.min(Number(left), Number(right)) * horizontalPixelRatio;
          const width = Math.max(
            1,
            Math.abs(Number(right) - Number(left)) * horizontalPixelRatio,
          );
          const y = Math.min(Number(top), Number(bottom)) * verticalPixelRatio;
          const height = Math.max(
            1,
            Math.abs(Number(bottom) - Number(top)) * verticalPixelRatio,
          );
          context.fillStyle = this.fillColor;
          context.fillRect(x, y, width, height);
          context.strokeStyle = this.strokeColor;
          context.strokeRect(x, y, width, height);
        }
      },
    );
  }
}

/** 单个缠论实例的中枢矩形入口；由 `ChartView` 按实例创建与销毁。 */
export class ChanlunLayer {
  private readonly primitive = new ChanlunPrimitive();
  private readonly candles: ISeriesApi<"Candlestick">;

  constructor(candles: ISeriesApi<"Candlestick">) {
    this.candles = candles;
    candles.attachPrimitive(this.primitive);
  }

  setData(zhongshus: readonly ChanlunZhongshu[]): void {
    this.primitive.setData(zhongshus);
  }

  setStyle(strokeColor: string, fillColor: string): void {
    this.primitive.setStyle(strokeColor, fillColor);
  }

  destroy(): void {
    this.candles.detachPrimitive(this.primitive);
  }
}
