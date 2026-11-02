import { fetchStrategies, runBacktest } from "./backtestApi";
import type {
  BacktestRequest,
  BacktestResponse,
  BacktestSegment,
  StrategyParam,
  StrategyRow,
} from "./types";

export interface BacktestContext {
  symbol: string;
  interval: string;
  barTimes: number[];
}

export interface BacktestPanelOptions {
  closeButton: HTMLButtonElement;
  strategySelect: HTMLSelectElement;
  strategyDesc: HTMLElement;
  paramHost: HTMLElement;
  segmentSelect: HTMLSelectElement;
  ledgerLine: HTMLElement;
  runButton: HTMLButtonElement;
  errorBox: HTMLElement;
  results: HTMLElement;
  resultsTitle: HTMLElement;
  resultsWindow: HTMLElement;
  resultsClose: HTMLButtonElement;
  metricsHost: HTMLElement;
  equityHost: HTMLElement;
  note: HTMLElement;
  onClose: () => void;
  onRun: (run: BacktestResponse) => void;
  onClear: () => void;
}

const SVG_NS = "http://www.w3.org/2000/svg";
const EQUITY_WIDTH = 300;
const EQUITY_HEIGHT = 96;

/** 右侧策略抽屉 + 图表下方回测结果面板。 */
export class BacktestPanel {
  private readonly options: BacktestPanelOptions;
  private strategies: StrategyRow[] = [];
  private context: BacktestContext | null = null;
  private seq = 0;

  constructor(options: BacktestPanelOptions) {
    this.options = options;
    this.options.closeButton.addEventListener("click", () => this.options.onClose());
    this.options.resultsClose.addEventListener("click", () => this.clearRun());
    this.options.strategySelect.addEventListener("change", () => {
      this.renderStrategy();
      this.updateLedger();
    });
    this.options.segmentSelect.addEventListener("change", () => this.updateLedger());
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

  /** symbol/interval 变化时调用：清掉旧回测，避免标注错位。 */
  setContext(symbol: string, interval: string, barTimes: number[]): void {
    this.context = { symbol, interval, barTimes };
    this.clearRun();
    this.renderStrategy();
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

    const body: BacktestRequest = {
      strategy_id: strategy.id,
      symbol: context.symbol,
      interval: context.interval,
      params: this.readParams(),
      segment,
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
    const metrics = run.metrics;
    const items: Array<[string, string, "positive" | "negative" | null]> = [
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
      ["每笔均值", percent(metrics.mean_net), sign(metrics.mean_net)],
      ["交易数", String(metrics.n), null],
      ["多 / 空", `${metrics.n_long} / ${metrics.n_short}`, null],
      ["平均持仓", `${metrics.avg_bars.toFixed(0)} 根`, null],
    ];
    this.options.metricsHost.replaceChildren(
      ...items.map(([label, value, tone]) => {
        const cell = document.createElement("div");
        if (tone !== null) {
          cell.className = tone;
        }
        const term = document.createElement("dt");
        term.textContent = label;
        const detail = document.createElement("dd");
        detail.textContent = value;
        cell.append(term, detail);
        return cell;
      }),
    );

    this.options.resultsTitle.textContent = `${run.strategy_name} · ${run.symbol} ${run.interval}`;
    this.options.resultsWindow.textContent = `${run.window.stats_start} → ${run.window.stats_end} · ${run.window.bars} 根 · 图表 ${run.trades.length} 笔`;
    this.options.note.textContent = [
      `台账：${run.ledger.family} · spec ${run.ledger.spec_hash.slice(0, 8)} · 已用 ${run.ledger.attempts}/${run.ledger.budget}`,
      run.ledger.recorded ? `已记录 trial ${run.ledger.trial_id ?? ""}` : "本次未写台账",
      ...run.warnings,
    ].join(" ｜ ");
    this.options.results.hidden = false;
    this.drawEquity(run);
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
    const line = document.createElementNS(SVG_NS, "polyline");
    line.setAttribute("points", coords.join(" "));
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", run.metrics.total_net >= 0 ? "#26a69a" : "#ef5350");
    line.setAttribute("stroke-width", "1.6");
    svg.append(line);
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

  /** 侧栏展开时刷新台账提示（由 main 的图标栏调用）。 */
  refresh(): void {
    this.updateLedger();
  }

  private clearRun(): void {
    this.seq += 1;
    this.options.results.hidden = true;
    this.options.metricsHost.replaceChildren();
    this.options.equityHost.replaceChildren();
    this.options.note.textContent = "";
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

function percent(value: number): string {
  return `${(value * 100).toFixed(2)}%`;
}

function sign(value: number): "positive" | "negative" | null {
  if (value > 0) return "positive";
  if (value < 0) return "negative";
  return null;
}
