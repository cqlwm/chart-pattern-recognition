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

import type {
  BacktestTrade,
  Bar,
  ChartResponse,
  ChartSignal,
  Pattern,
  PatternPoint,
  PatternStatus,
  Pivot,
  VertexRole,
} from "./types";
import { PatternLayer } from "./patternLayer";
import { SignalBoxLayer } from "./signalBoxLayer";
import {
  chartViewKey,
  type ChartViewStateStore,
} from "./prefs";

/** 滚轮缩放会连续触发事件，等手势停下来再写 localStorage。 */
const VIEW_PERSIST_DELAY_MS = 250;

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

const ROLE_LABELS: Record<VertexRole, string> = {
  left_shoulder: "左肩",
  head: "头",
  right_shoulder: "右肩",
  neckline: "颈",
  first_peak: "顶1",
  second_peak: "顶2",
  first_trough: "底1",
  second_trough: "底2",
  high: "",
  low: "",
};

function toPatternMarker(
  point: PatternPoint,
  status: PatternStatus,
): SeriesMarker<Time> {
  const marker: SeriesMarker<Time> = {
    time: point.time as UTCTimestamp,
    position: point.kind === "high" ? "aboveBar" : "belowBar",
    shape: "circle",
    color: status === "confirmed" ? "#58a6ff" : "#d29922",
  };
  const label = ROLE_LABELS[point.role];
  if (label !== "") {
    marker.text = label;
  }
  return marker;
}

function toSignalMarker(signal: ChartSignal): SeriesMarker<Time> {
  const bullish = signal.direction >= 0;
  return {
    time: signal.time as UTCTimestamp,
    position: bullish ? "belowBar" : "aboveBar",
    shape: bullish ? "arrowUp" : "arrowDown",
    color: signal.source === "hypothesis" ? "#ffa657" : "#a371f7",
    text: signal.id.split("_")[0],
  };
}

export interface ChartViewOptions {
  container: HTMLElement;
  legend: HTMLElement;
  jumpLatest: HTMLButtonElement;
  viewStore: ChartViewStateStore;
}

/** 封装 lightweight-charts 的创建、数据更新、十字光标图例与「回到最新」按钮。 */
export class ChartView {
  private readonly chart: IChartApi;
  private readonly candles: ISeriesApi<"Candlestick">;
  private readonly alpha: ISeriesApi<"Line">;
  private readonly zigzag: ISeriesApi<"Line">;
  private readonly markers: ISeriesMarkersPluginApi<Time>;
  private readonly patternLayer: PatternLayer;
  private readonly legend: HTMLElement;
  private readonly jumpLatest: HTMLButtonElement;
  private readonly viewStore: ChartViewStateStore;
  private data: ChartResponse | null = null;
  private pivotByTime = new Map<number, Pivot>();
  private pivotMarkers: SeriesMarker<Time>[] = [];
  private patternMarkers: SeriesMarker<Time>[] = [];
  private signalMarkers: SeriesMarker<Time>[] = [];
  private strategyMarkers: SeriesMarker<Time>[] = [];
  private readonly signalBox: SignalBoxLayer;
  private viewKey: string | null = null;
  private persistTimer: number | null = null;

  constructor(options: ChartViewOptions) {
    const { container, legend, jumpLatest, viewStore } = options;
    this.legend = legend;
    this.jumpLatest = jumpLatest;
    this.viewStore = viewStore;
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
    });
    this.zigzag = this.chart.addSeries(LineSeries, {
      color: "#f0b90b",
      lineWidth: 2,
      lineStyle: LineStyle.Solid,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    this.markers = createSeriesMarkers(this.candles, []);
    this.patternLayer = new PatternLayer(this.chart, this.candles);
    this.signalBox = new SignalBoxLayer(this.candles);

    // 只跟随用户手势记录视图：setData / fitContent 是程序行为，不能覆盖用户的选择。
    const onGesture = (): void => {
      this.schedulePersist();
    };
    container.addEventListener("wheel", onGesture, { passive: true });
    container.addEventListener("pointerup", onGesture);
    window.addEventListener("pagehide", () => {
      this.flushViewState();
    });

    this.jumpLatest.addEventListener("click", () => {
      // scrollToRealTime() 走动画，末帧不会精确落到目标位置，这里直接瞬时跳转。
      const timeScale = this.chart.timeScale();
      timeScale.scrollToPosition(timeScale.options().rightOffset, false);
      this.syncJumpLatest();
      this.schedulePersist();
    });
    this.chart.timeScale().subscribeVisibleLogicalRangeChange(() => {
      this.syncJumpLatest();
    });
    this.chart.timeScale().subscribeSizeChange(() => {
      this.syncLayout();
    });
    this.syncLayout();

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
    // 换标的/周期前先把上一份视图写回它自己的 key，避免被新数据覆盖。
    this.flushViewState();
    this.viewKey = chartViewKey(data.symbol, data.interval);

    this.data = data;
    this.pivotByTime = new Map(data.pivots.map((pivot) => [pivot.time, pivot]));

    this.candles.setData(data.bars.map(toCandle));
    this.alpha.setData(data.alpha_trend.map(toLine));
    this.zigzag.setData(data.pivots.map(toLine));
    this.pivotMarkers = data.pivots.map(toMarker);
    this.signalMarkers = data.signals.map(toSignalMarker);
    this.patternMarkers = [];
    this.strategyMarkers = [];
    this.patternLayer.clear();
    this.clearSignal();
    this.refreshMarkers();

    const saved = this.viewStore.load(this.viewKey);
    if (saved === null) {
      this.chart.timeScale().fitContent();
    } else {
      // 位置必须走 scrollToPosition：applyOptions({rightOffset}) 会把时间轴的
      // 「配置项」rightOffset 一起改掉，之后 fitContent / 回到最新都会以它为基准。
      this.chart.timeScale().applyOptions({ barSpacing: saved.barSpacing });
      this.chart.timeScale().scrollToPosition(saved.rightOffset, false);
    }

    this.syncLayout();
    this.syncJumpLatest();
    this.renderSummary();
  }

  focusPattern(pattern: Pattern): void {
    if (this.data === null) {
      return;
    }
    this.clearSignal();
    this.patternLayer.focus(pattern, this.data.bars.length);
    this.patternMarkers = pattern.points.map((point) =>
      toPatternMarker(point, pattern.status),
    );
    this.refreshMarkers();
    this.schedulePersist();
  }

  clearPattern(): void {
    this.patternLayer.clear();
    this.patternMarkers = [];
    this.refreshMarkers();
  }

  /** 选中信号后定位到该根 K 线，并画出 entry/stop/target；setup 没有价位时不画线。 */
  focusSignal(signal: ChartSignal): void {
    this.clearSignal();
    this.scrollToTime(signal.time);
    if (
      this.data === null ||
      signal.entry === null ||
      signal.stop === null ||
      signal.target === null
    ) {
      return;
    }
    const start = this.data.bars.findIndex((bar) => bar.time === signal.time);
    if (start < 0) {
      return;
    }
    this.signalBox.show({
      startIndex: start,
      endIndex: this.findExitIndex(start, signal),
      entry: signal.entry,
      stop: signal.stop,
      target: signal.target,
    });
  }

  /** 从信号下一根开始找先到的一侧；同根双触发按止损，与后端口径一致。 */
  private findExitIndex(start: number, signal: ChartSignal): number {
    if (this.data === null || signal.stop === null || signal.target === null) {
      return start;
    }
    const { bars } = this.data;
    const stop = signal.stop;
    const target = signal.target;
    const bullish = signal.direction >= 0;
    for (let index = start + 1; index < bars.length; index += 1) {
      const bar = bars[index];
      if (bar === undefined) {
        break;
      }
      if (bullish) {
        if (bar.low <= stop) {
          return index;
        }
        if (bar.high >= target) {
          return index;
        }
      } else {
        if (bar.high >= stop) {
          return index;
        }
        if (bar.low <= target) {
          return index;
        }
      }
    }
    return bars.length - 1;
  }

  private scrollToTime(time: number): void {
    if (this.data === null) {
      return;
    }
    const index = this.data.bars.findIndex((bar) => bar.time === time);
    if (index < 0) {
      return;
    }
    // 与形态一致：只横向滚动，不重算 barSpacing，保持用户当前的时间/价格轴精度。
    this.patternLayer.scrollToIndex(index, this.data.bars.length);
    this.schedulePersist();
  }

  clearSignal(): void {
    this.signalBox.clear();
  }

  /** 回测买卖点：入场箭头 + 出场方块；只画当前 K 线窗口内、时间存在的交易。 */
  showStrategyTrades(trades: BacktestTrade[]): void {
    const data = this.data;
    if (data === null) {
      return;
    }
    const barTimes = new Set(data.bars.map((bar) => bar.time));
    const markers: SeriesMarker<Time>[] = [];
    for (const trade of trades) {
      if (!barTimes.has(trade.entry_time)) {
        continue;
      }
      const long = trade.direction >= 0;
      markers.push({
        time: trade.entry_time as UTCTimestamp,
        position: long ? "belowBar" : "aboveBar",
        shape: long ? "arrowUp" : "arrowDown",
        color: long ? "#3fb950" : "#ff7b72",
        text: long ? "多" : "空",
      });
      if (barTimes.has(trade.exit_time)) {
        markers.push({
          time: trade.exit_time as UTCTimestamp,
          position: long ? "aboveBar" : "belowBar",
          shape: "square",
          color: trade.net > 0 ? "#26a69a" : "#ef5350",
        });
      }
    }
    this.strategyMarkers = markers;
    this.refreshMarkers();
  }

  clearStrategyTrades(): void {
    this.strategyMarkers = [];
    this.refreshMarkers();
  }

  private refreshMarkers(): void {
    const patternTimes = new Set(
      this.patternMarkers.map((marker) => Number(marker.time)),
    );
    const merged = [
      ...this.pivotMarkers.filter(
        (marker) => !patternTimes.has(Number(marker.time)),
      ),
      ...this.patternMarkers,
      ...this.signalMarkers,
      ...this.strategyMarkers,
    ];
    merged.sort((left, right) => Number(left.time) - Number(right.time));
    this.markers.setMarkers(merged);
  }

  /** 按钮贴在价格轴左侧、时间轴上方；两者尺寸随数据和窗口变化，所以动态计算。 */
  private syncLayout(): void {
    const priceWidth = this.chart.priceScale("right").width();
    const axisHeight = this.chart.timeScale().height();
    this.jumpLatest.style.right = `${Math.round(priceWidth) + 10}px`;
    this.jumpLatest.style.bottom = `${Math.round(axisHeight) + 10}px`;
  }

  private syncJumpLatest(): void {
    const bars = this.data?.bars;
    const hasData = bars !== undefined && bars.length > 0;
    this.jumpLatest.hidden = !hasData || this.isShowingLatest();
  }

  /** 最新一根 K 线是否已在视口内（右侧留白也算）。 */
  private isShowingLatest(): boolean {
    const bars = this.data?.bars;
    if (bars === undefined || bars.length === 0) {
      return false;
    }
    const range = this.chart.timeScale().getVisibleLogicalRange();
    return range !== null && range.to >= bars.length - 1;
  }

  private schedulePersist(): void {
    if (this.persistTimer !== null) {
      window.clearTimeout(this.persistTimer);
    }
    this.persistTimer = window.setTimeout(() => {
      this.persistTimer = null;
      this.persistViewState();
    }, VIEW_PERSIST_DELAY_MS);
  }

  private persistViewState(): void {
    if (this.viewKey === null) {
      return;
    }
    const timeScale = this.chart.timeScale();
    this.viewStore.save(this.viewKey, {
      barSpacing: timeScale.options().barSpacing,
      rightOffset: timeScale.scrollPosition(),
    });
  }

  private flushViewState(): void {
    if (this.persistTimer === null) {
      return;
    }
    window.clearTimeout(this.persistTimer);
    this.persistTimer = null;
    this.persistViewState();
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
