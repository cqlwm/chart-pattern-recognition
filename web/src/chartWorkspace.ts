/**
 * 多图工作区：布局、面板 DOM、ChartView 实例、活动面板与跨面板联动。
 *
 * 这里不负责行情加载、指标计算、策略回测或侧栏渲染；这些通过回调交给 main.ts。
 */

import type { ChartQuery } from "./api";
import { ChartView } from "./chart";
import type { ChartStatusTone } from "./chartStatus.ts";
import type { IndicatorReadoutValue } from "./indicatorReadouts";
import { displayAlias, marketLabel, type Instrument } from "./instrument";
import {
  defaultPaneIntervals,
  layoutCellCount,
  type LayoutId,
} from "./layout";
import { saveWorkspaceState, type ChartViewStateStore } from "./prefs";
import { createStudyWorkspace, type StudyWorkspace } from "./studyWorkspace";
import { enhanceSelect } from "./themedSelect";
import { INTERVALS, type Interval } from "./timeframes";
import type { ChartResponse } from "./types";
import {
  createWorkspaceState,
  MAX_PANES,
  type StoredPaneState,
  type StoredWorkspaceState,
  type WorkspaceSyncState,
} from "./workspaceState";

export interface ChartPane {
  readonly id: string;
  readonly slot: number;
  instrument: Instrument;
  interval: string;
  data: ChartResponse | null;
  query: ChartQuery | null;
  studyWorkspace: StudyWorkspace;
  studyAbort: AbortController | null;
  refreshWindow: { start: number; data: ChartResponse } | null;
  seq: number;
  loading: boolean;
  loadingMore: boolean;
  historyExhausted: boolean;
  readonly root: HTMLElement;
  readonly canvas: HTMLElement;
  readonly chartHost: HTMLElement;
  readonly overlayHost: HTMLElement;
  readonly headerSymbol: HTMLElement;
  readonly headerMarket: HTMLElement;
  readonly statusEl: HTMLElement;
  readonly statusTextEl: HTMLElement;
  readonly intervalSelect: HTMLSelectElement;
  readonly legendEl: HTMLElement;
  readonly readoutEl: HTMLElement;
  readonly loadMoreButton: HTMLButtonElement;
  readonly view: ChartView;
  updateHeader(): void;
  updateLoadMore(): void;
  /** 面板内头部状态：加载中/失败/缓存数据或当前根数·折点·形态。 */
  setStatus(text: string, tone?: ChartStatusTone): void;
}

export interface ChartWorkspaceOptions {
  grid: HTMLElement;
  viewStore: ChartViewStateStore;
  notify: (message: string) => void;
  onReadouts: (
    pane: ChartPane,
    values: ReadonlyMap<string, readonly IndicatorReadoutValue[]>,
  ) => void;
  onPaneCreate: (pane: ChartPane) => void;
  onLoadMore: (pane: ChartPane) => void;
  /** 返回 false 表示拒绝本次周期切换（例如复盘模式）。 */
  onIntervalChange: (pane: ChartPane, interval: string) => boolean;
  onActiveChange: (pane: ChartPane) => void;
  sharedOverlays: {
    rangeSelection: HTMLElement;
    rangeCapture: HTMLElement;
    drawingCapture: HTMLElement;
  };
}

interface PaneCallbacks {
  parent: HTMLElement;
  viewStore: ChartViewStateStore;
  notify: (message: string) => void;
  onReadouts: (
    pane: ChartPane,
    values: ReadonlyMap<string, readonly IndicatorReadoutValue[]>,
  ) => void;
  onCrosshairTime: (pane: ChartPane, time: number | null) => void;
  onVisibleWindow: (
    pane: ChartPane,
    window: { fromTime: number; toTime: number },
  ) => void;
  requestActivate: (pane: ChartPane) => void;
  requestInterval: (pane: ChartPane, interval: string) => boolean;
  requestLoadMore: (pane: ChartPane) => void;
}

const JUMP_LATEST_ICON =
  '<svg viewBox="0 0 16 16" aria-hidden="true">' +
  '<path d="M3.5 3.5 8 8l-4.5 4.5" /><path d="M8.5 3.5 13 8l-4.5 4.5" />' +
  "</svg>";

const LOAD_MORE_ICON =
  '<svg viewBox="0 0 16 16" aria-hidden="true">' +
  '<path d="M9.5 3.5 5 8l4.5 4.5" /><path d="M13 3.5 8.5 8l4.5 4.5" />' +
  "</svg>";

export class ChartWorkspace {
  private readonly options: ChartWorkspaceOptions;
  private readonly configs: StoredPaneState[];
  private panes: ChartPaneImpl[] = [];
  private layout: LayoutId;
  private activePaneId: string;
  private sync: WorkspaceSyncState;
  private syncingCrosshair = false;
  private syncingTimeRange = false;

  constructor(options: ChartWorkspaceOptions, state: StoredWorkspaceState) {
    this.options = options;
    this.layout = state.layout;
    this.activePaneId = state.activePaneId;
    this.sync = { ...state.sync };
    this.configs = state.panes.map((pane) => ({ ...pane }));
    options.grid.dataset["layout"] = state.layout;
    this.ensurePanes(layoutCellCount(state.layout), false);
    this.updateActiveClass();
  }

  get active(): ChartPane {
    const pane = this.panes.find((item) => item.id === this.activePaneId);
    if (pane === undefined) {
      throw new Error("多图工作区没有活动面板");
    }
    return pane;
  }

  get currentLayout(): LayoutId {
    return this.layout;
  }

  get syncState(): WorkspaceSyncState {
    return { ...this.sync };
  }

  visiblePanes(): readonly ChartPane[] {
    return [...this.panes].sort((a, b) => a.slot - b.slot);
  }

  findPane(id: string): ChartPane | null {
    return this.panes.find((pane) => pane.id === id) ?? null;
  }

  /** 布局切换：收缩时释放尾部面板，扩展时按 slot 配置重建。 */
  setLayout(layout: LayoutId): void {
    if (layout === this.layout) {
      return;
    }
    const previousActive = this.activePaneId;
    this.layout = layout;
    this.options.grid.dataset["layout"] = layout;
    this.ensurePanes(layoutCellCount(layout), true);
    if (!this.panes.some((pane) => pane.id === this.activePaneId)) {
      this.activePaneId = this.panes[0]?.id ?? "pane-1";
    }
    this.updateActiveClass();
    this.persist();
    if (this.activePaneId !== previousActive) {
      this.options.onActiveChange(this.active);
    }
  }

  setActive(id: string): void {
    if (id === this.activePaneId) {
      return;
    }
    const pane = this.findPane(id);
    if (pane === null) {
      return;
    }
    this.activePaneId = id;
    this.updateActiveClass();
    this.persist();
    this.options.onActiveChange(this.active);
  }

  /** 所有面板共用标的；休眠 slot 的配置也一起更新。 */
  setInstrument(instrument: Instrument): void {
    for (const config of this.configs) {
      config.market = instrument.market;
      config.symbol = instrument.symbol;
    }
    for (const pane of this.panes) {
      pane.instrument = { ...instrument };
      pane.updateHeader();
    }
    this.persist();
  }

  /** 更新某个面板的周期；配置合法性与实际加载由 main.ts 回调决定。 */
  setPaneInterval(id: string, interval: string, emit = true): boolean {
    const pane = this.panes.find((item) => item.id === id);
    if (pane === undefined || pane.interval === interval) {
      return true;
    }
    if (!INTERVALS.includes(interval as Interval)) {
      return false;
    }
    const previous = pane.interval;
    pane.interval = interval;
    pane.updateHeader();
    if (emit && !this.options.onIntervalChange(pane, interval)) {
      pane.interval = previous;
      pane.updateHeader();
      return false;
    }
    this.syncConfig(pane);
    this.persist();
    return true;
  }

  setSync(next: Partial<WorkspaceSyncState>): void {
    const changed = {
      crosshair: next.crosshair ?? this.sync.crosshair,
      timeRange: next.timeRange ?? this.sync.timeRange,
    };
    const enablingTimeRange = !this.sync.timeRange && changed.timeRange;
    this.sync = changed;
    this.persist();
    if (enablingTimeRange) {
      this.alignTimeRanges(this.active.id);
    }
  }

  alignTimeRanges(sourceId: string): void {
    const source = this.findPane(sourceId);
    const window = source?.view.visibleTimeWindow() ?? null;
    if (window === null) {
      return;
    }
    this.syncingTimeRange = true;
    try {
      for (const pane of this.panes) {
        if (pane.id !== sourceId) {
          pane.view.setVisibleTimeWindow(window);
        }
      }
    } finally {
      this.syncingTimeRange = false;
    }
  }

  /** 复盘/趋势聚焦：CSS 隐藏非活动面板，退出后恢复原布局。 */
  setFocused(focused: boolean): void {
    this.options.grid.classList.toggle("is-focused", focused);
  }

  private ensurePanes(count: number, emitCreate: boolean): void {
    for (const pane of [...this.panes]) {
      if (pane.slot >= count) {
        pane.dispose();
      }
    }
    this.panes = this.panes.filter((pane) => pane.slot < count);
    this.fillConfigs(count);
    for (let slot = 0; slot < count; slot += 1) {
      if (this.panes.some((pane) => pane.slot === slot)) {
        continue;
      }
      const pane = new ChartPaneImpl(this.configs[slot]!, slot, {
        parent: this.options.grid,
        viewStore: this.options.viewStore,
        notify: this.options.notify,
        onReadouts: this.options.onReadouts,
        onCrosshairTime: (source, time) => this.broadcastCrosshair(source, time),
        onVisibleWindow: (source, window) =>
          this.broadcastTimeRange(source, window),
        requestActivate: (source) => this.setActive(source.id),
        requestInterval: (source, interval) =>
          this.setPaneInterval(source.id, interval, true),
        requestLoadMore: (source) => this.options.onLoadMore(source),
      });
      this.panes.push(pane);
      if (emitCreate) {
        this.options.onPaneCreate(pane);
      }
    }
    this.panes.sort((a, b) => a.slot - b.slot);
  }

  private fillConfigs(count: number): void {
    if (this.configs.length >= count) {
      return;
    }
    const active = this.panes.find((pane) => pane.id === this.activePaneId);
    const fallback = active?.interval ?? "1h";
    const instrument = active?.instrument;
    const intervals = defaultPaneIntervals(fallback as Interval, 4).filter(
      (item) => item !== fallback,
    );
    while (this.configs.length < count) {
      const slot = this.configs.length;
      this.configs.push({
        id: `pane-${slot + 1}`,
        market: instrument?.market ?? "spot",
        symbol: instrument?.symbol ?? "BTCUSDT",
        interval: intervals[slot - 1] ?? fallback,
      });
    }
  }

  private updateActiveClass(): void {
    for (const pane of this.panes) {
      pane.root.classList.toggle("is-active", pane.id === this.activePaneId);
    }
    this.relocateOverlays();
  }

  private relocateOverlays(): void {
    const pane = this.panes.find((item) => item.id === this.activePaneId);
    if (pane === undefined) {
      return;
    }
    pane.overlayHost.append(
      this.options.sharedOverlays.rangeSelection,
      this.options.sharedOverlays.rangeCapture,
      this.options.sharedOverlays.drawingCapture,
    );
  }

  private broadcastCrosshair(source: ChartPane, time: number | null): void {
    if (!this.sync.crosshair || this.syncingCrosshair) {
      return;
    }
    this.syncingCrosshair = true;
    try {
      for (const pane of this.panes) {
        if (pane.id !== source.id) {
          pane.view.setSyncedCrosshair(time);
        }
      }
    } finally {
      this.syncingCrosshair = false;
    }
  }

  private broadcastTimeRange(
    source: ChartPane,
    window: { fromTime: number; toTime: number },
  ): void {
    if (!this.sync.timeRange || this.syncingTimeRange) {
      return;
    }
    this.syncingTimeRange = true;
    try {
      for (const pane of this.panes) {
        if (pane.id !== source.id) {
          pane.view.setVisibleTimeWindow(window);
        }
      }
    } finally {
      this.syncingTimeRange = false;
    }
  }

  private syncConfig(pane: ChartPane): void {
    const config = this.configs[pane.slot];
    if (config === undefined) {
      return;
    }
    config.market = pane.instrument.market;
    config.symbol = pane.instrument.symbol;
    config.interval = pane.interval;
  }

  private persist(): void {
    for (const pane of this.panes) {
      this.syncConfig(pane);
    }
    const state = createWorkspaceState(
      this.layout,
      this.activePaneId,
      this.configs.slice(0, MAX_PANES),
      this.sync,
    );
    saveWorkspaceState(state);
  }
}

class ChartPaneImpl implements ChartPane {
  readonly id: string;
  readonly slot: number;
  instrument: Instrument;
  interval: string;
  data: ChartResponse | null = null;
  query: ChartQuery | null = null;
  studyWorkspace: StudyWorkspace = createStudyWorkspace();
  studyAbort: AbortController | null = null;
  refreshWindow: { start: number; data: ChartResponse } | null = null;
  seq = 0;
  loading = false;
  loadingMore = false;
  historyExhausted = false;
  readonly root: HTMLElement;
  readonly canvas: HTMLElement;
  readonly chartHost: HTMLElement;
  readonly overlayHost: HTMLElement;
  readonly headerSymbol: HTMLElement;
  readonly headerMarket: HTMLElement;
  readonly statusEl: HTMLElement;
  readonly statusTextEl: HTMLElement;
  readonly intervalSelect: HTMLSelectElement;
  readonly legendEl: HTMLElement;
  readonly readoutEl: HTMLElement;
  readonly loadMoreButton: HTMLButtonElement;
  readonly view: ChartView;

  constructor(config: StoredPaneState, slot: number, options: PaneCallbacks) {
    this.id = config.id;
    this.slot = slot;
    this.instrument = { market: config.market, symbol: config.symbol };
    this.interval = config.interval;

    this.root = document.createElement("section");
    this.root.className = "chart-pane";
    this.root.dataset["paneId"] = this.id;
    this.canvas = document.createElement("div");
    this.canvas.className = "chart-pane-canvas";
    this.chartHost = document.createElement("div");
    this.chartHost.className = "chart-pane-chart";
    this.overlayHost = document.createElement("div");
    this.overlayHost.className = "chart-pane-overlays";

    const header = document.createElement("div");
    header.className = "chart-header chart-pane-header";
    const title = document.createElement("div");
    title.className = "chart-title";
    this.headerSymbol = document.createElement("span");
    this.headerSymbol.className = "chart-symbol";
    this.intervalSelect = document.createElement("select");
    this.intervalSelect.className = "chart-interval-select";
    this.intervalSelect.setAttribute("aria-label", "面板周期");
    for (const interval of INTERVALS) {
      const option = document.createElement("option");
      option.value = interval;
      option.textContent = interval;
      this.intervalSelect.append(option);
    }
    this.intervalSelect.value = this.interval;
    this.headerMarket = document.createElement("span");
    this.headerMarket.className = "chart-market";
    this.statusEl = document.createElement("span");
    this.statusEl.className = "chart-status";
    const dot = document.createElement("i");
    dot.className = "live-dot";
    dot.setAttribute("aria-hidden", "true");
    this.statusTextEl = document.createElement("span");
    this.statusTextEl.className = "chart-status-text";
    this.statusEl.append(dot, this.statusTextEl);
    title.append(
      this.headerSymbol,
      this.intervalSelect,
      this.headerMarket,
      this.statusEl,
    );
    header.append(title);

    this.legendEl = document.createElement("div");
    this.legendEl.className = "legend chart-pane-legend";
    this.legendEl.setAttribute("aria-label", "本面板指标");

    this.readoutEl = document.createElement("div");
    this.readoutEl.className = "chart-readout chart-pane-readout";
    this.readoutEl.textContent = "加载中…";

    const jumpLatest = document.createElement("button");
    jumpLatest.type = "button";
    jumpLatest.className = "jump-latest";
    jumpLatest.title = "回到最新 K 线";
    jumpLatest.setAttribute("aria-label", "回到最新 K 线");
    jumpLatest.innerHTML = JUMP_LATEST_ICON;

    this.loadMoreButton = document.createElement("button");
    this.loadMoreButton.type = "button";
    this.loadMoreButton.className = "load-more";
    this.loadMoreButton.innerHTML = LOAD_MORE_ICON;
    this.loadMoreButton.hidden = true;
    this.loadMoreButton.addEventListener("click", () => {
      options.requestLoadMore(this);
    });

    this.canvas.append(this.chartHost, this.overlayHost);
    this.root.append(
      this.canvas,
      header,
      this.legendEl,
      this.readoutEl,
      jumpLatest,
      this.loadMoreButton,
    );
    options.parent.append(this.root);
    enhanceSelect(this.intervalSelect);

    this.view = new ChartView({
      container: this.chartHost,
      readout: this.readoutEl,
      jumpLatest,
      viewStore: options.viewStore,
      viewKeyNamespace: this.id,
      notify: options.notify,
      onReadouts: (values) => options.onReadouts(this, values),
    });

    this.root.addEventListener(
      "pointerdown",
      () => {
        options.requestActivate(this);
      },
      true,
    );
    this.intervalSelect.addEventListener("change", () => {
      options.requestInterval(this, this.intervalSelect.value);
    });
    this.view.subscribeCrosshairTime((time) => {
      options.onCrosshairTime(this, time);
    });
    this.view.subscribeVisibleTimeWindow((window) => {
      options.onVisibleWindow(this, window);
    });

    this.updateHeader();
    this.updateLoadMore();
    this.setStatus("加载中…", "busy");
  }

  setStatus(text: string, tone: ChartStatusTone = "ok"): void {
    this.statusTextEl.textContent = text;
    this.statusEl.classList.toggle("busy", tone === "busy");
    this.statusEl.classList.toggle("error", tone === "error");
  }

  updateHeader(): void {
    this.headerSymbol.textContent = displayAlias(this.instrument);
    this.headerMarket.textContent = marketLabel(this.instrument.market);
    this.intervalSelect.value = this.interval;
  }

  updateLoadMore(): void {
    this.loadMoreButton.hidden = this.data === null;
    this.loadMoreButton.disabled =
      this.loading || this.loadingMore || this.historyExhausted;
    this.loadMoreButton.classList.toggle("is-loading", this.loadingMore);
    const title = this.historyExhausted
      ? "已到该周期可提供的最早历史"
      : this.loadingMore
        ? "加载更多历史中…"
        : this.loading
          ? "图表加载中…"
          : "加载更多 K 线（1000 根）";
    this.loadMoreButton.title = title;
    this.loadMoreButton.setAttribute("aria-label", title);
  }

  dispose(): void {
    this.seq += 1;
    this.studyAbort?.abort();
    this.studyAbort = null;
    this.loading = false;
    this.view.dispose();
    this.root.remove();
  }
}
