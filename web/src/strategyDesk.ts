/** 策略工作台：策略目录/恢复、增删改、回测运行、结果抽屉、图例与覆盖层同步。 */

import type { ChartPane } from "./chartWorkspace.ts";
import { errorMessage } from "./feedback.ts";
import { STRATEGY_COLORS } from "./indicators.ts";
import type { Instrument } from "./instrument.ts";
import type { LegendRowModel } from "./legendView.ts";
import { percent } from "./numberFormat.ts";
import {
  loadStrategyWorkspace,
  saveStrategyWorkspace,
  type StoredStrategyWorkspace,
} from "./prefs.ts";
import {
  DEFAULT_ACCOUNT_SETTINGS,
  DEFAULT_FEE_PERCENT,
  DEFAULT_RANGE_MODE,
  DEFAULT_SLIPPAGE_PERCENT,
  type SettingsExtra,
} from "./settingsDialog.ts";
import {
  DEFAULT_STRATEGY_BARS,
  accountRequest,
  clampAccountSettings,
  createRestoredStrategy,
  normalizeRangeMode,
  resolveBacktestWindow,
  type ActiveStrategy,
} from "./strategyModel.ts";
import type { StrategyResultTab } from "./strategyResults.ts";
import { intervalSeconds } from "./timeframes.ts";
import type {
  BacktestRequest,
  BacktestResponse,
  BacktestTrade,
  ChartResponse,
  StrategyRow,
  TrialRow,
} from "./types.ts";

/** 点击窗口外交易时，向其入场前多加载的上下文根数。 */
const CONTEXT_BARS = 300;

export interface StrategyWorkspacePort {
  readonly active: ChartPane;
  visiblePanes(): readonly ChartPane[];
}

export interface StrategyChartPort {
  readonly data: ChartResponse | null;
  readonly instrument: Instrument | null;
  readonly interval: string;
  firstBarTime(): number | null;
  lastBarTime(): number | null;
  focusTrade(trade: BacktestTrade): void;
  hasBarTime(time: number): boolean;
}

export interface StrategyResultsPort {
  hide(): void;
  setTabs(tabs: StrategyResultTab[], activeId: string | null): void;
  showRunning(tab: StrategyResultTab): void;
  showError(tab: StrategyResultTab, message: string): void;
  show(tab: StrategyResultTab, run: BacktestResponse): void;
  setTrials(records: TrialRow[], error: string | null): void;
}

export interface StrategyStorage {
  load(): StoredStrategyWorkspace | null;
  save(workspace: StoredStrategyWorkspace): void;
}

export interface StrategyDeskHost {
  workspace: StrategyWorkspacePort;
  chart: StrategyChartPort;
  results: StrategyResultsPort;
  isReviewActive(): boolean;
  showToast(message: string): void;
  showError(message: string): void;
  onLegendChanged(): void;
  openSettings(strategy: ActiveStrategy): void;
  onCatalogLoaded(strategies: readonly StrategyRow[]): void;
  onCatalogError(message: string): void;
  fetchStrategies(): Promise<{ strategies: StrategyRow[] }>;
  runBacktest(body: BacktestRequest): Promise<BacktestResponse>;
  fetchTrials(): Promise<{ records: TrialRow[] }>;
  loadContextWindow(
    instrument: Instrument,
    interval: string,
    start: number,
  ): Promise<ChartResponse | null>;
}

export interface StrategyDeskOptions {
  storage?: StrategyStorage;
}

const defaultStorage: StrategyStorage = {
  load: loadStrategyWorkspace,
  save: saveStrategyWorkspace,
};

export class StrategyDesk {
  private readonly host: StrategyDeskHost;
  private readonly storage: StrategyStorage;
  private catalog: StrategyRow[] = [];
  private readonly activeStrategiesValue: ActiveStrategy[] = [];
  private strategiesRestored = false;
  private selectedStrategyIdValue: string | null = null;
  private trialRecords: TrialRow[] = [];
  private trialsError: string | null = null;

  constructor(host: StrategyDeskHost, options: StrategyDeskOptions = {}) {
    this.host = host;
    this.storage = options.storage ?? defaultStorage;
  }

  get activeStrategies(): readonly ActiveStrategy[] {
    return this.activeStrategiesValue;
  }

  get selectedStrategyId(): string | null {
    return this.selectedStrategyIdValue;
  }

  has(id: string): boolean {
    return this.activeStrategiesValue.some((item) => item.row.id === id);
  }

  /** 拉取策略目录并恢复上次工作区；目录返回前不写缓存，避免覆盖旧配置。 */
  async init(): Promise<void> {
    try {
      const payload = await this.host.fetchStrategies();
      this.catalog = payload.strategies;
      this.host.onCatalogLoaded(this.catalog);
      this.restoreActiveStrategies();
    } catch (error) {
      this.host.onCatalogError(errorMessage(error));
    }
  }

  add(row: StrategyRow): void {
    if (this.host.isReviewActive()) {
      this.host.showToast("复盘模式暂不支持策略回测，请退出后运行");
      return;
    }
    if (this.activeStrategiesValue.some((item) => item.row.id === row.id)) {
      return;
    }
    const data = this.host.chart.data;
    if (data === null) {
      this.host.showToast("图表尚未加载完成，请稍后再添加策略");
      return;
    }
    if (!row.intervals.includes(data.interval)) {
      this.host.showToast(`${row.name} 不支持 ${data.interval} 周期`);
      return;
    }
    const used = new Set(
      this.activeStrategiesValue.map((item) => item.color),
    );
    const color =
      STRATEGY_COLORS.find((candidate) => !used.has(candidate)) ??
      STRATEGY_COLORS[
        this.activeStrategiesValue.length % STRATEGY_COLORS.length
      ] ??
      "#38bdf8";
    const strategy: ActiveStrategy = {
      row,
      color,
      params: Object.fromEntries(
        row.params.map((param) => [param.name, param.default]),
      ),
      bars: DEFAULT_STRATEGY_BARS,
      segment: "full",
      feePercent: DEFAULT_FEE_PERCENT,
      slippagePercent: DEFAULT_SLIPPAGE_PERCENT,
      rangeMode: DEFAULT_RANGE_MODE,
      rangeStart: "",
      rangeEnd: "",
      account: { ...DEFAULT_ACCOUNT_SETTINGS },
      visible: true,
      running: false,
      error: null,
      run: null,
      seq: 0,
    };
    this.activeStrategiesValue.push(strategy);
    this.selectedStrategyIdValue = row.id;
    this.updateWorkspace();
    void this.runStrategy(strategy);
  }

  remove(id: string): void {
    const index = this.activeStrategiesValue.findIndex(
      (item) => item.row.id === id,
    );
    if (index < 0) {
      return;
    }
    const removed = this.activeStrategiesValue[index];
    if (removed !== undefined) {
      removed.seq += 1;
    }
    this.activeStrategiesValue.splice(index, 1);
    if (this.selectedStrategyIdValue === id) {
      this.selectedStrategyIdValue =
        this.activeStrategiesValue[0]?.row.id ?? null;
    }
    this.updateWorkspace();
  }

  select(id: string): void {
    if (!this.has(id)) {
      return;
    }
    this.selectedStrategyIdValue = id;
    this.updateWorkspace();
  }

  closeResults(): void {
    this.selectedStrategyIdValue = null;
    this.updateWorkspace();
  }

  toggleVisible(id: string): void {
    const strategy = this.activeStrategiesValue.find(
      (item) => item.row.id === id,
    );
    if (strategy === undefined) {
      return;
    }
    strategy.visible = !strategy.visible;
    this.updateWorkspace();
  }

  /** 设置弹窗提交：更新参数与回测选项后立即重跑。 */
  applySettings(
    id: string,
    values: Record<string, number>,
    extra: SettingsExtra,
  ): void {
    const strategy = this.activeStrategiesValue.find(
      (item) => item.row.id === id,
    );
    if (strategy === undefined) {
      return;
    }
    const segment = extra.segment ?? "full";
    strategy.params = values;
    strategy.bars = extra.bars ?? DEFAULT_STRATEGY_BARS;
    strategy.segment = segment;
    strategy.feePercent = extra.feePercent ?? DEFAULT_FEE_PERCENT;
    strategy.slippagePercent =
      extra.slippagePercent ?? DEFAULT_SLIPPAGE_PERCENT;
    strategy.rangeMode = normalizeRangeMode(
      extra.rangeMode ?? DEFAULT_RANGE_MODE,
    );
    strategy.rangeStart = extra.rangeStart ?? "";
    strategy.rangeEnd = extra.rangeEnd ?? "";
    strategy.account = clampAccountSettings(
      extra.account ?? { ...DEFAULT_ACCOUNT_SETTINGS },
    );
    this.persistStrategies();
    void this.runStrategy(strategy);
  }

  rerunStrategies(): void {
    for (const strategy of this.activeStrategiesValue) {
      if (strategy.segment === "holdout") {
        strategy.seq += 1;
        strategy.running = false;
        strategy.error = "Holdout 不自动重跑，请在设置中手动运行";
        strategy.run = null;
        this.updateWorkspace();
        continue;
      }
      void this.runStrategy(strategy);
    }
  }

  async refreshTrials(): Promise<void> {
    try {
      const payload = await this.host.fetchTrials();
      this.trialRecords = payload.records;
      this.trialsError = null;
    } catch (error) {
      this.trialsError = errorMessage(error);
    }
    this.host.results.setTrials(this.trialRecords, this.trialsError);
  }

  /** 同步结果抽屉、活动面板策略覆盖层与图例。 */
  updateWorkspace(): void {
    if (this.host.isReviewActive()) {
      this.host.results.hide();
      return;
    }
    this.persistStrategies();
    this.host.onLegendChanged();
    const overlays = this.activeStrategiesValue.map((strategy) => ({
      key: strategy.row.id,
      color: strategy.color,
      trades: strategy.run?.trades ?? [],
      openPositions: strategy.run?.open_positions ?? [],
      visible: strategy.visible,
    }));
    for (const pane of this.host.workspace.visiblePanes()) {
      pane.view.setStrategyOverlays(
        pane.id === this.host.workspace.active.id ? overlays : [],
      );
    }

    const tabs = this.activeStrategiesValue.map((strategy) =>
      this.resultTab(strategy),
    );
    this.host.results.setTabs(tabs, this.selectedStrategyIdValue);
    const selected =
      this.activeStrategiesValue.find(
        (item) => item.row.id === this.selectedStrategyIdValue,
      ) ?? null;
    if (selected === null) {
      this.host.results.hide();
      return;
    }
    const tab = this.resultTab(selected);
    if (selected.running) {
      this.host.results.showRunning(tab);
    } else if (selected.error !== null) {
      this.host.results.showError(tab, selected.error);
    } else if (selected.run !== null) {
      this.host.results.show(tab, selected.run);
    } else {
      this.host.results.hide();
    }
  }

  legendRows(): LegendRowModel[] {
    if (this.host.isReviewActive()) {
      return [];
    }
    return this.activeStrategiesValue.map((strategy) => {
      const meta = strategy.running
        ? "运行中…"
        : strategy.error !== null
          ? "回测失败"
          : strategy.run !== null
            ? `${percent(strategy.run.metrics.total_net)} · ${strategy.run.metrics.n} 笔`
            : "等待运行";
      return {
        key: `strategy:${strategy.row.id}`,
        color: strategy.color,
        name: strategy.row.name,
        meta,
        visible: strategy.visible,
        active: strategy.row.id === this.selectedStrategyIdValue,
        warning: strategy.error !== null,
        onMain: () => this.select(strategy.row.id),
        onToggle: () => this.toggleVisible(strategy.row.id),
        onSettings: () => this.host.openSettings(strategy),
        onRemove: () => this.remove(strategy.row.id),
      };
    });
  }

  /** 点击交易：必要时向图表层请求更早的上下文窗口，再定位到入场根。 */
  async focusTrade(trade: BacktestTrade): Promise<void> {
    const selected = this.activeStrategiesValue.find(
      (item) => item.row.id === this.selectedStrategyIdValue,
    );
    if (selected === undefined) {
      return;
    }
    if (!selected.visible) {
      selected.visible = true;
      this.updateWorkspace();
    }

    const first = this.host.chart.firstBarTime();
    const last = this.host.chart.lastBarTime();
    const target = trade.entry_time;
    if (first === null || last === null || target >= first) {
      this.host.chart.focusTrade(trade);
      return;
    }

    const instrument = this.host.chart.instrument;
    if (instrument === null) {
      return;
    }
    const interval = this.host.chart.interval;
    const start = target - CONTEXT_BARS * intervalSeconds(interval);
    try {
      const data = await this.host.loadContextWindow(instrument, interval, start);
      if (data === null) {
        return;
      }
      if (this.host.chart.hasBarTime(trade.entry_time)) {
        this.host.chart.focusTrade(trade);
      } else {
        this.host.showError(
          `已加载 ${data.bars.length} 根 K 线仍无法覆盖该笔交易，可能超出交易所可提供的历史`,
        );
      }
    } catch (error) {
      this.host.showError(errorMessage(error));
    }
  }

  private restoreActiveStrategies(): void {
    if (this.strategiesRestored) {
      return;
    }
    this.strategiesRestored = true;
    const stored = this.storage.load();
    if (stored === null) {
      return;
    }
    const seen = new Set<string>();
    for (const item of stored.strategies) {
      const row = this.catalog.find((candidate) => candidate.id === item.id);
      if (row === undefined || seen.has(row.id)) {
        continue;
      }
      seen.add(row.id);
      this.activeStrategiesValue.push(
        createRestoredStrategy(row, item, DEFAULT_STRATEGY_BARS),
      );
    }
    const selectedExists = this.activeStrategiesValue.some(
      (item) => item.row.id === stored.selectedId,
    );
    if (stored.selectedId === null) {
      // 用户主动关闭了结果抽屉：保留「不选中」，刷新后不重新弹出。
      this.selectedStrategyIdValue = null;
    } else {
      this.selectedStrategyIdValue = selectedExists
        ? stored.selectedId
        : (this.activeStrategiesValue[0]?.row.id ?? null);
    }
    this.updateWorkspace();
    if (
      this.activeStrategiesValue.length > 0 &&
      this.host.chart.data !== null &&
      !this.host.isReviewActive()
    ) {
      this.rerunStrategies();
    }
  }

  private persistStrategies(): void {
    if (!this.strategiesRestored) {
      return;
    }
    this.storage.save({
      selectedId: this.selectedStrategyIdValue,
      strategies: this.activeStrategiesValue.map((strategy) => ({
        id: strategy.row.id,
        color: strategy.color,
        params: strategy.params,
        bars: strategy.bars,
        segment: strategy.segment,
        feePercent: strategy.feePercent,
        slippagePercent: strategy.slippagePercent,
        rangeMode: strategy.rangeMode,
        rangeStart: strategy.rangeStart,
        rangeEnd: strategy.rangeEnd,
        account: strategy.account,
        visible: strategy.visible,
      })),
    });
  }

  private async runStrategy(strategy: ActiveStrategy): Promise<void> {
    const data = this.host.chart.data;
    if (data === null) {
      return;
    }
    if (!strategy.row.intervals.includes(data.interval)) {
      strategy.running = false;
      strategy.error = `${strategy.row.name} 不支持 ${data.interval}`;
      strategy.run = null;
      this.updateWorkspace();
      return;
    }

    const seq = ++strategy.seq;
    strategy.running = true;
    strategy.error = null;
    strategy.run = null;
    this.updateWorkspace();

    const window = resolveBacktestWindow(
      strategy,
      data.bars[0]?.time ?? null,
      data.bars.at(-1)?.time ?? null,
    );
    const body: BacktestRequest = {
      strategy_id: strategy.row.id,
      market: data.market,
      symbol: data.symbol,
      interval: data.interval,
      params: strategy.params,
      bars: window.bars,
      segment: strategy.segment,
      start: window.start,
      end: window.end,
      all_history: window.all_history,
      marker_start: data.bars[0]?.time ?? null,
      marker_end: data.bars.at(-1)?.time ?? null,
      acknowledge_holdout: strategy.segment === "holdout",
      fee: strategy.feePercent / 100,
      slippage: strategy.slippagePercent / 100,
      account: accountRequest(strategy.account),
    };

    try {
      const run = await this.host.runBacktest(body);
      if (seq !== strategy.seq) {
        return;
      }
      strategy.run = run;
      if (run.ledger.recorded) {
        void this.refreshTrials();
      }
    } catch (error) {
      if (seq !== strategy.seq) {
        return;
      }
      strategy.error = errorMessage(error);
      strategy.run = null;
    } finally {
      if (seq === strategy.seq) {
        strategy.running = false;
        this.updateWorkspace();
      }
    }
  }

  private resultTab(strategy: ActiveStrategy): StrategyResultTab {
    return {
      id: strategy.row.id,
      name: strategy.row.name,
      color: strategy.color,
      running: strategy.running,
      error: strategy.error,
      run: strategy.run,
    };
  }
}
