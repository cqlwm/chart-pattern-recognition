import { fetchStrategies, runBacktest } from "./backtestApi";
import type {
  BacktestRequest,
  BacktestResponse,
  BacktestSegment,
  BacktestTrade,
  StrategyParam,
  StrategyRow,
} from "./types";

export interface BacktestContext {
  symbol: string;
  interval: string;
  barTimes: number[];
}

export interface BacktestPanelOptions {
  strategySelect: HTMLSelectElement;
  strategyDesc: HTMLElement;
  paramHost: HTMLElement;
  rangeSelect: HTMLSelectElement;
  rangeCustom: HTMLElement;
  rangeStart: HTMLInputElement;
  rangeEnd: HTMLInputElement;
  segmentSelect: HTMLSelectElement;
  ledgerLine: HTMLElement;
  runButton: HTMLButtonElement;
  errorBox: HTMLElement;
  results: HTMLElement;
  resultsWindow: HTMLElement;
  resultsClose: HTMLButtonElement;
  tabOverview: HTMLButtonElement;
  tabTrades: HTMLButtonElement;
  overviewPane: HTMLElement;
  tradesPane: HTMLElement;
  expandButton: HTMLButtonElement;
  metricsHost: HTMLElement;
  breakdownHost: HTMLElement;
  directionsHost: HTMLElement;
  equityHost: HTMLElement;
  tradesHost: HTMLTableSectionElement;
  tradesEmpty: HTMLElement;
  note: HTMLElement;
  onRun: (run: BacktestResponse) => void;
  onClear: () => void;
  onSelectTrade: (trade: BacktestTrade) => void;
}

type ResultsTab = "overview" | "trades";
type Tone = "positive" | "negative" | null;

const SVG_NS = "http://www.w3.org/2000/svg";
const EQUITY_WIDTH = 300;
const EQUITY_HEIGHT = 104;

/** 右侧策略抽屉 + 图表下方回测结果面板（概览 / 交易清单）。 */
export class BacktestPanel {
  private readonly options: BacktestPanelOptions;
  private strategies: StrategyRow[] = [];
  private context: BacktestContext | null = null;
  private seq = 0;
  private tab: ResultsTab = "overview";
  private expanded = false;
  private activeTradeRow: HTMLTableRowElement | null = null;
  private storedRun: BacktestResponse | null = null;

  constructor(options: BacktestPanelOptions) {
    this.options = options;
    this.options.resultsClose.addEventListener("click", () => this.clearRun());
    this.options.tabOverview.addEventListener("click", () => this.setTab("overview"));
    this.options.tabTrades.addEventListener("click", () => this.setTab("trades"));
    this.options.expandButton.addEventListener("click", () => this.toggleExpand());
    this.options.strategySelect.addEventListener("change", () => {
      this.renderStrategy();
      this.updateLedger();
    });
    this.options.segmentSelect.addEventListener("change", () => this.updateLedger());
    this.options.rangeSelect.addEventListener("change", () => this.syncRangeMode());
    this.options.runButton.addEventListener("click", () => {
      void this.run();
    });
  }

  async init(): Promise<void> {
    try {
      const payload = await fetchStrategies();
      this.strategies = payload.strategies;
      this.options.strategySelect.replaceChildren(
        ...payload.strategies.map((strategy) => {
          const option = document.createElement("option");
          option.value = strategy.id;
          option.textContent = strategy.name;
          return option;
        }),
      );
      this.renderStrategy();
    } catch (error) {
      this.showError(error);
    }
  }

  /** 最近一次成功回测的结果；图表补齐历史后需要重放其买卖点。 */
  get lastRun(): BacktestResponse | null {
    return this.storedRun;
  }

  /** symbol/interval 变化时调用：清掉旧回测，避免标注错位。 */
  setContext(symbol: string, interval: string, barTimes: number[]): void {
    this.context = { symbol, interval, barTimes };
    this.clearRun();
    this.renderStrategy();
  }

  /** 图表补齐历史后调用：只扩展可见 K 线窗口，不清空当前回测结果。 */
  extendContext(barTimes: number[]): void {
    if (this.context !== null) {
      this.context = { ...this.context, barTimes };
    }
  }

  /** 侧栏展开时刷新台账提示（由 main 的图标栏调用）。 */
  refresh(): void {
    this.updateLedger();
  }

  private currentStrategy(): StrategyRow | null {
    const id = this.options.strategySelect.value;
    return this.strategies.find((strategy) => strategy.id === id) ?? null;
  }

  private renderStrategy(): void {
    const strategy = this.currentStrategy();
    if (strategy === null) {
      this.options.strategyDesc.textContent = "没有可用策略";
      this.options.paramHost.replaceChildren();
      return;
    }
    this.options.strategyDesc.textContent = strategy.description;
    this.options.paramHost.replaceChildren(
      ...strategy.params.map((param) => this.paramField(param)),
    );
  }

  private paramField(param: StrategyParam): HTMLElement {
    const label = document.createElement("label");
    label.className = "param-field";
    const name = document.createElement("span");
    name.textContent = param.label;
    const input = document.createElement("input");
    input.type = "number";
    input.name = param.name;
    input.value = String(param.default);
    input.min = String(param.min);
    input.max = String(param.max);
    input.step = String(param.step);
    input.dataset.kind = param.kind;
    label.append(name, input);
    return label;
  }

  private readParams(): Record<string, number> {
    const params: Record<string, number> = {};
    for (const input of this.options.paramHost.querySelectorAll("input")) {
      const value = Number(input.value);
      if (Number.isFinite(value)) {
        params[input.name] = value;
      }
    }
    return params;
  }

  private syncRangeMode(): void {
    const custom = this.options.rangeSelect.value === "custom";
    this.options.rangeCustom.hidden = !custom;
    if (!custom) {
      return;
    }
    if (this.options.rangeStart.value === "" || this.options.rangeEnd.value === "") {
      const today = new Date();
      const start = new Date(today.getTime() - 90 * 86_400_000);
      this.options.rangeStart.value = isoDate(start);
      this.options.rangeEnd.value = isoDate(today);
    }
  }

  private readRange(): { bars: number } | { start: string; end: string } {
    const value = this.options.rangeSelect.value;
    if (value !== "custom") {
      return { bars: Number(value) };
    }
    const start = this.options.rangeStart.value;
    const end = this.options.rangeEnd.value;
    if (start === "" || end === "") {
      throw new Error("自定义区间需要同时填写开始和结束日期");
    }
    if (start > end) {
      throw new Error("开始日期不能晚于结束日期");
    }
    return { start, end };
  }

  private segment(): BacktestSegment {
    const value = this.options.segmentSelect.value;
    return value === "holdout" || value === "train" ? value : "full";
  }

  private async run(): Promise<void> {
    const strategy = this.currentStrategy();
    const context = this.context;
    if (strategy === null || context === null) {
      return;
    }
    const segment = this.segment();
    if (segment === "holdout" && !window.confirm("Holdout 只能消费一次，确认继续？")) {
      return;
    }

    let range: { bars: number } | { start: string; end: string };
    try {
      range = this.readRange();
    } catch (error) {
      this.showError(error);
      return;
    }

    const body: BacktestRequest = {
      strategy_id: strategy.id,
      symbol: context.symbol,
      interval: context.interval,
      params: this.readParams(),
      segment,
      ...range,
      marker_start: context.barTimes[0] ?? null,
      marker_end: context.barTimes[context.barTimes.length - 1] ?? null,
      acknowledge_holdout: segment === "holdout",
    };

    const seq = ++this.seq;
    this.options.runButton.disabled = true;
    this.hideError();
    try {
      const run = await runBacktest(body);
      if (seq !== this.seq) {
        return;
      }
      this.renderRun(run);
      this.options.onRun(run);
    } catch (error) {
      if (seq !== this.seq) {
        return;
      }
      this.showError(error);
    } finally {
      this.options.runButton.disabled = false;
    }
  }

  private renderRun(run: BacktestResponse): void {
    this.storedRun = run;
    const metrics = run.metrics;
    const headline: Array<[string, string, Tone]> = [
      ["总损益", percent(metrics.total_net), sign(metrics.total_net)],
      ["最大回撤", percent(metrics.max_drawdown), sign(metrics.max_drawdown)],
      [
        "盈利交易",
        `${(metrics.win_rate * 100).toFixed(1)}% (${metrics.wins}/${metrics.n})`,
        null,
      ],
      [
        "盈利因子",
        metrics.profit_factor === null ? "—" : metrics.profit_factor.toFixed(2),
        null,
      ],
    ];
    this.options.metricsHost.replaceChildren(
      ...headline.map(([label, value, tone]) => fact(label, value, tone)),
    );

    const breakdown: Array<[string, string, Tone]> = [
      ["毛利润", percent(metrics.gross_profit), "positive"],
      ["毛亏损", percent(metrics.gross_loss), "negative"],
      ["平均盈利", percent(metrics.avg_win), sign(metrics.avg_win)],
      ["平均亏损", percent(metrics.avg_loss), sign(metrics.avg_loss)],
      ["最大单笔盈利", percent(metrics.largest_win), sign(metrics.largest_win)],
      ["最大单笔亏损", percent(metrics.largest_loss), sign(metrics.largest_loss)],
      ["每笔均值", percent(metrics.mean_net), sign(metrics.mean_net)],
      ["平均持仓", `${metrics.avg_bars.toFixed(0)} 根`, null],
      ["手续费成本", percent(metrics.fee_cost), "negative"],
      ["滑点成本", percent(metrics.slippage_cost), "negative"],
    ];
    this.options.breakdownHost.replaceChildren(
      ...breakdown.map(([label, value, tone]) => fact(label, value, tone)),
    );

    const directions: Array<[string, string, Tone]> = [
      ["做多次数", String(metrics.n_long), null],
      ["做多胜率", `${(metrics.win_rate_long * 100).toFixed(1)}%`, null],
      ["做多净损益", percent(metrics.net_long), sign(metrics.net_long)],
      ["做空次数", String(metrics.n_short), null],
      ["做空胜率", `${(metrics.win_rate_short * 100).toFixed(1)}%`, null],
      ["做空净损益", percent(metrics.net_short), sign(metrics.net_short)],
    ];
    this.options.directionsHost.replaceChildren(
      ...directions.map(([label, value, tone]) => fact(label, value, tone)),
    );

    this.options.resultsWindow.textContent = `${run.window.stats_start} → ${run.window.stats_end} · ${run.window.bars} 根 · ${run.metrics.n} 笔`;
    this.options.note.textContent = [
      `台账：${run.ledger.family} · spec ${run.ledger.spec_hash.slice(0, 8)} · 已用 ${run.ledger.attempts}/${run.ledger.budget}`,
      run.ledger.recorded ? `已记录 trial ${run.ledger.trial_id ?? ""}` : "本次未写台账",
      run.trades_truncated ? "交易清单只显示最近 2000 笔" : "",
      ...run.warnings,
    ]
      .filter((line) => line !== "")
      .join(" ｜ ");

    this.options.results.hidden = false;
    this.setTab(this.tab);
    this.drawEquity(run);
    this.renderTrades(run.trades);
  }

  private renderTrades(trades: BacktestTrade[]): void {
    this.activeTradeRow = null;
    if (trades.length === 0) {
      this.options.tradesHost.replaceChildren();
      this.options.tradesEmpty.hidden = false;
      return;
    }
    this.options.tradesEmpty.hidden = true;

    const rows = trades
      .map((trade, index) => ({ trade, number: index + 1 }))
      .reverse()
      .map(({ trade, number }) => {
        const row = document.createElement("tr");
        const net = percent(trade.net);
        const cells: Array<[string, string]> = [
          [String(number), ""],
          [trade.direction > 0 ? "做多" : "做空", ""],
          [formatTime(trade.entry_time), ""],
          [formatPrice(trade.entry), "num"],
          [formatTime(trade.exit_time), ""],
          [formatPrice(trade.exit), "num"],
          [net, "num trade-net"],
          [percent(trade.mfe), "num"],
          [percent(trade.mae), "num"],
        ];
        cells.forEach(([text, className], cellIndex) => {
          const cell = document.createElement("td");
          cell.textContent = text;
          if (cellIndex === 1) {
            cell.className = `trade-direction ${trade.direction > 0 ? "long" : "short"}`;
          } else if (cellIndex === 6) {
            cell.className = `${className} ${trade.net >= 0 ? "positive" : "negative"}`;
          } else if (className !== "") {
            cell.className = className;
          }
          row.append(cell);
        });
        row.addEventListener("click", () => {
          this.activeTradeRow?.classList.remove("active");
          row.classList.add("active");
          this.activeTradeRow = row;
          this.options.onSelectTrade(trade);
        });
        return row;
      });

    this.options.tradesHost.replaceChildren(...rows);
  }

  private setTab(tab: ResultsTab): void {
    this.tab = tab;
    const overview = tab === "overview";
    this.options.overviewPane.hidden = !overview;
    this.options.tradesPane.hidden = overview;
    this.options.tabOverview.classList.toggle("active", overview);
    this.options.tabTrades.classList.toggle("active", !overview);
    this.options.tabOverview.setAttribute("aria-selected", String(overview));
    this.options.tabTrades.setAttribute("aria-selected", String(!overview));
  }

  private toggleExpand(): void {
    this.expanded = !this.expanded;
    this.options.results.classList.toggle("expanded", this.expanded);
    this.options.expandButton.setAttribute("aria-pressed", String(this.expanded));
  }

  private drawEquity(run: BacktestResponse): void {
    const host = this.options.equityHost;
    host.replaceChildren();
    const points = run.equity;
    if (points.length < 2) {
      return;
    }
    const values = points.map((point) => point.value);
    const min = Math.min(...values);
    const max = Math.max(...values);
    const span = max - min || 1;
    const step = EQUITY_WIDTH / (points.length - 1);
    const coords = values.map((value, index) => {
      const x = index * step;
      const y = EQUITY_HEIGHT - ((value - min) / span) * (EQUITY_HEIGHT - 8) - 4;
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    });

    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", `0 0 ${EQUITY_WIDTH} ${EQUITY_HEIGHT}`);
    svg.setAttribute("preserveAspectRatio", "none");

    const zero = document.createElementNS(SVG_NS, "line");
    const zeroY = EQUITY_HEIGHT - ((0 - min) / span) * (EQUITY_HEIGHT - 8) - 4;
    zero.setAttribute("x1", "0");
    zero.setAttribute("x2", String(EQUITY_WIDTH));
    zero.setAttribute("y1", zeroY.toFixed(2));
    zero.setAttribute("y2", zeroY.toFixed(2));
    zero.setAttribute("stroke", "#232b3a");
    zero.setAttribute("stroke-dasharray", "3 3");

    const line = document.createElementNS(SVG_NS, "polyline");
    line.setAttribute("points", coords.join(" "));
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", run.metrics.total_net >= 0 ? "#26a69a" : "#ef5350");
    line.setAttribute("stroke-width", "1.6");
    svg.append(zero, line);
    host.append(svg);
  }

  private updateLedger(): void {
    const strategy = this.currentStrategy();
    const segment = this.segment();
    if (strategy === null) {
      this.options.ledgerLine.textContent = "";
      return;
    }
    const hint =
      segment === "holdout"
        ? "holdout 会写入一条试验记录，且同一 spec 只能消费一次"
        : segment === "full"
          ? "全部历史含 holdout，仅用于看图，不写台账、不作证据"
          : "训练段不写台账，可用于调参";
    this.options.ledgerLine.textContent = `${strategy.family} · ${hint}`;
  }

  private clearRun(): void {
    this.seq += 1;
    this.storedRun = null;
    this.options.results.hidden = true;
    this.options.metricsHost.replaceChildren();
    this.options.breakdownHost.replaceChildren();
    this.options.directionsHost.replaceChildren();
    this.options.equityHost.replaceChildren();
    this.options.tradesHost.replaceChildren();
    this.options.tradesEmpty.hidden = true;
    this.options.note.textContent = "";
    this.activeTradeRow = null;
    this.options.onClear();
  }

  private showError(error: unknown): void {
    const message = error instanceof Error ? error.message : "回测失败";
    this.options.errorBox.textContent = message;
    this.options.errorBox.hidden = false;
  }

  private hideError(): void {
    this.options.errorBox.hidden = true;
    this.options.errorBox.textContent = "";
  }
}

function fact(label: string, value: string, tone: Tone): HTMLElement {
  const wrapper = document.createElement("div");
  if (tone !== null) {
    wrapper.className = tone;
  }
  const term = document.createElement("dt");
  term.textContent = label;
  const detail = document.createElement("dd");
  detail.textContent = value;
  wrapper.append(term, detail);
  return wrapper;
}

function percent(value: number): string {
  return `${(value * 100).toFixed(2)}%`;
}

function formatPrice(value: number): string {
  if (value >= 1000) {
    return value.toFixed(2);
  }
  return value.toFixed(4).replace(/0+$/, "").replace(/\.$/, "");
}

function isoDate(date: Date): string {
  const pad = (part: number): string => String(part).padStart(2, "0");
  return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())}`;
}

function formatTime(seconds: number): string {
  const date = new Date(seconds * 1000);
  const pad = (part: number): string => String(part).padStart(2, "0");
  return `${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}`;
}

function sign(value: number): Tone {
  if (value > 0) return "positive";
  if (value < 0) return "negative";
  return null;
}
