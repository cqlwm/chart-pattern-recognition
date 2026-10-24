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
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type LineData,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";

import type { Bar, ChartResponse, Pivot } from "./types";

const priceFormatter = new Intl.NumberFormat("en-US", {
  maximumFractionDigits: 4,
});

function formatPrice(value: number): string {
  return priceFormatter.format(value);
}

function formatTime(time: Time): string {
  if (typeof time === "number") {
    const iso = new Date(time * 1000).toISOString();
    return `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;
  }
  return String(time);
}

function toCandle(bar: Bar): CandlestickData<Time> {
  return {
    time: bar.time as UTCTimestamp,
    open: bar.open,
    high: bar.high,
    low: bar.low,
    close: bar.close,
  };
}

function toLine(point: { time: number; value: number }): LineData<Time> {
  return { time: point.time as UTCTimestamp, value: point.value };
}

function toMarker(pivot: Pivot): SeriesMarker<Time> {
  const color = pivot.confirmed
    ? pivot.kind === "high"
      ? "#ff7b72"
      : "#3fb950"
    : "#8b949e";

  const marker: SeriesMarker<Time> = {
    time: pivot.time as UTCTimestamp,
    position: pivot.kind === "high" ? "aboveBar" : "belowBar",
    shape: "circle",
    color,
  };
  if (!pivot.confirmed) {
    marker.text = "?";
  }
  return marker;
}

/** 封装 lightweight-charts 的创建、数据更新与十字光标图例。 */
export class ChartView {
  private readonly chart: IChartApi;
  private readonly candles: ISeriesApi<"Candlestick">;
  private readonly alpha: ISeriesApi<"Line">;
  private readonly zigzag: ISeriesApi<"Line">;
  private readonly markers: ISeriesMarkersPluginApi<Time>;
  private readonly legend: HTMLElement;
  private data: ChartResponse | null = null;
  private pivotByTime = new Map<number, Pivot>();

  constructor(container: HTMLElement, legend: HTMLElement) {
    this.legend = legend;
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
        rightOffset: 4,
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
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
      title: "AlphaTrend",
    });
    this.zigzag = this.chart.addSeries(LineSeries, {
      color: "#f0b90b",
      lineWidth: 2,
      lineStyle: LineStyle.Solid,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
      title: "Zigzag",
    });
    this.markers = createSeriesMarkers(this.candles, []);

    this.chart.subscribeCrosshairMove((param) => {
      const bar = param.seriesData.get(this.candles);
      if (param.time === undefined || bar === undefined || !("open" in bar)) {
        this.renderSummary();
        return;
      }

      const alpha = param.seriesData.get(this.alpha);
      const alphaValue =
        alpha !== undefined && "value" in alpha ? alpha.value : null;
      const seconds = param.time as UTCTimestamp;
      const pivot = this.pivotByTime.get(seconds);

      const parts = [
        formatTime(param.time),
        `O ${formatPrice(bar.open)}`,
        `H ${formatPrice(bar.high)}`,
        `L ${formatPrice(bar.low)}`,
        `C ${formatPrice(bar.close)}`,
        `Alpha ${alphaValue === null ? "—" : formatPrice(alphaValue)}`,
      ];
      if (pivot !== undefined) {
        parts.push(
          `${pivot.kind === "high" ? "高点" : "低点"} ${formatPrice(pivot.value)}` +
            (pivot.confirmed ? "" : "（未确认）"),
        );
      }
      this.legend.textContent = parts.join("   ");
    });
  }

  render(data: ChartResponse): void {
    this.data = data;
    this.pivotByTime = new Map(data.pivots.map((pivot) => [pivot.time, pivot]));

    this.candles.setData(data.bars.map(toCandle));
    this.alpha.setData(data.alpha_trend.map(toLine));
    this.zigzag.setData(data.pivots.map(toLine));
    this.markers.setMarkers(data.pivots.map(toMarker));
    this.chart.timeScale().fitContent();
    this.renderSummary();
  }

  private renderSummary(): void {
    const data = this.data;
    const last = data?.bars.at(-1);
    if (data === null || last === undefined) {
      return;
    }

    const alpha = data.alpha_trend.at(-1);
    this.legend.textContent = [
      `${data.symbol} · ${data.interval}`,
      `O ${formatPrice(last.open)}`,
      `H ${formatPrice(last.high)}`,
      `L ${formatPrice(last.low)}`,
      `C ${formatPrice(last.close)}`,
      `Alpha ${alpha === undefined ? "—" : formatPrice(alpha.value)}`,
      `${data.pivots.length} 个折点`,
    ].join("   ");
  }
}
