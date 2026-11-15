import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  createSeriesMarkers,
  type CandlestickData,
  type HistogramData,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type LineData,
  type LineWidth,
  type Logical,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";

import type {
  BacktestTrade,
  Bar,
  ChartResponse,
  Pattern,
  PatternPoint,
  PatternStatus,
  Pivot,
  VertexRole,
} from "./types";
import type { IndicatorDatum } from "./indicators";
import { ChartContextMenu } from "./chartContextMenu";
import { DrawingLayer, type DrawingRenderState } from "./drawingLayer";
import type { DrawingPoint } from "./drawings";
import { PatternLayer } from "./patternLayer";
import { formatPrice, inferPricePrecision } from "./priceFormat";
import { PriceAxisCrosshairTip } from "./priceAxisTip";
import { chartViewKey, type ChartViewStateStore } from "./prefs";
import { ReviewLayer, type ReviewOverlay } from "./reviewLayer";
import { SmcLayer } from "./smcLayer";
import { intervalSeconds } from "./timeframes";
import { TrendSpeedLayer } from "./trendSpeedLayer";

/** 滚轮缩放会连续触发事件，等手势停下来再写 localStorage。 */
const VIEW_PERSIST_DELAY_MS = 250;
/** 回到最新时在右侧保留的空白占视口宽度的比例。 */
const LATEST_RIGHT_MARGIN_RATIO = 1 / 3;
/** 磁吸时鼠标与 OHLC 价位的最大像素距离。 */
const MAGNET_PRICE_TOLERANCE = 8;

const TRADE_DIMMED_ALPHA = "55";

export interface StrategyOverlay {
  key: string;
  color: string;
  trades: BacktestTrade[];
  visible: boolean;
}

export interface OverlayLineOptions {
  name: string;
  color: string;
  lineWidth: LineWidth;
}

interface OverlayLine {
  series: ISeriesApi<"Line">;
  name: string;
  data: LineData<Time>[];
  visible: boolean;
}

/** 切周期/原地重绘时沿用的视野：缩放精度不变，右边缘时间优先。 */
interface CarriedView {
  barSpacing: number;
  /** 右边缘落在 K 线范围内时的锚定时间；落在右侧留白区时为 null。 */
  rightEdgeTime: number | null;
  /** 右边缘落在留白区时保留的留白根数（barSpacing 不变，等价于保留相同像素留白）。 */
  rightOffset: number;
  /** 视口覆盖了全部 K 线（fitContent / 缩小到底）：重绘后继续显示全部。 */
  fitAll: boolean;
}

function formatVolume(value: number): string {
  if (value >= 1_000_000_000) {
    return `${(value / 1_000_000_000).toFixed(2)}B`;
  }
  if (value >= 1_000_000) {
    return `${(value / 1_000_000).toFixed(2)}M`;
  }
  if (value >= 1_000) {
    return `${(value / 1_000).toFixed(1)}K`;
  }
  return value.toFixed(2);
}

/** 带符号的百分比；舍入到 0 的涨跌不显示正负号，避免出现 -0.00%。 */
function formatSignedPct(value: number): string {
  const pct = Math.abs(value) < 0.005 ? 0 : value;
  return `${pct > 0 ? "+" : ""}${pct.toFixed(2)}%`;
}

/** 在 OHLC 后追加 K 线涨跌幅与振幅，均以开盘价为基准（与 Binance K 线口径一致）。 */
function appendCandleStats(
  parts: string[],
  bar: Pick<Bar, "open" | "high" | "low" | "close">,
): void {
  if (bar.open <= 0) {
    return;
  }
  const change = ((bar.close - bar.open) / bar.open) * 100;
  const amplitude = ((bar.high - bar.low) / bar.open) * 100;
  parts.push(
    `涨跌幅 ${formatSignedPct(change)}`,
    `振幅 ${amplitude.toFixed(2)}%`,
  );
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

function tradeColor(color: string, dimmed: boolean): string {
  return dimmed ? `${color}${TRADE_DIMMED_ALPHA}` : color;
}

/** 入场箭头 + 出场方块；selected 时放大并直接标注「入 / 出」。 */
function toTradeMarkers(
  trade: BacktestTrade,
  selected: boolean,
  dimmed: boolean,
  hasExit: boolean,
  color: string,
): SeriesMarker<Time>[] {
  const long = trade.direction >= 0;
  const markers: SeriesMarker<Time>[] = [
    {
      time: trade.entry_time as UTCTimestamp,
      position: long ? "belowBar" : "aboveBar",
      shape: long ? "arrowUp" : "arrowDown",
      color: tradeColor(color, dimmed),
      text: selected ? "入" : long ? "多" : "空",
      ...(selected ? { size: 2 } : {}),
    },
  ];
  if (hasExit) {
    markers.push({
      time: trade.exit_time as UTCTimestamp,
      position: long ? "aboveBar" : "belowBar",
      shape: "square",
      color: tradeColor(color, dimmed),
      ...(selected ? { size: 2, text: "出" } : {}),
    });
  }
  return markers;
}

function toLineWidth(value: number): LineWidth {
  const rounded = Math.round(value);
  return Math.min(4, Math.max(1, rounded)) as LineWidth;
}

export interface ChartViewOptions {
  container: HTMLElement;
  readout: HTMLElement;
  jumpLatest: HTMLButtonElement;
  viewStore: ChartViewStateStore;
  notify: (message: string) => void;
}

/** 封装 lightweight-charts 的创建、数据更新、叠加指标与「回到最新」按钮。 */
export class ChartView {
  private readonly chart: IChartApi;
  private readonly candles: ISeriesApi<"Candlestick">;
  private readonly alpha: ISeriesApi<"Line">;
  private readonly zigzag: ISeriesApi<"Line">;
  private readonly markers: ISeriesMarkersPluginApi<Time>;
  private readonly patternLayer: PatternLayer;
  private readonly reviewLayer: ReviewLayer;
  private readonly smcLayer: SmcLayer;
  private readonly trendSpeedLayer: TrendSpeedLayer;
  private readonly priceAxisTip: PriceAxisCrosshairTip;
  private readonly contextMenu: ChartContextMenu;
  private readonly drawingLayer: DrawingLayer;
  private readonly readout: HTMLElement;
  private readonly jumpLatest: HTMLButtonElement;
  private readonly viewStore: ChartViewStateStore;
  private readonly overlaySeries = new Map<string, OverlayLine>();
  private volumeSeries: ISeriesApi<"Histogram"> | null = null;
  private data: ChartResponse | null = null;
  private pivotByTime = new Map<number, Pivot>();
  private pivotMarkers: SeriesMarker<Time>[] = [];
  private patternMarkers: SeriesMarker<Time>[] = [];
  private strategyMarkers: SeriesMarker<Time>[] = [];
  private strategyOverlays: StrategyOverlay[] = [];
  private selectedTrade: BacktestTrade | null = null;
  private alphaVisible = true;
  private zigzagVisible = true;
  private smcVisible = true;
  private trendSpeedVisible = false;
  private viewKey: string | null = null;
  private persistTimer: number | null = null;
  /** 价格轴/读数共用的小数位；默认与 lightweight-charts 一致为 2。 */
  private priceDigits = 2;

  constructor(options: ChartViewOptions) {
    const { container, readout, jumpLatest, viewStore } = options;
    this.readout = readout;
    this.jumpLatest = jumpLatest;
    this.viewStore = viewStore;
    this.chart = createChart(container, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: "#07090d" },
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
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 4,
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: {
          color: "rgba(125, 211, 252, 0.35)",
          labelBackgroundColor: "#151b24",
        },
        horzLine: {
          color: "rgba(125, 211, 252, 0.35)",
          // 价格轴的横向标签由 PriceAxisCrosshairTip 绘制（价格 + 相对最新价涨跌幅）。
          labelVisible: false,
          labelBackgroundColor: "#151b24",
        },
      },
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
    this.reviewLayer = new ReviewLayer(this.candles, () => this.priceDigits);
    this.smcLayer = new SmcLayer(this.candles);
    this.trendSpeedLayer = new TrendSpeedLayer(this.chart);
    this.drawingLayer = new DrawingLayer(this.candles, {
      timeToX: (time) => this.timeToXExtrapolated(time),
      priceToY: (price) => this.priceToY(price),
    });
    this.priceAxisTip = new PriceAxisCrosshairTip({
      chart: this.chart,
      candles: this.candles,
      container,
    });
    this.contextMenu = new ChartContextMenu({
      chart: this.chart,
      candles: this.candles,
      container,
      notify: options.notify,
    });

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
      const barSpacing = timeScale.options().barSpacing;
      const width = timeScale.width();
      const rightOffset =
        barSpacing > 0 && width > 0
          ? (width / barSpacing) * LATEST_RIGHT_MARGIN_RATIO
          : timeScale.options().rightOffset;
      timeScale.scrollToPosition(rightOffset, false);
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
      this.priceAxisTip.update(param, this.data?.bars.at(-1)?.close ?? null);
      const bar = param.seriesData.get(this.candles);
      if (param.time === undefined || bar === undefined || !("open" in bar)) {
        this.renderSummary();
        return;
      }

      const seconds = param.time as UTCTimestamp;
      const pivot = this.pivotByTime.get(seconds);
      const parts = [
        formatTime(param.time),
        `O ${formatPrice(bar.open, this.priceDigits)}`,
        `H ${formatPrice(bar.high, this.priceDigits)}`,
        `L ${formatPrice(bar.low, this.priceDigits)}`,
        `C ${formatPrice(bar.close, this.priceDigits)}`,
      ];
      appendCandleStats(parts, bar);

      if (this.alphaVisible) {
        const alpha = param.seriesData.get(this.alpha);
        if (alpha !== undefined && "value" in alpha) {
          parts.push(`Alpha ${formatPrice(alpha.value, this.priceDigits)}`);
        }
      }
      for (const line of this.overlaySeries.values()) {
        if (!line.visible) {
          continue;
        }
        const point = param.seriesData.get(line.series);
        if (point !== undefined && "value" in point) {
          parts.push(`${line.name} ${formatPrice(point.value, this.priceDigits)}`);
        }
      }
      if (this.volumeSeries !== null) {
        const volume = param.seriesData.get(this.volumeSeries);
        if (volume !== undefined && "value" in volume) {
          parts.push(`Vol ${formatVolume(volume.value)}`);
        }
      }
      if (pivot !== undefined) {
        const label = pivot.kind === "high" ? "高点" : "低点";
        parts.push(
          `${label} ${formatPrice(pivot.value, this.priceDigits)}` +
            (pivot.confirmed ? "" : "（未确认）"),
        );
      }
      this.readout.textContent = parts.join("   ");
    });
  }

  render(data: ChartResponse): void {
    // 换标的/周期前先把上一份视图写回它自己的 key，避免被新数据覆盖。
    this.flushViewState();
    this.contextMenu.close();
    // 同标的同周期重绘（自动刷新、调整形态严格度、补历史）沿用**当前**视野：
    // 右边缘贴住最新时继续跟随，否则按时间锚定，避免刷新时视口跳动。
    // 同标的切周期沿用换算后的视野；换标的或首次加载则按缓存恢复或 fitContent。
    const carried = this.sameScope(data)
      ? this.captureView()
      : this.carriedView(data);
    this.viewKey = chartViewKey(
      { market: data.market, symbol: data.symbol },
      data.interval,
    );

    this.data = data;
    this.pivotByTime = new Map(data.pivots.map((pivot) => [pivot.time, pivot]));
    this.applyPricePrecision(data.bars);

    this.candles.setData(data.bars.map(toCandle));
    this.alpha.setData(data.alpha_trend.map(toLine));
    this.zigzag.setData(data.pivots.map(toLine));
    this.pivotMarkers = data.pivots.map(toMarker);
    this.patternMarkers = [];
    this.strategyMarkers = [];
    this.strategyOverlays = [];
    this.selectedTrade = null;
    this.patternLayer.clear();
    this.reviewLayer.clear();
    this.smcLayer.setData(
      data.smc ?? null,
      data.bars.at(-1)?.time ?? null,
    );
    this.smcLayer.setVisible(this.smcVisible);
    this.trendSpeedLayer.setData(data.trend_speed ?? null);
    this.trendSpeedLayer.setVisible(this.trendSpeedVisible);
    this.refreshMarkers();

    const saved = carried === null ? this.viewStore.load(this.viewKey) : null;
    if (carried !== null) {
      this.restoreCarriedView(carried, data);
    } else if (saved === null) {
      this.chart.timeScale().fitContent();
    } else {
      // 位置必须走 scrollToPosition：applyOptions({rightOffset}) 会把时间轴的
      // 「配置项」rightOffset 一起改掉，之后 fitContent 会以它为基准。
      this.chart.timeScale().applyOptions({ barSpacing: saved.barSpacing });
      this.chart.timeScale().scrollToPosition(saved.rightOffset, false);
    }

    this.syncLayout();
    this.syncJumpLatest();
    this.renderSummary();
  }

  /** 当前标的价格轴的小数位；未加载数据时为默认 2。 */
  pricePrecision(): number {
    return this.priceDigits;
  }

  /** 按 K 线 OHLC 推断精度并写入蜡烛系列，价格轴/轴提示/右键菜单随之更新。 */
  private applyPricePrecision(bars: Bar[]): void {
    const precision = inferPricePrecision(bars);
    if (precision === null) {
      return;
    }
    this.priceDigits = precision;
    this.candles.applyOptions({
      priceFormat: { type: "price", precision, minMove: 10 ** -precision },
    });
  }

  /** 新数据与当前数据是同一标的、同一周期时视为原地重绘，而不是切换视图。 */
  private sameScope(next: ChartResponse): boolean {
    const previous = this.data;
    return (
      previous !== null &&
      previous.market === next.market &&
      previous.symbol === next.symbol &&
      previous.interval === next.interval
    );
  }

  /**
   * 抓取切周期前的视野：换标的、首次加载或新数据仍是同一周期时返回 null，
   * 继续走「按 key 恢复缓存 / fitContent」的原有逻辑。
   */
  private carriedView(next: ChartResponse): CarriedView | null {
    const previous = this.data;
    if (
      previous === null ||
      previous.market !== next.market ||
      previous.symbol !== next.symbol ||
      previous.interval === next.interval
    ) {
      return null;
    }
    return this.captureView();
  }

  /**
   * 抓取当前视口：缩放精度 + 右边缘。
   *
   * - 全部 K 线都在视口内（fitContent 状态）：刷新后继续显示全部，
   *   否则新增的 K 线会落在视口右侧永远看不到。
   * - 右边缘在留白区：按根数保留，刷新后继续跟随最新。
   * - 右边缘落在 K 线范围内：按时间锚定，刷新后视口内容不随时间漂移。
   */
  private captureView(): CarriedView | null {
    const previous = this.data;
    if (previous === null) {
      return null;
    }
    const timeScale = this.chart.timeScale();
    const range = timeScale.getVisibleLogicalRange();
    const barSpacing = timeScale.options().barSpacing;
    if (range === null || !Number.isFinite(barSpacing) || barSpacing <= 0) {
      return null;
    }
    const lastIndex = previous.bars.length - 1;
    if (range.from <= 0 && range.to >= lastIndex) {
      return {
        barSpacing,
        rightEdgeTime: null,
        rightOffset: 0,
        fitAll: true,
      };
    }
    if (range.to > lastIndex) {
      // 留白不是时间，按根数保留，避免切到更细周期后留白被换算成十几个小时。
      return {
        barSpacing,
        rightEdgeTime: null,
        rightOffset: range.to - lastIndex,
        fitAll: false,
      };
    }
    const rightEdgeTime = this.timeAtLogical(previous, Math.max(0, range.to));
    if (rightEdgeTime === null) {
      return null;
    }
    return { barSpacing, rightEdgeTime, rightOffset: 0, fitAll: false };
  }

  /** 逻辑索引对应的时间；索引可以是小数（视口边界通常落在两根 K 线之间）。 */
  private timeAtLogical(data: ChartResponse, index: number): number | null {
    const bar = data.bars[Math.floor(index)];
    if (bar === undefined) {
      return null;
    }
    return bar.time + (index - Math.floor(index)) * intervalSeconds(data.interval);
  }

  /**
   * 保持缩放精度与右边缘位置：在 K 线范围内按时间锚定，原来左移 100 根 5m
   * （约 8 小时），切到 1h 后就是左移约 8 根；落在留白区则保留相同根数。
   * `scrollPosition` 为负表示向历史回看；锚点早于新窗口最早 K 线时由图表夹紧。
   */
  private restoreCarriedView(view: CarriedView, data: ChartResponse): void {
    const last = data.bars.at(-1);
    if (last === undefined) {
      this.chart.timeScale().fitContent();
      return;
    }
    const timeScale = this.chart.timeScale();
    if (view.fitAll) {
      timeScale.fitContent();
      return;
    }
    timeScale.applyOptions({ barSpacing: view.barSpacing });
    timeScale.scrollToPosition(
      view.rightEdgeTime === null
        ? view.rightOffset
        : (view.rightEdgeTime - last.time) / intervalSeconds(data.interval),
      false,
    );
  }

  setAlphaVisible(visible: boolean): void {
    this.alphaVisible = visible;
    this.alpha.applyOptions({ visible });
    this.renderSummary();
  }

  setAlphaLineWidth(width: number): void {
    this.alpha.applyOptions({ lineWidth: toLineWidth(width) });
  }

  setZigzagVisible(visible: boolean): void {
    this.zigzagVisible = visible;
    this.zigzag.applyOptions({ visible });
    this.refreshMarkers();
    this.renderSummary();
  }

  setZigzagLineWidth(width: number): void {
    this.zigzag.applyOptions({ lineWidth: toLineWidth(width) });
  }

  setSmcVisible(visible: boolean): void {
    this.smcVisible = visible;
    this.smcLayer.setVisible(visible);
    this.renderSummary();
  }

  setTrendSpeedVisible(visible: boolean): void {
    this.trendSpeedVisible = visible;
    this.trendSpeedLayer.setVisible(visible);
  }

  /** 新增或更新一条主图叠加线；同一 id 重复调用只替换数据。 */
  setOverlayLine(
    id: string,
    data: IndicatorDatum[],
    options: OverlayLineOptions,
  ): void {
    const points = data.map(toLine);
    const existing = this.overlaySeries.get(id);
    if (existing !== undefined) {
      existing.series.applyOptions({
        color: options.color,
        lineWidth: options.lineWidth,
        visible: true,
      });
      existing.series.setData(points);
      this.overlaySeries.set(id, {
        ...existing,
        name: options.name,
        data: points,
        visible: true,
      });
      this.renderSummary();
      return;
    }

    const series = this.chart.addSeries(LineSeries, {
      color: options.color,
      lineWidth: options.lineWidth,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    series.setData(points);
    this.overlaySeries.set(id, {
      series,
      name: options.name,
      data: points,
      visible: true,
    });
    this.renderSummary();
  }

  setOverlayVisible(id: string, visible: boolean): void {
    const line = this.overlaySeries.get(id);
    if (line === undefined) {
      return;
    }
    line.series.applyOptions({ visible });
    line.visible = visible;
    this.renderSummary();
  }

  setOverlayLineWidth(id: string, width: number): void {
    this.overlaySeries.get(id)?.series.applyOptions({
      lineWidth: toLineWidth(width),
    });
  }

  removeOverlay(id: string): void {
    const line = this.overlaySeries.get(id);
    if (line === undefined) {
      return;
    }
    this.chart.removeSeries(line.series);
    this.overlaySeries.delete(id);
    this.renderSummary();
  }

  /** 成交量单独占一个 pane；关闭时连同 pane 一起移除。 */
  setVolume(visible: boolean, bars: Bar[]): void {
    if (!visible) {
      if (this.volumeSeries !== null) {
        this.chart.removeSeries(this.volumeSeries);
        this.volumeSeries = null;
        this.chart.removePane(1);
      }
      this.renderSummary();
      return;
    }

    const points: HistogramData<Time>[] = bars.map((bar) => ({
      time: bar.time as UTCTimestamp,
      value: bar.volume,
      color:
        bar.close >= bar.open
          ? "rgba(38, 166, 154, 0.45)"
          : "rgba(239, 83, 80, 0.45)",
    }));

    if (this.volumeSeries === null) {
      this.volumeSeries = this.chart.addSeries(
        HistogramSeries,
        {
          priceFormat: { type: "volume" },
          priceLineVisible: false,
          lastValueVisible: false,
        },
        1,
      );
      this.chart.panes()[1]?.setHeight(120);
    }
    this.volumeSeries.setData(points);
    this.renderSummary();
  }

  setStrategyOverlays(overlays: StrategyOverlay[]): void {
    this.strategyOverlays = overlays;
    this.renderStrategyMarkers();
  }

  /** 复盘模式：持仓区间、入/出场与 MAE/MFE；传 null 清除。 */
  setReviewOverlay(overlay: ReviewOverlay | null): void {
    this.reviewLayer.setOverlay(overlay);
  }

  focusPattern(pattern: Pattern): void {
    if (this.data === null) {
      return;
    }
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

  /** 复盘模式：让当前窗口铺满视口，不改变持久化的主图视野。 */
  fitContent(): void {
    this.chart.timeScale().fitContent();
    this.syncLayout();
    this.syncJumpLatest();
  }

  /**
   * 复盘模式：数据已加载 1000 根，首屏把持仓区间放到视口中部，
   * 两侧各留 `padBars` 根上下文；用户仍可缩放/平移到其余历史。
   */
  focusReviewWindow(entryTime: number, exitTime: number, padBars = 40): void {
    const data = this.data;
    if (data === null) {
      return;
    }
    const timeScale = this.chart.timeScale();
    const entry = timeScale.timeToIndex(entryTime as UTCTimestamp, false);
    const exit = timeScale.timeToIndex(exitTime as UTCTimestamp, false);
    if (entry === null || exit === null) {
      this.fitContent();
      return;
    }
    const from = Math.max(
      0,
      Math.min(Number(entry), Number(exit)) - padBars,
    );
    const to = Math.min(
      data.bars.length - 1,
      Math.max(Number(entry), Number(exit)) + padBars,
    );
    if (to - from < 4) {
      this.fitContent();
      return;
    }
    timeScale.setVisibleLogicalRange({
      from: from as Logical,
      to: to as Logical,
    });
    this.syncLayout();
    this.syncJumpLatest();
  }

  /** 交易清单点行：高亮该笔入场/出场标记，并横向滚到入场，不改缩放。 */
  focusTrade(trade: BacktestTrade): void {
    this.selectedTrade = trade;
    this.renderStrategyMarkers();
    if (this.data === null) {
      return;
    }
    const index = this.data.bars.findIndex((bar) => bar.time === trade.entry_time);
    if (index < 0) {
      return;
    }
    this.patternLayer.scrollToIndex(index, this.data.bars.length);
    this.schedulePersist();
  }

  /** 当前加载窗口内最早一根 K 线的时间；无数据时为 null。 */
  firstBarTime(): number | null {
    const first = this.data?.bars[0];
    return first === undefined ? null : first.time;
  }

  /** 当前加载窗口内最新一根 K 线的时间；无数据时为 null。 */
  lastBarTime(): number | null {
    const last = this.data?.bars.at(-1);
    return last === undefined ? null : last.time;
  }

  /** 某根 K 线是否已在当前加载窗口内。 */
  hasBarTime(time: number): boolean {
    return this.data?.bars.some((bar) => bar.time === time) ?? false;
  }

  /** 绘图状态直接交给主图最上层的 primitive；缩放/平移由图表重绘驱动。 */
  setDrawings(state: DrawingRenderState): void {
    this.drawingLayer.setState(state);
  }

  setDrawingsVisible(visible: boolean): void {
    this.drawingLayer.setVisible(visible);
  }

  /** 主图绘图区宽度（不含右侧价格轴）。 */
  plotWidth(): number {
    return this.chart.timeScale().width();
  }

  /** 主图绘图区高度（第一副图，不含时间轴与成交量副图）。 */
  plotHeight(): number {
    return this.chart.panes()[0]?.getHeight() ?? 0;
  }

  /** UTC 秒 → 像素横坐标；数据范围外按 K 线步长外推，供右侧留白区的绘图锚点使用。 */
  timeToXExtrapolated(time: number): number | null {
    const direct = this.timeToX(time);
    if (direct !== null) {
      return direct;
    }
    const data = this.data;
    const first = data?.bars[0];
    const last = data?.bars.at(-1);
    if (data === null || first === undefined || last === undefined) {
      return null;
    }
    const step = intervalSeconds(data.interval);
    if (step <= 0) {
      return null;
    }
    const logical =
      time >= last.time
        ? data.bars.length - 1 + (time - last.time) / step
        : (time - first.time) / step;
    const x = this.chart.timeScale().logicalToCoordinate(logical as Logical);
    return x === null ? null : Number(x);
  }

  /** 像素横坐标 → UTC 秒；左右留白区按 K 线步长外推。 */
  timeAtXExtrapolated(x: number): number | null {
    const data = this.data;
    const logical = this.logicalAtX(x);
    if (data === null || logical === null) {
      return null;
    }
    const bars = data.bars;
    const first = bars[0];
    const last = bars.at(-1);
    if (first === undefined || last === undefined) {
      return null;
    }
    const step = intervalSeconds(data.interval);
    const lastIndex = bars.length - 1;
    if (logical < 0) {
      return first.time + logical * step;
    }
    if (logical >= lastIndex) {
      return last.time + (logical - lastIndex) * step;
    }
    return this.timeAtLogical(data, logical);
  }

  /** 像素纵坐标 → 价格；用于框选第二个角点。 */
  priceAtY(y: number): number | null {
    return this.candles.coordinateToPrice(y);
  }

  /**
   * OHLC 磁吸：光标靠近某根 K 线的开/高/低/收时，返回该 K 线时间与对应价格。
   * 横向也需落在该 K 线中心附近，避免在右侧留白区误吸附到最后一根。
   */
  snapDrawingPoint(x: number, y: number): DrawingPoint | null {
    const data = this.data;
    const logical = this.logicalAtX(x);
    if (data === null || logical === null || data.bars.length === 0) {
      return null;
    }
    const bar = data.bars[Math.round(logical)];
    if (bar === undefined) {
      return null;
    }
    const barX = this.timeToX(bar.time);
    if (barX === null) {
      return null;
    }
    if (Math.abs(x - barX) > Math.max(6, this.barSpacing() / 2)) {
      return null;
    }

    let bestPrice: number | null = null;
    let bestDistance = Number.POSITIVE_INFINITY;
    for (const price of [bar.open, bar.high, bar.low, bar.close]) {
      const priceY = this.priceToY(price);
      if (priceY === null) {
        continue;
      }
      const distance = Math.abs(y - priceY);
      if (distance < bestDistance) {
        bestDistance = distance;
        bestPrice = price;
      }
    }
    if (bestPrice === null || bestDistance > MAGNET_PRICE_TOLERANCE) {
      return null;
    }
    return { time: bar.time, price: bestPrice };
  }

  /** UTC 秒 → 像素横坐标；用于二维选区叠加层。 */
  timeToX(time: number): number | null {
    const x = this.chart.timeScale().timeToCoordinate(time as UTCTimestamp);
    return x === null ? null : Number(x);
  }

  /** 价格 → 像素纵坐标；用于二维选区叠加层。 */
  priceToY(price: number): number | null {
    return this.candles.priceToCoordinate(price);
  }

  /** 当前时间轴每根 K 线的像素宽度。 */
  barSpacing(): number {
    return this.chart.timeScale().options().barSpacing;
  }

  /** 订阅图表布局变化（缩放/平移/尺寸），返回取消函数。 */
  subscribeLayout(callback: () => void): () => void {
    const timeScale = this.chart.timeScale();
    timeScale.subscribeVisibleLogicalRangeChange(callback);
    timeScale.subscribeSizeChange(callback);
    return () => {
      timeScale.unsubscribeVisibleLogicalRangeChange(callback);
      timeScale.unsubscribeSizeChange(callback);
    };
  }

  /** 像素横坐标 → 逻辑索引；用于把框选位置吸附到 K 线。 */
  logicalAtX(x: number): number | null {
    const logical = this.chart.timeScale().coordinateToLogical(x);
    return logical === null ? null : Number(logical);
  }

  /** 像素横坐标 → UTC 秒；用于定位菜单。 */
  timeAtX(x: number): number | null {
    const time = this.chart.timeScale().coordinateToTime(x);
    return typeof time === "number" ? time : null;
  }

  /** UTC 秒 → 像素横坐标（相对图表容器）。 */
  coordinateAtTime(time: number): number | null {
    return this.chart.timeScale().timeToCoordinate(time as UTCTimestamp);
  }

  /** 框选期间关闭主图平移/缩放，结束后恢复默认交互。 */
  setInteractionEnabled(enabled: boolean): void {
    this.chart.applyOptions({
      handleScroll: enabled,
      handleScale: enabled,
    });
  }

  private renderStrategyMarkers(): void {
    const data = this.data;
    if (data === null) {
      this.strategyMarkers = [];
      this.refreshMarkers();
      return;
    }
    const barTimes = new Set(data.bars.map((bar) => bar.time));
    const selectedPresent =
      this.selectedTrade !== null && barTimes.has(this.selectedTrade.entry_time);
    const markers: SeriesMarker<Time>[] = [];
    for (const overlay of this.strategyOverlays) {
      if (!overlay.visible) {
        continue;
      }
      for (const trade of overlay.trades) {
        if (!barTimes.has(trade.entry_time)) {
          continue;
        }
        const selected = trade === this.selectedTrade;
        markers.push(
          ...toTradeMarkers(
            trade,
            selected,
            selectedPresent && !selected,
            barTimes.has(trade.exit_time),
            overlay.color,
          ),
        );
      }
    }
    this.strategyMarkers = markers;
    this.refreshMarkers();
  }

  private refreshMarkers(): void {
    const patternTimes = new Set(
      this.patternMarkers.map((marker) => Number(marker.time)),
    );
    const pivots = this.zigzagVisible
      ? this.pivotMarkers.filter(
          (marker) => !patternTimes.has(Number(marker.time)),
        )
      : [];
    const merged = [...pivots, ...this.patternMarkers, ...this.strategyMarkers];
    merged.sort((left, right) => Number(left.time) - Number(right.time));
    this.markers.setMarkers(merged);
  }

  /** 按钮贴在价格轴左侧、时间轴上方；两者尺寸随数据和窗口变化，所以动态计算。 */
  private syncLayout(): void {
    const priceWidth = this.chart.priceScale("right").width();
    const axisHeight = this.chart.timeScale().height();
    this.jumpLatest.style.right = `${Math.round(priceWidth) + 10}px`;
    this.jumpLatest.style.bottom = `${Math.round(axisHeight) + 10}px`;
    this.priceAxisTip.syncWidth();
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

    const parts = [
      `${data.symbol} · ${data.interval}`,
      `O ${formatPrice(last.open, this.priceDigits)}`,
      `H ${formatPrice(last.high, this.priceDigits)}`,
      `L ${formatPrice(last.low, this.priceDigits)}`,
      `C ${formatPrice(last.close, this.priceDigits)}`,
    ];
    appendCandleStats(parts, last);
    if (this.alphaVisible) {
      const alpha = data.alpha_trend.at(-1);
      if (alpha !== undefined) {
        parts.push(`Alpha ${formatPrice(alpha.value, this.priceDigits)}`);
      }
    }
    if (this.zigzagVisible) {
      const pivot = data.pivots.at(-1);
      if (pivot !== undefined) {
        parts.push(`Zigzag ${formatPrice(pivot.value, this.priceDigits)}`);
      }
    }
    for (const line of this.overlaySeries.values()) {
      if (!line.visible) {
        continue;
      }
      const point = line.data.at(-1);
      if (point !== undefined) {
        parts.push(`${line.name} ${formatPrice(point.value, this.priceDigits)}`);
      }
    }
    if (this.volumeSeries !== null) {
      parts.push(`Vol ${formatVolume(last.volume)}`);
    }
    this.readout.textContent = parts.join("   ");
  }
}
