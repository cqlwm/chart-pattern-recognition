/** 图表下方的策略结果抽屉：概览指标、权益曲线与交易清单。 */

import type { BacktestResponse, BacktestTrade } from "./types";

type Tone = "positive" | "negative" | null;
type ResultsTab = "overview" | "trades";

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
  tabsHost: HTMLElement;
  status: HTMLElement;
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

  constructor(options: StrategyResultsOptions) {
    this.options = options;
    this.options.closeButton.addEventListener("click", () => {
      this.hide();
      this.options.onClose();
    });
    this.options.tabOverview.addEventListener("click", () => this.setTab("overview"));
    this.options.tabTrades.addEventListener("click", () => this.setTab("trades"));
    this.options.expandButton.addEventListener("click", () => this.toggleExpand());
  }

  get expandedState(): boolean {
    return this.expanded;
  }

  showRunning(tab: StrategyResultTab): void {
    this.options.root.hidden = false;
    this.options.name.textContent = tab.name;
    this.options.windowLabel.textContent = "运行中…";
    this.options.status.hidden = false;
    this.options.status.className = "results-status";
    this.options.status.textContent = "正在运行回测，结果返回后自动刷新";
    this.clearMetrics();
    this.options.root.classList.remove("expanded");
    this.expanded = false;
    this.setTab("overview");
  }

  showError(tab: StrategyResultTab, message: string): void {
    this.options.root.hidden = false;
    this.options.name.textContent = tab.name;
    this.options.windowLabel.textContent = "回测失败";
    this.options.status.hidden = false;
    this.options.status.className = "results-status error";
    this.options.status.textContent = message;
    this.clearMetrics();
    this.setTab("overview");
  }

  show(tab: StrategyResultTab, run: BacktestResponse): void {
    this.options.root.hidden = false;
    this.options.name.textContent = tab.name;
    this.options.windowLabel.textContent =
      `${run.symbol} · ${run.interval} · ${run.window.stats_start} → ${run.window.stats_end} · ${run.metrics.n} 笔`;
    this.options.status.hidden = true;
    this.options.status.textContent = "";
    this.options.status.className = "results-status";
    this.renderRun(run);
  }

  /** 多策略时由外部传入完整 tab 列表与当前选中项。 */
  setTabs(tabs: StrategyResultTab[], activeId: string | null): void {
    this.renderTabs(tabs, activeId);
  }

  hide(): void {
    this.options.root.hidden = true;
    this.options.root.classList.remove("expanded");
    this.expanded = false;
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
      `台账：${run.ledger.family} · spec ${run.ledger.spec_hash.slice(0, 8)} · 已用 ${run.ledger.attempts}/${run.ledger.budget}`,
      run.ledger.recorded ? `已记录 trial ${run.ledger.trial_id ?? ""}` : "本次未写台账",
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
    this.options.overviewPane.hidden = !overview;
    this.options.tradesPane.hidden = overview;
    this.options.tabOverview.classList.toggle("active", overview);
    this.options.tabTrades.classList.toggle("active", !overview);
    this.options.tabOverview.setAttribute("aria-selected", String(overview));
    this.options.tabTrades.setAttribute("aria-selected", String(!overview));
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
