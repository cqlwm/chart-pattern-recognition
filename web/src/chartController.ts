/** 图表加载控制器：模式切换、asynchronous 请求守卫、趋势参数与时间图加载/刷新。 */

import type { ChartQuery, TrendBarsQuery } from "./api.ts";
import {
  assertChartIdentity,
  assertTrendInstrument,
  buildChartQuery,
  buildTrendQuery,
  isChartIdentityEqual,
  trendScopeMatches,
} from "./chartRequests.ts";
import type { ChartStatusTone } from "./chartStatus.ts";
import { earlierHistoryStart, historyExtends } from "./chartSync.ts";
import { errorMessage } from "./feedback.ts";
import type { ChartPane } from "./chartWorkspace.ts";
import type { Instrument } from "./instrument.ts";
import {
  DEFAULT_TREND_PARAMS,
  saveChartMode,
  saveTrendParams,
  type ChartMode,
  type TrendParams,
} from "./prefs.ts";
import { LatestRequest } from "./requestGuard.ts";
import { intervalSeconds } from "./timeframes.ts";
import type { ChartResponse, TrendBarsResponse } from "./types.ts";

/** 图表接口与默认查询共用同一批次大小。 */
export const CHART_LOAD_LIMIT = 1000;
const TREND_DEBOUNCE_MS = 300;

export interface ChartWorkspacePort {
  readonly active: ChartPane;
  visiblePanes(): readonly ChartPane[];
  setInstrument(instrument: Instrument): void;
}

export interface ChartSessionPort {
  data: ChartResponse | null;
  readonly interval: string;
  setInterval(interval: string): void;
}

export interface ChartFeedbackPort {
  readonly isLoading: boolean;
  setLoading(loading: boolean): void;
  hideError(): void;
  showError(message: string): void;
  showToast(message: string): void;
}

export interface ChartControllerHost {
  workspace: ChartWorkspacePort;
  session: ChartSessionPort;
  feedback: ChartFeedbackPort;
  fetchChart(query: ChartQuery): Promise<ChartResponse>;
  fetchTrendBars(query: TrendBarsQuery): Promise<TrendBarsResponse>;
  resolveSymbol(): Instrument | null;
  isLocked(): boolean;
  patternMinScore(): number;
  applyPane(
    pane: ChartPane,
    data: ChartResponse,
    rerun: boolean,
    query: ChartQuery,
  ): void;
  abortReplay(): void;
  /** 开始手动加载：清理选区、保存配置、同步工作区与顶栏，并作废旧的回看定位请求。 */
  onLoadStart(instrument: Instrument, mode: ChartMode): void;
  scheduleAutoRefresh(): void;
  runAutoRefreshTask(task: () => Promise<void>): Promise<void>;
  applyModeUi(mode: ChartMode): void;
  applyTrendInputs(params: TrendParams): void;
  /** 展示趋势数据；syncScope 为 true 时同时同步当前标的/周期与交易面板。 */
  showTrend(data: TrendBarsResponse, resetView: boolean, syncScope: boolean): void;
  /** 更新趋势图头部状态（加载中、失败或段数统计）。 */
  setTrendStatus(text: string, tone: ChartStatusTone): void;
  showTimeMode(data: ChartResponse): void;
  onActiveIntervalChanged(pane: ChartPane, interval: string): void;
  setTimer(callback: () => void, delayMs: number): number;
  clearTimer(handle: number): void;
}

export interface ChartControllerOptions {
  mode: ChartMode;
  trendParams: TrendParams;
}

interface LoadPaneOptions {
  rerun?: boolean;
}

export class ChartController {
  private readonly host: ChartControllerHost;
  private chartMode: ChartMode;
  private trendParams: TrendParams;
  private trendData: TrendBarsResponse | null = null;
  private readonly trendRequest = new LatestRequest();
  private readonly focusRequest = new LatestRequest();
  private trendDebounce: number | null = null;

  constructor(host: ChartControllerHost, options: ChartControllerOptions) {
    this.host = host;
    this.chartMode = options.mode;
    this.trendParams = options.trendParams;
  }

  get mode(): ChartMode {
    return this.chartMode;
  }

  get params(): TrendParams {
    return this.trendParams;
  }

  get currentTrendData(): TrendBarsResponse | null {
    return this.trendData;
  }

  get isTrendMode(): boolean {
    return this.chartMode === "trend";
  }

  /** 视图切换：先更新模式与界面，再复用缓存或重新加载。 */
  switchMode(mode: ChartMode): void {
    if (mode === this.chartMode || this.host.isLocked()) {
      return;
    }
    const instrument = this.host.resolveSymbol();
    if (instrument === null) {
      return;
    }

    this.chartMode = mode;
    saveChartMode(mode);
    this.cancelTrendDebounce();
    if (mode === "time") {
      this.trendRequest.invalidate();
    }
    this.host.applyModeUi(mode);

    if (mode === "trend") {
      if (
        trendScopeMatches(
          this.trendData,
          instrument,
          this.host.session.interval,
          this.trendParams,
        )
      ) {
        this.host.showTrend(this.trendData, false, false);
        return;
      }
      this.reloadTrend(true);
      return;
    }

    const data = this.host.session.data;
    const matches =
      data !== null &&
      data.market === instrument.market &&
      data.symbol === instrument.symbol &&
      data.interval === this.host.session.interval;
    if (matches && data !== null) {
      this.host.showTimeMode(data);
      if (this.host.workspace.visiblePanes().some((pane) => pane.data === null)) {
        void this.load();
      } else {
        // 趋势模式下自动刷新只更新趋势图；切回时间图时静默补一次最新行情。
        void this.refreshChart();
      }
    } else {
      void this.load();
    }
  }

  /** 趋势参数输入变化：数值夹取、立即渲染或防抖重载。 */
  updateTrendParams(
    periodRaw: number,
    multipleRaw: number,
    showIncomplete: boolean,
  ): void {
    const previous = this.trendParams;
    const next: TrendParams = {
      period: Number.isFinite(periodRaw)
        ? Math.min(200, Math.max(2, Math.round(periodRaw)))
        : DEFAULT_TREND_PARAMS.period,
      multiple: Number.isFinite(multipleRaw)
        ? Math.min(10, Math.max(0.1, multipleRaw))
        : DEFAULT_TREND_PARAMS.multiple,
      showIncomplete,
    };
    const recompute =
      next.period !== previous.period ||
      Math.abs(next.multiple - previous.multiple) >= 1e-9;
    this.trendParams = next;
    saveTrendParams(next);
    this.host.applyTrendInputs(next);

    if (this.chartMode !== "trend") {
      return;
    }
    if (!recompute) {
      if (this.trendData !== null) {
        this.host.showTrend(this.trendData, false, false);
      }
      return;
    }

    this.trendData = null;
    this.trendRequest.invalidate();
    this.cancelTrendDebounce();
    this.trendDebounce = this.host.setTimer(() => {
      this.trendDebounce = null;
      this.reloadTrend(true);
    }, TREND_DEBOUNCE_MS);
  }

  /** 手动加载当前标的的所有可见面板（趋势模式下只加载趋势图）。 */
  async load(): Promise<void> {
    this.host.abortReplay();
    const instrument = this.host.resolveSymbol();
    if (instrument === null) {
      return;
    }
    this.focusRequest.invalidate();
    const feedback = this.host.feedback;
    const mode = this.chartMode;
    feedback.setLoading(true);
    feedback.hideError();
    this.host.onLoadStart(instrument, mode);

    if (mode === "trend") {
      this.host.setTrendStatus("加载中…", "busy");
      try {
        await this.loadTrend(instrument, this.host.session.interval, true);
      } catch (error) {
        this.host.setTrendStatus("加载失败", "error");
        feedback.showError(errorMessage(error));
      } finally {
        feedback.setLoading(false);
        this.host.scheduleAutoRefresh();
      }
      return;
    }

    try {
      await Promise.all(
        this.host.workspace.visiblePanes().map((pane) =>
          this.loadPane(pane, {
            rerun: pane.id === this.host.workspace.active.id,
          }),
        ),
      );
    } finally {
      feedback.setLoading(false);
      // 手动加载后重新计时，避免刚加载完又被自动刷新拉一次。
      this.host.scheduleAutoRefresh();
    }
  }

  async loadActivePane(): Promise<void> {
    const feedback = this.host.feedback;
    feedback.setLoading(true);
    feedback.hideError();
    try {
      await this.loadPane(this.host.workspace.active, { rerun: true });
    } finally {
      feedback.setLoading(false);
      this.host.scheduleAutoRefresh();
    }
  }

  /** 加载单个面板；非活动面板只更新自己的状态，不写活动面板全局态。 */
  async loadPane(
    pane: ChartPane,
    options: LoadPaneOptions = {},
  ): Promise<void> {
    if (this.chartMode === "trend") {
      return;
    }
    const instrument = pane.instrument;
    const interval = pane.interval;
    const query = buildChartQuery(
      instrument,
      interval,
      CHART_LOAD_LIMIT,
      this.host.patternMinScore(),
    );
    const seq = ++pane.seq;
    pane.loading = true;
    pane.loadingMore = false;
    pane.historyExhausted = false;
    pane.setStatus("加载中…", "busy");
    pane.updateLoadMore();

    try {
      const data = await this.host.fetchChart(query);
      if (seq !== pane.seq || this.chartMode !== "time") {
        return;
      }
      assertChartIdentity(
        { market: instrument.market, symbol: instrument.symbol, interval },
        data,
      );
      pane.refreshWindow = null;
      this.host.applyPane(pane, data, options.rerun === true, query);
    } catch (error) {
      if (seq !== pane.seq) {
        return;
      }
      pane.setStatus("加载失败", "error");
      if (pane.id === this.host.workspace.active.id) {
        this.host.feedback.showError(errorMessage(error));
      }
    } finally {
      if (seq === pane.seq) {
        pane.loading = false;
        pane.updateLoadMore();
      }
    }
  }

  /** 面板周期切换：先由工作区更新配置，再决定重载单面板还是整图趋势。 */
  handlePaneIntervalChange(pane: ChartPane, interval: string): boolean {
    if (this.host.isLocked()) {
      return false;
    }
    this.host.session.setInterval(interval);
    if (pane.id === this.host.workspace.active.id) {
      this.host.onActiveIntervalChanged(pane, interval);
    }
    if (this.chartMode === "trend") {
      if (pane.id === this.host.workspace.active.id) {
        this.reloadTrend(true);
      }
      return true;
    }
    if (pane.id === this.host.workspace.active.id) {
      void this.loadActivePane();
    } else {
      void this.loadPane(pane, { rerun: false });
    }
    return true;
  }

  /** 只刷新图表与形态清单，不重跑策略；用于调整形态严格度。 */
  async reloadPatterns(): Promise<void> {
    await Promise.all(
      this.host.workspace
        .visiblePanes()
        .filter((pane) => pane.data !== null)
        .map((pane) => this.reloadPanePatterns(pane)),
    );
  }

  async reloadPanePatterns(pane: ChartPane): Promise<void> {
    const data = pane.data;
    if (data === null) {
      return;
    }
    const seq = pane.seq;
    const query = buildChartQuery(
      { market: data.market, symbol: data.symbol },
      data.interval,
      CHART_LOAD_LIMIT,
      this.host.patternMinScore(),
      data.bars[0]?.time,
    );
    try {
      const next = await this.host.fetchChart(query);
      if (pane.seq !== seq || pane.data !== data) {
        return;
      }
      this.host.applyPane(pane, next, false, query);
    } catch (error) {
      this.host.feedback.showToast(errorMessage(error));
    }
  }

  /** 「加载更多」：每次向前扩一页历史，保留当前视野。 */
  async loadMoreHistory(pane: ChartPane): Promise<void> {
    const data = pane.data;
    const first = data?.bars[0];
    if (
      data === null ||
      first === undefined ||
      pane.loading ||
      pane.loadingMore ||
      pane.historyExhausted ||
      this.chartMode !== "time"
    ) {
      return;
    }

    const start = earlierHistoryStart(
      first.time,
      intervalSeconds(data.interval),
    );
    const query = buildChartQuery(
      { market: data.market, symbol: data.symbol },
      data.interval,
      CHART_LOAD_LIMIT,
      this.host.patternMinScore(),
      start,
    );
    const seq = pane.seq;
    pane.loadingMore = true;
    pane.updateLoadMore();

    try {
      const next = await this.host.fetchChart(query);
      if (pane.seq !== seq || pane.data !== data || this.chartMode !== "time") {
        return;
      }
      assertChartIdentity(
        { market: data.market, symbol: data.symbol, interval: data.interval },
        next,
      );
      if (!historyExtends(first.time, next.bars[0]?.time)) {
        pane.historyExhausted = true;
        this.host.feedback.showToast("已到该周期可提供的最早历史");
        return;
      }
      pane.refreshWindow = null;
      this.host.applyPane(pane, next, false, query);
    } catch (error) {
      if (pane.seq === seq) {
        this.host.feedback.showToast(`加载更多失败：${errorMessage(error)}`);
      }
    } finally {
      if (pane.seq === seq) {
        pane.loadingMore = false;
        pane.updateLoadMore();
      }
    }
  }

  /** 自动刷新定时任务：趋势模式刷新趋势图，时间模式刷新所有可见面板。 */
  async refreshForTimer(): Promise<void> {
    if (this.chartMode === "trend") {
      await this.refreshTrend();
    } else {
      await Promise.all(
        this.host.workspace.visiblePanes().map((pane) => this.refreshPane(pane)),
      );
    }
  }

  /** 在自动刷新互斥标记内静默刷新当前视图。 */
  async refreshChart(): Promise<void> {
    await this.host.runAutoRefreshTask(async () => {
      if (this.chartMode === "trend") {
        await this.refreshTrend();
      } else {
        await this.refreshPane(this.host.workspace.active);
      }
    });
  }

  /**
   * 把当前窗口向右延伸到最新并原地重绘：首次以首根 K 线为起点，之后复用同一个起点，
   * 避免后端对齐余量让窗口逐轮变长。
   */
  async refreshTrend(): Promise<void> {
    const data = this.trendData;
    if (data === null) {
      return;
    }
    const instrument: Instrument = { market: data.market, symbol: data.symbol };
    const next = await this.host.fetchTrendBars(
      buildTrendQuery(instrument, data.interval, CHART_LOAD_LIMIT, this.trendParams),
    );
    if (this.trendData !== data || this.chartMode !== "trend") {
      return;
    }
    if (
      next.market !== data.market ||
      next.symbol !== data.symbol ||
      next.interval !== data.interval
    ) {
      return;
    }
    this.trendData = next;
    this.host.showTrend(next, false, false);
  }

  async refreshPane(pane: ChartPane): Promise<void> {
    const data = pane.data;
    if (data === null) {
      return;
    }
    const seq = pane.seq;
    const start =
      pane.refreshWindow !== null && pane.refreshWindow.data === data
        ? pane.refreshWindow.start
        : data.bars[0]?.time;
    if (start === undefined) {
      return;
    }
    try {
      const query = buildChartQuery(
        { market: data.market, symbol: data.symbol },
        data.interval,
        CHART_LOAD_LIMIT,
        this.host.patternMinScore(),
        start,
      );
      const next = await this.host.fetchChart(query);
      // 请求期间手动加载/切换标的/切换周期/收缩布局都会替换面板，此时丢弃这次结果。
      if (pane.seq !== seq || pane.data !== data) {
        return;
      }
      if (this.chartMode !== "time") {
        return;
      }
      if (
        !isChartIdentityEqual(
          { market: data.market, symbol: data.symbol, interval: data.interval },
          next,
        )
      ) {
        return;
      }
      this.host.applyPane(pane, next, false, query);
      pane.refreshWindow = { start, data: next };
    } catch {
      // 后台轮询失败保持静默：下一轮继续重试，不打断正在看图的用户
    }
  }

  /**
   * 为定位历史交易加载一段上下文窗口并应用到活动面板。
   * 期间若发生完整加载或新的定位请求，旧结果返回 null 静默丢弃。
   */
  async loadContextWindow(
    instrument: Instrument,
    interval: string,
    start: number,
  ): Promise<ChartResponse | null> {
    const token = this.focusRequest.next();
    const query: ChartQuery = {
      market: instrument.market,
      symbol: instrument.symbol,
      interval,
      limit: CHART_LOAD_LIMIT,
      start,
    };
    try {
      const data = await this.host.fetchChart(query);
      if (!this.focusRequest.isCurrent(token)) {
        return null;
      }
      if (
        data.market !== instrument.market ||
        data.symbol !== instrument.symbol ||
        data.interval !== interval
      ) {
        return null;
      }
      this.host.applyPane(this.host.workspace.active, data, false, query);
      return data;
    } catch (error) {
      if (!this.focusRequest.isCurrent(token)) {
        return null;
      }
      throw error;
    }
  }

  private async loadTrend(
    instrument: Instrument,
    interval: string,
    resetView: boolean,
  ): Promise<void> {
    const token = this.trendRequest.next();
    const data = await this.host.fetchTrendBars(
      buildTrendQuery(instrument, interval, CHART_LOAD_LIMIT, this.trendParams),
    );
    if (!this.trendRequest.isCurrent(token) || this.chartMode !== "trend") {
      return;
    }
    assertTrendInstrument(instrument, data);
    this.trendData = data;
    this.host.showTrend(data, resetView, true);
  }

  private reloadTrend(resetView: boolean): void {
    const instrument = this.host.resolveSymbol();
    if (instrument === null) {
      return;
    }
    const feedback = this.host.feedback;
    feedback.setLoading(true);
    feedback.hideError();
    this.host.setTrendStatus("加载中…", "busy");
    void this.loadTrend(instrument, this.host.session.interval, resetView)
      .catch((error) => {
        this.host.setTrendStatus("加载失败", "error");
        feedback.showError(errorMessage(error));
      })
      .finally(() => {
        feedback.setLoading(false);
        this.host.scheduleAutoRefresh();
      });
  }

  private cancelTrendDebounce(): void {
    if (this.trendDebounce !== null) {
      this.host.clearTimer(this.trendDebounce);
      this.trendDebounce = null;
    }
  }
}
