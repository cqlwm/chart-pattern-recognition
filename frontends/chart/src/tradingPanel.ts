/** 交易台：模拟账户、策略运行、持仓/订单与账户级控制。 */

import { fetchStrategies } from "./backtestApi.ts";
import type { StrategyOverlay } from "./chart.ts";
import type { ConfirmRequest } from "./confirmDialog.ts";
import type { Instrument } from "./instrument.ts";
import {
  createTradingAccount,
  createTradingRun,
  fetchTradingCommands,
  fetchTradingEquity,
  fetchTradingOrders,
  fetchTradingOverview,
  fetchTradingPositions,
  killSwitchTradingAccount,
  submitTradingCommand,
  type TradingAccount,
  type TradingCommand,
  type TradingEquityPoint,
  type TradingOrder,
  type TradingPosition,
  type TradingRun,
} from "./tradingApi.ts";
import { INTERVALS } from "./timeframes";
import {
  buildEquitySparkline,
  buildTradingOverlay,
  chartScopePositions,
  formatAmount,
  formatCommandAction,
  formatCommandStatus,
  formatIsoTime,
  formatOrderSide,
  formatPositionSide,
  formatPrice,
  formatQuantity,
  formatRunStatus,
  formatSignedAmount,
  formatTradingTime,
  parseHiddenChartRuns,
  pendingTransitionLabel,
  runRealizedPnl,
  summarizeRunPositions,
  visibleChartPositions,
} from "./tradingFormat.ts";
import type { StrategyRow } from "./types.ts";

const ACCOUNT_STORAGE_KEY = "cpr.trading.account.v1";
const CHART_RUNS_STORAGE_KEY = "cpr.trading.chart-runs.v1";
const REFRESH_INTERVAL_MS = 10_000;

type RunAction = "pause" | "resume" | "close_all";
type DetailTab = "config" | "positions" | "orders" | "equity" | "commands";

export interface TradingPanelOptions {
  currentInstrument: () => Instrument | null;
  onOverlay: (overlay: StrategyOverlay | null) => void;
  confirm: (request: ConfirmRequest) => Promise<boolean>;
}

interface CellSpec {
  text: string;
  className?: string;
}

function requireElement<T extends HTMLElement>(root: ParentNode, selector: string): T {
  const element = root.querySelector<T>(selector);
  if (element === null) {
    throw new Error(`缺少交易面板元素：${selector}`);
  }
  return element;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function isRunAction(value: string): value is RunAction {
  return value === "pause" || value === "resume" || value === "close_all";
}

function isDetailTab(value: string): value is DetailTab {
  return (
    value === "config" ||
    value === "positions" ||
    value === "orders" ||
    value === "equity" ||
    value === "commands"
  );
}

function loadSelectedAccount(): string | null {
  try {
    return window.localStorage.getItem(ACCOUNT_STORAGE_KEY);
  } catch {
    return null;
  }
}

function saveSelectedAccount(accountId: string | null): void {
  try {
    if (accountId === null) {
      window.localStorage.removeItem(ACCOUNT_STORAGE_KEY);
    } else {
      window.localStorage.setItem(ACCOUNT_STORAGE_KEY, accountId);
    }
  } catch {
    // localStorage 不可用时静默降级
  }
}

function loadHiddenChartRuns(): Set<string> {
  try {
    return parseHiddenChartRuns(
      window.localStorage.getItem(CHART_RUNS_STORAGE_KEY),
    );
  } catch {
    return new Set();
  }
}

function saveHiddenChartRuns(runIds: ReadonlySet<string>): void {
  try {
    window.localStorage.setItem(
      CHART_RUNS_STORAGE_KEY,
      JSON.stringify([...runIds]),
    );
  } catch {
    // localStorage 不可用时静默降级
  }
}

function textSpan(text: string): HTMLSpanElement {
  const span = document.createElement("span");
  span.textContent = text;
  return span;
}

function buildTable(
  headers: readonly CellSpec[],
  rows: readonly (readonly CellSpec[])[],
): HTMLTableElement {  const table = document.createElement("table");
  table.className = "trading-table";
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const header of headers) {
    const cell = document.createElement("th");
    cell.textContent = header.text;
    if (header.className !== undefined) {
      cell.className = header.className;
    }
    headRow.append(cell);
  }
  thead.append(headRow);
  table.append(thead);

  const tbody = document.createElement("tbody");
  for (const specs of rows) {
    const row = document.createElement("tr");
    for (const spec of specs) {
      const cell = document.createElement("td");
      cell.textContent = spec.text;
      if (spec.className !== undefined) {
        cell.className = spec.className;
      }
      row.append(cell);
    }
    tbody.append(row);
  }
  table.append(tbody);
  return table;
}

function emptyHint(text: string): HTMLParagraphElement {
  const paragraph = document.createElement("p");
  paragraph.className = "pattern-empty trading-empty";
  paragraph.textContent = text;
  return paragraph;
}

function metricCard(
  label: string,
  value: string,
  tone?: "positive" | "negative",
): HTMLElement {
  const card = document.createElement("div");
  card.className = "trading-metric";
  const labelEl = document.createElement("span");
  labelEl.className = "trading-metric-label";
  labelEl.textContent = label;
  const valueEl = document.createElement("span");
  valueEl.className =
    tone === undefined ? "trading-metric-value" : `trading-metric-value ${tone}`;
  valueEl.textContent = value;
  card.append(labelEl, valueEl);
  return card;
}

export class TradingPanel {
  private readonly options: TradingPanelOptions;
  private readonly accountSelect: HTMLSelectElement;
  private readonly accountForm: HTMLFormElement;
  private readonly accountLabel: HTMLInputElement;
  private readonly accountBalance: HTMLInputElement;
  private readonly accountNew: HTMLButtonElement;
  private readonly accountCancel: HTMLButtonElement;
  private readonly refreshButton: HTMLButtonElement;
  private readonly errorEl: HTMLElement;
  private readonly statusEl: HTMLElement;
  private readonly strategySelect: HTMLSelectElement;
  private readonly intervalSelect: HTMLSelectElement;
  private readonly notionalInput: HTMLInputElement;
  private readonly runForm: HTMLFormElement;
  private readonly runSubmit: HTMLButtonElement;
  private readonly runHint: HTMLElement;
  private readonly runList: HTMLUListElement;
  private readonly runsEmpty: HTMLElement;
  private readonly runCount: HTMLElement;
  private readonly paramsBlock: HTMLElement;
  private readonly paramsGrid: HTMLElement;
  private readonly paramsReset: HTMLButtonElement;
  private readonly positionWrap: HTMLElement;
  private readonly positionsEmpty: HTMLElement;
  private readonly positionCount: HTMLElement;
  private readonly orderWrap: HTMLElement;
  private readonly ordersEmpty: HTMLElement;
  private readonly orderCount: HTMLElement;
  private readonly killButton: HTMLButtonElement;
  private readonly runtimeWarning: HTMLElement;
  private readonly listView: HTMLElement;
  private readonly detailView: HTMLElement;
  private readonly detailBack: HTMLButtonElement;
  private readonly detailTitle: HTMLElement;
  private readonly detailMeta: HTMLElement;
  private readonly detailStatus: HTMLElement;
  private readonly detailToggle: HTMLButtonElement;
  private readonly detailClose: HTMLButtonElement;
  private readonly detailError: HTMLElement;
  private readonly detailMetrics: HTMLElement;
  private readonly detailTabs: HTMLElement;
  private readonly detailContent: HTMLElement;

  private accounts: TradingAccount[] = [];
  private runs: TradingRun[] = [];
  private positions: TradingPosition[] = [];
  private orders: TradingOrder[] = [];
  private commands: TradingCommand[] = [];
  private strategies: StrategyRow[] = [];
  private selectedAccountId: string | null = loadSelectedAccount();
  private hiddenChartRuns: Set<string> = loadHiddenChartRuns();
  private refreshTimer: number | null = null;
  private statusTimer: number | null = null;
  private busy = false;
  private strategiesLoaded = false;
  private onlineRuns = 0;
  private detailRunId: string | null = null;
  private detailTab: DetailTab = "config";
  private detailPositions: TradingPosition[] = [];
  private detailOrders: TradingOrder[] = [];
  private detailCommands: TradingCommand[] = [];
  private detailEquity: TradingEquityPoint[] = [];

  constructor(root: HTMLElement, options: TradingPanelOptions) {
    this.options = options;
    this.accountSelect = requireElement<HTMLSelectElement>(root, "#trading-account");
    this.accountForm = requireElement<HTMLFormElement>(root, "#trading-account-form");
    this.accountLabel = requireElement<HTMLInputElement>(root, "#trading-account-label");
    this.accountBalance = requireElement<HTMLInputElement>(root, "#trading-account-balance");
    this.accountNew = requireElement<HTMLButtonElement>(root, "#trading-account-new");
    this.accountCancel = requireElement<HTMLButtonElement>(root, "#trading-account-cancel");
    this.refreshButton = requireElement<HTMLButtonElement>(root, "#trading-refresh");
    this.errorEl = requireElement<HTMLElement>(root, "#trading-error");
    this.statusEl = requireElement<HTMLElement>(root, "#trading-status");
    this.strategySelect = requireElement<HTMLSelectElement>(root, "#trading-strategy");
    this.intervalSelect = requireElement<HTMLSelectElement>(root, "#trading-interval");
    this.intervalSelect.replaceChildren(
      ...INTERVALS.map((interval) => {
        const option = document.createElement("option");
        option.value = interval;
        option.textContent = interval;
        return option;
      }),
    );
    this.notionalInput = requireElement<HTMLInputElement>(root, "#trading-notional");
    this.runForm = requireElement<HTMLFormElement>(root, "#trading-run-form");
    this.runSubmit = requireElement<HTMLButtonElement>(root, "#trading-run-submit");
    this.runHint = requireElement<HTMLElement>(root, "#trading-run-hint");
    this.runList = requireElement<HTMLUListElement>(root, "#trading-runs");
    this.runsEmpty = requireElement<HTMLElement>(root, "#trading-runs-empty");
    this.runCount = requireElement<HTMLElement>(root, "#trading-run-count");
    this.paramsBlock = requireElement<HTMLElement>(root, "#trading-params-block");
    this.paramsGrid = requireElement<HTMLElement>(root, "#trading-params");
    this.paramsReset = requireElement<HTMLButtonElement>(root, "#trading-params-reset");
    this.positionWrap = requireElement<HTMLElement>(root, "#trading-positions");
    this.positionsEmpty = requireElement<HTMLElement>(root, "#trading-positions-empty");
    this.positionCount = requireElement<HTMLElement>(root, "#trading-position-count");
    this.orderWrap = requireElement<HTMLElement>(root, "#trading-orders");
    this.ordersEmpty = requireElement<HTMLElement>(root, "#trading-orders-empty");
    this.orderCount = requireElement<HTMLElement>(root, "#trading-order-count");
    this.killButton = requireElement<HTMLButtonElement>(root, "#trading-kill");
    this.runtimeWarning = requireElement<HTMLElement>(root, "#trading-runtime-warning");
    this.listView = requireElement<HTMLElement>(root, "#trading-list-view");
    this.detailView = requireElement<HTMLElement>(root, "#trading-detail");
    this.detailBack = requireElement<HTMLButtonElement>(root, "#trading-detail-back");
    this.detailTitle = requireElement<HTMLElement>(root, "#trading-detail-title");
    this.detailMeta = requireElement<HTMLElement>(root, "#trading-detail-meta");
    this.detailStatus = requireElement<HTMLElement>(root, "#trading-detail-status");
    this.detailToggle = requireElement<HTMLButtonElement>(root, "#trading-detail-toggle");
    this.detailClose = requireElement<HTMLButtonElement>(root, "#trading-detail-close");
    this.detailError = requireElement<HTMLElement>(root, "#trading-detail-error");
    this.detailMetrics = requireElement<HTMLElement>(root, "#trading-detail-metrics");
    this.detailTabs = requireElement<HTMLElement>(root, "#trading-detail-tabs");
    this.detailContent = requireElement<HTMLElement>(root, "#trading-detail-content");
  }

  mount(): void {
    this.accountSelect.addEventListener("change", () => {
      this.selectedAccountId = this.accountSelect.value === "" ? null : this.accountSelect.value;
      saveSelectedAccount(this.selectedAccountId);
      this.detailRunId = null;
      void this.refresh();
    });
    this.accountNew.addEventListener("click", () => {
      this.accountForm.hidden = false;
      this.accountLabel.focus();
    });
    this.accountCancel.addEventListener("click", () => {
      this.accountForm.hidden = true;
    });
    this.accountForm.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.createAccount();
    });
    this.refreshButton.addEventListener("click", () => {
      void this.refresh();
    });
    this.runForm.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.createRun();
    });
    this.strategySelect.addEventListener("change", () => this.renderParams());
    this.paramsReset.addEventListener("click", () => this.renderParams());
    this.runList.addEventListener("click", (event) => this.handleRunClick(event));
    this.killButton.addEventListener("click", () => {
      void this.killSwitch();
    });
    this.detailBack.addEventListener("click", () => this.closeDetail());
    this.detailToggle.addEventListener("click", () => {
      const run = this.detailRun();
      if (run === null) {
        return;
      }
      void this.runCommand(run.id, run.status === "paused" ? "resume" : "pause");
    });
    this.detailClose.addEventListener("click", () => {
      const run = this.detailRun();
      if (run !== null) {
        void this.runCommand(run.id, "close_all");
      }
    });
    this.detailTabs.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof Element)) {
        return;
      }
      const button = target.closest<HTMLButtonElement>("button[data-detail-tab]");
      if (button === null) {
        return;
      }
      const tab = button.dataset.detailTab;
      if (tab === undefined || !isDetailTab(tab)) {
        return;
      }
      this.detailTab = tab;
      this.renderDetail();
    });
  }

  start(): void {
    if (!this.strategiesLoaded) {
      void this.loadStrategies();
    }
    void this.refresh();
    if (this.refreshTimer === null) {
      this.refreshTimer = window.setInterval(() => {
        void this.refresh();
      }, REFRESH_INTERVAL_MS);
    }
  }

  stop(): void {
    if (this.refreshTimer !== null) {
      window.clearInterval(this.refreshTimer);
      this.refreshTimer = null;
    }
  }

  instrumentChanged(): void {
    this.renderHint();
    this.emitOverlay();
  }

  private async loadStrategies(): Promise<void> {
    try {
      const response = await fetchStrategies();
      this.strategies = response.strategies.filter(
        (row) => !row.requires_htf,
      );
      this.renderStrategies();
      this.renderParams();
      this.strategiesLoaded = true;
    } catch (error) {
      this.setError(errorMessage(error));
    }
  }

  private renderStrategies(): void {
    const previous = this.strategySelect.value;
    this.strategySelect.replaceChildren();
    if (this.strategies.length === 0) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "暂无可用策略";
      this.strategySelect.append(option);
      this.strategySelect.disabled = true;
      return;
    }
    this.strategySelect.disabled = false;
    for (const row of this.strategies) {
      const option = document.createElement("option");
      option.value = row.id;
      option.textContent = `${row.name} · ${row.id}`;
      if (row.id === previous || (previous === "" && row.id === "alpha_breakout_no_overlap")) {
        option.selected = true;
      }
      this.strategySelect.append(option);
    }
  }

  private renderParams(): void {
    const strategyId = this.strategySelect.value;
    const strategy = this.strategies.find((row) => row.id === strategyId);
    if (strategy === undefined || strategy.params.length === 0) {
      this.paramsBlock.hidden = true;
      this.paramsGrid.replaceChildren();
      return;
    }
    this.paramsBlock.hidden = false;
    this.paramsGrid.replaceChildren();
    for (const spec of strategy.params) {
      const field = document.createElement("label");
      field.className = "trading-field";
      field.title = `${spec.label}（${spec.name}）`;
      const label = document.createElement("span");
      label.textContent = spec.label;
      field.append(label);
      if (spec.kind === "bool") {
        const select = document.createElement("select");
        select.dataset.paramName = spec.name;
        for (const [value, text] of [
          ["0", "关"],
          ["1", "开"],
        ] as const) {
          const option = document.createElement("option");
          option.value = value;
          option.textContent = text;
          option.selected = (spec.default > 0 ? "1" : "0") === value;
          select.append(option);
        }
        field.append(select);
      } else {
        const input = document.createElement("input");
        input.type = "number";
        input.dataset.paramName = spec.name;
        input.min = String(spec.min);
        input.max = String(spec.max);
        input.step = spec.kind === "int" ? "1" : String(spec.step);
        input.value = String(spec.default);
        field.append(input);
      }
      this.paramsGrid.append(field);
    }
  }

  private readParams(): Record<string, number> | null {
    const params: Record<string, number> = {};
    const fields = this.paramsGrid.querySelectorAll<
      HTMLInputElement | HTMLSelectElement
    >("[data-param-name]");
    for (const field of fields) {
      const name = field.dataset.paramName;
      if (name === undefined) {
        continue;
      }
      if (field.value.trim() === "") {
        this.setError(`参数 ${name} 不能为空`);
        return null;
      }
      const value = Number(field.value);
      if (!Number.isFinite(value)) {
        this.setError(`参数 ${name} 必须是数值`);
        return null;
      }
      params[name] = value;
    }
    return params;
  }

  private async refresh(): Promise<void> {
    if (this.busy) {
      return;
    }
    this.busy = true;
    try {
      const overview = await fetchTradingOverview();
      this.accounts = overview.accounts;
      this.runs = overview.runs;
      this.commands = overview.recent_commands;
      this.onlineRuns = overview.online_runs;
      this.ensureAccount();
      if (this.detailRunId !== null && this.detailRun() === null) {
        this.detailRunId = null;
      }
      this.renderAccounts();
      const accountId = this.selectedAccountId;
      const detailRun = this.detailRun();
      if (detailRun !== null && accountId !== null) {
        const [positions, orders, commands, equity] = await Promise.all([
          fetchTradingPositions(accountId, false, 200, detailRun.id),
          fetchTradingOrders(accountId, 100, detailRun.id),
          fetchTradingCommands(accountId, detailRun.id, 50),
          fetchTradingEquity(accountId, detailRun.id, 300),
        ]);
        this.detailPositions = positions;
        this.detailOrders = orders;
        this.detailCommands = commands;
        this.detailEquity = equity;
        this.positions = positions;
        this.orders = orders;
      } else if (accountId !== null) {
        const [positions, orders] = await Promise.all([
          fetchTradingPositions(accountId, false, 200),
          fetchTradingOrders(accountId, 100),
        ]);
        this.positions = positions;
        this.orders = orders;
      } else {
        this.positions = [];
        this.orders = [];
      }
      this.render();
      this.emitOverlay();
      this.setError(null);
    } catch (error) {
      this.setError(errorMessage(error));
    } finally {
      this.busy = false;
    }
  }

  /** 按「图表」开关过滤持仓后重发 overlay；不重新请求后端。 */
  private emitOverlay(): void {
    const positions = chartScopePositions(
      visibleChartPositions(this.positions, this.hiddenChartRuns),
      this.options.currentInstrument(),
    );
    this.options.onOverlay(buildTradingOverlay(positions, this.runs));
  }

  private toggleChartRun(runId: string): void {
    if (this.hiddenChartRuns.has(runId)) {
      this.hiddenChartRuns.delete(runId);
    } else {
      this.hiddenChartRuns.add(runId);
    }
    saveHiddenChartRuns(this.hiddenChartRuns);
    this.renderRuns();
    this.emitOverlay();
  }

  private detailRun(): TradingRun | null {
    if (this.detailRunId === null) {
      return null;
    }
    return this.runs.find((run) => run.id === this.detailRunId) ?? null;
  }

  private openDetail(runId: string): void {
    this.detailRunId = runId;
    this.detailTab = "config";
    this.detailPositions = [];
    this.detailOrders = [];
    this.detailCommands = [];
    this.detailEquity = [];
    void this.refresh();
  }

  private closeDetail(): void {
    this.detailRunId = null;
    this.detailTab = "config";
    void this.refresh();
  }

  private ensureAccount(): void {
    if (this.accounts.length === 0) {
      this.selectedAccountId = null;
      return;
    }
    const exists = this.accounts.some(
      (account) => account.id === this.selectedAccountId,
    );
    if (!exists) {
      this.selectedAccountId = this.accounts[0]?.id ?? null;
      saveSelectedAccount(this.selectedAccountId);
    }
  }

  private render(): void {
    this.renderRuntimeWarning();
    if (this.detailRun() !== null) {
      this.listView.hidden = true;
      this.detailView.hidden = false;
      this.renderDetail();
    } else {
      this.listView.hidden = false;
      this.detailView.hidden = true;
      this.renderRuns();
      this.renderPositions();
      this.renderOrders();
      this.renderHint();
    }
    this.killButton.disabled = this.selectedAccountId === null;
  }

  private renderRuntimeWarning(): void {
    const offline = this.runs.length > 0 && this.onlineRuns === 0;
    this.runtimeWarning.hidden = !offline;
    this.runtimeWarning.textContent = offline
      ? "交易运行时离线：暂停/全平等命令会排队，启动 uv run cpr trader run 后执行。"
      : "";
  }

  private renderAccounts(): void {
    this.accountSelect.replaceChildren();
    if (this.accounts.length === 0) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "暂无模拟账户";
      this.accountSelect.append(option);
      this.accountSelect.disabled = true;
      return;
    }
    this.accountSelect.disabled = false;
    for (const account of this.accounts) {
      const option = document.createElement("option");
      option.value = account.id;
      option.textContent = `${account.label} · ${formatAmount(account.equity)} USDT`;
      option.selected = account.id === this.selectedAccountId;
      this.accountSelect.append(option);
    }
  }

  private selectedRuns(): TradingRun[] {
    if (this.selectedAccountId === null) {
      return [];
    }
    return this.runs.filter((run) => run.account_id === this.selectedAccountId);
  }

  private renderRuns(): void {
    const runs = this.selectedRuns();
    this.runCount.textContent = runs.length === 0 ? "" : `${runs.length} 个`;
    this.runsEmpty.hidden = runs.length !== 0;
    this.runList.replaceChildren();
    for (const run of runs) {
      this.runList.append(this.runItem(run));
    }
  }

  private runItem(run: TradingRun): HTMLLIElement {
    const item = document.createElement("li");
    item.className = "trading-run";

    const head = document.createElement("div");
    head.className = "trading-run-head";
    const title = document.createElement("span");
    title.className = "trading-run-title";
    title.textContent = run.strategy_id;
    const transition = pendingTransitionLabel(this.commands, run.id);
    const badge = document.createElement("span");
    badge.className = `trading-run-badge ${transition === null ? run.status : "pending"}`;
    badge.textContent = transition ?? formatRunStatus(run.status);
    const headRight = document.createElement("span");
    headRight.className = "trading-run-head-right";
    headRight.append(this.chartToggle(run), badge);
    head.append(title, headRight);
    item.append(head);

    const meta = document.createElement("div");
    meta.className = "trading-run-meta";
    meta.append(
      textSpan(`${run.symbol} · ${run.interval}`),
      textSpan(run.online ? "在线" : "离线"),
      textSpan(
        run.last_bar_time === null
          ? "等待首次评估"
          : formatTradingTime(run.last_bar_time),
      ),
    );
    item.append(meta);

    const realized = runRealizedPnl(this.positions, run.id);
    const pnl = document.createElement("div");
    pnl.className = "trading-run-pnl";
    pnl.classList.add(realized >= 0 ? "positive" : "negative");
    pnl.textContent = `已实现 ${formatSignedAmount(realized)} USDT`;
    item.append(pnl);

    if (run.last_error !== null && run.last_error !== "") {
      const error = document.createElement("p");
      error.className = "trading-run-error";
      error.textContent = run.last_error;
      item.append(error);
    }

    const actions = document.createElement("div");
    actions.className = "trading-run-actions";
    const detail = document.createElement("button");
    detail.type = "button";
    detail.className = "ghost-btn";
    detail.textContent = "详情";
    detail.dataset.runDetail = run.id;
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "ghost-btn";
    toggle.textContent = run.status === "paused" ? "恢复" : "暂停";
    toggle.dataset.runAction = run.status === "paused" ? "resume" : "pause";
    toggle.dataset.runId = run.id;
    toggle.disabled = transition !== null;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "ghost-btn";
    close.textContent = "全平";
    close.dataset.runAction = "close_all";
    close.dataset.runId = run.id;
    close.disabled = transition !== null;
    actions.append(detail, toggle, close);
    item.append(actions);
    return item;
  }

  /** 运行行上的「图表」开关：控制该实例的订单标记是否画到主图。 */
  private chartToggle(run: TradingRun): HTMLButtonElement {
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "trading-chart-toggle";
    toggle.dataset.runChart = run.id;
    const shown = !this.hiddenChartRuns.has(run.id);
    toggle.setAttribute("aria-pressed", String(shown));
    toggle.title = shown
      ? "图表上显示该实例的订单标记，点击隐藏"
      : "图表上隐藏该实例的订单标记，点击显示";
    toggle.textContent = "图表";
    return toggle;
  }

  private renderPositions(): void {
    const positions = this.positions.slice(0, 50);
    this.positionCount.textContent =
      positions.length === 0 ? "" : `${positions.length} 条`;
    this.positionsEmpty.hidden = positions.length !== 0;
    this.positionWrap.replaceChildren();
    if (positions.length === 0) {
      return;
    }
    this.positionWrap.append(this.positionTable(positions));
  }

  private positionTable(
    positions: readonly TradingPosition[],
  ): HTMLTableElement {
    const rows = positions.map((position) => {
      const unrealized = position.unrealized;
      const pnlClass =
        unrealized === null || Math.abs(unrealized) < 0.005
          ? undefined
          : unrealized > 0
            ? "positive"
            : "negative";
      const realizedClass =
        Math.abs(position.realized_pnl) < 0.005
          ? undefined
          : position.realized_pnl > 0
            ? "positive"
            : "negative";
      return [
        { text: position.symbol },
        { text: formatPositionSide(position.position_side) },
        { text: formatQuantity(position.quantity), className: "num" },
        { text: formatPrice(position.entry_price), className: "num" },
        {
          text: unrealized === null ? "—" : formatSignedAmount(unrealized),
          className: pnlClass === undefined ? "num" : `num ${pnlClass}`,
        },
        {
          text: formatSignedAmount(position.realized_pnl),
          className: realizedClass === undefined ? "num" : `num ${realizedClass}`,
        },
        { text: position.status === "open" ? "持仓" : "已平" },
      ];
    });
    return buildTable(
      [
        { text: "标的" },
        { text: "方向" },
        { text: "数量", className: "num" },
        { text: "入场", className: "num" },
        { text: "浮盈", className: "num" },
        { text: "已实现", className: "num" },
        { text: "状态" },
      ],
      rows,
    );
  }

  private renderOrders(): void {
    const orders = this.orders.slice(0, 50);
    this.orderCount.textContent = orders.length === 0 ? "" : `${orders.length} 条`;
    this.ordersEmpty.hidden = orders.length !== 0;
    this.orderWrap.replaceChildren();
    if (orders.length === 0) {
      return;
    }
    this.orderWrap.append(this.orderTable(orders));
  }

  private orderTable(orders: readonly TradingOrder[]): HTMLTableElement {
    const rows = orders.map((order) => [
      { text: formatTradingTime(order.signal_bar_time) },
      { text: order.symbol },
      { text: formatOrderSide(order.side) },
      { text: formatQuantity(order.quantity), className: "num" },
      { text: formatPrice(order.reference_price), className: "num" },
      {
        text:
          order.status === "filled"
            ? "成交"
            : order.status === "rejected"
              ? "拒单"
              : "撤单",
      },
      { text: order.reason },
    ]);
    return buildTable(
      [
        { text: "时间" },
        { text: "标的" },
        { text: "方向" },
        { text: "数量", className: "num" },
        { text: "价格", className: "num" },
        { text: "状态" },
        { text: "原因" },
      ],
      rows,
    );
  }

  private renderDetail(): void {
    const run = this.detailRun();
    if (run === null) {
      return;
    }
    this.detailTitle.textContent = run.strategy_id;
    this.detailMeta.textContent = `${run.symbol} · ${run.interval} · v${run.strategy_version}`;
    const transition = pendingTransitionLabel(this.commands, run.id);
    this.detailStatus.className = `trading-run-badge ${transition === null ? run.status : "pending"}`;
    this.detailStatus.textContent = transition ?? formatRunStatus(run.status);
    this.detailToggle.textContent =
      transition ?? (run.status === "paused" ? "恢复" : "暂停");
    this.detailToggle.disabled = transition !== null;
    this.detailClose.disabled = transition !== null;
    this.detailError.hidden = run.last_error === null || run.last_error === "";
    this.detailError.textContent = run.last_error ?? "";
    this.renderDetailMetrics();
    for (const button of this.detailTabs.querySelectorAll<HTMLButtonElement>(
      "button[data-detail-tab]",
    )) {
      button.classList.toggle("active", button.dataset.detailTab === this.detailTab);
    }
    this.detailContent.replaceChildren();
    switch (this.detailTab) {
      case "config":
        this.detailContent.append(this.configView(run));
        break;
      case "positions":
        this.detailContent.append(
          this.detailPositions.length === 0
            ? emptyHint("暂无持仓")
            : this.positionTable(this.detailPositions),
        );
        break;
      case "orders":
        this.detailContent.append(
          this.detailOrders.length === 0
            ? emptyHint("暂无订单")
            : this.orderTable(this.detailOrders),
        );
        break;
      case "equity":
        this.detailContent.append(this.equityView());
        break;
      case "commands":
        this.detailContent.append(
          this.detailCommands.length === 0
            ? emptyHint("暂无命令")
            : this.commandTable(this.detailCommands),
        );
        break;
    }
  }

  private renderDetailMetrics(): void {
    const metrics = summarizeRunPositions(this.detailPositions);
    const latest = this.detailEquity.at(-1);
    this.detailMetrics.replaceChildren(
      metricCard(
        "已实现盈亏",
        `${formatSignedAmount(metrics.realized)} USDT`,
        metrics.realized >= 0 ? "positive" : "negative",
      ),
      metricCard(
        "最新权益",
        latest === undefined ? "—" : `${formatAmount(latest.equity)} USDT`,
      ),
      metricCard(
        "浮动盈亏",
        latest === undefined ? "—" : `${formatSignedAmount(latest.unrealized)} USDT`,
        latest === undefined || Math.abs(latest.unrealized) < 0.005
          ? undefined
          : latest.unrealized > 0
            ? "positive"
            : "negative",
      ),
      metricCard(
        "平仓 / 胜率",
        `${metrics.closedCount} / ${
          metrics.winRate === null ? "—" : `${(metrics.winRate * 100).toFixed(0)}%`
        }`,
      ),
      metricCard("手续费", `${formatAmount(metrics.fees)} USDT`),
    );
  }

  private configView(run: TradingRun): HTMLElement {
    const list = document.createElement("dl");
    list.className = "trading-kv";
    const entries: readonly [string, string][] = [
      ["策略", run.strategy_id],
      ["版本", run.strategy_version],
      ["标的", `${run.symbol} · ${run.market}`],
      ["周期", run.interval],
      ["单次名义", `${formatAmount(run.per_order_notional)} USDT`],
      ["数量步长", String(run.qty_step)],
      ["最小名义", `${formatAmount(run.min_notional)} USDT`],
      ["手续费", `${(run.fee * 100).toFixed(3)}% / 边`],
      ["滑点", `${(run.slippage * 100).toFixed(3)}% / 边`],
      ["历史上限", `${run.max_bars} 根`],
      ["最近评估", formatTradingTime(run.last_bar_time)],
      ["期望状态", run.desired_state === "running" ? "运行" : "暂停"],
    ];
    for (const [label, value] of entries) {
      const term = document.createElement("dt");
      term.textContent = label;
      const description = document.createElement("dd");
      description.textContent = value;
      list.append(term, description);
    }
    const wrapper = document.createElement("div");
    wrapper.className = "trading-config";
    wrapper.append(list);
    const params = Object.entries(run.params).sort(([left], [right]) =>
      left.localeCompare(right),
    );
    if (params.length > 0) {
      const title = document.createElement("p");
      title.className = "trading-subtitle";
      title.textContent = "策略参数";
      wrapper.append(
        title,
        buildTable(
          [{ text: "参数" }, { text: "值", className: "num" }],
          params.map(([name, value]) => [
            { text: name },
            { text: String(value), className: "num" },
          ]),
        ),
      );
    }
    return wrapper;
  }

  private equityView(): HTMLElement {
    const wrapper = document.createElement("div");
    wrapper.className = "trading-equity";
    if (this.detailEquity.length < 2) {
      wrapper.append(emptyHint("权益曲线需要至少 2 次 bar 评估"));
      return wrapper;
    }
    const latest = this.detailEquity.at(-1);
    if (latest !== undefined) {
      const summary = document.createElement("dl");
      summary.className = "trading-kv";
      for (const [label, value] of [
        ["权益", `${formatAmount(latest.equity)} USDT`],
        ["余额", `${formatAmount(latest.balance)} USDT`],
        ["占用保证金", `${formatAmount(latest.margin_used)} USDT`],
        ["浮动盈亏", `${formatSignedAmount(latest.unrealized)} USDT`],
        ["采样点", `${this.detailEquity.length} 个`],
      ] as const) {
        const term = document.createElement("dt");
        term.textContent = label;
        const description = document.createElement("dd");
        description.textContent = value;
        summary.append(term, description);
      }
      wrapper.append(summary);
    }
    const path = buildEquitySparkline(this.detailEquity, 440, 88);
    if (path !== null) {
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("viewBox", "0 0 440 88");
      svg.setAttribute("class", "trading-sparkline");
      const line = document.createElementNS("http://www.w3.org/2000/svg", "path");
      line.setAttribute("d", path);
      line.setAttribute("fill", "none");
      line.setAttribute("stroke", "var(--accent-strong)");
      line.setAttribute("stroke-width", "1.5");
      svg.append(line);
      wrapper.append(svg);
    }
    const tail = this.detailEquity.slice(-12).reverse();
    wrapper.append(
      buildTable(
        [
          { text: "时间" },
          { text: "权益", className: "num" },
          { text: "浮动", className: "num" },
        ],
        tail.map((point) => [
          { text: formatTradingTime(point.ts) },
          { text: formatAmount(point.equity), className: "num" },
          { text: formatSignedAmount(point.unrealized), className: "num" },
        ]),
      ),
    );
    return wrapper;
  }

  private commandTable(commands: readonly TradingCommand[]): HTMLTableElement {
    const rows = commands.map((command) => {
      const statusClass =
        command.status === "failed"
          ? "negative"
          : command.status === "succeeded"
            ? "positive"
            : "";
      return [
        { text: formatIsoTime(command.requested_at) },
        { text: formatCommandAction(command.action) },
        {
          text: formatCommandStatus(command.status),
          className: statusClass,
        },
        { text: command.result ?? "—" },
      ];
    });
    return buildTable(
      [
        { text: "时间" },
        { text: "动作" },
        { text: "状态" },
        { text: "结果" },
      ],
      rows,
    );
  }

  private renderHint(): void {
    const instrument = this.options.currentInstrument();
    if (this.selectedAccountId === null) {
      this.runHint.textContent = "先创建或选择一个模拟账户";
      this.runSubmit.disabled = true;
      return;
    }
    if (instrument === null) {
      this.runHint.textContent = "先加载图表标的";
      this.runSubmit.disabled = true;
      return;
    }
    if (instrument.market !== "usdm") {
      this.runHint.textContent = "交易仅支持 USDT-M 永续，请在交易对输入 .P";
      this.runSubmit.disabled = true;
      return;
    }
    this.runHint.textContent = `将在 ${instrument.symbol} 上创建运行`;
    this.runSubmit.disabled = false;
  }

  private handleRunClick(event: MouseEvent): void {
    const target = event.target;
    if (!(target instanceof Element)) {
      return;
    }
    const chartButton = target.closest<HTMLButtonElement>(
      "button[data-run-chart]",
    );
    if (chartButton !== null) {
      const runId = chartButton.dataset.runChart;
      if (runId !== undefined) {
        this.toggleChartRun(runId);
      }
      return;
    }
    const detailButton = target.closest<HTMLButtonElement>(
      "button[data-run-detail]",
    );
    if (detailButton !== null) {
      const detailRunId = detailButton.dataset.runDetail;
      if (detailRunId !== undefined) {
        this.openDetail(detailRunId);
      }
      return;
    }
    const button = target.closest<HTMLButtonElement>("button[data-run-action]");
    if (button === null) {
      return;
    }
    const runId = button.dataset.runId;
    const action = button.dataset.runAction;
    if (runId === undefined || action === undefined || !isRunAction(action)) {
      return;
    }
    void this.runCommand(runId, action);
  }

  private async runCommand(runId: string, action: RunAction): Promise<void> {
    if (action === "close_all") {
      const confirmed = await this.options.confirm({
        title: "全平运行",
        message: "将按最新收盘价平掉该运行的所有持仓，并暂停运行。",
        confirmLabel: "全平",
      });
      if (!confirmed) {
        return;
      }
    }
    try {
      await submitTradingCommand(runId, action);
      const verb = action === "pause" ? "暂停" : action === "resume" ? "恢复" : "全平";
      this.setStatus(
        this.onlineRuns === 0
          ? `已提交${verb}；交易运行时离线，启动 cpr trader run 后执行`
          : `已提交${verb}`,
      );
      await this.refresh();
    } catch (error) {
      this.setError(errorMessage(error));
    }
  }

  private async createAccount(): Promise<void> {
    const label = this.accountLabel.value.trim();
    const balance = Number(this.accountBalance.value);
    if (label === "") {
      this.setError("账户名称不能为空");
      return;
    }
    if (!Number.isFinite(balance) || balance <= 0) {
      this.setError("初始余额必须是大于 0 的数值");
      return;
    }
    try {
      const account = await createTradingAccount(label, balance);
      this.selectedAccountId = account.id;
      saveSelectedAccount(account.id);
      this.accountForm.hidden = true;
      this.accountLabel.value = "";
      this.setStatus(`已创建账户 ${account.label}`);
      await this.refresh();
    } catch (error) {
      this.setError(errorMessage(error));
    }
  }

  private async createRun(): Promise<void> {
    const instrument = this.options.currentInstrument();
    const accountId = this.selectedAccountId;
    const strategyId = this.strategySelect.value;
    const interval = this.intervalSelect.value;
    const notional = Number(this.notionalInput.value);
    if (instrument === null || instrument.market !== "usdm") {
      this.setError("交易仅支持 USDT-M 永续");
      return;
    }
    if (accountId === null) {
      this.setError("先创建或选择模拟账户");
      return;
    }
    if (strategyId === "") {
      this.setError("没有可用策略");
      return;
    }
    if (!Number.isFinite(notional) || notional <= 0) {
      this.setError("单次名义必须是大于 0 的数值");
      return;
    }
    const params = this.readParams();
    if (params === null) {
      return;
    }
    try {
      const run = await createTradingRun({
        account_id: accountId,
        strategy_id: strategyId,
        symbol: instrument.symbol,
        interval,
        market: "usdm",
        per_order_notional: notional,
        params,
      });
      this.setStatus(`已创建运行 ${run.strategy_id} · ${run.symbol} ${run.interval}`);
      await this.refresh();
    } catch (error) {
      this.setError(errorMessage(error));
    }
  }

  private async killSwitch(): Promise<void> {
    if (this.selectedAccountId === null) {
      return;
    }
    const confirmed = await this.options.confirm({
      title: "账户全平并暂停",
      message: "将按最新收盘价平掉该账户所有活跃持仓，并暂停全部运行。",
      confirmLabel: "全平并暂停",
    });
    if (!confirmed) {
      return;
    }
    try {
      await killSwitchTradingAccount(this.selectedAccountId);
      this.setStatus("已提交账户级 kill switch");
      await this.refresh();
    } catch (error) {
      this.setError(errorMessage(error));
    }
  }

  private setError(message: string | null): void {
    this.errorEl.hidden = message === null;
    this.errorEl.textContent = message ?? "";
  }

  private setStatus(message: string): void {
    this.statusEl.hidden = false;
    this.statusEl.textContent = message;
    if (this.statusTimer !== null) {
      window.clearTimeout(this.statusTimer);
    }
    this.statusTimer = window.setTimeout(() => {
      this.statusEl.hidden = true;
      this.statusTimer = null;
    }, 4_000);
  }
}
