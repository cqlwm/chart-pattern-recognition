import "./research.css";

import type { BacktestResponse } from "./types";
import {
  type DeskResponse,
  type DeskStatus,
  type DeskStrategy,
  type Overview,
  type TrialRow,
  type TrialsResponse,
  fetchDesk,
  fetchOverview,
  fetchTrials,
  runDeskBacktest,
} from "./strategyDeskApi";

const STATUS_LABEL: Record<DeskStatus, string> = {
  draft: "待验证",
  pending: "观察中",
  failed: "已否决",
  passed: "已通过",
  retired: "已归档",
};

const STATUS_ORDER: DeskStatus[] = ["passed", "pending", "draft", "failed", "retired"];

const statusEl = requireElement<HTMLDivElement>("#status");
const overviewEl = requireElement<HTMLDivElement>("#overview");
const filtersEl = requireElement<HTMLDivElement>("#status-filters");
const searchEl = requireElement<HTMLInputElement>("#search");
const tableEl = requireElement<HTMLDivElement>("#strategies");
const detailEl = requireElement<HTMLElement>("#detail");
const detailTitleEl = requireElement<HTMLHeadingElement>("#detail-title");
const detailBodyEl = requireElement<HTMLDivElement>("#detail-body");
const detailCloseEl = requireElement<HTMLButtonElement>("#detail-close");
const trialsEl = requireElement<HTMLDivElement>("#trials");
const budgetEl = requireElement<HTMLDivElement>("#trial-budget");
const symbolEl = requireElement<HTMLSelectElement>("#desk-symbol");
const barsEl = requireElement<HTMLSelectElement>("#desk-bars");

let rows: DeskStrategy[] = [];
let activeStatus: DeskStatus | "all" = "all";
let activeId: string | null = null;
let runSeq = 0;

function requireElement<T extends Element>(selector: string): T {
  const element = document.querySelector<T>(selector);
  if (element === null) {
    throw new Error(`页面缺少元素：${selector}`);
  }
  return element;
}

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className !== undefined) {
    node.className = className;
  }
  if (text !== undefined) {
    node.textContent = text;
  }
  return node;
}

function pct(value: number | null, digits = 2): string {
  return value === null ? "—" : `${(value * 100).toFixed(digits)}%`;
}

function rMultiple(value: number | null): string {
  return value === null ? "—" : `${value.toFixed(3)}R`;
}

function shortTime(value: string | null): string {
  if (value === null) return "—";
  return value.slice(0, 10);
}

async function load(): Promise<void> {
  statusEl.textContent = "加载中…";
  try {
    const [overview, desk, trials] = await Promise.all([
      fetchOverview(),
      fetchDesk(),
      fetchTrials(),
    ]);
    rows = desk.strategies;
    renderOverview(overview, desk);
    renderFilters();
    renderTable();
    renderTrials(trials);
    statusEl.textContent = `as_of ${desk.as_of.replace("T", " ").slice(0, 19)}`;
  } catch (error) {
    statusEl.textContent = error instanceof Error ? error.message : "加载失败";
    tableEl.replaceChildren(el("p", "empty-state", "研究台数据加载失败"));
  }
}

function renderOverview(overview: Overview, desk: DeskResponse): void {
  const counts: Record<string, number> = {};
  for (const row of desk.strategies) {
    counts[row.status] = (counts[row.status] ?? 0) + 1;
  }
  const cards: Array<[string, string, string]> = [
    ["策略总数", String(desk.strategies.length), ""],
    ["已通过", String(counts.passed ?? 0), "tone-positive"],
    ["观察中 / 待验证", String((counts.pending ?? 0) + (counts.draft ?? 0)), "tone-warning"],
    ["已否决", String(counts.failed ?? 0), ""],
    ["全局 M", `${overview.attempts} / ${overview.budget}`, ""],
  ];
  overviewEl.replaceChildren(
    ...cards.map(([label, value, tone]) => {
      const card = el("div", `overview-card ${tone}`.trim());
      card.append(el("div", "overview-label", label), el("div", "overview-value", value));
      return card;
    }),
  );
}

function renderFilters(): void {
  const options: Array<[DeskStatus | "all", string]> = [
    ["all", "全部"],
    ...STATUS_ORDER.map((status): [DeskStatus, string] => [status, STATUS_LABEL[status]]),
  ];
  filtersEl.replaceChildren(
    ...options.map(([value, label]) => {
      const chip = el("button", value === activeStatus ? "chip active" : "chip", label);
      chip.type = "button";
      chip.addEventListener("click", () => {
        activeStatus = value;
        renderFilters();
        renderTable();
      });
      return chip;
    }),
  );
}

function visibleRows(): DeskStrategy[] {
  const keyword = searchEl.value.trim().toLowerCase();
  return rows.filter((row) => {
    if (activeStatus !== "all" && row.status !== activeStatus) {
      return false;
    }
    if (keyword === "") {
      return true;
    }
    return (
      row.id.toLowerCase().includes(keyword) ||
      row.name.toLowerCase().includes(keyword) ||
      row.hypothesis_id.toLowerCase().includes(keyword)
    );
  });
}

function renderTable(): void {
  const visible = visibleRows();
  if (visible.length === 0) {
    tableEl.replaceChildren(el("p", "empty-state", "没有匹配的策略"));
    return;
  }
  const table = el("table", "grid");
  const head = el("thead");
  const headRow = el("tr");
  for (const [label, align] of [
    ["策略", ""],
    ["状态", ""],
    ["Tier", ""],
    ["n", "num"],
    ["均值", "num"],
    ["胜率", "num"],
    ["尝试", "num"],
    ["数据窗口", ""],
  ] as Array<[string, string]>) {
    const th = el("th", align, label);
    headRow.append(th);
  }
  head.append(headRow);

  const body = el("tbody");
  for (const row of visible) {
    const tr = el("tr", row.id === activeId ? "row selected" : "row");
    tr.tabIndex = 0;
    const badge = el("span", `status-badge status-${row.status}`, STATUS_LABEL[row.status]);
    badge.title = row.status_reason;
    const cells: HTMLElement[] = [
      el("td", "", `${row.name}`),
      el("td"),
      el("td", "", row.tier ?? "—"),
      el("td", "num", row.n === null ? "—" : String(row.n)),
      el("td", "num", rMultiple(row.mean)),
      el("td", "num", pct(row.win_rate, 1)),
      el("td", "num", String(row.attempts)),
      el("td", "", `${shortTime(row.data_start)} → ${shortTime(row.data_end)}`),
    ];
    cells[1]?.append(badge);
    tr.append(...cells);
    tr.addEventListener("click", () => selectStrategy(row));
    tr.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        selectStrategy(row);
      }
    });
    body.append(tr);
  }
  table.append(head, body);
  tableEl.replaceChildren(table);
}

function selectStrategy(row: DeskStrategy): void {
  activeId = row.id;
  renderTable();
  detailEl.hidden = false;
  document.body.classList.add("has-detail");
  detailTitleEl.textContent = row.name;

  const facts = el("dl", "metrics");
  const add = (label: string, value: string): void => {
    facts.append(el("dt", undefined, label), el("dd", undefined, value));
  };
  add("假设 ID", row.hypothesis_id);
  add("版本", row.version);
  add("家族", row.family);
  add("状态", `${STATUS_LABEL[row.status]} · ${row.status_reason}`);
  add("Tier", row.tier === null ? "—" : `${row.tier} · ${row.tier_reason ?? ""}`);
  add("样本", row.n === null ? "—" : String(row.n));
  add("均值", rMultiple(row.mean));
  add("区间", row.data_start === null ? "—" : `${row.data_start} → ${row.data_end ?? ""}`);
  add("尝试", `${row.attempts} 次`);

  const params = el("p", "desk-params", `参数：${row.params.map((p) => p.label).join(" · ") || "无"}`);
  const note = el("p", "desk-note", row.description);

  const interval = el("select");
  for (const value of row.intervals) {
    const option = el("option", undefined, value);
    option.value = value;
    interval.append(option);
  }
  const control = el("div", "desk-run");
  const runButton = el("button", "chip active", "运行回测");
  runButton.type = "button";
  const result = el("div", "desk-result");
  runButton.addEventListener("click", () => {
    void run(row, interval.value, runButton, result);
  });
  control.append(interval, runButton);

  detailBodyEl.replaceChildren(note, facts, params, control, result);
}

async function run(
  row: DeskStrategy,
  interval: string,
  button: HTMLButtonElement,
  host: HTMLElement,
): Promise<void> {
  const seq = ++runSeq;
  button.disabled = true;
  host.textContent = "运行中…";
  try {
    const run = await runDeskBacktest({
      strategy_id: row.id,
      symbol: symbolEl.value,
      interval,
      bars: Number(barsEl.value),
      segment: "full",
    });
    if (seq !== runSeq) {
      return;
    }
    host.replaceChildren(renderRunSummary(run));
  } catch (error) {
    if (seq !== runSeq) {
      return;
    }
    host.textContent = error instanceof Error ? error.message : "回测失败";
    host.classList.add("warn");
  } finally {
    button.disabled = false;
  }
}

function renderRunSummary(run: BacktestResponse): HTMLElement {
  const metrics = run.metrics;
  const list = el("dl", "metrics");
  const add = (label: string, value: string): void => {
    list.append(el("dt", undefined, label), el("dd", undefined, value));
  };
  add("样本", String(metrics.n));
  add("均值", metrics.mean_r === null ? pct(metrics.mean_net) : rMultiple(metrics.mean_r));
  add("胜率", pct(metrics.win_rate, 1));
  add("总损益", pct(metrics.total_net));
  add("最大回撤", pct(metrics.max_drawdown));
  add(
    "盈利因子",
    metrics.profit_factor === null ? "—" : metrics.profit_factor.toFixed(2),
  );
  add("Tier", `${run.tier} · ${run.tier_reason}`);

  const wrapper = el("div");
  wrapper.append(
    el("p", "desk-result-head", `${run.strategy_name} · ${run.symbol} ${run.interval} · ${run.window.stats_start} → ${run.window.stats_end}`),
    list,
  );
  return wrapper;
}

function renderTrials(payload: TrialsResponse): void {
  budgetEl.textContent = `M=${payload.m_global} · 预算 ${payload.budget}`;
  if (payload.records.length === 0) {
    trialsEl.replaceChildren(el("p", "empty-state", "台账为空"));
    return;
  }
  const table = el("table", "grid");
  const head = el("thead");
  const headRow = el("tr");
  for (const label of ["时间", "假设", "Tier", "n", "均值", "备注"]) {
    headRow.append(el("th", undefined, label));
  }
  head.append(headRow);

  const body = el("tbody");
  const records = [...payload.records].reverse();
  for (const record of records) {
    body.append(trialRow(record));
  }
  table.append(head, body);
  trialsEl.replaceChildren(table);
}

function trialRow(record: TrialRow): HTMLTableRowElement {
  const tr = el("tr", "row");
  tr.append(
    el("td", "", record.recorded_at.replace("T", " ").slice(0, 16)),
    el("td", "", record.hypothesis_id),
    el("td", `tier-${record.tier}`, record.tier),
    el("td", "num", String(record.n)),
    el("td", "num", record.mean.toFixed(3)),
    el("td", "", record.note ?? ""),
  );
  return tr;
}

detailCloseEl.addEventListener("click", () => {
  detailEl.hidden = true;
  document.body.classList.remove("has-detail");
  activeId = null;
  renderTable();
});
searchEl.addEventListener("input", () => renderTable());

void load();
