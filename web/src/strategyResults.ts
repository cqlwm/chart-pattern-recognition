/** 图表下方的策略结果抽屉：概览指标、权益曲线与交易清单。 */

import type { BacktestResponse, BacktestTrade, TrialRow } from "./types";

type Tone = "positive" | "negative" | null;
type ResultsTab = "overview" | "trades" | "research";

export interface StrategyResultTab {
  id: string;
  name: string;
  color: string;
  running: boolean;
  error: string | null;
  run: BacktestResponse | null;
}

export interface StrategyResultsOptions {
  root: HTMLElement;
  name: HTMLElement;
  windowLabel: HTMLElement;
  statusBadge: HTMLElement;
  tabsHost: HTMLElement;
  status: HTMLElement;
  tabOverview: HTMLButtonElement;
  tabTrades: HTMLButtonElement;
  tabResearch: HTMLButtonElement;
  overviewPane: HTMLElement;
  tradesPane: HTMLElement;
  researchPane: HTMLElement;
  researchWarning: HTMLElement;
  researchRunFacts: HTMLElement;
  researchLedgerFacts: HTMLElement;
  researchProgress: HTMLElement;
  researchProgressFill: HTMLElement;
  researchProgressLabel: HTMLElement;
  researchSpec: HTMLElement;
  researchCopy: HTMLButtonElement;
  researchHistoryBody: HTMLTableSectionElement;
  researchHistoryEmpty: HTMLElement;
  researchHistoryCount: HTMLElement;
  expandButton: HTMLButtonElement;
  metricsHost: HTMLElement;
  breakdownHost: HTMLElement;
  directionsHost: HTMLElement;
  equityHost: HTMLElement;
  tradesHost: HTMLTableSectionElement;
  tradesEmpty: HTMLElement;
  note: HTMLElement;
  closeButton: HTMLButtonElement;
  onSelectStrategy: (id: string) => void;
  onSelectTrade: (trade: BacktestTrade) => void;
  onClose: () => void;
}

const SVG_NS = "http://www.w3.org/2000/svg";
const EQUITY_WIDTH = 360;
const EQUITY_HEIGHT = 112;

export class StrategyResultsView {
  private readonly options: StrategyResultsOptions;
  private tab: ResultsTab = "overview";
  private expanded = false;
  private activeTradeRow: HTMLTableRowElement | null = null;
  private currentRun: BacktestResponse | null = null;
  private trials: TrialRow[] = [];
  private trialsError: string | null = null;

  constructor(options: StrategyResultsOptions) {
    this.options = options;
    this.options.closeButton.addEventListener("click", () => {
      this.hide();
      this.options.onClose();
    });
    this.options.tabOverview.addEventListener("click", () => this.setTab("overview"));
    this.options.tabTrades.addEventListener("click", () => this.setTab("trades"));
    this.options.tabResearch.addEventListener("click", () => this.setTab("research"));
    this.options.researchCopy.addEventListener("click", () => {
      void this.copySpec();
    });
    this.options.expandButton.addEventListener("click", () => this.toggleExpand());
  }

  get expandedState(): boolean {
    return this.expanded;
  }

  showRunning(tab: StrategyResultTab): void {
    this.options.root.hidden = false;
    this.currentRun = null;
    this.options.name.textContent = tab.name;
    this.options.windowLabel.textContent = "运行中…";
    this.options.status.hidden = false;
    this.options.status.className = "results-status";
    this.options.status.textContent = "正在运行回测，结果返回后自动刷新";
    this.setStatusBadge(null, tab);
    this.clearMetrics();
    this.clearResearch("回测运行中，完成后显示研究记录");
    this.options.root.classList.remove("expanded");
    this.expanded = false;
    this.setTab("overview");
  }

  showError(tab: StrategyResultTab, message: string): void {
    this.options.root.hidden = false;
    this.currentRun = null;
    this.options.name.textContent = tab.name;
    this.options.windowLabel.textContent = "回测失败";
    this.options.status.hidden = false;
    this.options.status.className = "results-status error";
    this.options.status.textContent = message;
    this.setStatusBadge(null, tab);
    this.clearMetrics();
    this.clearResearch("回测失败，暂无研究记录");
    this.setTab("overview");
  }

  show(tab: StrategyResultTab, run: BacktestResponse): void {
    this.options.root.hidden = false;
    this.currentRun = run;
    this.options.name.textContent = tab.name;
    this.options.windowLabel.textContent =
      `${run.symbol} · ${run.interval} · ${run.window.stats_start} → ${run.window.stats_end} · ${run.metrics.n} 笔`;
    this.options.status.hidden = true;
    this.options.status.textContent = "";
    this.options.status.className = "results-status";
    this.setStatusBadge(run, tab);
    this.renderResearch(run);
    this.renderRun(run);
  }

  /** 多策略时由外部传入完整 tab 列表与当前选中项。 */
  setTabs(tabs: StrategyResultTab[], activeId: string | null): void {
    this.renderTabs(tabs, activeId);
  }

  /** 台账历史由外部注入；研究页签只按当前策略族过滤。 */
  setTrials(records: TrialRow[], error: string | null): void {
    this.trials = records;
    this.trialsError = error;
    if (this.currentRun !== null) {
      this.renderResearch(this.currentRun);
    }
  }

  hide(): void {
    this.options.root.hidden = true;
    this.options.root.classList.remove("expanded");
    this.expanded = false;
    this.currentRun = null;
  }

  private renderTabs(tabs: StrategyResultTab[], activeId: string | null): void {
    if (tabs.length <= 1) {
      this.options.tabsHost.replaceChildren();
      return;
    }
    const nodes = tabs.map((tab) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "strategy-tab";
      if (tab.id === activeId) {
        button.classList.add("active");
      }
      if (tab.error !== null) {
        button.classList.add("has-error");
      }
      const dot = document.createElement("span");
      dot.className = "strategy-tab-dot";
      dot.style.background = tab.color;
      button.append(dot, document.createTextNode(tab.name));
      button.addEventListener("click", () => {
        this.options.onSelectStrategy(tab.id);
      });
      return button;
    });
    this.options.tabsHost.replaceChildren(...nodes);
  }

  private renderRun(run: BacktestResponse): void {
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

    this.options.note.textContent = [
      run.trades_truncated ? "交易清单只显示最近 2000 笔" : "",
      ...run.warnings,
    ]
      .filter((line) => line !== "")
      .join(" ｜ ");

    this.drawEquity(run);
    this.renderTrades(run.trades);
    this.setTab(this.tab);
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
    const trades = tab === "trades";
    const research = tab === "research";
    this.options.overviewPane.hidden = !overview;
    this.options.tradesPane.hidden = !trades;
    this.options.researchPane.hidden = !research;
    this.options.tabOverview.classList.toggle("active", overview);
    this.options.tabTrades.classList.toggle("active", trades);
    this.options.tabResearch.classList.toggle("active", research);
    this.options.tabOverview.setAttribute("aria-selected", String(overview));
    this.options.tabTrades.setAttribute("aria-selected", String(trades));
    this.options.tabResearch.setAttribute("aria-selected", String(research));
  }

  private setStatusBadge(
    run: BacktestResponse | null,
    tab: StrategyResultTab | null = null,
  ): void {
    const badge = this.options.statusBadge;
    if (run === null) {
      if (tab?.error !== null && tab?.error !== undefined) {
        badge.hidden = false;
        badge.className = "research-badge error";
        badge.textContent = "回测失败";
        return;
      }
      if (tab?.running === true) {
        badge.hidden = false;
        badge.className = "research-badge running";
        badge.textContent = "运行中";
        return;
      }
      badge.hidden = true;
      return;
    }

    badge.hidden = false;
    if (run.ledger.recorded) {
      badge.className = "research-badge recorded";
      badge.textContent = "已记录";
    } else if (run.ledger.holdout_consumed) {
      badge.className = "research-badge consumed";
      badge.textContent = "Holdout 已消费";
    } else if (run.ledger.attempts >= run.ledger.budget) {
      badge.className = "research-badge exhausted";
      badge.textContent = "预算用尽";
    } else {
      badge.className = "research-badge exploratory";
      badge.textContent = "探索回测";
    }
  }

  private renderResearch(run: BacktestResponse): void {
    const ledger = run.ledger;
    this.options.researchRunFacts.replaceChildren();
    addResearchFact(this.options.researchRunFacts, "口径", segmentLabel(run.segment));
    addResearchFact(
      this.options.researchRunFacts,
      "标的 / 周期",
      `${run.symbol} · ${run.interval}`,
    );
    addResearchFact(
      this.options.researchRunFacts,
      "统计窗口",
      `${run.window.stats_start} → ${run.window.stats_end} · ${run.window.bars} 根`,
    );
    addResearchFact(
      this.options.researchRunFacts,
      "参数",
      formatParams(run.params),
    );

    this.options.researchSpec.textContent = ledger.spec_hash.slice(0, 8);
    this.options.researchSpec.title = ledger.spec_hash;

    this.options.researchLedgerFacts.replaceChildren();
    addResearchFact(this.options.researchLedgerFacts, "策略族", ledger.family);
    addResearchFact(
      this.options.researchLedgerFacts,
      "Holdout 尝试",
      `${ledger.attempts} / ${ledger.budget}`,
    );
    addResearchFact(
      this.options.researchLedgerFacts,
      "Holdout 状态",
      ledger.recorded
        ? "已消费（本次已记录）"
        : ledger.holdout_consumed
          ? "已消费"
          : "未消费",
    );
    addResearchFact(
      this.options.researchLedgerFacts,
      "本次记录",
      ledger.trial_id ?? "—",
    );

    const ratio = ledger.budget > 0 ? ledger.attempts / ledger.budget : 0;
    this.options.researchProgress.hidden = ledger.budget <= 0;
    this.options.researchProgressFill.style.width = `${Math.min(100, ratio * 100).toFixed(1)}%`;
    this.options.researchProgressLabel.textContent = `${ledger.attempts} / ${ledger.budget}`;

    this.renderResearchWarning(run);
    this.renderResearchHistory(run);
  }

  private renderResearchWarning(run: BacktestResponse): void {
    const ledger = run.ledger;
    let message: string | null = null;
    let tone = "warning";

    if (run.segment === "full") {
      message =
        "full 区间包含 Holdout，结果仅用于观察，不计入正式研究记录。要形成证据，请把统计口径改为 Holdout 并运行一次。";
    } else if (run.segment === "train") {
      message =
        "train 区间不含 Holdout，适合调参；要形成证据，请用 Holdout 运行一次。";
      tone = "info";
    } else if (ledger.recorded) {
      message = "本次 Holdout 已写入研究记录；同一规格不能重复运行。";
      tone = "success";
    } else if (ledger.holdout_consumed) {
      message = "该规格的 Holdout 已被消费，不能再次运行。";
    } else if (ledger.attempts >= ledger.budget) {
      message = "本族 Holdout 尝试预算已用尽，需要换族或扩大语料。";
      tone = "error";
    }

    if (message === null) {
      this.options.researchWarning.hidden = true;
      this.options.researchWarning.textContent = "";
      return;
    }
    this.options.researchWarning.hidden = false;
    this.options.researchWarning.className = `research-warning ${tone}`;
    this.options.researchWarning.textContent = message;
  }

  private renderResearchHistory(run: BacktestResponse): void {
    const ledger = run.ledger;
    this.options.researchHistoryBody.replaceChildren();

    if (this.trialsError !== null) {
      this.options.researchHistoryCount.textContent = "—";
      this.options.researchHistoryEmpty.hidden = false;
      this.options.researchHistoryEmpty.textContent =
        `研究记录加载失败：${this.trialsError}`;
      return;
    }

    const records = this.trials
      .filter((record) => record.family === ledger.family)
      .sort((left, right) => right.recorded_at.localeCompare(left.recorded_at));

    this.options.researchHistoryCount.textContent = `${records.length} 条`;
    if (records.length === 0) {
      this.options.researchHistoryEmpty.hidden = false;
      this.options.researchHistoryEmpty.textContent = "本族还没有正式 Holdout 记录";
      return;
    }

    this.options.researchHistoryEmpty.hidden = true;
    const rows = records.map((record) => {
      const row = document.createElement("tr");
      if (record.trial_id === ledger.trial_id) {
        row.classList.add("is-current");
      }
      const cells: Array<[string, string]> = [
        [formatShortTime(record.recorded_at), ""],
        [record.spec_hash.slice(0, 8), "mono"],
        [`${record.data_start} → ${record.data_end}`, "mono"],
        [String(record.n), "num"],
        [formatMetric(record.mean), "num"],
        [`[${formatMetric(record.ci_low)}, ${formatMetric(record.ci_high)}]`, "num"],
        [record.tier, "research-tier"],
        [formatTrialScope(record.note), "mono"],
      ];
      for (const [text, className] of cells) {
        const cell = document.createElement("td");
        cell.textContent = text;
        if (className !== "") {
          cell.className = className;
        }
        row.append(cell);
      }
      return row;
    });
    this.options.researchHistoryBody.replaceChildren(...rows);
  }

  private clearResearch(message: string): void {
    this.options.researchRunFacts.replaceChildren();
    this.options.researchLedgerFacts.replaceChildren();
    this.options.researchProgress.hidden = true;
    this.options.researchProgressFill.style.width = "0%";
    this.options.researchProgressLabel.textContent = "";
    this.options.researchWarning.hidden = true;
    this.options.researchWarning.textContent = "";
    this.options.researchSpec.textContent = "—";
    this.options.researchSpec.title = "";
    this.options.researchHistoryBody.replaceChildren();
    this.options.researchHistoryCount.textContent = "";
    this.options.researchHistoryEmpty.hidden = false;
    this.options.researchHistoryEmpty.textContent = message;
  }

  private async copySpec(): Promise<void> {
    const run = this.currentRun;
    if (run === null) {
      return;
    }
    const button = this.options.researchCopy;
    const original = button.textContent;
    try {
      await navigator.clipboard.writeText(run.ledger.spec_hash);
      button.textContent = "已复制";
    } catch {
      button.textContent = "复制失败";
    }
    window.setTimeout(() => {
      button.textContent = original;
    }, 1400);
  }

  private toggleExpand(): void {
    this.expanded = !this.expanded;
    this.options.root.classList.toggle("expanded", this.expanded);
    this.options.expandButton.setAttribute("aria-pressed", String(this.expanded));
  }

  private clearMetrics(): void {
    this.options.metricsHost.replaceChildren();
    this.options.breakdownHost.replaceChildren();
    this.options.directionsHost.replaceChildren();
    this.options.equityHost.replaceChildren();
    this.options.tradesHost.replaceChildren();
    this.options.tradesEmpty.hidden = true;
    this.options.note.textContent = "";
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
    zero.setAttribute("stroke", "rgba(255, 255, 255, 0.12)");
    zero.setAttribute("stroke-dasharray", "3 3");

    const line = document.createElementNS(SVG_NS, "polyline");
    line.setAttribute("points", coords.join(" "));
    line.setAttribute("fill", "none");
    line.setAttribute(
      "stroke",
      run.metrics.total_net >= 0 ? "#26a69a" : "#ef5350",
    );
    line.setAttribute("stroke-width", "1.8");
    svg.append(zero, line);
    host.append(svg);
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

function addResearchFact(host: HTMLElement, label: string, value: string): void {
  const term = document.createElement("dt");
  term.textContent = label;
  const detail = document.createElement("dd");
  detail.textContent = value;
  host.append(term, detail);
}

function segmentLabel(segment: BacktestResponse["segment"]): string {
  if (segment === "train") {
    return "训练段 70%";
  }
  if (segment === "holdout") {
    return "Holdout 30%";
  }
  return "整段（含 Holdout）";
}

function formatParams(params: Record<string, number>): string {
  const entries = Object.entries(params).sort(([left], [right]) =>
    left.localeCompare(right),
  );
  if (entries.length === 0) {
    return "默认参数";
  }
  return entries
    .map(([name, value]) => `${name} ${Number.isInteger(value) ? value : value.toFixed(2)}`)
    .join(" · ");
}

function formatShortTime(value: string): string {
  return value.replace("T", " ").slice(0, 16);
}

function formatTrialScope(note: string | null): string {
  if (note === null) {
    return "—";
  }
  const parts = note.split("/");
  if (parts.length >= 3 && parts[0] === "holdout") {
    return `${parts[1]} · ${parts[2]}`;
  }
  return note;
}

function formatMetric(value: number): string {
  return value.toFixed(3);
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
