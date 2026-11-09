/** 跨周期浮窗：选区在目标周期上的可拖动小图，并叠加主图周期折点。 */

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

import { fetchChart } from "./api";
import { displayAlias } from "./instrument";
import type { RangeSelection } from "./rangeSelection";
import { SelectionLayer } from "./selectionLayer";
import {
  INTERVALS,
  RANGE_WARMUP_BARS,
  formatRangeTime,
  intervalSeconds,
  type Interval,
} from "./timeframes";
import type { Bar, ChartResponse, Market, Pivot } from "./types";

export interface FloatingChartOptions {
  root: HTMLElement;
  head: HTMLElement;
  symbolEl: HTMLElement;
  intervalEl: HTMLElement;
  rangeEl: HTMLElement;
  chartHost: HTMLElement;
  status: HTMLElement;
  intervalSelect: HTMLSelectElement;
  parentToggle: HTMLInputElement;
  parentLabel: HTMLElement;
  closeButton: HTMLButtonElement;
  count: HTMLElement;
  onClose: () => void;
}

export interface FloatingChartOpenOptions {
  market: Market;
  symbol: string;
  selection: RangeSelection;
  mainInterval: string;
  initialInterval: string;
  parentPivots: Pivot[];
  parentInterval: string;
  anchor: DOMRect;
  anchorX: number;
}

const MAX_PARENT_PIVOTS = 10;
const HIGH_COLOR = "#ff7b72";
const LOW_COLOR = "#3fb950";

interface DragState {
  pointerId: number;
  startX: number;
  startY: number;
  left: number;
  top: number;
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

function nearestBarTime(bars: Bar[], time: number): number | null {
  let best: number | null = null;
  let bestDistance = Number.POSITIVE_INFINITY;
  for (const bar of bars) {
    const distance = Math.abs(bar.time - time);
    if (distance < bestDistance) {
      best = bar.time;
      bestDistance = distance;
    }
  }
  return best;
}

export class FloatingChartWindow {
  private readonly options: FloatingChartOptions;
  private chart: IChartApi | null = null;
  private candles: ISeriesApi<"Candlestick"> | null = null;
  private zigzag: ISeriesApi<"Line"> | null = null;
  private selectionLayer: SelectionLayer | null = null;
  private parentMarkers: ISeriesMarkersPluginApi<Time> | null = null;
  private parentLines: Array<ISeriesApi<"Line">> = [];
  private openFlag = false;
  private market: Market = "spot";
  private symbol = "";
  private selection: RangeSelection | null = null;
  private parentPivots: Pivot[] = [];
  private targetInterval = "";
  private showParent = true;
  private lastData: ChartResponse | null = null;
  private seq = 0;
  private drag: DragState | null = null;

  constructor(options: FloatingChartOptions) {
    this.options = options;
    this.options.closeButton.addEventListener("click", () => this.close());
    this.options.intervalSelect.addEventListener("change", () => {
      this.targetInterval = this.options.intervalSelect.value;
      this.updateHeader();
      void this.load();
    });
    this.options.parentToggle.addEventListener("change", () => {
      this.showParent = this.options.parentToggle.checked;
      if (this.lastData !== null) {
        this.renderParent(this.lastData);
      }
    });
    this.options.head.addEventListener("pointerdown", this.handleDragStart);
  }

  get isOpen(): boolean {
    return this.openFlag;
  }

  open(config: FloatingChartOpenOptions): void {
    if (this.openFlag) {
      this.close();
    }
    this.openFlag = true;
    this.market = config.market;
    this.symbol = config.symbol;
    this.selection = config.selection;
    this.parentPivots = config.parentPivots;
    this.targetInterval = config.initialInterval;
    this.showParent = true;
    this.options.parentToggle.checked = true;

    const options = INTERVALS.filter(
      (interval) => interval !== config.mainInterval,
    );
    this.options.intervalSelect.replaceChildren(
      ...options.map((interval) => {
        const option = document.createElement("option");
        option.value = interval;
        option.textContent = interval;
        return option;
      }),
    );
    if (options.includes(config.initialInterval as Interval)) {
      this.options.intervalSelect.value = config.initialInterval;
    } else {
      const fallback = options[0];
      if (fallback !== undefined) {
        this.targetInterval = fallback;
        this.options.intervalSelect.value = fallback;
      }
    }

    this.options.parentLabel.textContent = `主图 ${config.parentInterval} 折点`;
    this.options.rangeEl.textContent =
      `${formatRangeTime(config.selection.startTime)} → ` +
      `${formatRangeTime(config.selection.coverEndTime)} · ` +
      `主图 ${config.selection.bars} 根 ${config.mainInterval}`;
    this.updateHeader();
    this.options.root.hidden = false;
    this.ensureChart();
    this.place(config);
    document.addEventListener("keydown", this.handleKeyDown);
    void this.load();
  }

  close(): void {
    if (!this.openFlag) {
      return;
    }
    this.openFlag = false;
    this.seq += 1;
    this.drag = null;
    document.removeEventListener("keydown", this.handleKeyDown);
    this.destroyChart();
    this.options.root.hidden = true;
    this.options.status.hidden = true;
    this.options.onClose();
  }

  private ensureChart(): void {
    if (this.chart !== null) {
      return;
    }
    this.chart = createChart(this.options.chartHost, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: "#080b11" },
        textColor: "#aeb8c5",
        fontFamily:
          "'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif",
        fontSize: 10,
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: "rgba(255, 255, 255, 0.045)" },
        horzLines: { color: "rgba(255, 255, 255, 0.045)" },
      },
      rightPriceScale: {
        borderColor: "rgba(255, 255, 255, 0.08)",
        scaleMargins: { top: 0.12, bottom: 0.12 },
      },
      timeScale: {
        borderColor: "rgba(255, 255, 255, 0.08)",
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 1,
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
    this.zigzag = this.chart.addSeries(LineSeries, {
      color: "#f0b90b",
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    this.selectionLayer = new SelectionLayer(this.candles);
    this.parentMarkers = createSeriesMarkers(this.candles, []);
  }

  private destroyChart(): void {
    this.chart?.remove();
    this.chart = null;
    this.candles = null;
    this.zigzag = null;
    this.selectionLayer = null;
    this.parentMarkers = null;
    this.parentLines = [];
    this.lastData = null;
  }

  private async load(): Promise<void> {
    const selection = this.selection;
    if (selection === null || !this.openFlag) {
      return;
    }
    const target = this.targetInterval;
    const step = intervalSeconds(target);
    const warmup = RANGE_WARMUP_BARS;
    const start = selection.startTime - warmup * step;
    const end = selection.coverEndTime - 1;
    const seq = ++this.seq;
    this.setStatus(`加载 ${target} 区间…`, "loading");
    try {
      const data = await fetchChart({
        market: this.market,
        symbol: this.symbol,
        interval: target,
        limit: 1000,
        start,
        end,
      });
      if (seq !== this.seq || !this.openFlag) {
        return;
      }
      if (data.market !== this.market || data.symbol !== this.symbol) {
        this.clearChartData();
        this.setStatus(
          `行情身份不一致：请求 ${this.market}:${this.symbol}，返回 ${data.market}:${data.symbol}`,
          "error",
        );
        return;
      }
      if (data.bars.length === 0) {
        this.clearChartData();
        this.setStatus(`所选区间没有 ${target} K 线`, "error");
        return;
      }
      this.lastData = data;
      this.render(data);
      this.setStatus(null);
    } catch (error) {
      if (seq !== this.seq || !this.openFlag) {
        return;
      }
      this.clearChartData();
      this.setStatus(
        `加载失败：${error instanceof Error ? error.message : String(error)}`,
        "error",
      );
    }
  }

  private render(data: ChartResponse): void {
    if (this.candles === null || this.zigzag === null) {
      return;
    }
    this.candles.setData(data.bars.map(toCandle));
    this.zigzag.setData(data.pivots.map(toLine));
    this.renderParent(data);
    this.renderSelectionBand(data);
    this.setVisibleRange(data);

    const selection = this.selection;
    if (selection !== null) {
      const target = this.targetInterval;
      const step = intervalSeconds(target);
      const visible = data.bars.filter(
        (bar) =>
          bar.time < selection.coverEndTime &&
          bar.time + step > selection.startTime,
      ).length;
      const firstTime = data.bars[0]?.time;
      const lastTime = data.bars.at(-1)?.time;
      const missing =
        (firstTime !== undefined && firstTime > selection.startTime) ||
        (lastTime !== undefined && lastTime + step < selection.coverEndTime);
      this.options.count.textContent =
        `选区 ${visible} 根 ${target} · 上下文 ${Math.max(0, data.bars.length - visible)} 根` +
        (missing ? " · 数据未覆盖完整选区" : "");
    }
  }

  private renderSelectionBand(data: ChartResponse): void {
    const selection = this.selection;
    if (selection === null || this.selectionLayer === null) {
      return;
    }
    const step = intervalSeconds(this.targetInterval);
    const overlaps = data.bars
      .map((bar, index) => ({ bar, index }))
      .filter(
        ({ bar }) =>
          bar.time < selection.coverEndTime &&
          bar.time + step > selection.startTime,
      );
    if (overlaps.length === 0) {
      this.selectionLayer.clear();
      return;
    }
    const first = overlaps[0]?.index ?? 0;
    const last = overlaps.at(-1)?.index ?? first;
    this.selectionLayer.setRange(first, last);
  }

  private setVisibleRange(data: ChartResponse): void {
    const selection = this.selection;
    if (selection === null || this.chart === null) {
      return;
    }
    const step = intervalSeconds(this.targetInterval);
    const first = data.bars[0]?.time ?? selection.startTime;
    const last = data.bars.at(-1)?.time ?? selection.endTime;
    let from = Math.max(selection.startTime, first);
    let to = Math.min(selection.coverEndTime, last + step);
    // 选区很短时至少展示 6 根目标周期 K 线，避免出现整屏只有半根蜡烛。
    const minSpan = step * 6;
    if (to - from < minSpan) {
      const center = (from + to) / 2;
      from = Math.max(first, center - minSpan / 2);
      to = Math.min(last + step, center + minSpan / 2);
    }
    if (to <= from) {
      this.chart.timeScale().fitContent();
      return;
    }
    this.chart.timeScale().setVisibleRange({
      from: from as UTCTimestamp,
      to: to as UTCTimestamp,
    });
  }

  private renderParent(data: ChartResponse): void {
    if (this.chart === null || this.parentMarkers === null) {
      return;
    }
    for (const line of this.parentLines) {
      this.chart.removeSeries(line);
    }
    this.parentLines = [];
    this.parentMarkers.setMarkers([]);

    const selection = this.selection;
    if (!this.showParent || selection === null) {
      return;
    }
    const visibleBars = data.bars.filter(
      (bar) =>
        bar.time >= selection.startTime && bar.time < selection.coverEndTime,
    );
    if (visibleBars.length === 0) {
      return;
    }
    const minLow = Math.min(...visibleBars.map((bar) => bar.low));
    const maxHigh = Math.max(...visibleBars.map((bar) => bar.high));
    const pivots = this.parentPivots
      .filter(
        (pivot) =>
          pivot.confirmed &&
          pivot.time >= selection.startTime &&
          pivot.time < selection.coverEndTime &&
          pivot.value >= minLow &&
          pivot.value <= maxHigh,
      )
      .slice(-MAX_PARENT_PIVOTS);
    if (pivots.length === 0) {
      return;
    }

    const firstTime = visibleBars[0]?.time;
    const lastTime = visibleBars.at(-1)?.time;
    if (firstTime === undefined || lastTime === undefined) {
      return;
    }
    const markers: SeriesMarker<Time>[] = [];
    for (const pivot of pivots) {
      const high = pivot.kind === "high";
      const color = high ? HIGH_COLOR : LOW_COLOR;
      const line = this.chart.addSeries(LineSeries, {
        color,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
      });
      line.setData([
        { time: firstTime as UTCTimestamp, value: pivot.value },
        { time: lastTime as UTCTimestamp, value: pivot.value },
      ]);
      this.parentLines.push(line);

      const markerTime = nearestBarTime(visibleBars, pivot.time);
      if (markerTime !== null) {
        markers.push({
          time: markerTime as UTCTimestamp,
          position: high ? "aboveBar" : "belowBar",
          shape: "circle",
          color,
          text: high ? "主高" : "主低",
        });
      }
    }
    this.parentMarkers.setMarkers(markers);
  }

  private clearChartData(): void {
    this.candles?.setData([]);
    this.zigzag?.setData([]);
    if (this.chart !== null) {
      for (const line of this.parentLines) {
        this.chart.removeSeries(line);
      }
    }
    this.parentLines = [];
    this.parentMarkers?.setMarkers([]);
    this.lastData = null;
    this.options.count.textContent = "";
  }

  private setStatus(
    message: string | null,
    tone: "loading" | "error" = "loading",
  ): void {
    if (message === null) {
      this.options.status.hidden = true;
      this.options.status.textContent = "";
      return;
    }
    this.options.status.hidden = false;
    this.options.status.className = `floating-status ${tone}`;
    this.options.status.textContent = message;
  }

  private updateHeader(): void {
    this.options.symbolEl.textContent = displayAlias({
      market: this.market,
      symbol: this.symbol,
    });
    this.options.intervalEl.textContent = this.targetInterval;
  }

  private place(config: FloatingChartOpenOptions): void {
    if (window.matchMedia("(max-width: 760px)").matches) {
      this.options.root.style.left = "";
      this.options.root.style.top = "";
      return;
    }
    const width = Math.min(560, window.innerWidth - 32);
    const height = Math.min(430, window.innerHeight - 120);
    const preferRight = config.anchorX < config.anchor.width / 2;
    let left = preferRight
      ? config.anchor.left + config.anchor.width - width - 24
      : config.anchor.left + 24;
    left = Math.min(
      window.innerWidth - width - 12,
      Math.max(12, left),
    );
    const top = Math.min(
      window.innerHeight - height - 12,
      Math.max(64, config.anchor.top + 120),
    );
    this.options.root.style.width = `${width}px`;
    this.options.root.style.height = `${height}px`;
    this.options.root.style.left = `${Math.round(left)}px`;
    this.options.root.style.top = `${Math.round(top)}px`;
  }

  private readonly handleDragStart = (event: PointerEvent): void => {
    if (window.matchMedia("(max-width: 760px)").matches) {
      return;
    }
    const target = event.target;
    if (target instanceof Element && target.closest(".floating-controls") !== null) {
      return;
    }
    event.preventDefault();
    const rect = this.options.root.getBoundingClientRect();
    this.drag = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      left: rect.left,
      top: rect.top,
    };
    this.options.head.setPointerCapture(event.pointerId);
    this.options.head.addEventListener("pointermove", this.handleDragMove);
    this.options.head.addEventListener("pointerup", this.handleDragEnd);
    this.options.head.addEventListener("pointercancel", this.handleDragEnd);
  };

  private readonly handleDragMove = (event: PointerEvent): void => {
    const drag = this.drag;
    if (drag === null) {
      return;
    }
    const width = this.options.root.offsetWidth;
    const height = this.options.root.offsetHeight;
    const left = Math.min(
      window.innerWidth - width - 8,
      Math.max(8, drag.left + event.clientX - drag.startX),
    );
    const top = Math.min(
      window.innerHeight - height - 8,
      Math.max(8, drag.top + event.clientY - drag.startY),
    );
    this.options.root.style.left = `${Math.round(left)}px`;
    this.options.root.style.top = `${Math.round(top)}px`;
  };

  private readonly handleDragEnd = (): void => {
    const drag = this.drag;
    this.drag = null;
    if (drag !== null && this.options.head.hasPointerCapture(drag.pointerId)) {
      this.options.head.releasePointerCapture(drag.pointerId);
    }
    this.options.head.removeEventListener("pointermove", this.handleDragMove);
    this.options.head.removeEventListener("pointerup", this.handleDragEnd);
    this.options.head.removeEventListener("pointercancel", this.handleDragEnd);
  };

  private readonly handleKeyDown = (event: KeyboardEvent): void => {
    if (event.key === "Escape") {
      event.preventDefault();
      this.close();
    }
  };
}
