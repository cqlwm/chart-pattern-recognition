/** 样本对照图：K 线 + AlphaTrend + 入场/止损/目标 + 持仓区间。

只读后端返回的窗口数据；不参与信号判定。入场之后默认加暗色罩，避免把“看到结局”
当成“当时就知道”。
 */

import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  LineSeries,
  LineStyle,
  createChart,
  createSeriesMarkers,
  type CandlestickData,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type LineData,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import type {
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesPrimitive,
  SeriesAttachedParameter,
} from "lightweight-charts";
import type { CanvasRenderingTarget2D } from "fancy-canvas";

import type { SampleChartData, SampleRow } from "./researchApi";

interface SpanSpec {
  from: number;
  to: number;
  fill: string;
  border: string | null;
}

class SpanPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApi | null = null;
  private requestUpdate: (() => void) | null = null;
  private spans: SpanSpec[] = [];
  private readonly renderer: IPrimitivePaneRenderer;
  private readonly views: readonly IPrimitivePaneView[];
  private readonly onTop: boolean;

  constructor(onTop: boolean) {
    this.onTop = onTop;
    this.renderer = onTop
      ? {
          draw: (target) => {
            this.paint(target);
          },
        }
      : {
          draw: () => undefined,
          drawBackground: (target) => {
            this.paint(target);
          },
        };
    this.views = [
      {
        zOrder: () => (this.onTop ? "top" : "bottom"),
        renderer: () => this.renderer,
      },
    ];
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.chart = param.chart as IChartApi;
    this.requestUpdate = param.requestUpdate;
  }

  detached(): void {
    this.chart = null;
    this.requestUpdate = null;
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this.views;
  }

  setSpans(spans: SpanSpec[]): void {
    this.spans = spans;
    this.requestUpdate?.();
  }

  private paint(target: CanvasRenderingTarget2D): void {
    if (this.chart === null) {
      return;
    }
    const scale = this.chart.timeScale();
    target.useBitmapCoordinateSpace((scope) => {
      const ctx = scope.context;
      const ratio = scope.horizontalPixelRatio;
      for (const span of this.spans) {
        const x1 = scale.timeToCoordinate(span.from as UTCTimestamp);
        const x2 = scale.timeToCoordinate(span.to as UTCTimestamp);
        if (x1 === null || x2 === null) {
          continue;
        }
        const left = Math.min(x1, x2) * ratio;
        const right = Math.max(x1, x2) * ratio;
        ctx.fillStyle = span.fill;
        ctx.fillRect(left, 0, right - left, scope.bitmapSize.height);
        if (span.border !== null) {
          ctx.strokeStyle = span.border;
          ctx.lineWidth = ratio;
          ctx.beginPath();
          ctx.moveTo(left, 0);
          ctx.lineTo(left, scope.bitmapSize.height);
          ctx.stroke();
        }
      }
    });
  }
}

export class SampleChart {
  private readonly chart: IChartApi;
  private readonly candles: ISeriesApi<"Candlestick">;
  private readonly alpha: ISeriesApi<"Line">;
  private readonly zigzag: ISeriesApi<"Line">;
  private readonly markers: ISeriesMarkersPluginApi<Time>;
  private readonly span = new SpanPrimitive(false);
  private readonly futureSpan = new SpanPrimitive(true);
  private priceLines: IPriceLine[] = [];

  constructor(container: HTMLElement) {
    this.chart = createChart(container, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: "#0b0f17" },
        textColor: "#c9d1d9",
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: "#161c27" },
        horzLines: { color: "#161c27" },
      },
      rightPriceScale: { borderColor: "#232b3a" },
      timeScale: {
        borderColor: "#232b3a",
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 3,
      },
      crosshair: { mode: CrosshairMode.Normal },
    });
    this.candles = this.chart.addSeries(CandlestickSeries, {
      upColor: "#26a69a",
      downColor: "#ef5350",
      borderVisible: false,
      wickUpColor: "#26a69a",
      wickDownColor: "#ef5350",
      priceLineVisible: false,
    });
    this.alpha = this.chart.addSeries(LineSeries, {
      color: "#58a6ff",
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
    });
    this.zigzag = this.chart.addSeries(LineSeries, {
      color: "#f0b90b",
      lineWidth: 2,
      lineStyle: LineStyle.Solid,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    this.candles.attachPrimitive(this.span);
    // 顶层遮罩挂在最后添加的 series 上，才能盖住 zigzag 与 alpha 线。
    this.zigzag.attachPrimitive(this.futureSpan);
    this.markers = createSeriesMarkers(this.candles, []);
  }

  render(sample: SampleRow, chart: SampleChartData, hideFuture: boolean): void {
    const cutoff = hideFuture ? sample.trigger_time : Number.MAX_SAFE_INTEGER;
    const bars = chart.bars.filter((bar) => bar.time <= cutoff);
    const candles: CandlestickData<Time>[] = bars.map((bar) => ({
      time: bar.time as UTCTimestamp,
      open: bar.open,
      high: bar.high,
      low: bar.low,
      close: bar.close,
    }));
    const alpha: LineData<Time>[] = chart.alpha
      .filter((point) => point.time <= cutoff)
      .map((point) => ({
        time: point.time as UTCTimestamp,
        value: point.value,
      }));
    const pivots = chart.pivots.filter((pivot) => pivot.time <= cutoff);
    const zigzag: LineData<Time>[] = pivots.map((pivot) => ({
      time: pivot.time as UTCTimestamp,
      value: pivot.value,
    }));
    this.candles.setData(candles);
    this.alpha.setData(alpha);
    this.zigzag.setData(zigzag);

    for (const line of this.priceLines) {
      this.candles.removePriceLine(line);
    }
    this.priceLines = [];
    this.addPriceLine(sample.entry, "#58a6ff", "入场", LineStyle.Dashed);
    if (sample.stop !== null) {
      this.addPriceLine(
        sample.stop,
        "#f85149",
        `止损 ${sample.stop.toFixed(2)}`,
        LineStyle.Dashed,
      );
    }
    if (sample.target !== null) {
      this.addPriceLine(
        sample.target,
        "#3fb950",
        `目标 ${sample.target.toFixed(2)}`,
        LineStyle.Dashed,
      );
    }
    if (chart.range_high !== null) {
      this.addPriceLine(
        chart.range_high,
        "#8b949e",
        "区间上沿",
        LineStyle.Dotted,
        false,
      );
    }
    if (chart.range_low !== null) {
      this.addPriceLine(
        chart.range_low,
        "#8b949e",
        "区间下沿",
        LineStyle.Dotted,
        false,
      );
    }

    const markers: SeriesMarker<Time>[] = pivots.map((pivot) => ({
      time: pivot.time as UTCTimestamp,
      position: pivot.kind === "high" ? "aboveBar" : "belowBar",
      shape: "circle",
      color: !pivot.confirmed
        ? "#8b949e"
        : pivot.kind === "high"
          ? "#ff7b72"
          : "#3fb950",
    }));
    markers.push({
      time: sample.trigger_time as UTCTimestamp,
      position: sample.direction > 0 ? "belowBar" : "aboveBar",
      shape: sample.direction > 0 ? "arrowUp" : "arrowDown",
      color: "#58a6ff",
      text: `入场 ${sample.entry.toFixed(2)}`,
    });
    if (
      sample.exit_time !== null &&
      sample.exit_time !== sample.trigger_time &&
      sample.exit_time <= cutoff
    ) {
      markers.push({
        time: sample.exit_time as UTCTimestamp,
        position: "aboveBar",
        shape: "circle",
        color: outcomeColor(sample.outcome),
        text: `出场 ${sample.outcome}`,
      });
    }
    this.markers.setMarkers(markers);

    const spans: SpanSpec[] = [];
    if (sample.exit_time !== null && sample.exit_time > sample.trigger_time) {
      spans.push({
        from: sample.trigger_time,
        to: Math.min(sample.exit_time, cutoff),
        fill: "rgba(88, 166, 255, 0.12)",
        border: "rgba(88, 166, 255, 0.45)",
      });
    }
    this.span.setSpans(spans);
    this.futureSpan.setSpans(
      !hideFuture &&
        sample.exit_time !== null &&
        sample.exit_time < chart.end_time
        ? [
            {
              from: sample.exit_time,
              to: chart.end_time,
              fill: "rgba(5, 8, 13, 0.75)",
              border: null,
            },
          ]
        : [],
    );
    this.chart.timeScale().fitContent();
  }

  private addPriceLine(
    price: number,
    color: string,
    title: string,
    style: LineStyle,
    axisLabel = true,
  ): void {
    this.priceLines.push(
      this.candles.createPriceLine({
        price,
        color,
        lineWidth: 1,
        lineStyle: style,
        axisLabelVisible: axisLabel,
        title,
      }),
    );
  }
}

export function outcomeColor(outcome: string): string {
  switch (outcome) {
    case "target":
      return "#3fb950";
    case "stop":
      return "#f85149";
    case "timeout":
      return "#d29922";
    default:
      return "#8b949e";
  }
}
