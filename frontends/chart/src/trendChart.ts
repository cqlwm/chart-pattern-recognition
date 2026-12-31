/**
 * 趋势 K 线图表视图。
 *
 * 与主图 `ChartView` 独立：横轴是段序号，不是时间；合成时间戳只用于让
 * lightweight-charts 等宽排列，刻度与十字光标标签全部反查成段号。
 */

import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  createChart,
  createSeriesMarkers,
  type CandlestickData,
  type HistogramData,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type MouseEventParams,
  type SeriesMarker,
  type Time,
} from "lightweight-charts";

import { inferPricePrecision } from "./priceFormat";
import {
  formatTrendTick,
  formatTrendTimeLabel,
  fromSyntheticTime,
  toSyntheticTime,
} from "./trendAxis";
import { formatTrendReadout } from "./trendReadout";
import type { TrendBar, TrendBarsResponse } from "./types";

const UP_COLOR = "#26a69a";
const DOWN_COLOR = "#ef5350";
const BACKGROUND = "#07090d";
const LIVE_COLOR = "#d29922";

export interface TrendChartViewOptions {
  container: HTMLElement;
  readout: HTMLElement;
  jumpLatest: HTMLButtonElement;
}

export class TrendChartView {
  private readonly container: HTMLElement;
  private readonly readout: HTMLElement;
  private readonly jumpLatest: HTMLButtonElement;
  private readonly chart: IChartApi;
  private readonly candles: ISeriesApi<"Candlestick">;
  private readonly volume: ISeriesApi<"Histogram">;
  private readonly markers: ISeriesMarkersPluginApi<Time>;

  private bars: readonly TrendBar[] = [];
  private precision = 2;
  private showIncomplete = true;
  private hasData = false;
  private hasRendered = false;
  private pendingFit = false;

  constructor(options: TrendChartViewOptions) {
    this.container = options.container;
    this.readout = options.readout;
    this.jumpLatest = options.jumpLatest;

    this.chart = createChart(this.container, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: BACKGROUND },
        textColor: "#aeb8c5",
        fontFamily:
          "'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif",
        fontSize: 11,
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: "rgba(255, 255, 255, 0.045)" },
        horzLines: { color: "rgba(255, 255, 255, 0.045)" },
      },
      rightPriceScale: {
        borderColor: "rgba(255, 255, 255, 0.08)",
        scaleMargins: { top: 0.08, bottom: 0.12 },
      },
      timeScale: {
        borderColor: "rgba(255, 255, 255, 0.08)",
        timeVisible: false,
        secondsVisible: false,
        rightOffset: 4,
        tickMarkFormatter: (time: Time): string => formatTrendTick(time),
      },
      localization: {
        timeFormatter: (time: Time): string => formatTrendTimeLabel(time),
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: {
          color: "rgba(125, 211, 252, 0.35)",
          labelBackgroundColor: "#151b24",
        },
        horzLine: {
          color: "rgba(125, 211, 252, 0.35)",
          labelBackgroundColor: "#151b24",
        },
      },
    });

    this.candles = this.chart.addSeries(CandlestickSeries, {
      upColor: UP_COLOR,
      downColor: DOWN_COLOR,
      borderVisible: true,
      borderUpColor: UP_COLOR,
      borderDownColor: DOWN_COLOR,
      wickUpColor: UP_COLOR,
      wickDownColor: DOWN_COLOR,
      priceLineVisible: false,
    });
    this.markers = createSeriesMarkers(this.candles, []);
    this.volume = this.chart.addSeries(
      HistogramSeries,
      {
        priceFormat: { type: "volume" },
        priceLineVisible: false,
        lastValueVisible: false,
      },
      1,
    );
    this.chart.panes()[1]?.setHeight(96);

    this.chart.subscribeCrosshairMove((param) => this.handleCrosshair(param));
    this.chart.timeScale().subscribeVisibleLogicalRangeChange(() => {
      this.syncJumpLatest();
    });
    this.chart.timeScale().subscribeSizeChange(() => {
      this.syncLayout();
    });
    this.jumpLatest.addEventListener("click", () => {
      this.chart
        .timeScale()
        .scrollToPosition(this.chart.timeScale().options().rightOffset, false);
      this.syncJumpLatest();
    });
    this.syncLayout();
  }

  render(data: TrendBarsResponse, showIncomplete: boolean, resetView: boolean): void {
    this.bars = data.bars;
    this.showIncomplete = showIncomplete;
    this.precision = inferPricePrecision(data.bars) ?? 2;

    const visible = this.visibleBars();
    this.candles.applyOptions({
      priceFormat: {
        precision: this.precision,
        minMove: 10 ** -this.precision,
      },
    });
    this.candles.setData(visible.map((bar) => toCandle(bar)));
    this.volume.setData(visible.map((bar) => toVolume(bar)));

    const last = visible.at(-1);
    this.markers.setMarkers(
      last === undefined || last.is_complete
        ? []
        : [
            {
              time: toSyntheticTime(last.index),
              position: "aboveBar",
              color: LIVE_COLOR,
              shape: "arrowDown",
              text: "LIVE",
            } satisfies SeriesMarker<Time>,
          ],
    );

    this.hasData = visible.length > 0;
    this.updateReadout(last ?? null);
    if (resetView || !this.hasRendered) {
      this.fitIfReady();
    }
    this.hasRendered = true;
    this.syncJumpLatest();
    this.syncLayout();
  }

  setVisible(visible: boolean): void {
    if (!visible) {
      return;
    }
    requestAnimationFrame(() => {
      this.resize();
      if (this.pendingFit) {
        this.chart.timeScale().fitContent();
        this.pendingFit = false;
      }
      this.syncLayout();
      this.syncJumpLatest();
    });
  }

  private visibleBars(): readonly TrendBar[] {
    return this.showIncomplete
      ? this.bars
      : this.bars.filter((bar) => bar.is_complete);
  }

  private updateReadout(bar: TrendBar | null): void {
    if (bar === null) {
      this.readout.textContent =
        this.bars.length === 0
          ? "预热中：等待首个 AlphaTrend 翻转"
          : "暂无完成的趋势段";
      return;
    }
    this.readout.textContent = formatTrendReadout(bar, this.precision);
  }

  private handleCrosshair(param: MouseEventParams<Time>): void {
    if (param.time === undefined) {
      this.updateReadout(this.visibleBars().at(-1) ?? null);
      return;
    }
    const index = fromSyntheticTime(param.time);
    if (index === null) {
      return;
    }
    const bar = this.bars.find((item) => item.index === index);
    if (bar !== undefined) {
      this.updateReadout(bar);
    }
  }

  private fitIfReady(): void {
    if (this.container.clientWidth > 0 && this.container.clientHeight > 0) {
      this.chart.timeScale().fitContent();
      return;
    }
    this.pendingFit = true;
  }

  private resize(): void {
    const width = this.container.clientWidth;
    const height = this.container.clientHeight;
    if (width > 0 && height > 0) {
      this.chart.resize(width, height);
    }
  }

  /** 按钮贴在价格轴左侧、时间轴上方，和主图保持同一套位置逻辑。 */
  private syncLayout(): void {
    const priceWidth = this.chart.priceScale("right").width();
    const axisHeight = this.chart.timeScale().height();
    this.jumpLatest.style.right = `${Math.round(priceWidth) + 10}px`;
    this.jumpLatest.style.bottom = `${Math.round(axisHeight) + 10}px`;
  }

  private syncJumpLatest(): void {
    const bars = this.visibleBars();
    const range = this.chart.timeScale().getVisibleLogicalRange();
    const showingLatest =
      range !== null && range.to >= Math.max(0, bars.length - 1);
    this.jumpLatest.hidden = !this.hasData || showingLatest;
  }
}

function toCandle(bar: TrendBar): CandlestickData<Time> {
  const color = bar.direction === "up" ? UP_COLOR : DOWN_COLOR;
  return {
    time: toSyntheticTime(bar.index),
    open: bar.open,
    high: bar.high,
    low: bar.low,
    close: bar.close,
    color: bar.is_complete ? color : BACKGROUND,
    borderColor: color,
    wickColor: color,
  };
}

function toVolume(bar: TrendBar): HistogramData<Time> {
  return {
    time: toSyntheticTime(bar.index),
    value: bar.volume,
    color:
      bar.direction === "up"
        ? "rgba(38, 166, 154, 0.45)"
        : "rgba(239, 83, 80, 0.45)",
  };
}
