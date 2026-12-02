/**
 * 交易员复盘模式：左侧队列 / 中间主图 / 右侧详情。
 *
 * 复用主图 `ChartView`，不新建第二张图；行情走 `/api/chart`，指标与标注走
 * `/api/review`。键盘只在复盘模式激活且焦点不在输入控件时接管。
 */

import { fetchChart, type ChartQuery } from "./api";
import type { ChartView } from "./chart";
import {
  fetchReviewDatasets,
  fetchReviewMetrics,
  fetchReviewTrades,
  saveReviewAnnotation,
} from "./reviewApi";
import { INTERVALS, intervalSeconds } from "./timeframes";
import {
  parseReviewInterval,
  reviewIntervalCandidates,
} from "./reviewIntervals";
import type { ReviewIntervalChoice } from "./reviewIntervals";
import type {
  ChartResponse,
  ReviewAnnotation,
  ReviewAnnotationPatch,
  ReviewDataset,
  ReviewFilter,
  ReviewMetrics,
  ReviewProcess,
  ReviewSort,
  ReviewTab,
  ReviewTrade,
} from "./types";

interface CohortFilter {
  kind: "side" | "hold" | "symbol" | "size" | "top";
  value: string;
  label: string;
}

interface StoredUi {
  datasetId: string | null;
  tradeId: string | null;
  filter: ReviewFilter;
  sort: ReviewSort;
  tab: ReviewTab;
  interval: ReviewIntervalChoice;
}

export interface ReviewControllerOptions {
  workspace: HTMLElement;
  chartView: ChartView;
  renderChart: (data: ChartResponse, query: ChartQuery) => void;
  enter: () => void;
  exit: () => void;
  notify: (message: string) => void;
  patternMinScore: () => number;
  /** 绘图工具或区间框选激活时，复盘快捷键让位。 */
  isDrawingActive: () => boolean;
}

const STORAGE_KEY = "cpr.review.ui.v1";
/** 与主图 LIMIT 保持一致：复盘一次加载 1000 根，指标/结构有足够历史。 */
const REVIEW_BARS = 1000;
/** 出场后保留的上下文根数，决定 1000 根窗口的右端。 */
const POST_EXIT_BARS = 40;
/** 首屏聚焦持仓区间时，入场前/出场后额外显示的根数。 */
const FOCUS_PAD_BARS = 40;
const NOTE_DEBOUNCE_MS = 500;
const HOLD_BUCKETS = [
  { value: "lt2h", label: "< 2h", test: (hours: number) => hours < 2 },
  { value: "2to12h", label: "2–12h", test: (hours: number) => hours < 12 },
  { value: "12hto3d", label: "12h–3d", test: (hours: number) => hours < 72 },
  { value: "gt3d", label: "> 3d", test: () => true },
] as const;
const SIZE_BUCKETS = [
  { value: "lt100k", label: "< 10 万", test: (value: number) => value < 100_000 },
  { value: "100kto500k", label: "10–50 万", test: (value: number) => value < 500_000 },
  { value: "500kto1m", label: "50–100 万", test: (value: number) => value < 1_000_000 },
  { value: "gt1m", label: "> 100 万", test: () => true },
] as const;

const moneyFormatter = new Intl.NumberFormat("en-US", {
  maximumFractionDigits: 0,
});
const priceFormatter = new Intl.NumberFormat("en-US", {
  maximumFractionDigits: 5,
});
const timeFormatter = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

function requireElement<T extends Element>(selector: string): T {
  const element = document.querySelector<T>(selector);
  if (element === null) {
    throw new Error(`页面缺少复盘元素：${selector}`);
  }
  return element;
}

function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function formatMoney(value: number): string {
  const sign = value > 0 ? "+" : "";
  return `${sign}${moneyFormatter.format(Math.round(value))}`;
}

function formatAmount(value: number): string {
  return moneyFormatter.format(Math.round(value));
}

function formatCompact(value: number): string {
  const absolute = Math.abs(value);
  if (absolute >= 1_000_000) {
    return `${value / 1_000_000 > 0 ? "+" : ""}${(value / 1_000_000).toFixed(2)}M`;
  }
  if (absolute >= 1_000) {
    return `${value / 1_000 > 0 ? "+" : ""}${(value / 1_000).toFixed(1)}K`;
  }
  return formatMoney(value);
}

function formatPercent(value: number | null, digits = 1): string {
  if (value === null || !Number.isFinite(value)) {
    return "—";
  }
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(digits)}%`;
}

function formatHold(hours: number): string {
  if (hours < 1) {
    return `${Math.max(1, Math.round(hours * 60))}m`;
  }
  if (hours < 24) {
    return `${hours.toFixed(1)}h`;
  }
  return `${(hours / 24).toFixed(1)}d`;
}

function formatPrice(value: number): string {
  if (value >= 1000) {
    return priceFormatter.format(Math.round(value));
  }
  if (value >= 1) {
    return value.toFixed(3);
  }
  return value.toFixed(5);
}

function formatTime(seconds: number): string {
  return timeFormatter.format(new Date(seconds * 1000));
}

function autoInterval(holdHours: number): ReviewIntervalChoice {
  if (holdHours < 2) {
    return "5m";
  }
  if (holdHours < 12) {
    return "15m";
  }
  if (holdHours < 72) {
    return "1h";
  }
  return "4h";
}

function holdBucket(hours: number): (typeof HOLD_BUCKETS)[number] {
  for (const bucket of HOLD_BUCKETS) {
    if (bucket.test(hours)) {
      return bucket;
    }
  }
  return HOLD_BUCKETS[HOLD_BUCKETS.length - 1] ?? HOLD_BUCKETS[0];
}

function sizeBucket(notional: number): (typeof SIZE_BUCKETS)[number] {
  for (const bucket of SIZE_BUCKETS) {
    if (bucket.test(notional)) {
      return bucket;
    }
  }
  return SIZE_BUCKETS[SIZE_BUCKETS.length - 1] ?? SIZE_BUCKETS[0];
}

function parseReviewHash(
  hash: string,
): { datasetId: string; tradeId: string } | null {
  const match = /^#review\/([a-z0-9_-]+)\/([A-Za-z0-9_-]+)$/.exec(hash);
  if (match === null) {
    return null;
  }
  const datasetId = match[1];
  const tradeId = match[2];
  if (datasetId === undefined || tradeId === undefined) {
    return null;
  }
  return { datasetId, tradeId };
}

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  return (
    target.isContentEditable ||
    target.tagName === "INPUT" ||
    target.tagName === "TEXTAREA" ||
    target.tagName === "SELECT"
  );
}

export class ReviewController {
  private readonly options: ReviewControllerOptions;
  private readonly queue = requireElement<HTMLElement>("#review-queue");
  private readonly detail = requireElement<HTMLElement>("#review-detail");
  private readonly toggle = requireElement<HTMLButtonElement>("#review-toggle");
  private readonly closeButton =
    requireElement<HTMLButtonElement>("#review-close");
  private readonly datasetName =
    requireElement<HTMLElement>("#review-dataset-name");
  private readonly datasetMeta =
    requireElement<HTMLElement>("#review-dataset-meta");
  private readonly progressFill =
    requireElement<HTMLElement>("#review-progress-fill");
  private readonly progressLabel =
    requireElement<HTMLElement>("#review-progress-label");
  private readonly tabQueue = requireElement<HTMLButtonElement>("#review-tab-queue");
  private readonly tabProfile =
    requireElement<HTMLButtonElement>("#review-tab-profile");
  private readonly queuePane =
    requireElement<HTMLElement>("#review-queue-pane");
  private readonly profilePane =
    requireElement<HTMLElement>("#review-profile-pane");
  private readonly filterButtons = Array.from(
    document.querySelectorAll<HTMLButtonElement>(".review-filter"),
  );
  private readonly count = requireElement<HTMLElement>("#review-count");
  private readonly search = requireElement<HTMLInputElement>("#review-search");
  private readonly sort = requireElement<HTMLSelectElement>("#review-sort");
  private readonly intervalSelect =
    requireElement<HTMLSelectElement>("#review-interval");
  private readonly cohort = requireElement<HTMLElement>("#review-cohort");
  private readonly cohortLabel =
    requireElement<HTMLElement>("#review-cohort-label");
  private readonly cohortClear =
    requireElement<HTMLButtonElement>("#review-cohort-clear");
  private readonly rows = requireElement<HTMLTableSectionElement>("#review-rows");
  private readonly empty = requireElement<HTMLElement>("#review-empty");
  private readonly kpis = requireElement<HTMLElement>("#review-kpis");
  private readonly profileGroups =
    requireElement<HTMLElement>("#review-profile-groups");
  private readonly symbol = requireElement<HTMLElement>("#review-symbol");
  private readonly sideChip = requireElement<HTMLElement>("#review-side-chip");
  private readonly indexLabel = requireElement<HTMLElement>("#review-index");
  private readonly facts = requireElement<HTMLElement>("#review-facts");
  private readonly quality = requireElement<HTMLElement>("#review-quality");
  private readonly mirror = requireElement<HTMLElement>("#review-mirror");
  private readonly metricsHost = requireElement<HTMLElement>("#review-metrics");
  private readonly verdicts = requireElement<HTMLElement>("#review-verdicts");
  private readonly skipButton =
    requireElement<HTMLButtonElement>("#review-skip");
  private readonly note = requireElement<HTMLTextAreaElement>("#review-note");
  private readonly saveState =
    requireElement<HTMLElement>("#review-save-state");
  private readonly context = requireElement<HTMLElement>("#review-context");
  private readonly chartBanner =
    requireElement<HTMLElement>("#review-chart-banner");

  private datasets: ReviewDataset[] = [];
  private dataset: ReviewDataset | null = null;
  private trades: ReviewTrade[] = [];
  private active = false;
  private current: ReviewTrade | null = null;
  private metrics: ReviewMetrics | null = null;
  private metricsState: "idle" | "loading" | "error" = "idle";
  private filter: ReviewFilter = "all";
  private sortMode: ReviewSort = "index";
  private tab: ReviewTab = "queue";
  private intervalChoice: ReviewIntervalChoice = "auto";
  private cohortFilter: CohortFilter | null = null;
  private seq = 0;
  private noteTimer: number | null = null;
  private noteDirty = false;
  private saveChain: Promise<void> = Promise.resolve();
  private metricsCache = new Map<string, ReviewMetrics>();

  constructor(options: ReviewControllerOptions) {
    this.options = options;
    this.intervalSelect.replaceChildren(
      new Option("自动周期", "auto"),
      ...INTERVALS.map((interval) => new Option(interval, interval)),
    );
    this.toggle.addEventListener("click", () => {
      void this.toggleMode();
    });
    this.closeButton.addEventListener("click", () => this.close());
    this.tabQueue.addEventListener("click", () => this.setTab("queue"));
    this.tabProfile.addEventListener("click", () => this.setTab("profile"));
    for (const button of this.filterButtons) {
      button.addEventListener("click", () => {
        this.setFilter((button.dataset["filter"] as ReviewFilter) ?? "all");
      });
    }
    this.search.addEventListener("input", () => this.renderList());
    this.sort.addEventListener("change", () => {
      this.sortMode =
        (this.sort.value as ReviewSort | undefined) ?? "index";
      this.saveUi();
      this.renderList();
    });
    this.intervalSelect.addEventListener("change", () => {
      this.intervalChoice = parseReviewInterval(this.intervalSelect.value);
      this.saveUi();
      if (this.current !== null) {
        void this.select(this.current.id);
      }
    });
    this.rows.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) {
        return;
      }
      const row = target.closest<HTMLTableRowElement>("tr[data-trade-id]");
      const tradeId = row?.dataset["tradeId"];
      if (tradeId !== undefined) {
        void this.select(tradeId);
      }
    });
    this.profileGroups.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) {
        return;
      }
      const button = target.closest<HTMLButtonElement>("button[data-kind]");
      if (button === null) {
        return;
      }
      const kind = button.dataset["kind"];
      const value = button.dataset["value"];
      const label = button.dataset["label"];
      if (kind === undefined || value === undefined || label === undefined) {
        return;
      }
      this.setCohort({
        kind: kind as CohortFilter["kind"],
        value,
        label,
      });
    });
    this.cohortClear.addEventListener("click", () => this.clearCohort());
    this.verdicts.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) {
        return;
      }
      const button = target.closest<HTMLButtonElement>("button[data-process]");
      const process = button?.dataset["process"];
      if (process !== undefined) {
        this.setProcess(process as ReviewProcess);
      }
    });
    this.skipButton.addEventListener("click", () => this.skipTrade());
    this.note.addEventListener("input", () => this.handleNoteInput());
    this.note.addEventListener("blur", () => this.flushNote());
    // 捕获阶段先判断绘图模式，避免 Esc 同时被绘图控制器和复盘模式消费。
    document.addEventListener("keydown", this.handleKeyDown, true);
  }

  /** 多图工作区切换活动面板后，复盘叠加层跟随新的 ChartView。 */
  setChartView(chartView: ChartView): void {
    this.options.chartView = chartView;
  }

  /** 读取 URL hash 并自动打开复盘；返回是否命中。 */
  openFromHash(): boolean {
    const parsed = parseReviewHash(window.location.hash);
    if (parsed === null) {
      return false;
    }
    void this.open(parsed.datasetId, parsed.tradeId);
    return true;
  }

  async toggleMode(): Promise<void> {
    if (this.active) {
      this.close();
      return;
    }
    await this.open();
  }

  async open(datasetId?: string, tradeId?: string): Promise<void> {
    if (this.active) {
      if (tradeId !== undefined) {
        await this.select(tradeId);
      }
      return;
    }
    this.active = true;
    this.current = null;
    this.options.enter();
    this.options.workspace.classList.add("review-mode");
    this.queue.hidden = false;
    this.detail.hidden = false;
    this.toggle.classList.add("active");
    this.toggle.textContent = "退出复盘";
    const stored = this.readStoredUi();
    this.restoreUi(stored);
    this.renderList();

    try {
      const response = await fetchReviewDatasets();
      this.datasets = response.datasets;
      if (this.datasets.length === 0) {
        this.showQueueError("没有可用的复盘数据集");
        return;
      }
      const dataset =
        this.datasets.find(
          (item) => item.id === (datasetId ?? stored?.datasetId),
        ) ?? this.datasets[0];
      if (dataset === undefined) {
        this.showQueueError("没有可用的复盘数据集");
        return;
      }
      await this.loadTrades(dataset.id);
      const target =
        tradeId ??
        stored?.tradeId ??
        this.firstPending()?.id ??
        this.trades[0]?.id;
      if (target !== undefined) {
        await this.select(target);
      } else {
        this.showQueueError("该数据集没有已平仓位");
      }
    } catch (error) {
      this.showQueueError(`复盘数据加载失败：${errorMessage(error)}`);
    }
  }

  close(): void {
    if (!this.active) {
      return;
    }
    this.active = false;
    this.flushNote();
    this.seq += 1;
    this.current = null;
    this.options.chartView.setReviewOverlay(null);
    this.options.workspace.classList.remove("review-mode");
    this.queue.hidden = true;
    this.detail.hidden = true;
    this.toggle.classList.remove("active");
    this.toggle.textContent = "复盘";
    this.hideChartBanner();
    if (window.location.hash.startsWith("#review/")) {
      window.history.replaceState(
        null,
        "",
        `${window.location.pathname}${window.location.search}`,
      );
    }
    this.options.exit();
  }

  private async loadTrades(datasetId: string): Promise<void> {
    const response = await fetchReviewTrades(datasetId);
    this.dataset = response.dataset;
    this.trades = response.trades;
    this.datasetName.textContent = response.dataset.name;
    this.datasetMeta.textContent =
      `${response.dataset.total} 笔 · 累计 ${formatMoney(response.dataset.total_pnl)}` +
      ` · 胜率 ${(response.dataset.win_rate * 100).toFixed(1)}%`;
    this.renderProgress();
    this.renderProfile();
    this.renderList();
    this.saveUi();
  }

  private async select(tradeId: string): Promise<void> {
    const trade = this.trades.find((item) => item.id === tradeId);
    if (trade === undefined) {
      return;
    }
    this.current = trade;
    this.metrics = this.metricsCache.get(trade.id) ?? null;
    this.metricsState = this.metrics === null ? "loading" : "idle";
    this.noteDirty = false;
    this.renderList();
    this.renderDetail();
    this.renderProgress();
    this.updateHash();
    this.saveUi();

    const seq = ++this.seq;
    const resolved = this.resolveInterval(trade);
    let chart: ChartResponse | null = null;
    let chartQuery: ChartQuery | null = null;
    let usedInterval = resolved;
    let chartError = "";
    for (const interval of reviewIntervalCandidates(resolved)) {
      const [start, end] = this.windowFor(trade, interval);
      try {
        const query: ChartQuery = {
          market: "usdm",
          symbol: trade.symbol,
          interval,
          limit: REVIEW_BARS,
          start,
          end,
          patternMinScore: this.options.patternMinScore(),
        };
        const data = await fetchChart(query);
        if (seq !== this.seq) {
          return;
        }
        chart = data;
        chartQuery = query;
        usedInterval = interval;
        break;
      } catch (error) {
        chartError = errorMessage(error);
      }
    }
    if (seq !== this.seq) {
      return;
    }
    let snapped: { entryTime: number; exitTime: number } | null = null;
    if (chart === null) {
      this.options.chartView.setReviewOverlay(null);
      this.showChartBanner(`行情缺失：${chartError || "无法加载 K 线"}`, "bad");
    } else if (chartQuery === null) {
      this.options.chartView.setReviewOverlay(null);
      this.showChartBanner("行情窗口缺失", "bad");
    } else {
      snapped = this.snapOverlayTimes(chart, trade);
      this.options.renderChart(chart, chartQuery);
      this.options.chartView.focusReviewWindow(
        snapped.entryTime,
        snapped.exitTime,
        FOCUS_PAD_BARS,
      );
      const covered = this.coversTrade(chart, trade);
      if (!covered) {
        this.showChartBanner("行情未完整覆盖持仓区间", "warn");
      } else if (chart.bars.length < REVIEW_BARS) {
        this.showChartBanner(
          `该标的可用历史仅 ${chart.bars.length}/${REVIEW_BARS} 根`,
          "warn",
        );
      } else {
        this.hideChartBanner();
      }
      this.setOverlay(trade, this.metrics, snapped);
    }

    let metrics: ReviewMetrics | null = null;
    try {
      metrics = await fetchReviewMetrics(
        this.dataset?.id ?? "",
        trade.id,
        usedInterval,
      );
    } catch (error) {
      if (seq !== this.seq) {
        return;
      }
      this.metricsState = "error";
      this.metrics = null;
      this.renderDetail();
      this.setOverlay(trade, null, snapped);
      this.options.notify(`指标加载失败：${errorMessage(error)}`);
      return;
    }
    if (seq !== this.seq) {
      return;
    }
    this.metrics = metrics;
    this.metricsState = "idle";
    this.metricsCache.set(trade.id, metrics);
    this.renderDetail();
    this.setOverlay(trade, metrics, snapped);
    if (metrics.metrics_source === "MISSING") {
      this.showChartBanner(metrics.warning ?? "行情缺失", "bad");
    } else if (metrics.metrics_source === "PARTIAL") {
      this.showChartBanner(metrics.warning ?? "行情部分缺失", "warn");
    }
  }

  private resolveInterval(trade: ReviewTrade): ReviewIntervalChoice {
    return this.intervalChoice === "auto"
      ? autoInterval(trade.hold_hours)
      : this.intervalChoice;
  }

  private windowFor(
    trade: ReviewTrade,
    interval: ReviewIntervalChoice,
  ): [number, number] {
    const step = intervalSeconds(interval);
    const end = trade.closed + POST_EXIT_BARS * step;
    const start = end - (REVIEW_BARS - 1) * step;
    return [start, end];
  }

  private coversTrade(data: ChartResponse, trade: ReviewTrade): boolean {
    const first = data.bars[0]?.time;
    const last = data.bars.at(-1)?.time;
    return (
      first !== undefined &&
      last !== undefined &&
      first <= trade.opened &&
      last >= trade.closed
    );
  }

  private snapOverlayTimes(
    chart: ChartResponse,
    trade: ReviewTrade,
  ): { entryTime: number; exitTime: number } {
    const bars = chart.bars;
    const first = bars[0]?.time ?? trade.opened;
    const snap = (target: number): number => {
      let result = first;
      for (const bar of bars) {
        if (bar.time <= target) {
          result = bar.time;
        } else {
          break;
        }
      }
      return result;
    };
    return { entryTime: snap(trade.opened), exitTime: snap(trade.closed) };
  }

  private setOverlay(
    trade: ReviewTrade,
    metrics: ReviewMetrics | null,
    times: { entryTime: number; exitTime: number } | null,
  ): void {
    if (times === null) {
      this.options.chartView.setReviewOverlay(null);
      return;
    }
    this.options.chartView.setReviewOverlay({
      entryTime: times.entryTime,
      exitTime: times.exitTime,
      entryPrice: trade.entry_px,
      exitPrice: trade.exit_px,
      side: trade.side,
      leverage: trade.leverage,
      holdHours: trade.hold_hours,
      pnl: trade.pnl,
      mfePct: metrics?.mfe_pct ?? null,
      maePct: metrics?.mae_pct ?? null,
    });
  }

  private visibleTrades(): ReviewTrade[] {
    const keyword = this.search.value.trim().toUpperCase();
    const topIds =
      this.cohortFilter?.kind === "top"
        ? new Set(
            [...this.trades]
              .sort((left, right) => right.pnl - left.pnl)
              .slice(0, Math.max(0, Number(this.cohortFilter.value)))
              .map((trade) => trade.id),
          )
        : null;
    const rows = this.trades.filter((trade) => {
      if (this.filter === "todo" && trade.annotation.status !== "PENDING") {
        return false;
      }
      if (this.filter === "win" && trade.pnl <= 0) {
        return false;
      }
      if (this.filter === "loss" && trade.pnl > 0) {
        return false;
      }
      if (keyword !== "" && !trade.symbol.includes(keyword)) {
        return false;
      }
      if (this.cohortFilter !== null) {
        if (
          this.cohortFilter.kind === "side" &&
          trade.side !== this.cohortFilter.value
        ) {
          return false;
        }
        if (
          this.cohortFilter.kind === "hold" &&
          holdBucket(trade.hold_hours).value !== this.cohortFilter.value
        ) {
          return false;
        }
        if (
          this.cohortFilter.kind === "symbol" &&
          trade.symbol !== this.cohortFilter.value
        ) {
          return false;
        }
        if (
          this.cohortFilter.kind === "size" &&
          sizeBucket(trade.notional).value !== this.cohortFilter.value
        ) {
          return false;
        }
        if (topIds !== null && !topIds.has(trade.id)) {
          return false;
        }
      }
      return true;
    });
    const sorted = [...rows];
    if (this.sortMode === "pnl_desc") {
      sorted.sort((left, right) => right.pnl - left.pnl);
    } else if (this.sortMode === "hold_desc") {
      sorted.sort((left, right) => right.hold_hours - left.hold_hours);
    } else {
      sorted.sort((left, right) => left.index - right.index);
    }
    return sorted;
  }

  private renderList(): void {
    const visible = this.visibleTrades();
    this.count.textContent = `${visible.length}/${this.trades.length}`;
    this.rows.innerHTML = visible
      .map((trade) => {
        const selected = trade.id === this.current?.id;
        const status = trade.annotation.status;
        const statusSymbol =
          status === "REVIEWED" ? "●" : status === "SKIPPED" ? "–" : "○";
        const statusClass =
          status === "REVIEWED"
            ? "review-status reviewed"
            : status === "SKIPPED"
              ? "review-status skipped"
              : "review-status pending";
        const process = trade.annotation.process;
        const processLabel =
          process === "GOOD"
            ? "对"
            : process === "WRONG"
              ? "错"
              : process === "UNCLEAR"
                ? "?"
                : "";
        const pnlClass = trade.pnl > 0 ? "pos" : "neg";
        return `<tr class="${selected ? "sel" : ""}" data-trade-id="${escapeHtml(trade.id)}">
          <td class="review-index-cell">${trade.index}</td>
          <td>${escapeHtml(trade.symbol)}</td>
          <td class="review-side-cell ${trade.side === "LONG" ? "long" : "short"}">
            ${trade.side === "LONG" ? "多" : "空"}
          </td>
          <td class="num">${formatHold(trade.hold_hours)}</td>
          <td class="num ${pnlClass}">${formatCompact(trade.pnl)}</td>
          <td><span class="${statusClass}">${statusSymbol}</span>${processLabel}</td>
        </tr>`;
      })
      .join("");
    this.empty.hidden = visible.length > 0;
    this.cohort.hidden = this.cohortFilter === null;
    if (this.cohortFilter !== null) {
      this.cohortLabel.textContent = `筛选：${this.cohortFilter.label}`;
    }
    if (this.current !== null) {
      const row = this.rows.querySelector<HTMLTableRowElement>(
        `tr[data-trade-id="${CSS.escape(this.current.id)}"]`,
      );
      row?.scrollIntoView({ block: "nearest" });
    }
  }

  private renderProgress(): void {
    const reviewed = this.trades.filter(
      (trade) => trade.annotation.status === "REVIEWED",
    ).length;
    const total = this.trades.length;
    this.progressFill.style.width =
      total === 0 ? "0%" : `${(reviewed / total) * 100}%`;
    this.progressLabel.textContent = `${reviewed}/${total}`;
  }

  private renderDetail(): void {
    const trade = this.current;
    if (trade === null) {
      this.symbol.textContent = "—";
      this.sideChip.textContent = "—";
      this.indexLabel.textContent = "";
      this.facts.innerHTML = "";
      this.mirror.innerHTML = "";
      this.metricsHost.innerHTML = "";
      this.verdicts.innerHTML = "";
      this.context.innerHTML = "";
      return;
    }
    this.symbol.textContent = trade.symbol;
    this.sideChip.textContent =
      trade.side === "LONG" ? `多 ${trade.leverage}x` : `空 ${trade.leverage}x`;
    this.sideChip.className = `review-chip ${trade.side === "LONG" ? "long" : "short"}`;
    this.indexLabel.textContent = `#${trade.index} / ${this.trades.length}`;

    const facts: Array<[string, string]> = [
      ["名义金额", formatAmount(trade.notional)],
      ["开 / 平", `${formatPrice(trade.entry_px)} → ${formatPrice(trade.exit_px)}`],
      ["持仓", formatHold(trade.hold_hours)],
      [
        "盈亏 / 价格收益",
        `${formatMoney(trade.pnl)} · ${formatPercent(trade.price_pnl_pct)}`,
      ],
      ["平台 ROI", formatPercent(trade.roi_pct)],
      ["开仓", formatTime(trade.opened)],
      ["平仓", formatTime(trade.closed)],
      ["月份", trade.open_month],
    ];
    this.facts.innerHTML = facts
      .map(
        ([label, value]) =>
          `<div class="review-fact"><span>${label}</span><b>${value}</b></div>`,
      )
      .join("");

    this.renderQuality();
    this.renderMirror();
    this.renderMetrics();
    this.renderVerdicts();
    this.renderContext(trade);
    if (document.activeElement !== this.note) {
      this.note.value = trade.annotation.note;
    }
  }

  private renderQuality(): void {
    const metrics = this.metrics;
    if (this.metricsState === "loading") {
      this.quality.textContent = "指标加载中";
      this.quality.className = "review-quality loading";
      return;
    }
    if (this.metricsState === "error") {
      this.quality.textContent = "指标加载失败";
      this.quality.className = "review-quality bad";
      return;
    }
    if (metrics === null) {
      this.quality.textContent = "";
      this.quality.className = "review-quality";
      return;
    }
    if (metrics.metrics_source === "COMPUTED") {
      this.quality.textContent = "行情完整";
      this.quality.className = "review-quality ok";
    } else if (metrics.metrics_source === "PARTIAL") {
      this.quality.textContent = "部分缺失";
      this.quality.className = "review-quality warn";
    } else {
      this.quality.textContent = "行情缺失";
      this.quality.className = "review-quality bad";
    }
  }

  private renderMirror(): void {
    const metrics = this.metrics;
    if (metrics === null || metrics.mfe_pct === null || metrics.mae_pct === null) {
      this.mirror.innerHTML =
        '<p class="review-muted">' +
        (this.metricsState === "loading"
          ? "正在计算 MAE / MFE…"
          : "行情缺失，无法计算 MAE / MFE") +
        "</p>";
      return;
    }
    const scale = Math.max(Math.abs(metrics.mfe_pct), Math.abs(metrics.mae_pct), 0.01);
    const mfeWidth = (Math.abs(metrics.mfe_pct) / scale) * 46;
    const maeWidth = (Math.abs(metrics.mae_pct) / scale) * 46;
    this.mirror.innerHTML = `<div class="review-mirror-track">
        <span class="review-mirror-zero"></span>
        <span class="review-mirror-bar mae" style="width:${maeWidth}%"></span>
        <span class="review-mirror-bar mfe" style="width:${mfeWidth}%"></span>
      </div>
      <div class="review-mirror-labels">
        <span class="neg">MAE ${formatPercent(metrics.mae_pct, 2)}</span>
        <span class="pos">MFE ${formatPercent(metrics.mfe_pct, 2)}</span>
      </div>`;
  }

  private renderMetrics(): void {
    const metrics = this.metrics;
    if (metrics === null) {
      this.metricsHost.innerHTML = "";
      return;
    }
    const rows: Array<[string, string]> = [
      ["MFE", formatPercent(metrics.mfe_pct, 2)],
      ["MAE", formatPercent(metrics.mae_pct, 2)],
      ["捕获率", formatPercent(metrics.capture === null ? null : metrics.capture * 100, 1)],
      ["MAE 倍数", metrics.mae_multiple === null ? "—" : metrics.mae_multiple.toFixed(2)],
      [
        "入场效率",
        metrics.entry_efficiency === null
          ? "—"
          : `${(metrics.entry_efficiency * 100).toFixed(0)}%`,
      ],
      [
        "出场后 20 根",
        formatPercent(metrics.post_exit_drift_pct, 2),
      ],
      ["K 线覆盖", `${metrics.bars_used}/${metrics.expected_bars}`],
      ["计算周期", metrics.interval],
    ];
    this.metricsHost.innerHTML =
      rows
        .map(
          ([label, value]) =>
            `<div class="review-metric"><span>${label}</span><b>${value}</b></div>`,
        )
        .join("") +
      (metrics.warning === null
        ? ""
        : `<p class="review-warning">${escapeHtml(metrics.warning)}</p>`);
  }

  private renderVerdicts(): void {
    const process = this.current?.annotation.process ?? null;
    const options: Array<[ReviewProcess, string]> = [
      ["GOOD", "做对"],
      ["WRONG", "做错"],
      ["UNCLEAR", "说不清"],
    ];
    this.verdicts.innerHTML = options
      .map(
        ([value, label]) =>
          `<button class="review-verdict ${process === value ? "on" : ""}" ` +
          `type="button" data-process="${value}">${label}</button>`,
      )
      .join("");
  }

  private renderContext(trade: ReviewTrade): void {
    const fillLabel =
      trade.fill_coverage === "FULL"
        ? "完整"
        : trade.fill_coverage === "PARTIAL"
          ? "部分"
          : "无";
    const rows: Array<[string, string]> = [
      ["同时在场名义", formatAmount(trade.concurrent_notional)],
      ["仓位规模分位", `${(trade.size_percentile * 100).toFixed(0)}%`],
      [
        "成交明细",
        trade.fill_count > 0
          ? `${fillLabel}（${trade.fill_count} 笔近似匹配）`
          : "未覆盖",
      ],
      ["复盘状态", trade.annotation.status === "REVIEWED" ? "已复盘" : trade.annotation.status === "SKIPPED" ? "已跳过" : "未复盘"],
      ["数据集", this.dataset?.name ?? "—"],
    ];
    this.context.innerHTML = rows
      .map(
        ([label, value]) =>
          `<div class="review-context-row"><span>${label}</span><b>${value}</b></div>`,
      )
      .join("");
  }

  private renderProfile(): void {
    const trades = this.trades;
    if (trades.length === 0) {
      this.kpis.innerHTML = '<p class="review-muted">暂无数据</p>';
      this.profileGroups.innerHTML = "";
      return;
    }
    const totalPnl = trades.reduce((sum, trade) => sum + trade.pnl, 0);
    const wins = trades.filter((trade) => trade.pnl > 0);
    const losses = trades.filter((trade) => trade.pnl <= 0);
    const grossWin = wins.reduce((sum, trade) => sum + trade.pnl, 0);
    const grossLoss = Math.abs(losses.reduce((sum, trade) => sum + trade.pnl, 0));
    const profitFactor = grossLoss > 0 ? grossWin / grossLoss : null;
    const sortedPnl = [...trades].sort((left, right) => right.pnl - left.pnl);
    const top5 = sortedPnl.slice(0, 5).reduce((sum, trade) => sum + trade.pnl, 0);
    const top5Share = totalPnl !== 0 ? (top5 / totalPnl) * 100 : 0;
    const kpiRows: Array<[string, string, string]> = [
      ["累计盈亏", formatMoney(totalPnl), "组合已实现"],
      ["胜率", `${((wins.length / trades.length) * 100).toFixed(1)}%`, `${wins.length}/${trades.length}`],
      ["利润因子", profitFactor === null ? "—" : profitFactor.toFixed(2), "毛盈利 / 毛亏损"],
      ["前 5 笔占比", `${top5Share.toFixed(0)}%`, "利润集中度"],
    ];
    this.kpis.innerHTML = kpiRows
      .map(
        ([label, value, note]) =>
          `<div class="review-kpi"><span>${label}</span><b>${value}</b><em>${note}</em></div>`,
      )
      .join("");

    const sideRows = (["LONG", "SHORT"] as const).map((side) => {
      const group = trades.filter((trade) => trade.side === side);
      return {
        kind: "side" as const,
        value: side,
        label: side === "LONG" ? "多头" : "空头",
        trades: group,
      };
    });
    const holdRows = HOLD_BUCKETS.map((bucket) => ({
      kind: "hold" as const,
      value: bucket.value,
      label: bucket.label,
      trades: trades.filter(
        (trade) => holdBucket(trade.hold_hours).value === bucket.value,
      ),
    }));
    const sizeRows = SIZE_BUCKETS.map((bucket) => ({
      kind: "size" as const,
      value: bucket.value,
      label: bucket.label,
      trades: trades.filter(
        (trade) => sizeBucket(trade.notional).value === bucket.value,
      ),
    }));
    const symbolMap = new Map<string, ReviewTrade[]>();
    for (const trade of trades) {
      const group = symbolMap.get(trade.symbol) ?? [];
      group.push(trade);
      symbolMap.set(trade.symbol, group);
    }
    const symbolRows = [...symbolMap.entries()]
      .map(([symbol, group]) => ({
        kind: "symbol" as const,
        value: symbol,
        label: symbol,
        trades: group,
        pnl: group.reduce((sum, trade) => sum + trade.pnl, 0),
      }))
      .sort((left, right) => Math.abs(right.pnl) - Math.abs(left.pnl))
      .slice(0, 8);
    const topRows = [1, 3, 5, 10].map((count) => ({
      kind: "top" as const,
      value: String(count),
      label: `前 ${count} 笔`,
      trades: sortedPnl.slice(0, count),
    }));

    this.profileGroups.innerHTML = [
      this.profileSection("利润集中度", topRows),
      this.profileSection("方向", sideRows),
      this.profileSection("持仓时长", holdRows),
      this.profileSection("仓位规模", sizeRows),
      this.profileSection("标的（按盈亏绝对值）", symbolRows),
    ].join("");
  }

  private profileSection(
    title: string,
    rows: Array<{
      kind: CohortFilter["kind"];
      value: string;
      label: string;
      trades: ReviewTrade[];
    }>,
  ): string {
    const body = rows
      .map((row) => {
        const pnl = row.trades.reduce((sum, trade) => sum + trade.pnl, 0);
        const wins = row.trades.filter((trade) => trade.pnl > 0).length;
        const winRate =
          row.trades.length === 0 ? 0 : (wins / row.trades.length) * 100;
        const pnlClass = pnl > 0 ? "pos" : "neg";
        return `<button class="review-group" type="button" data-kind="${row.kind}" data-value="${escapeHtml(row.value)}" data-label="${escapeHtml(row.label)}">
          <span class="review-group-label">${escapeHtml(row.label)}</span>
          <span class="review-group-n">${row.trades.length}</span>
          <span class="review-group-pnl ${pnlClass}">${formatCompact(pnl)}</span>
          <span class="review-group-wr">${winRate.toFixed(0)}%</span>
        </button>`;
      })
      .join("");
    return `<section class="review-profile-section"><h3>${title}</h3><div class="review-group-head"><span>分组</span><span>n</span><span>盈亏</span><span>胜率</span></div>${body}</section>`;
  }

  private setCohort(filter: CohortFilter): void {
    this.cohortFilter = filter;
    this.setTab("queue");
    this.renderList();
    const visible = this.visibleTrades();
    if (
      this.current === null ||
      !visible.some((trade) => trade.id === this.current?.id)
    ) {
      const first = visible[0];
      if (first !== undefined) {
        void this.select(first.id);
      }
    }
  }

  private clearCohort(): void {
    this.cohortFilter = null;
    this.renderList();
  }

  private setFilter(filter: ReviewFilter): void {
    this.filter = filter;
    for (const button of this.filterButtons) {
      button.classList.toggle("active", button.dataset["filter"] === filter);
    }
    this.saveUi();
    this.renderList();
  }

  private setTab(tab: ReviewTab, persist = true): void {
    this.tab = tab;
    this.tabQueue.classList.toggle("active", tab === "queue");
    this.tabProfile.classList.toggle("active", tab === "profile");
    this.tabQueue.setAttribute("aria-selected", String(tab === "queue"));
    this.tabProfile.setAttribute("aria-selected", String(tab === "profile"));
    this.queuePane.hidden = tab !== "queue";
    this.profilePane.hidden = tab !== "profile";
    if (tab === "profile") {
      this.renderProfile();
    } else {
      this.renderList();
    }
    if (persist) {
      this.saveUi();
    }
  }

  private step(delta: number): void {
    const visible = this.visibleTrades();
    if (visible.length === 0) {
      return;
    }
    const currentIndex = visible.findIndex(
      (trade) => trade.id === this.current?.id,
    );
    const nextIndex =
      currentIndex < 0
        ? 0
        : Math.min(visible.length - 1, Math.max(0, currentIndex + delta));
    const next = visible[nextIndex];
    if (next !== undefined) {
      void this.select(next.id);
    }
  }

  private toggleReviewed(): void {
    const trade = this.current;
    if (trade === null) {
      return;
    }
    const next = trade.annotation.status !== "REVIEWED";
    this.savePatch({ reviewed: next, skipped: false });
  }

  private setProcess(process: ReviewProcess): void {
    this.savePatch({ process });
  }

  private skipTrade(): void {
    this.savePatch({ skipped: true, reviewed: false });
  }

  private savePatch(patch: Omit<ReviewAnnotationPatch, "trade_id">): void {
    const trade = this.current;
    const dataset = this.dataset;
    if (trade === null || dataset === null) {
      return;
    }
    const optimistic: ReviewAnnotation = {
      ...trade.annotation,
      ...patch,
      status:
        patch.reviewed === true
          ? "REVIEWED"
          : patch.skipped === true
            ? "SKIPPED"
            : patch.reviewed === false || patch.skipped === false
              ? "PENDING"
              : trade.annotation.status,
      updated: Date.now(),
    };
    this.applyAnnotation(trade, optimistic);
    this.saveState.textContent = "保存中…";
    this.saveChain = this.saveChain
      .then(async () => {
        const fresh = await saveReviewAnnotation(dataset.id, {
          trade_id: trade.id,
          ...patch,
        });
        if (this.current?.id === trade.id) {
          this.applyAnnotation(trade, fresh);
          this.saveState.textContent = `已保存 ${formatTime(fresh.updated === null ? Date.now() / 1000 : fresh.updated / 1000)}`;
        }
      })
      .catch((error: unknown) => {
        this.saveState.textContent = "保存失败";
        this.options.notify(`标注保存失败：${errorMessage(error)}`);
      });
  }

  private applyAnnotation(
    trade: ReviewTrade,
    annotation: ReviewAnnotation,
  ): void {
    trade.annotation = annotation;
    if (this.dataset !== null) {
      this.dataset.reviewed = this.trades.filter(
        (item) => item.annotation.status === "REVIEWED",
      ).length;
    }
    this.renderProgress();
    this.renderList();
    if (this.current?.id === trade.id) {
      this.renderDetail();
    }
  }

  private handleNoteInput(): void {
    const trade = this.current;
    if (trade === null) {
      return;
    }
    this.noteDirty = true;
    this.saveState.textContent = "编辑中…";
    if (this.noteTimer !== null) {
      window.clearTimeout(this.noteTimer);
    }
    this.noteTimer = window.setTimeout(() => {
      this.noteTimer = null;
      this.flushNote();
    }, NOTE_DEBOUNCE_MS);
    trade.annotation = { ...trade.annotation, note: this.note.value };
  }

  private flushNote(): void {
    if (this.noteTimer !== null) {
      window.clearTimeout(this.noteTimer);
      this.noteTimer = null;
    }
    if (!this.noteDirty) {
      return;
    }
    this.noteDirty = false;
    this.savePatch({ note: this.note.value });
  }

  private updateHash(): void {
    const dataset = this.dataset;
    const trade = this.current;
    if (dataset === null || trade === null) {
      return;
    }
    window.history.replaceState(
      null,
      "",
      `#review/${dataset.id}/${trade.id}`,
    );
  }

  private showQueueError(message: string): void {
    this.rows.innerHTML = "";
    this.count.textContent = "0";
    this.empty.hidden = false;
    this.empty.textContent = message;
  }

  private showChartBanner(message: string, kind: "warn" | "bad"): void {
    this.chartBanner.hidden = false;
    this.chartBanner.textContent = message;
    this.chartBanner.className = `review-chart-banner ${kind}`;
  }

  private hideChartBanner(): void {
    this.chartBanner.hidden = true;
    this.chartBanner.textContent = "";
  }

  private firstPending(): ReviewTrade | undefined {
    return this.trades.find((trade) => trade.annotation.status === "PENDING");
  }

  private saveUi(): void {
    try {
      const value: StoredUi = {
        datasetId: this.dataset?.id ?? null,
        tradeId: this.current?.id ?? null,
        filter: this.filter,
        sort: this.sortMode,
        tab: this.tab,
        interval: this.intervalChoice,
      };
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(value));
    } catch {
      // 隐私模式 / 配额不足：静默降级
    }
  }

  private readStoredUi(): StoredUi | null {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (raw === null) {
        return null;
      }
      return JSON.parse(raw) as StoredUi;
    } catch {
      return null;
    }
  }

  private restoreUi(stored: StoredUi | null): void {
    if (stored === null) {
      return;
    }
    this.filter = stored.filter;
    this.sortMode = stored.sort;
    this.tab = stored.tab;
    const interval = parseReviewInterval(stored.interval);
    this.intervalChoice = interval;
    this.search.value = "";
    this.sort.value = stored.sort;
    this.intervalSelect.value = interval;
    for (const button of this.filterButtons) {
      button.classList.toggle(
        "active",
        button.dataset["filter"] === stored.filter,
      );
    }
    this.setTab(stored.tab, false);
  }

  private readonly handleKeyDown = (event: KeyboardEvent): void => {
    if (!this.active || isTypingTarget(event.target)) {
      return;
    }
    if (document.querySelector(".modal:not([hidden])") !== null) {
      return;
    }
    if (this.options.isDrawingActive()) {
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      this.close();
      return;
    }
    if (event.key === "Enter") {
      if (
        event.target instanceof HTMLElement &&
        event.target.closest("button") !== null
      ) {
        return;
      }
      event.preventDefault();
      this.toggleReviewed();
      return;
    }
    if (event.key === "j" || event.key === "J" || event.key === "ArrowDown") {
      event.preventDefault();
      this.step(event.shiftKey ? 10 : 1);
      return;
    }
    if (event.key === "k" || event.key === "K" || event.key === "ArrowUp") {
      event.preventDefault();
      this.step(event.shiftKey ? -10 : -1);
      return;
    }
    if (event.key === "1") {
      event.preventDefault();
      this.setProcess("GOOD");
      return;
    }
    if (event.key === "2") {
      event.preventDefault();
      this.setProcess("WRONG");
      return;
    }
    if (event.key === "3") {
      event.preventDefault();
      this.setProcess("UNCLEAR");
      return;
    }
    if (event.key === "f" || event.key === "F") {
      event.preventDefault();
      this.setFilter(this.filter === "todo" ? "all" : "todo");
    }
  };
}
