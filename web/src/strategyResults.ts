/** 图表下方的策略结果抽屉：概览指标、权益曲线与交易清单。 */

import { copyText } from "./clipboard";
import { displayAlias, marketLabel } from "./instrument";
import { percent, signedPercent, signedR } from "./numberFormat";
import { PathPanel } from "./pathPanel";
import { formatTradeReport, segmentLabel } from "./tradeReport";
import { buildTradeRows } from "./tradeRows";
import type {
  BacktestMetrics,
  BacktestResponse,
  BacktestTrade,
  TrialRow,
} from "./types";

type Tone = "positive" | "negative" | null;
type ResultsTab = "overview" | "trades" | "path" | "research";
type BarFill = "gross" | "cost" | "positive" | "negative";

const usdFormatter = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

function formatUsd(value: number): string {
  return `${usdFormatter.format(Math.round(value))}U`;
}

interface BarSpec {
  label: string;
  hint: string;
  value: number;
  display: string;
  fill: BarFill;
  tone: Tone;
  total?: boolean;
}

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
  tabPath: HTMLButtonElement;
  tabResearch: HTMLButtonElement;
  overviewPane: HTMLElement;
  tradesPane: HTMLElement;
  pathPane: HTMLElement;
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
  waterfallHost: HTMLElement;
  costNote: HTMLElement;
  outcomeHost: HTMLElement;
  outcomeNote: HTMLElement;
  directionsHost: HTMLElement;
  directionsNote: HTMLElement;
  equityHost: HTMLElement;
  equityNote: HTMLElement;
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
const COPY_TRADE_LABEL = "复制";
const COPY_FEEDBACK_MS = 1400;

export class StrategyResultsView {
  private readonly options: StrategyResultsOptions;
  private tab: ResultsTab = "overview";
  private expanded = false;
  private activeTradeRow: HTMLTableRowElement | null = null;
  private currentRun: BacktestResponse | null = null;
  private trials: TrialRow[] = [];
  private trialsError: string | null = null;
  private readonly pathPanel: PathPanel;
  private readonly copyTimers = new WeakMap<HTMLButtonElement, number>();

  constructor(options: StrategyResultsOptions) {
    this.options = options;
    this.pathPanel = new PathPanel(options.pathPane);
    this.options.closeButton.addEventListener("click", () => {
      this.hide();
      this.options.onClose();
    });
    this.options.tabOverview.addEventListener("click", () => this.setTab("overview"));
    this.options.tabTrades.addEventListener("click", () => this.setTab("trades"));
    this.options.tabPath.addEventListener("click", () => this.setTab("path"));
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
    this.pathPanel.clear();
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
    this.pathPanel.clear();
    this.clearResearch("回测失败，暂无研究记录");
    this.setTab("overview");
  }

  show(tab: StrategyResultTab, run: BacktestResponse): void {
    this.options.root.hidden = false;
    this.currentRun = run;
    this.options.name.textContent = tab.name;
    this.options.windowLabel.textContent =
      `${displayAlias(run)} · ${marketLabel(run.market)} · ${run.interval} · ` +
      `${run.window.stats_start} → ${run.window.stats_end} · ${run.metrics.n} 笔` +
      (run.open_positions.length > 0
        ? ` · 未平 ${run.open_positions.length}`
        : "");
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
    this.pathPanel.clear();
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
    const cost = metrics.fee_cost + metrics.slippage_cost;
    // 引擎口径 net = gross - round_trip：净损益 + 全部成本 = 未扣成本的价格毛收益。
    const priceGross = metrics.total_net + cost;
    const perTradeCost = metrics.n > 0 ? cost / metrics.n : 0;

    const headline: Array<[string, string, string, Tone]> = [
      [
        "净损益",
        signedPercent(metrics.total_net),
        `每笔 ${signedPercent(metrics.mean_net)} · ${metrics.n} 笔${metrics.mean_r === null ? "" : ` · 均 ${signedR(metrics.mean_r)}`}`,
        sign(metrics.total_net),
      ],
      [
        "最大回撤",
        signedPercent(metrics.max_drawdown),
        "权益峰值以来",
        sign(metrics.max_drawdown),
      ],
      [
        "盈利交易",
        `${(metrics.win_rate * 100).toFixed(1)}%`,
        `${metrics.wins} 胜 / ${metrics.losses} 负`,
        null,
      ],
      [
        "盈利因子",
        metrics.profit_factor === null ? "—" : metrics.profit_factor.toFixed(2),
        metrics.gross_loss > 0 ? "盈利单净额 ÷ 亏损单净额" : "没有亏损交易",
        null,
      ],
    ];
    if (run.account !== null && run.account !== undefined) {
      headline.push([
        "账户资金",
        formatUsd(run.account.final),
        `每笔 ${run.account.risk_pct}% 风险 · 最低 ${formatUsd(run.account.low)} · 最高 ${formatUsd(run.account.high)}`,
        sign(run.account.total_return),
      ]);
    }
    this.options.metricsHost.replaceChildren(
      ...headline.map(([label, value, hint, tone]) => kpi(label, value, hint, tone)),
    );
    this.renderAttribution(metrics, priceGross, perTradeCost);
    this.renderOutcome(metrics);
    this.renderDirections(metrics);
    this.options.equityNote.textContent =
      metrics.n > 0
        ? `${signedPercent(metrics.total_net)} · ${metrics.n} 笔 · 回撤 ${percent(metrics.max_drawdown)}`
        : "";

    this.options.note.textContent = [
      run.trades_truncated ? "交易清单只显示最近 2000 笔" : "",
      run.open_positions.length > 0
        ? "未平仓按最后一根收盘估值并扣除往返成本"
        : "",
      ...run.warnings,
    ]
      .filter((line) => line !== "")
      .join(" ｜ ");

    this.drawEquity(run);
    this.renderTrades(run);
    this.pathPanel.render(run);
    this.setTab(this.tab);
  }

  private renderAttribution(
    metrics: BacktestMetrics,
    priceGross: number,
    perTradeCost: number,
  ): void {
    const n = metrics.n;
    const rows: BarSpec[] = [
      {
        label: "价格毛收益",
        hint: "未扣成本",
        value: priceGross,
        display: signedPercent(priceGross),
        fill: "gross",
        tone: sign(priceGross),
      },
      {
        label: "− 手续费",
        hint: n > 0 ? `往返 ${percent(metrics.fee_cost / n)}` : "—",
        value: -metrics.fee_cost,
        display: percent(metrics.fee_cost),
        fill: "cost",
        tone: "negative",
      },
      {
        label: "− 滑点",
        hint: n > 0 ? `往返 ${percent(metrics.slippage_cost / n)}` : "—",
        value: -metrics.slippage_cost,
        display: percent(metrics.slippage_cost),
        fill: "cost",
        tone: "negative",
      },
      {
        label: "= 净损益",
        hint:
          n > 0
            ? `每笔 ${signedPercent(metrics.mean_net)}${metrics.total_r === null ? "" : ` · 合计 ${signedR(metrics.total_r)}`}`
            : "—",
        value: metrics.total_net,
        display: signedPercent(metrics.total_net),
        fill: metrics.total_net >= 0 ? "positive" : "negative",
        tone: sign(metrics.total_net),
        total: true,
      },
    ];
    renderBars(this.options.waterfallHost, rows);

    if (n === 0) {
      this.options.costNote.textContent = "当前窗口没有成交，暂无成本归因。";
      return;
    }
    const totalCost = metrics.fee_cost + metrics.slippage_cost;
    const share = priceGross > 0 ? totalCost / priceGross : null;
    const shareText =
      share === null
        ? "毛收益为负，成本进一步扩大亏损"
        : share > 1
          ? `成本是毛收益的 ${share.toFixed(1)} 倍`
          : `吞噬毛收益的 ${(share * 100).toFixed(1)}%`;
    this.options.costNote.textContent = [
      `成本合计 ${percent(totalCost)}`,
      `每笔往返 ${percent(perTradeCost)}`,
      shareText,
    ].join(" · ");
  }

  private renderOutcome(metrics: BacktestMetrics): void {
    const rows: BarSpec[] = [
      {
        label: "盈利单净额",
        hint: `${metrics.wins} 笔 · 均 ${signedPercent(metrics.avg_win)}`,
        value: metrics.gross_profit,
        display: signedPercent(metrics.gross_profit),
        fill: "positive",
        tone: "positive",
      },
      {
        label: "亏损单净额",
        hint: `${metrics.losses} 笔 · 均 ${signedPercent(-metrics.avg_loss)}`,
        value: -metrics.gross_loss,
        display: signedPercent(-metrics.gross_loss),
        fill: "negative",
        tone: "negative",
      },
    ];
    renderBars(this.options.outcomeHost, rows);
    this.options.outcomeNote.textContent =
      metrics.n > 0
        ? [
            `净额相抵 ${signedPercent(metrics.gross_profit)} − ${percent(metrics.gross_loss)} = ${signedPercent(metrics.total_net)}`,
            `单笔最大 ${signedPercent(metrics.largest_win)} / ${signedPercent(metrics.largest_loss)}`,
            `均持仓 ${metrics.avg_bars.toFixed(0)} 根`,
          ].join(" · ")
        : "";
  }

  private renderDirections(metrics: BacktestMetrics): void {
    const rows: BarSpec[] = [
      {
        label: "做多",
        hint: `${metrics.n_long} 笔 · 胜率 ${(metrics.win_rate_long * 100).toFixed(1)}%`,
        value: metrics.net_long,
        display: signedPercent(metrics.net_long),
        fill: metrics.net_long >= 0 ? "positive" : "negative",
        tone: sign(metrics.net_long),
      },
      {
        label: "做空",
        hint: `${metrics.n_short} 笔 · 胜率 ${(metrics.win_rate_short * 100).toFixed(1)}%`,
        value: metrics.net_short,
        display: signedPercent(metrics.net_short),
        fill: metrics.net_short >= 0 ? "positive" : "negative",
        tone: sign(metrics.net_short),
      },
    ];
    renderBars(this.options.directionsHost, rows);
    this.options.directionsNote.textContent =
      metrics.n > 0
        ? sumEquation(metrics.net_long, metrics.net_short, metrics.total_net)
        : "";
  }

  private renderTrades(run: BacktestResponse): void {
    this.activeTradeRow = null;
    const rows = buildTradeRows(run);
    if (rows.length === 0) {
      this.options.tradesHost.replaceChildren();
      this.options.tradesEmpty.hidden = false;
      return;
    }
    this.options.tradesEmpty.hidden = true;

    const nodes = rows
      .reverse()
      .map(({ trade, number }) => {
        const row = document.createElement("tr");
        const isOpen = trade.exit_kind === "open";
        const net = isOpen ? `浮 ${percent(trade.net)}` : percent(trade.net);
        const cells: Array<[string, string]> = [
          [String(number), ""],
          [trade.direction > 0 ? "做多" : "做空", ""],
          [formatTime(trade.entry_time), ""],
          [formatPrice(trade.entry), "num"],
          [isOpen ? "未平仓" : formatTime(trade.exit_time), ""],
          [isOpen ? "—" : formatPrice(trade.exit), "num"],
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

        const copyCell = document.createElement("td");
        copyCell.className = "trade-copy-cell";
        const copyButton = document.createElement("button");
        copyButton.type = "button";
        copyButton.className = "trade-copy-btn";
        copyButton.textContent = COPY_TRADE_LABEL;
        copyButton.title = "复制这笔交易的完整信息";
        copyButton.setAttribute("aria-label", `复制第 ${number} 笔交易的完整信息`);
        copyButton.addEventListener("click", (event) => {
          event.stopPropagation();
          void this.copyTrade(run, trade, number, copyButton);
        });
        copyCell.append(copyButton);
        row.append(copyCell);

        row.addEventListener("click", () => {
          this.activeTradeRow?.classList.remove("active");
          row.classList.add("active");
          this.activeTradeRow = row;
          this.options.onSelectTrade(trade);
        });
        return row;
      });

    this.options.tradesHost.replaceChildren(...nodes);
  }

  private setTab(tab: ResultsTab): void {
    this.tab = tab;
    const overview = tab === "overview";
    const trades = tab === "trades";
    const path = tab === "path";
    const research = tab === "research";
    this.options.overviewPane.hidden = !overview;
    this.options.tradesPane.hidden = !trades;
    this.options.pathPane.hidden = !path;
    this.options.researchPane.hidden = !research;
    this.options.tabOverview.classList.toggle("active", overview);
    this.options.tabTrades.classList.toggle("active", trades);
    this.options.tabPath.classList.toggle("active", path);
    this.options.tabResearch.classList.toggle("active", research);
    this.options.tabOverview.setAttribute("aria-selected", String(overview));
    this.options.tabTrades.setAttribute("aria-selected", String(trades));
    this.options.tabPath.setAttribute("aria-selected", String(path));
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
      `${displayAlias(run)} · ${marketLabel(run.market)} · ${run.interval}`,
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

  private async copyTrade(
    run: BacktestResponse,
    trade: BacktestTrade,
    number: number,
    button: HTMLButtonElement,
  ): Promise<void> {
    const pending = this.copyTimers.get(button);
    if (pending !== undefined) {
      window.clearTimeout(pending);
    }
    button.disabled = true;
    button.classList.remove("copied");
    try {
      await copyText(formatTradeReport(run, trade, number));
      button.textContent = "已复制";
      button.classList.add("copied");
    } catch {
      button.textContent = "复制失败";
    } finally {
      button.disabled = false;
      const timer = window.setTimeout(() => {
        button.textContent = COPY_TRADE_LABEL;
        button.classList.remove("copied");
        this.copyTimers.delete(button);
      }, COPY_FEEDBACK_MS);
      this.copyTimers.set(button, timer);
    }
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
    this.options.waterfallHost.replaceChildren();
    this.options.costNote.textContent = "";
    this.options.outcomeHost.replaceChildren();
    this.options.outcomeNote.textContent = "";
    this.options.directionsHost.replaceChildren();
    this.options.directionsNote.textContent = "";
    this.options.equityHost.replaceChildren();
    this.options.equityNote.textContent = "";
    this.options.tradesHost.replaceChildren();
    this.options.tradesEmpty.hidden = true;
    this.options.note.textContent = "";
  }

  private drawEquity(run: BacktestResponse): void {
    const host = this.options.equityHost;
    host.replaceChildren();
    const points = run.equity;
    if (points.length < 2) {
      const empty = document.createElement("div");
      empty.className = "results-equity-empty";
      empty.textContent = "样本不足，暂无权益曲线";
      host.append(empty);
      return;
    }
    const values = points.map((point) => point.value);
    const min = Math.min(...values);
    const max = Math.max(...values);
    const span = max - min || 1;
    const step = EQUITY_WIDTH / (points.length - 1);
    const plot = (value: number): number =>
      EQUITY_HEIGHT - ((value - min) / span) * (EQUITY_HEIGHT - 10) - 5;
    const coords = values.map((value, index) => ({
      x: index * step,
      y: plot(value),
    }));
    const first = coords[0];
    const last = coords[coords.length - 1];
    if (first === undefined || last === undefined) {
      return;
    }

    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", `0 0 ${EQUITY_WIDTH} ${EQUITY_HEIGHT}`);
    svg.setAttribute("preserveAspectRatio", "none");

    const color = run.metrics.total_net >= 0 ? "#26a69a" : "#ef5350";
    const defs = document.createElementNS(SVG_NS, "defs");
    const gradient = document.createElementNS(SVG_NS, "linearGradient");
    gradient.setAttribute("id", "equity-area");
    gradient.setAttribute("x1", "0");
    gradient.setAttribute("y1", "0");
    gradient.setAttribute("x2", "0");
    gradient.setAttribute("y2", "1");
    const topStop = document.createElementNS(SVG_NS, "stop");
    topStop.setAttribute("offset", "0%");
    topStop.setAttribute("stop-color", color);
    topStop.setAttribute("stop-opacity", "0.26");
    const bottomStop = document.createElementNS(SVG_NS, "stop");
    bottomStop.setAttribute("offset", "100%");
    bottomStop.setAttribute("stop-color", color);
    bottomStop.setAttribute("stop-opacity", "0");
    gradient.append(topStop, bottomStop);
    defs.append(gradient);

    const pathData = coords
      .map(
        (point, index) =>
          `${index === 0 ? "M" : "L"} ${point.x.toFixed(2)} ${point.y.toFixed(2)}`,
      )
      .join(" ");
    const area = document.createElementNS(SVG_NS, "path");
    area.setAttribute(
      "d",
      `${pathData} L ${last.x.toFixed(2)} ${EQUITY_HEIGHT} L ${first.x.toFixed(2)} ${EQUITY_HEIGHT} Z`,
    );
    area.setAttribute("fill", "url(#equity-area)");

    const zero = document.createElementNS(SVG_NS, "line");
    const zeroY = plot(0);
    zero.setAttribute("x1", "0");
    zero.setAttribute("x2", String(EQUITY_WIDTH));
    zero.setAttribute("y1", zeroY.toFixed(2));
    zero.setAttribute("y2", zeroY.toFixed(2));
    zero.setAttribute("stroke", "rgba(255, 255, 255, 0.14)");
    zero.setAttribute("stroke-dasharray", "3 3");

    const line = document.createElementNS(SVG_NS, "polyline");
    line.setAttribute(
      "points",
      coords
        .map((point) => `${point.x.toFixed(2)},${point.y.toFixed(2)}`)
        .join(" "),
    );
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", color);
    line.setAttribute("stroke-width", "1.8");

    const dot = document.createElementNS(SVG_NS, "circle");
    dot.setAttribute("cx", last.x.toFixed(2));
    dot.setAttribute("cy", last.y.toFixed(2));
    dot.setAttribute("r", "2.4");
    dot.setAttribute("fill", color);

    svg.append(defs, area, zero, line, dot);
    host.append(svg);
  }
}

function kpi(label: string, value: string, hint: string, tone: Tone): HTMLElement {
  const wrapper = document.createElement("div");
  if (tone !== null) {
    wrapper.className = tone;
  }
  const term = document.createElement("span");
  term.className = "kpi-label";
  term.textContent = label;
  const detail = document.createElement("strong");
  detail.className = "kpi-value";
  detail.textContent = value;
  const note = document.createElement("p");
  note.className = "kpi-hint";
  note.textContent = hint;
  wrapper.append(term, detail, note);
  return wrapper;
}

function renderBars(host: HTMLElement, rows: BarSpec[]): void {
  const scale = Math.max(...rows.map((row) => Math.abs(row.value)), 1e-9);
  host.replaceChildren(...rows.map((row) => barRow(row, scale)));
}

function barRow(spec: BarSpec, scale: number): HTMLElement {
  const row = document.createElement("div");
  row.className = spec.total === true ? "bar-row is-total" : "bar-row";

  const label = document.createElement("div");
  label.className = "bar-label";
  const name = document.createElement("strong");
  name.textContent = spec.label;
  const hint = document.createElement("small");
  hint.textContent = spec.hint;
  label.append(name, hint);

  const track = document.createElement("div");
  track.className = "bar-track";
  const fill = document.createElement("span");
  const width = Math.min(50, Math.max(0.8, (Math.abs(spec.value) / scale) * 50));
  fill.className = `bar-fill ${spec.fill}`;
  fill.style.width = `${width.toFixed(2)}%`;
  fill.style.left =
    spec.value >= 0 ? "50%" : `${(50 - width).toFixed(2)}%`;
  track.append(fill);

  const value = document.createElement("span");
  value.className = "bar-value";
  if (spec.fill === "cost") {
    value.classList.add("cost");
  } else if (spec.tone !== null) {
    value.classList.add(spec.tone);
  }
  value.textContent = spec.display;

  row.append(label, track, value);
  return row;
}

function addResearchFact(host: HTMLElement, label: string, value: string): void {
  const term = document.createElement("dt");
  term.textContent = label;
  const detail = document.createElement("dd");
  detail.textContent = value;
  host.append(term, detail);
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

function sumEquation(left: number, right: number, total: number): string {
  const operator = right >= 0 ? "+" : "-";
  return `${signedPercent(left)} ${operator} ${percent(Math.abs(right))} = ${signedPercent(total)}`;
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
