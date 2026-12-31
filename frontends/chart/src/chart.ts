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
  BacktestOpenPosition,
  BacktestTrade,
  Bar,
  ChartResponse,
  DailyOhlcBar,
  Pattern,
  PatternPoint,
  PatternStatus,
  StructureHealthPoint,
  VertexRole,
} from "./types";
import type { IndicatorDatum } from "./indicators";
import { ChanlunLayer } from "./chanlunLayer";
import { LegChipLayer } from "./legChipLayer";
import {
  nearestBarIndex,
  resolveVisibleWindow,
  type TimeWindow,
} from "./chartSync";
import { ChartContextMenu } from "./chartContextMenu";
import { DailyOhlcLayer } from "./dailyOhlcLayer";
import { DrawingLayer, type DrawingRenderState } from "./drawingLayer";
import type { DrawingPoint } from "./drawings";
import { PatternLayer } from "./patternLayer";
import { formatPrice, inferPricePrecision } from "./priceFormat";
import { PriceAxisCrosshairTip } from "./priceAxisTip";
import { chartViewKey, type ChartViewStateStore } from "./prefs";
import { ReviewLayer, type ReviewOverlay } from "./reviewLayer";
import { SmcLayer } from "./smcLayer";
import { SessionLayer } from "./sessionLayer";
import { StructureHealthLayer } from "./structureHealthLayer";
import { TradeMarkerLayer } from "./tradeMarkerLayer";
import type {
  ChanlunLayerSpec,
  LegChipLayerSpec,
  MarkerContribution,
  OverlayLineSpec,
  SqueezeMomentumBarSpec,
  SqueezeMomentumStateMarker,
} from "./indicatorRender";
import {
  buildIndicatorReadouts,
  type IndicatorReadoutValue,
  type ReadoutLine,
  type ReadoutPoint,
} from "./indicatorReadouts";
import { mergeMarkers, type MarkerGroup } from "./markerMerge";
import { buildStrategyMarkers } from "./strategyMarkers";
import { mapTimeToX } from "./timeAxis";
import { intervalSeconds } from "./timeframes";
import { TrendSpeedLayer } from "./trendSpeedLayer";

/** 滚轮缩放会连续触发事件，等手势停下来再写 localStorage。 */
const VIEW_PERSIST_DELAY_MS = 250;
/** 回到最新时在右侧保留的空白占视口宽度的比例。 */
const LATEST_RIGHT_MARGIN_RATIO = 1 / 3;
/** 磁吸时鼠标与 OHLC 价位的最大像素距离。 */
const MAGNET_PRICE_TOLERANCE = 8;

export interface StrategyOverlay {
  key: string;
  color: string;
  trades: BacktestTrade[];
  openPositions: BacktestOpenPosition[];
  visible: boolean;
}

export interface OverlayLineOptions {
  name: string;
  color: string;
  lineWidth: LineWidth;
  lineStyle?: "solid" | "dashed";
  /** 是否进入图例实时读数；历史通道线与骨架设为 false。 */
  readout?: boolean;
  /** 指标实例 id；读数按它聚合到对应图例行。 */
  owner?: string;
  /** 同一实例多条线时的短标签，如 下沿 / 上沿。 */
  readoutLabel?: string;
}

interface OverlayLine {
  series: ISeriesApi<"Line">;
  name: string;
  data: LineData<Time>[];
  readoutPoints: IndicatorDatum[];
  visible: boolean;
  readout: boolean;
  owner?: string;
  readoutLabel?: string;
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

function toLineStyle(style: "solid" | "dashed" | undefined): LineStyle {
  return style === "dashed" ? LineStyle.Dashed : LineStyle.Solid;
}

export interface ChartViewOptions {
  container: HTMLElement;
  readout: HTMLElement;
  jumpLatest: HTMLButtonElement;
  viewStore: ChartViewStateStore;
  /** 多图工作区用：视图缓存 key 加面板命名空间，避免同周期面板互相覆盖。 */
  viewKeyNamespace?: string;
  notify: (message: string) => void;
  /** 指标实时读数的消费者；main.ts 用它更新左侧图例行。 */
  onReadouts?: (
    values: ReadonlyMap<string, readonly IndicatorReadoutValue[]>,
  ) => void;
}

/** 封装 lightweight-charts 的创建、数据更新、叠加指标与「回到最新」按钮。 */
export class ChartView {
  private readonly chart: IChartApi;
  private readonly candles: ISeriesApi<"Candlestick">;
  private readonly markers: ISeriesMarkersPluginApi<Time>;
  private readonly patternLayer: PatternLayer;
  private readonly reviewLayer: ReviewLayer;
  private readonly smcLayer: SmcLayer;
  private readonly sessionLayer: SessionLayer;
  private readonly dailyOhlcLayer: DailyOhlcLayer;
  private readonly structureHealthLayer: StructureHealthLayer;
  private readonly tradeMarkerLayer: TradeMarkerLayer;
  private readonly trendSpeedLayer: TrendSpeedLayer;
  private readonly priceAxisTip: PriceAxisCrosshairTip;
  private readonly contextMenu: ChartContextMenu;
  private readonly drawingLayer: DrawingLayer;
  private readonly readout: HTMLElement;
  private readonly onReadouts:
    | ((
        values: ReadonlyMap<string, readonly IndicatorReadoutValue[]>,
      ) => void)
    | null;
  private readonly jumpLatest: HTMLButtonElement;
  private readonly viewStore: ChartViewStateStore;
  private readonly viewKeyNamespace: string;
  private readonly crosshairListeners = new Set<(time: number | null) => void>();
  private readonly rangeListeners = new Set<(window: TimeWindow) => void>();
  private readonly handlePageHide = (): void => {
    this.flushViewState();
  };
  private readonly overlaySeries = new Map<string, OverlayLine>();
  private readonly indicatorMarkers = new Map<string, MarkerContribution>();
  private readonly chanlunLayers = new Map<string, ChanlunLayer>();
  private readonly legChipLayers = new Map<string, LegChipLayer>();
  private supplementalReadoutLines: readonly ReadoutLine[] = [];
  private volumeSeries: ISeriesApi<"Histogram"> | null = null;
  private volumeOwner: string | null = null;
  private volumeReadoutPoints: readonly ReadoutPoint[] = [];
  private volumeVisible = false;
  private volumeBars: readonly Bar[] = [];
  private squeezeSeries: ISeriesApi<"Histogram"> | null = null;
  private squeezeZeroSeries: ISeriesApi<"Line"> | null = null;
  private squeezeMarkerPlugin: ISeriesMarkersPluginApi<Time> | null = null;
  private squeezeVisible = false;
  private squeezeBars: readonly SqueezeMomentumBarSpec[] = [];
  private squeezeStateMarkers: readonly SqueezeMomentumStateMarker[] = [];
  /** 副图排布：成交量固定在上、挤压动量在下，布局变化时才重建 series。 */
  private subPaneLayout: "none" | "volume" | "squeeze" | "both" = "none";
  private data: ChartResponse | null = null;
  /** 回放锁定：逐帧重绘不写回视图缓存、不恢复旧视野，始终贴住回放游标。 */
  private replayPinned = false;
  /** 回放期固定用的蜡烛宽度：进入回放时按当前视野夹到可读区间，之后不再变。 */
  private replayBarSpacing = 6;
  private replaySpacingApplied = false;
  private barTimes: number[] = [];
  private patternMarkers: SeriesMarker<Time>[] = [];
  private strategyMarkers: SeriesMarker<Time>[] = [];
  private strategyOverlays: StrategyOverlay[] = [];
  private selectedTrade: BacktestTrade | null = null;
  private smcVisible = true;
  private sessionVisible = false;
  private sessionShowAsiaRange = true;
  private trendSpeedVisible = false;
  private viewKey: string | null = null;
  private persistTimer: number | null = null;
  private suppressCrosshairBroadcast = false;
  private suppressRangeBroadcast = false;
  private rangeEmitFrame: number | null = null;
  /** 价格轴/读数共用的小数位；默认与 lightweight-charts 一致为 2。 */
  private priceDigits = 2;

  constructor(options: ChartViewOptions) {
    const { container, readout, jumpLatest, viewStore } = options;
    this.readout = readout;
    this.onReadouts = options.onReadouts ?? null;
    this.viewKeyNamespace = options.viewKeyNamespace ?? "";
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
    this.markers = createSeriesMarkers(this.candles, []);
    this.patternLayer = new PatternLayer(this.chart, this.candles);
    this.reviewLayer = new ReviewLayer(this.candles, () => this.priceDigits);
    this.smcLayer = new SmcLayer(this.candles);
    this.sessionLayer = new SessionLayer(this.candles);
    this.dailyOhlcLayer = new DailyOhlcLayer(this.candles);
    this.structureHealthLayer = new StructureHealthLayer(this.candles);
    this.tradeMarkerLayer = new TradeMarkerLayer(this.candles);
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
    window.addEventListener("pagehide", this.handlePageHide);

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
      this.scheduleVisibleWindowEmit();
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
        this.emitCrosshair(null);
        return;
      }

      this.showBarReadout(param.time, bar);
      this.emitCrosshair(typeof param.time === "number" ? param.time : null);
    });
  }

  /** 多图工作区：监听本面板十字光标时间（移出图表时为 null）。 */
  subscribeCrosshairTime(callback: (time: number | null) => void): () => void {
    this.crosshairListeners.add(callback);
    return () => {
      this.crosshairListeners.delete(callback);
    };
  }

  /** 多图工作区：监听本面板可见时间窗口，用于时间轴联动。 */
  subscribeVisibleTimeWindow(callback: (window: TimeWindow) => void): () => void {
    this.rangeListeners.add(callback);
    return () => {
      this.rangeListeners.delete(callback);
    };
  }

  /** 当前可见 K 线的时间窗口；右侧留白按周期步长外推。 */
  visibleTimeWindow(): TimeWindow | null {
    const range = this.chart.timeScale().getVisibleLogicalRange();
    if (range === null || this.data === null) {
      return null;
    }
    return resolveVisibleWindow(
      { from: range.from, to: range.to },
      this.barTimes,
      intervalSeconds(this.data.interval),
    );
  }

  /** 导出当前图表画布（含 primitives，不含十字光标），用于分享卡片。 */
  takeScreenshot(): HTMLCanvasElement {
    return this.chart.takeScreenshot(true, false);
  }

  /** 时间轴联动：把目标面板设置到同一时间窗口。 */
  setVisibleTimeWindow(window: TimeWindow): void {
    this.suppressRangeBroadcast = true;
    try {
      this.chart.timeScale().setVisibleRange({
        from: window.fromTime as UTCTimestamp,
        to: window.toTime as UTCTimestamp,
      });
    } catch {
      // 目标周期历史不足时 lightweight-charts 会拒绝越界范围，保持原视野即可。
    }
    queueMicrotask(() => {
      this.suppressRangeBroadcast = false;
    });
  }

  /**
   * 十字光标联动：按目标面板 K 线就近吸附后放置十字光标。
   * 程序化设置不广播，避免多面板之间形成回环。
   */
  setSyncedCrosshair(time: number | null): void {
    if (time === null) {
      this.suppressCrosshairBroadcast = true;
      this.chart.clearCrosshairPosition();
      queueMicrotask(() => {
        this.suppressCrosshairBroadcast = false;
      });
      this.renderSummary();
      return;
    }
    const index = nearestBarIndex(time, this.barTimes);
    const bar = index === null ? undefined : this.data?.bars[index];
    if (bar === undefined) {
      return;
    }
    this.suppressCrosshairBroadcast = true;
    this.chart.setCrosshairPosition(
      bar.close,
      bar.time as UTCTimestamp,
      this.candles,
    );
    queueMicrotask(() => {
      this.suppressCrosshairBroadcast = false;
    });
    this.showBarReadout(bar.time as UTCTimestamp, {
      open: bar.open,
      high: bar.high,
      low: bar.low,
      close: bar.close,
    });
  }

  /** 释放轻量图表实例与全局监听；布局收缩时由工作区调用。 */
  dispose(): void {
    this.flushViewState();
    if (this.rangeEmitFrame !== null) {
      window.cancelAnimationFrame(this.rangeEmitFrame);
      this.rangeEmitFrame = null;
    }
    window.removeEventListener("pagehide", this.handlePageHide);
    this.crosshairListeners.clear();
    this.rangeListeners.clear();
    this.chart.remove();
  }

  render(data: ChartResponse): void {
    // 回放逐帧重绘：视野由回放游标决定，既不写回缓存也不按时间恢复旧视野。
    if (this.replayPinned) {
      this.renderFrame(data);
      return;
    }
    // 换标的/周期前先把上一份视图写回它自己的 key，避免被新数据覆盖。
    this.flushViewState();
    this.contextMenu.close();
    // 渲染期间的逻辑区间变化属于程序行为，不触发跨面板时间轴联动。
    this.suppressRangeBroadcast = true;
    // 同标的同周期重绘（自动刷新、调整形态严格度、补历史）沿用**当前**视野：
    // 右边缘贴住最新时继续跟随，否则按时间锚定，避免刷新时视口跳动。
    // 同标的切周期沿用换算后的视野；换标的或首次加载则按缓存恢复或 fitContent。
    const carried = this.sameScope(data)
      ? this.captureView()
      : this.carriedView(data);
    const scopeKey = chartViewKey(
      { market: data.market, symbol: data.symbol },
      data.interval,
    );
    this.viewKey =
      this.viewKeyNamespace === ""
        ? scopeKey
        : `${this.viewKeyNamespace}|${scopeKey}`;

    this.applyData(data);

    this.restoreView(carried, data);

    this.syncLayout();
    this.syncJumpLatest();
    this.renderSummary();
    queueMicrotask(() => {
      this.suppressRangeBroadcast = false;
    });
  }

  /** 恢复视野：切周期沿用换算视野，否则按缓存或 fitContent。 */
  private restoreView(carried: CarriedView | null, data: ChartResponse): void {
    const key = this.viewKey;
    const saved = carried === null && key !== null ? this.viewStore.load(key) : null;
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
  }

  /**
   * 回放开关：开启后 `render` 只重画数据、不读写视图缓存，并始终贴住最后一根。
   * 结束回放时传入 `false`，再渲染整窗数据即可恢复原来的跟随/缓存行为。
   */
  setReplayPinned(pinned: boolean): void {
    if (this.replayPinned === pinned) {
      return;
    }
    if (pinned) {
      this.flushViewState();
      const options = this.chart.timeScale().options();
      this.replayBarSpacing = Math.min(Math.max(options.barSpacing, 5), 14);
      this.replaySpacingApplied = false;
    }
    this.replayPinned = pinned;
  }

  /** 画一整窗数据并贴住右边缘；回放专用，不复用视图状态。 */
  private renderFrame(data: ChartResponse): void {
    this.applyData(data);
    if (!this.replaySpacingApplied) {
      // 整窗视图按 1000 根算出的宽度只有零点几像素，直接沿用它会把新数据压成一条线；
      // 回放改成固定的可读宽度，之后每帧只贴住右边缘。
      this.chart.timeScale().applyOptions({ barSpacing: this.replayBarSpacing });
      this.replaySpacingApplied = true;
    }
    this.chart.timeScale().scrollToRealTime();
    this.syncLayout();
    this.syncJumpLatest();
    this.renderSummary();
  }

  /** 写入数据本身（不含视野恢复）；`render` 与回放共用。 */
  private applyData(data: ChartResponse): void {
    this.data = data;
    this.barTimes = data.bars.map((bar) => bar.time);
    this.applyPricePrecision(data.bars);

    this.candles.setData(data.bars.map(toCandle));
    this.tradeMarkerLayer.setBars(data.bars);
    this.patternMarkers = [];
    this.strategyMarkers = [];
    this.indicatorMarkers.clear();
    this.strategyOverlays = [];
    this.selectedTrade = null;
    this.patternLayer.clear();
    this.reviewLayer.clear();
    this.smcLayer.setData(data.smc ?? null, data.bars.at(-1)?.time ?? null);
    this.smcLayer.setVisible(this.smcVisible);
    this.sessionLayer.setData(data.bars, intervalSeconds(data.interval));
    this.sessionLayer.setVisible(this.sessionVisible);
    this.sessionLayer.setShowAsiaRange(this.sessionShowAsiaRange);
    this.dailyOhlcLayer.setTimeAxis(data.bars, intervalSeconds(data.interval));
    this.structureHealthLayer.setData(
      data.bars,
      [],
      intervalSeconds(data.interval),
    );
    this.trendSpeedLayer.setData(data.trend_speed ?? null);
    this.trendSpeedLayer.setVisible(this.trendSpeedVisible);
    // 回放期指标线是按整窗算出来的，含未来信息；一律撤掉，退出回放后再由
    // applyIndicatorsToPane 重建。
    if (this.replayPinned) {
      for (const id of [...this.overlaySeries.keys()]) {
        this.removeOverlay(id);
      }
      this.supplementalReadoutLines = [];
      for (const [id, layer] of [...this.chanlunLayers]) {
        layer.destroy();
        this.chanlunLayers.delete(id);
      }
      for (const [id, layer] of [...this.legChipLayers]) {
        layer.destroy();
        this.legChipLayers.delete(id);
      }
      this.dailyOhlcLayer.clear();
    }
    this.refreshMarkers();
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

  setSmcVisible(visible: boolean): void {
    this.smcVisible = visible;
    this.smcLayer.setVisible(visible);
    this.renderSummary();
  }

  setSessionVisible(visible: boolean, showAsiaRange: boolean): void {
    this.sessionVisible = visible;
    this.sessionShowAsiaRange = showAsiaRange;
    this.sessionLayer.setVisible(visible);
    this.sessionLayer.setShowAsiaRange(showAsiaRange);
  }

  /** 日内日线 OHLC 价位：bars 来自 daily_ohlc study，visible 由指标实例控制。 */
  setDailyOhlc(bars: readonly DailyOhlcBar[], visible: boolean): void {
    this.dailyOhlcLayer.setData(bars, this.data?.interval ?? "");
    this.dailyOhlcLayer.setVisible(visible);
  }

  /** 结构健康度色带：可见性与逐根分级一起写入。 */
  setStructureHealth(
    points: readonly StructureHealthPoint[],
    visible: boolean,
  ): void {
    const data = this.data;
    this.structureHealthLayer.setData(
      data === null ? [] : data.bars,
      points,
      data === null ? 0 : intervalSeconds(data.interval),
    );
    this.structureHealthLayer.setVisible(visible);
  }

  setTrendSpeedVisible(visible: boolean): void {
    this.trendSpeedVisible = visible;
    this.trendSpeedLayer.setVisible(visible);
  }

  /** 按前缀同步指标叠加层：删除计划外的旧 id，再 upsert 计划内的线。 */
  syncOverlays(prefix: string, specs: readonly OverlayLineSpec[]): void {
    const expected = new Set(specs.map((spec) => spec.id));
    for (const id of [...this.overlaySeries.keys()]) {
      if (id.startsWith(prefix) && !expected.has(id)) {
        this.removeOverlay(id);
      }
    }
    for (const spec of specs) {
      this.setOverlayLine(spec.id, spec.points, {
        name: spec.name,
        color: spec.color,
        lineWidth: spec.lineWidth,
        lineStyle: spec.lineStyle,
        readout: spec.readout,
        owner: spec.owner,
        readoutLabel: spec.readoutLabel,
      });
      this.setOverlayVisible(spec.id, spec.visible);
    }
  }

  /** 按前缀同步指标 marker 组；`refreshMarkers` 会与形态/策略一起合并。 */
  syncMarkerContributions(
    prefix: string,
    contributions: readonly MarkerContribution[],
  ): void {
    for (const id of [...this.indicatorMarkers.keys()]) {
      if (id.startsWith(prefix)) {
        this.indicatorMarkers.delete(id);
      }
    }
    for (const contribution of contributions) {
      this.indicatorMarkers.set(contribution.id, contribution);
    }
    this.refreshMarkers();
  }

  /** 按前缀同步缠论中枢图层：计划外的实例销毁 primitive，计划内的更新数据。 */
  syncChanlunLayers(prefix: string, specs: readonly ChanlunLayerSpec[]): void {
    const expected = new Set(specs.map((spec) => spec.id));
    for (const [id, layer] of [...this.chanlunLayers]) {
      if (id.startsWith(prefix) && !expected.has(id)) {
        layer.destroy();
        this.chanlunLayers.delete(id);
      }
    }
    for (const spec of specs) {
      let layer = this.chanlunLayers.get(spec.id);
      if (layer === undefined) {
        layer = new ChanlunLayer(this.candles);
        this.chanlunLayers.set(spec.id, layer);
      }
      layer.setStyle(spec.strokeColor, spec.fillColor);
      layer.setData(spec.zhongshus);
    }
    this.renderSummary();
  }

  /** 按前缀同步逐笔筹码峰图层：计划外的实例销毁 primitive，计划内的更新数据。 */
  syncLegChipLayers(prefix: string, specs: readonly LegChipLayerSpec[]): void {
    const expected = new Set(specs.map((spec) => spec.id));
    for (const [id, layer] of [...this.legChipLayers]) {
      if (id.startsWith(prefix) && !expected.has(id)) {
        layer.destroy();
        this.legChipLayers.delete(id);
      }
    }
    for (const spec of specs) {
      let layer = this.legChipLayers.get(spec.id);
      if (layer === undefined) {
        layer = new LegChipLayer(this.candles);
        this.legChipLayers.set(spec.id, layer);
      }
      layer.setData(spec.legs);
    }
  }

  /** 缠论文本读数；每次渲染计划重建时整体替换。 */
  setSupplementalReadouts(lines: readonly ReadoutLine[]): void {
    this.supplementalReadoutLines = lines;
    this.renderSummary();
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
        lineStyle: toLineStyle(options.lineStyle),
        visible: true,
      });
      existing.series.setData(points);
      this.overlaySeries.set(id, {
        ...existing,
        name: options.name,
        data: points,
        readoutPoints: data,
        visible: true,
        readout: options.readout ?? true,
        owner: options.owner,
        readoutLabel: options.readoutLabel,
      });
      this.renderSummary();
      return;
    }

    const series = this.chart.addSeries(LineSeries, {
      color: options.color,
      lineWidth: options.lineWidth,
      lineStyle: toLineStyle(options.lineStyle),
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    series.setData(points);
    this.overlaySeries.set(id, {
      series,
      name: options.name,
      data: points,
      readoutPoints: data,
      visible: true,
      readout: options.readout ?? true,
      owner: options.owner,
      readoutLabel: options.readoutLabel,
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

  removeOverlay(id: string): void {
    const line = this.overlaySeries.get(id);
    if (line === undefined) {
      return;
    }
    this.chart.removeSeries(line.series);
    this.overlaySeries.delete(id);
    this.renderSummary();
  }

  /** 成交量占独立副图；与挤压动量同时可见时成交量在上、挤压动量在下。 */
  setVolume(
    visible: boolean,
    bars: readonly Bar[],
    owner: string | null = null,
  ): void {
    this.volumeOwner = owner;
    this.volumeVisible = visible;
    this.volumeBars = bars;
    this.applySubPaneLayout();
  }

  /**
   * 挤压动量独立副图：柱体按 Pine 四态着色，零轴圆点逐根标记当根挤压状态。
   * 实时读数走 `setSupplementalReadouts`（由渲染计划统一生成）。
   */
  setSqueezeMomentum(
    visible: boolean,
    bars: readonly SqueezeMomentumBarSpec[],
    stateMarkers: readonly SqueezeMomentumStateMarker[],
  ): void {
    this.squeezeVisible = visible;
    this.squeezeBars = bars;
    this.squeezeStateMarkers = stateMarkers;
    this.applySubPaneLayout();
  }

  /** 副图组合变化时按固定顺序重建；只是数据更新则就地 setData。 */
  private applySubPaneLayout(): void {
    const layout =
      this.volumeVisible && this.squeezeVisible
        ? "both"
        : this.volumeVisible
          ? "volume"
          : this.squeezeVisible
            ? "squeeze"
            : "none";
    if (layout !== this.subPaneLayout) {
      this.removeSubPaneSeries();
      this.subPaneLayout = layout;
      let paneIndex = 1;
      if (layout === "volume" || layout === "both") {
        this.createVolumeSeries(paneIndex);
        paneIndex += 1;
      }
      if (layout === "squeeze" || layout === "both") {
        this.createSqueezeSeries(paneIndex);
        paneIndex += 1;
      }
      for (let index = 1; index < paneIndex; index += 1) {
        this.chart.panes()[index]?.setHeight(120);
      }
    }
    if (this.volumeSeries === null) {
      this.volumeReadoutPoints = [];
    } else {
      this.updateVolumeSeries();
    }
    if (this.squeezeSeries !== null) {
      this.updateSqueezeSeries();
    }
    this.renderSummary();
  }

  private removeSubPaneSeries(): void {
    this.squeezeMarkerPlugin = null;
    if (this.squeezeZeroSeries !== null) {
      this.chart.removeSeries(this.squeezeZeroSeries);
      this.squeezeZeroSeries = null;
    }
    if (this.squeezeSeries !== null) {
      this.chart.removeSeries(this.squeezeSeries);
      this.squeezeSeries = null;
    }
    if (this.volumeSeries !== null) {
      this.chart.removeSeries(this.volumeSeries);
      this.volumeSeries = null;
    }
  }

  private createVolumeSeries(paneIndex: number): void {
    this.volumeSeries = this.chart.addSeries(
      HistogramSeries,
      {
        priceFormat: { type: "volume" },
        priceLineVisible: false,
        lastValueVisible: false,
      },
      paneIndex,
    );
  }

  private updateVolumeSeries(): void {
    const series = this.volumeSeries;
    if (series === null) {
      return;
    }
    const points: HistogramData<Time>[] = this.volumeBars.map((bar) => ({
      time: bar.time as UTCTimestamp,
      value: bar.volume,
      color:
        bar.close >= bar.open
          ? "rgba(38, 166, 154, 0.45)"
          : "rgba(239, 83, 80, 0.45)",
    }));
    this.volumeReadoutPoints = this.volumeBars.map((bar) => ({
      time: bar.time,
      value: bar.volume,
    }));
    series.setData(points);
  }

  private createSqueezeSeries(paneIndex: number): void {
    this.squeezeSeries = this.chart.addSeries(
      HistogramSeries,
      {
        priceLineVisible: false,
        lastValueVisible: false,
        priceFormat: { type: "price", precision: 2, minMove: 0.01 },
      },
      paneIndex,
    );
    // 零值线本身不可见，只作为状态圆点的挂载序列，让圆点落在零轴而不是柱顶。
    this.squeezeZeroSeries = this.chart.addSeries(
      LineSeries,
      {
        color: "rgba(0, 0, 0, 0)",
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
      },
      paneIndex,
    );
    this.squeezeMarkerPlugin = createSeriesMarkers(this.squeezeZeroSeries, []);
  }

  private updateSqueezeSeries(): void {
    const series = this.squeezeSeries;
    const zeroSeries = this.squeezeZeroSeries;
    if (series === null || zeroSeries === null) {
      return;
    }
    series.setData(
      this.squeezeBars.map((bar) => ({
        time: bar.time as UTCTimestamp,
        value: bar.value,
        color: bar.color,
      })),
    );
    zeroSeries.setData(
      this.squeezeBars.map((bar) => ({
        time: bar.time as UTCTimestamp,
        value: 0,
      })),
    );
    this.squeezeMarkerPlugin?.setMarkers(
      this.squeezeStateMarkers.map((marker) => ({
        time: marker.time as UTCTimestamp,
        position: "aboveBar" as const,
        shape: "circle" as const,
        color: marker.color,
      })),
    );
  }

  setStrategyOverlays(overlays: StrategyOverlay[]): void {
    this.strategyOverlays = overlays;
    this.renderStrategyMarkers();
  }

  /** 交易台 overlay：圆标由独立图层绘制，与回测策略 marker 互不干扰。 */
  setTradingOverlay(overlay: StrategyOverlay | null): void {
    this.tradeMarkerLayer.setOverlay(overlay);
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
    if (data === null) {
      return null;
    }
    return mapTimeToX(
      time,
      data.bars,
      intervalSeconds(data.interval),
      this.barSpacing(),
      (barTime) => this.timeToX(barTime),
    );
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
    this.strategyMarkers = buildStrategyMarkers(
      this.strategyOverlays,
      barTimes,
      this.selectedTrade,
    );
    this.refreshMarkers();
  }

  private refreshMarkers(): void {
    const patternTimes = new Set(
      this.patternMarkers.map((marker) => Number(marker.time)),
    );
    const groups: MarkerGroup[] = [
      ...this.indicatorMarkers.values(),
      {
        id: "patterns",
        markers: this.patternMarkers,
        yieldToPatterns: false,
      },
      {
        id: "strategy",
        markers: this.strategyMarkers,
        yieldToPatterns: false,
      },
    ];
    this.markers.setMarkers(mergeMarkers(groups, patternTimes));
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
    if (this.replayPinned) {
      return;
    }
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

  private showBarReadout(
    time: Time,
    bar: Pick<CandlestickData<Time>, "open" | "high" | "low" | "close">,
  ): void {
    const parts = [
      formatTime(time),
      `O ${formatPrice(bar.open, this.priceDigits)}`,
      `H ${formatPrice(bar.high, this.priceDigits)}`,
      `L ${formatPrice(bar.low, this.priceDigits)}`,
      `C ${formatPrice(bar.close, this.priceDigits)}`,
    ];
    appendCandleStats(parts, bar);
    this.readout.textContent = parts.join("   ");
    this.publishReadouts(time as UTCTimestamp);
  }

  private emitCrosshair(time: number | null): void {
    if (this.suppressCrosshairBroadcast || this.crosshairListeners.size === 0) {
      return;
    }
    for (const listener of this.crosshairListeners) {
      listener(time);
    }
  }

  private scheduleVisibleWindowEmit(): void {
    if (
      this.suppressRangeBroadcast ||
      this.rangeListeners.size === 0 ||
      this.rangeEmitFrame !== null
    ) {
      return;
    }
    this.rangeEmitFrame = window.requestAnimationFrame(() => {
      this.rangeEmitFrame = null;
      if (this.suppressRangeBroadcast) {
        return;
      }
      const window = this.visibleTimeWindow();
      if (window === null) {
        return;
      }
      for (const listener of this.rangeListeners) {
        listener(window);
      }
    });
  }

  private renderSummary(): void {
    const data = this.data;
    const last = data?.bars.at(-1);
    if (data === null || last === undefined) {
      this.readout.textContent = "";
      this.onReadouts?.(new Map());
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
    this.readout.textContent = parts.join("   ");
    this.publishReadouts(last.time);
  }

  /** 重新向图例推送一次当前读数；图例行重建后调用。 */
  refreshReadouts(): void {
    this.renderSummary();
  }

  /** 从趋势模式切回或容器尺寸变化后，恢复按钮位置、读数与「回到最新」显隐。 */
  refreshLayout(): void {
    this.syncLayout();
    this.syncJumpLatest();
    this.refreshReadouts();
  }

  /** 把各实例在指定时点的读数格式化为图例文本；时间由十字光标或最新一根决定。 */
  private publishReadouts(time: number): void {
    if (this.onReadouts === null) {
      return;
    }
    const lines: ReadoutLine[] = [];
    for (const line of this.overlaySeries.values()) {
      lines.push({
        owner: line.owner,
        readout: line.readout,
        visible: line.visible,
        readoutLabel: line.readoutLabel,
        points: line.readoutPoints,
      });
    }
    if (this.volumeSeries !== null && this.volumeOwner !== null) {
      lines.push({
        owner: this.volumeOwner,
        readout: true,
        visible: true,
        readoutLabel: "Vol",
        format: "volume",
        points: this.volumeReadoutPoints,
      });
    }
    for (const supplemental of this.supplementalReadoutLines) {
      lines.push(supplemental);
    }

    const raw = buildIndicatorReadouts(lines, time);
    const formatted = new Map<string, IndicatorReadoutValue[]>();
    for (const [owner, entries] of raw) {
      formatted.set(
        owner,
        entries.map((entry) => {
          const text =
            entry.text ??
            (entry.format === "volume"
              ? formatVolume(entry.value)
              : formatPrice(entry.value, this.priceDigits));
          return {
            label: entry.label,
            text: entry.tag === undefined ? text : `${text} ${entry.tag}`,
          };
        }),
      );
    }
    this.onReadouts(formatted);
  }
}
