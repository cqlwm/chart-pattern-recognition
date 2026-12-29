/**
 * 逐笔筹码峰图层：每个趋势通道实例一个 primitive。
 *
 * 沿 ZigZag 每一笔的横向区间（start_time → end_time）在该笔的价格带内画
 * 横向筹码柱：柱长 = 该格成交量（归一化到所有笔的最大单格成交量），
 * 方向向上（LOW→HIGH）用绿色、向下用红色；最高密集格（POC）更亮并画一条
 * POC 细横线；未确认末笔降透明度并用虚线画 POC。
 */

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

import type { TrendChannelLegChip } from "./types.ts";

const UP_FILL = "rgba(38, 166, 154, 0.28)";
const DOWN_FILL = "rgba(239, 83, 80, 0.26)";
const UP_POC_FILL = "rgba(38, 166, 154, 0.62)";
const DOWN_POC_FILL = "rgba(239, 83, 80, 0.58)";
const UP_POC_LINE = "rgba(38, 166, 154, 0.95)";
const DOWN_POC_LINE = "rgba(239, 83, 80, 0.92)";
const UNCONFIRMED_ALPHA = 0.45;

class LegChipPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApiBase<Time> | null = null;
  private series: ISeriesApi<"Candlestick", Time> | null = null;
  private requestUpdate: (() => void) | null = null;
  private legs: readonly TrendChannelLegChip[] = [];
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

  setData(legs: readonly TrendChannelLegChip[]): void {
    this.legs = legs;
    this.requestUpdate?.();
  }

  private paint(target: CanvasRenderingTarget2D): void {
    const chart = this.chart;
    const series = this.series;
    if (chart === null || series === null || this.legs.length === 0) {
      return;
    }
    let maxBinVolume = 0;
    for (const leg of this.legs) {
      for (const bin of leg.bins) {
        maxBinVolume = Math.max(maxBinVolume, bin.weight * leg.total_volume);
      }
    }
    if (!(maxBinVolume > 0)) {
      return;
    }
    const timeScale = chart.timeScale();
    const priceToY = (price: number): number | null =>
      series.priceToCoordinate(price);
    target.useBitmapCoordinateSpace(
      ({ context, horizontalPixelRatio, verticalPixelRatio }) => {
        context.save();
        for (const leg of this.legs) {
          const startX = timeScale.timeToCoordinate(
            leg.start_time as UTCTimestamp,
          );
          const endX = timeScale.timeToCoordinate(leg.end_time as UTCTimestamp);
          if (startX === null || endX === null) {
            continue;
          }
          const left = Math.min(Number(startX), Number(endX));
          const width = Math.max(1, Math.abs(Number(endX) - Number(startX)));
          const x = left * horizontalPixelRatio;
          const barMax = width * horizontalPixelRatio;
          const up = leg.direction === "up";
          context.globalAlpha = leg.confirmed ? 1 : UNCONFIRMED_ALPHA;
          for (const bin of leg.bins) {
            if (!(bin.weight > 0)) {
              continue;
            }
            const top = priceToY(bin.high);
            const bottom = priceToY(bin.low);
            if (top === null || bottom === null) {
              continue;
            }
            const y = Math.min(Number(top), Number(bottom)) * verticalPixelRatio;
            const height = Math.max(
              1,
              Math.abs(Number(bottom) - Number(top)) * verticalPixelRatio,
            );
            const share = (bin.weight * leg.total_volume) / maxBinVolume;
            const barWidth = Math.max(1, barMax * share);
            const isPoc = leg.poc >= bin.low && leg.poc <= bin.high;
            context.fillStyle = up
              ? isPoc
                ? UP_POC_FILL
                : UP_FILL
              : isPoc
                ? DOWN_POC_FILL
                : DOWN_FILL;
            context.fillRect(x, y, barWidth, height);
          }
          const pocY = priceToY(leg.poc);
          if (pocY !== null) {
            context.strokeStyle = up ? UP_POC_LINE : DOWN_POC_LINE;
            context.lineWidth = Math.max(
              1,
              Math.round(horizontalPixelRatio),
            );
            context.setLineDash(
              leg.confirmed ? [] : [4 * horizontalPixelRatio, 3 * horizontalPixelRatio],
            );
            const lineY = Number(pocY) * verticalPixelRatio;
            context.beginPath();
            context.moveTo(x, lineY);
            context.lineTo(x + barMax, lineY);
            context.stroke();
            context.setLineDash([]);
          }
        }
        context.restore();
      },
    );
  }
}

/** 单个趋势通道实例的逐笔筹码图层入口；由 `ChartView` 按实例创建与销毁。 */
export class LegChipLayer {
  private readonly primitive = new LegChipPrimitive();
  private readonly candles: ISeriesApi<"Candlestick">;

  constructor(candles: ISeriesApi<"Candlestick">) {
    this.candles = candles;
    candles.attachPrimitive(this.primitive);
  }

  setData(legs: readonly TrendChannelLegChip[]): void {
    this.primitive.setData(legs);
  }

  destroy(): void {
    this.candles.detachPrimitive(this.primitive);
  }
}