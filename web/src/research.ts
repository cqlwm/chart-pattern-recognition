import "./research.css";

import { twoSidedZ } from "./normal";

import {
  fetchHypotheses,
  fetchOverview,
  fetchSampleChart,
  fetchSamples,
  fetchTrials,
  type EvidenceRow,
  type Overview,
  type SampleDetail,
  type SampleRow,
  type Tier,
  type TrialsResponse,
} from "./researchApi";
import { SampleChart, outcomeColor } from "./sampleChart";

const TIER_LABEL: Record<Tier, string> = {
  REGISTERED: "已注册",
  A: "A",
  B: "B",
  C: "C",
  REJECTED: "已拒绝",
  INSUFFICIENT: "样本不足",
};

const TIER_ORDER: Record<Tier, number> = {
  A: 0,
  B: 1,
  C: 2,
  INSUFFICIENT: 3,
  REGISTERED: 4,
  REJECTED: 5,
};

type FilterId = "all" | "live" | "pending" | "rejected" | "c" | "generated";

const FILTERS: { id: FilterId; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "live", label: "可 live (A/B)" },
  { id: "pending", label: "未结论" },
  { id: "c", label: "仅描述 (C)" },
  { id: "rejected", label: "已拒绝" },
  { id: "generated", label: "生成候选" },
];

const statusEl = requireElement<HTMLDivElement>("#status");
const overviewEl = requireElement<HTMLDivElement>("#overview");
const filtersEl = requireElement<HTMLDivElement>("#tier-filters");
const searchEl = requireElement<HTMLInputElement>("#search");
const tableEl = requireElement<HTMLDivElement>("#hypotheses");
const detailEl = requireElement<HTMLElement>("#detail");
const detailTitleEl = requireElement<HTMLHeadingElement>("#detail-title");
const detailBodyEl = requireElement<HTMLDivElement>("#detail-body");
const detailCloseEl = requireElement<HTMLButtonElement>("#detail-close");
const trialsEl = requireElement<HTMLDivElement>("#trials");
const budgetEl = requireElement<HTMLDivElement>("#trial-budget");
const samplesEl = requireElement<HTMLElement>("#samples");
const samplesTitleEl = requireElement<HTMLHeadingElement>("#samples-title");
const sampleViewsEl = requireElement<HTMLDivElement>("#sample-views");
const sampleListEl = requireElement<HTMLDivElement>("#sample-list");
const samplesCloseEl = requireElement<HTMLButtonElement>("#samples-close");
const hideFutureEl = requireElement<HTMLInputElement>("#hide-future");
const sampleFactsEl = requireElement<HTMLDivElement>("#sample-facts");
const sampleChartHost = requireElement<HTMLDivElement>("#sample-chart");

const SAMPLE_PAGE_SIZE = 120;

const SAMPLE_VIEWS: { id: string; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "losers", label: "亏损" },
  { id: "direction_right_loss", label: "方向对但亏" },
  { id: "near_target", label: "差一点止盈" },
  { id: "lucky", label: "运气盈利" },
];

interface SamplesState {
  hypothesisId: string;
  rows: SampleRow[];
  views: Record<string, number>;
  view: string;
  page: number;
  selectedId: string | null;
  hideFuture: boolean;
  detail: SampleDetail | null;
  chart: SampleChart | null;
  seq: number;
}

let samples: SamplesState | null = null;

let rows: EvidenceRow[] = [];
let selectedId: string | null = null;
let activeFilter: FilterId = "all";
let query = "";
let domain: [number, number] = [-1, 1];

async function boot(): Promise<void> {
  statusEl.textContent = "加载中…";
  try {
    const [overview, hypotheses, trials] = await Promise.all([
      fetchOverview(),
      fetchHypotheses(),
      fetchTrials(),
    ]);
    rows = hypotheses.records;
    domain = computeDomain(rows);
    renderOverview(overview);
    renderFilters();
    renderTable();
    renderTrials(trials);
    updateStatus(hypotheses.data_end, hypotheses.as_of, overview.attempts);
  } catch (error) {
    statusEl.textContent =
      error instanceof Error ? error.message : "加载失败，请检查后端";
    statusEl.classList.add("error");
  }
}

function computeDomain(items: EvidenceRow[]): [number, number] {
  if (items.length === 0) {
    return [-1, 1];
  }
  const lows = items.map((row) => Math.min(row.ci_low, row.mean, 0));
  const highs = items.map((row) => Math.max(row.ci_high, row.mean, 0));
  const low = Math.min(...lows);
  const high = Math.max(...highs);
  const pad = Math.max((high - low) * 0.08, 0.05);
  return [low - pad, high + pad];
}

function renderOverview(overview: Overview): void {
  overviewEl.replaceChildren(
    card("数据截止", formatDate(overview.data_end), ageLabel(overview.data_end)),
    card(
      "累计尝试",
      `${overview.attempts}`,
      `每族预算 ${overview.budget} · FDR 的 M 按此计`,
    ),
    card(
      "可 live",
      `${overview.live_eligible}`,
      overview.live_eligible > 0 ? "存在 A/B 证据" : "没有任何假设通过闸门",
      overview.live_eligible > 0 ? "positive" : undefined,
    ),
    card(
      "结论分布",
      `${overview.counts["REJECTED"] ?? 0} 拒绝 / ${
        overview.counts["INSUFFICIENT"] ?? 0
      } 不足`,
      `C ${overview.counts["C"] ?? 0} · A ${overview.counts["A"] ?? 0} · B ${
        overview.counts["B"] ?? 0
      }`,
    ),
  );
}

function card(
  label: string,
  value: string,
  hint: string,
  tone?: "positive" | "warning",
): HTMLElement {
  const node = el("div", "overview-card");
  if (tone) {
    node.classList.add(`tone-${tone}`);
  }
  node.append(
    el("span", "overview-label", label),
    el("strong", "overview-value", value),
    el("span", "overview-hint", hint),
  );
  return node;
}

function renderFilters(): void {
  filtersEl.replaceChildren(
    ...FILTERS.map((filter) => {
      const button = el("button", "chip", filter.label);
      button.type = "button";
      button.classList.toggle("active", filter.id === activeFilter);
      button.addEventListener("click", () => {
        activeFilter = filter.id;
        renderFilters();
        renderTable();
      });
      return button;
    }),
  );
}

function matchesFilter(row: EvidenceRow): boolean {
  switch (activeFilter) {
    case "all":
      return true;
    case "live":
      return row.live_eligible;
    case "pending":
      return (
        row.tier === "INSUFFICIENT" ||
        row.tier === "REGISTERED" ||
        row.tier === "C"
      );
    case "c":
      return row.tier === "C";
    case "rejected":
      return row.tier === "REJECTED";
    case "generated":
      return row.family.startsWith("generated");
  }
}

function visibleRows(): EvidenceRow[] {
  const needle = query.trim().toLowerCase();
  return rows
    .filter(matchesFilter)
    .filter((row) => {
      if (needle === "") {
        return true;
      }
      return (
        row.hypothesis_id.toLowerCase().includes(needle) ||
        row.family.toLowerCase().includes(needle)
      );
    })
    .sort(
      (left, right) =>
        TIER_ORDER[left.tier] - TIER_ORDER[right.tier] ||
        left.hypothesis_id.localeCompare(right.hypothesis_id),
    );
}

function renderTable(): void {
  const items = visibleRows();
  if (rows.length === 0) {
    tableEl.replaceChildren(emptyState());
    return;
  }
  if (items.length === 0) {
    tableEl.replaceChildren(el("p", "empty", "当前筛选没有匹配的假设。"));
    return;
  }

  const table = el("table", "grid");
  const head = el("thead");
  const headRow = el("tr");
  for (const label of [
    "假设",
    "状态",
    "n / baseline",
    "平均净 R · 95% CI",
    "lift",
    "train → holdout",
    "品种",
    "尝试",
  ]) {
    headRow.append(el("th", undefined, label));
  }
  head.append(headRow);

  const body = el("tbody");
  for (const row of items) {
    const tr = el("tr", "row");
    tr.classList.toggle("selected", row.hypothesis_id === selectedId);
    tr.tabIndex = 0;
    tr.addEventListener("click", () => select(row.hypothesis_id));
    tr.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        select(row.hypothesis_id);
      }
    });

    const name = el("td", "name-cell");
    const title = el("strong", undefined, row.hypothesis_id);
    if (row.reason.startsWith("discovery-only")) {
      const tag = el("span", "discovery", "discovery");
      title.append(tag);
    }
    name.append(
      title,
      el(
        "span",
        "sub",
        row.family === row.version
          ? row.family
          : `${row.family} · ${row.version}`,
      ),
    );

    const tierCell = el("td");
    tierCell.append(tierBadge(row.tier, row.live_eligible));

    const countCell = el("td", "num");
    countCell.append(
      el("span", undefined, `${row.n}`),
      el(
        "span",
        "sub",
        row.baseline_n === null ? "无基线" : `base ${row.baseline_n}`,
      ),
    );

    const meanCell = el("td", "num");
    const meanLine = el("div", "mean-line");
    meanLine.append(
      el("span", signClass(row.mean), signedR(row.mean)),
      ciBar(row.ci_low, row.ci_high, row.mean, 96),
    );
    meanCell.append(meanLine);

    const liftCell = el("td", "num", formatR(row.lift));

    const splitCell = el("td", "num");
    splitCell.append(splitBar(row.train_mean, row.holdout_mean));

    const breadthCell = el(
      "td",
      "num",
      row.positive_symbols === null || row.total_symbols === null
        ? "—"
        : `${row.positive_symbols}/${row.total_symbols}`,
    );

    const attemptsCell = el("td", "num", `${row.family_attempts}`);

    tr.append(
      name,
      tierCell,
      countCell,
      meanCell,
      liftCell,
      splitCell,
      breadthCell,
      attemptsCell,
    );
    body.append(tr);
  }
  table.append(head, body);
  tableEl.replaceChildren(table);
}

function select(hypothesisId: string): void {
  selectedId = hypothesisId;
  renderTable();
  renderDetail();
}

function renderDetail(): void {
  const row = rows.find((item) => item.hypothesis_id === selectedId);
  if (row === undefined) {
    detailEl.hidden = true;
    document.body.classList.remove("has-detail");
    return;
  }
  detailEl.hidden = false;
  document.body.classList.add("has-detail");
  detailTitleEl.textContent = row.hypothesis_id;
  detailTitleEl.append(tierBadge(row.tier, row.live_eligible));

  const docTitle = el("p", "doc-title", row.doc.title);
  const docSummary = el("p", "doc-summary", row.doc.summary);
  const entryBlock = docList("入场", row.doc.entry, "ol");
  const exitBlock = docList("出场", row.doc.exit, "ol");
  const invalidationBlock = docList("失效", row.doc.invalidation, "ul");
  const paramsBlock = docParams(row.doc.params);
  const source = el("p", "doc-source", `规则来源：${row.doc.source}`);

  const reason = el("p", "reason", `判定：${row.reason}`);
  const metrics = el("dl", "metrics");
  const entries: [string, string][] = [
    ["样本", `${row.n}`],
    ["基线", row.baseline_n === null ? "不可识别" : `${row.baseline_n}`],
    ["均值 / 中位数", `${signedR(row.mean)} / ${signedR(row.median)}`],
    ["95% CI", `[${signedR(row.ci_low)}, ${signedR(row.ci_high)}]`],
    ["lift", formatR(row.lift)],
    ["p / p_adj", `${formatP(row.p_value)} / ${formatP(row.p_adjusted)}`],
    ["胜率", `${(row.win_rate * 100).toFixed(1)}%`],
    ["方向命中", formatPercent(row.direction_hit)],
    [
      "train / holdout",
      `${formatR(row.train_mean)} / ${formatR(row.holdout_mean)}`,
    ],
    [
      "品种广度",
      row.positive_symbols === null || row.total_symbols === null
        ? "—"
        : `${row.positive_symbols}/${row.total_symbols}`,
    ],
    ["周期一致", formatBool(row.timeframe_consistent)],
    ["family 尝试", `${row.family_attempts} 次`],
    ["holdout", row.holdout_consumed ? "已消费" : "未消费"],
  ];
  for (const [label, value] of entries) {
    metrics.append(el("dt", undefined, label), el("dd", undefined, value));
  }

  const large = el("div", "detail-ci");
  const pad = Math.max((row.ci_high - row.ci_low) * 0.15, 0.02);
  large.append(
    ciBar(row.ci_low, row.ci_high, row.mean, 300, [
      Math.min(row.ci_low, 0) - pad,
      Math.max(row.ci_high, 0) + pad,
    ]),
  );

  const symbolBlock = renderSymbols(row.extras["by_symbol"]);
  const meta = el("div", "meta");
  meta.append(
    el("span", undefined, `spec ${row.spec_hash}`),
    el("span", undefined, `${row.data_start.slice(0, 10)} → ${row.data_end.slice(0, 10)}`),
  );

  const openSamplesButton = el("button", "primary", "查看逐笔样本");
  openSamplesButton.type = "button";
  openSamplesButton.addEventListener("click", () => {
    void openSamples(row.hypothesis_id);
  });

  detailBodyEl.replaceChildren(
    openSamplesButton,
    docTitle,
    docSummary,
    entryBlock,
    exitBlock,
    invalidationBlock,
    ...(paramsBlock === null ? [] : [paramsBlock]),
    source,
    reason,
    large,
    metrics,
    ...(symbolBlock === null ? [] : [symbolBlock]),
    meta,
  );
}

async function openSamples(hypothesisId: string): Promise<void> {
  // 样本视图要占满整行：先收起详情侧栏，否则 sticky 面板会压住图表。
  detailEl.hidden = true;
  document.body.classList.remove("has-detail");
  samplesEl.hidden = false;
  samplesTitleEl.textContent = `逐笔样本 · ${hypothesisId}`;
  sampleListEl.replaceChildren(el("p", "empty", "加载中…"));
  samplesEl.scrollIntoView({ behavior: "smooth", block: "start" });
  try {
    const response = await fetchSamples(hypothesisId);
    samples = {
      hypothesisId,
      rows: response.samples,
      views: response.views,
      view: "all",
      page: 1,
      selectedId: null,
      hideFuture: false,
      detail: null,
      chart: samples?.chart ?? null,
      seq: 0,
    };
    hideFutureEl.checked = false;
    renderSampleViews();
    renderSampleList();
    const first = visibleSamples()[0];
    if (first !== undefined) {
      await selectSample(first.sample_id, false);
    } else {
      sampleFactsEl.replaceChildren(el("p", "empty", "该假设还没有导出样本。"));
    }
  } catch (error) {
    samples = null;
    sampleListEl.replaceChildren(
      el("p", "empty", error instanceof Error ? error.message : "加载样本失败"),
    );
  }
}

function renderSampleViews(): void {
  if (samples === null) {
    return;
  }
  sampleViewsEl.replaceChildren(
    ...SAMPLE_VIEWS.map((view) => {
      const count = samples?.views[view.id] ?? 0;
      const button = el("button", "chip", `${view.label} ${count}`);
      button.type = "button";
      button.classList.toggle("active", samples?.view === view.id);
      button.addEventListener("click", () => {
        if (samples === null) {
          return;
        }
        samples.view = view.id;
        samples.page = 1;
        renderSampleViews();
        renderSampleList();
      });
      return button;
    }),
  );
}

function matchesSampleView(row: SampleRow, view: string): boolean {
  const r = row.r_net ?? 0;
  switch (view) {
    case "all":
      return true;
    case "losers":
      return r <= 0;
    case "direction_right_loss":
      return row.label_sign === row.direction && r <= 0;
    case "near_target":
      return (row.mfe_atr ?? 0) >= 1.8 && row.outcome === "timeout";
    case "lucky":
      return row.label_sign === -row.direction && r > 0;
    default:
      return true;
  }
}

function visibleSamples(): SampleRow[] {
  if (samples === null) {
    return [];
  }
  return samples.rows
    .filter((row) => matchesSampleView(row, samples?.view ?? "all"))
    .sort((left, right) => right.trigger_time - left.trigger_time);
}

function renderSampleList(): void {
  if (samples === null) {
    return;
  }
  const state = samples;
  const items = visibleSamples();
  if (items.length === 0) {
    sampleListEl.replaceChildren(el("p", "empty", "当前筛选没有样本。"));
    return;
  }
  const shown = items.slice(0, state.page * SAMPLE_PAGE_SIZE);
  const nodes: HTMLElement[] = shown.map((row) => {
    const button = el("button", "sample-row");
    button.type = "button";
    button.classList.toggle("selected", row.sample_id === state.selectedId);
    button.append(
      el("span", "sample-time", formatSampleTime(row.trigger_time)),
      el(
        "span",
        "sample-symbol",
        `${row.symbol} · ${row.direction > 0 ? "多" : "空"}`,
      ),
      el(
        "span",
        "sample-meta",
        `${row.regime === "" ? "—" : row.regime}${
          row.state === null ? "" : ` · ${row.state}`
        }`,
      ),
      el("span", `sample-r ${signClass(row.r_net ?? 0)}`, signedR(row.r_net)),
      el(
        "span",
        "sample-outcome",
        outcomeLabel(row.outcome),
      ),
    );
    button.style.borderLeft = `3px solid ${outcomeColor(row.outcome)}`;
    button.addEventListener("click", () => {
      void selectSample(row.sample_id, true);
    });
    return button;
  });
  if (items.length > shown.length) {
    const more = el(
      "button",
      "more",
      `加载更多（已显示 ${shown.length} / ${items.length}）`,
    );
    more.type = "button";
    more.addEventListener("click", () => {
      if (samples !== null) {
        samples.page += 1;
        renderSampleList();
      }
    });
    nodes.push(more);
  }
  sampleListEl.replaceChildren(...nodes);
}

async function selectSample(sampleId: string, scroll: boolean): Promise<void> {
  if (samples === null) {
    return;
  }
  samples.selectedId = sampleId;
  renderSampleList();
  if (scroll) {
    const selected = sampleListEl.querySelector(".sample-row.selected");
    selected?.scrollIntoView({ block: "nearest" });
  }
  const seq = ++samples.seq;
  sampleFactsEl.replaceChildren(el("p", "empty", "加载图表…"));
  const row = samples.rows.find((item) => item.sample_id === sampleId);
  const after = Math.min(300, Math.max(60, (row?.bars_held ?? 0) + 10));
  try {
    const detail = await fetchSampleChart(sampleId, 150, after);
    if (samples === null || seq !== samples.seq) {
      return;
    }
    samples.detail = detail;
    if (samples.chart === null) {
      samples.chart = new SampleChart(sampleChartHost);
    }
    samples.chart.render(detail.sample, detail.chart, samples.hideFuture);
    renderSampleFacts(detail.sample);
  } catch (error) {
    sampleFactsEl.replaceChildren(
      el("p", "empty", error instanceof Error ? error.message : "图表加载失败"),
    );
  }
}

function renderSampleFacts(row: SampleRow): void {
  const facts: [string, string][] = [
    ["结局", outcomeLabel(row.outcome)],
    ["净 R", signedR(row.r_net)],
    ["方向", row.direction > 0 ? "做多" : "做空"],
    ["入场", row.entry.toFixed(4)],
    ["止损", row.stop === null ? "—" : row.stop.toFixed(4)],
    ["目标", row.target === null ? "—" : row.target.toFixed(4)],
    ["MFE / MAE", `${formatR(row.mfe_atr)} / ${formatR(row.mae_atr)} ATR`],
    ["结构标签", row.label_atr === null ? "—" : `${signedR(row.label_atr)} ATR`],
    ["regime", row.regime === "" ? "—" : row.regime],
    ["结构 / 区间", [row.state, row.range_shape, row.range_location].filter(Boolean).join(" · ") || "—"],
    ["持有", row.bars_held === null ? "—" : `${row.bars_held} 根`],
    ["触发", formatSampleTime(row.trigger_time)],
    ["出场", row.exit_time === null ? "—" : formatSampleTime(row.exit_time)],
  ];
  sampleFactsEl.replaceChildren(
    ...facts.map(([label, value]) => {
      const node = el("div", "fact");
      node.append(el("span", undefined, label), el("strong", undefined, value));
      return node;
    }),
  );
}

function outcomeLabel(outcome: string): string {
  switch (outcome) {
    case "target":
      return "止盈";
    case "stop":
      return "止损";
    case "timeout":
      return "时间出场";
    case "open":
      return "未平仓";
    default:
      return outcome;
  }
}

function formatSampleTime(seconds: number): string {
  const iso = new Date(seconds * 1000).toISOString();
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)}`;
}

function docList(
  title: string,
  items: string[],
  tag: "ol" | "ul",
): HTMLElement {
  const block = el("section", "doc-block");
  block.append(el("h3", undefined, title));
  const list = el(tag);
  for (const item of items) {
    list.append(el("li", undefined, item));
  }
  block.append(list);
  return block;
}

function docParams(params: Record<string, number | string>): HTMLElement | null {
  const keys = Object.keys(params);
  if (keys.length === 0) {
    return null;
  }
  const block = el("section", "doc-block");
  block.append(el("h3", undefined, "参数"));
  const grid = el("dl", "metrics");
  for (const key of keys.sort()) {
    const value = params[key];
    if (value === undefined) {
      continue;
    }
    grid.append(
      el("dt", undefined, key),
      el("dd", undefined, formatParam(value)),
    );
  }
  block.append(grid);
  return block;
}

function formatParam(value: number | string): string {
  if (typeof value === "string") {
    return value;
  }
  if (Number.isInteger(value)) {
    return `${value}`;
  }
  return `${Number(value.toFixed(4))}`;
}

function renderSymbols(value: unknown): HTMLElement | null {
  if (!Array.isArray(value) || value.length === 0) {
    return null;
  }
  const block = el("div", "symbols");
  block.append(el("h3", undefined, "分品种"));
  for (const item of value) {
    if (typeof item !== "object" || item === null) {
      continue;
    }
    const record = item as Record<string, unknown>;
    const symbol = typeof record["symbol"] === "string" ? record["symbol"] : "—";
    const n = typeof record["n"] === "number" ? record["n"] : 0;
    const mean = typeof record["mean"] === "number" ? record["mean"] : 0;
    const line = el("div", "symbol-row");
    line.append(
      el("span", undefined, symbol),
      el("span", "sub", `n=${n}`),
      el("span", signClass(mean), signedR(mean)),
    );
    block.append(line);
  }
  return block;
}

function renderTrials(trials: TrialsResponse): void {
  const z = twoSidedZ(0.05 / trials.m_global);
  budgetEl.replaceChildren(
    el("span", undefined, `M = ${trials.m_global}`),
    el("span", "sub", `预算 ${trials.budget}/族`),
    el(
      "span",
      "sub",
      `按当前 M，p<0.05 需要 |z| ≥ ${z.toFixed(2)}`,
    ),
  );

  if (trials.records.length === 0) {
    trialsEl.replaceChildren(
      el("p", "empty", "台账为空：先运行证据报告，或等待生成器批次。"),
    );
    return;
  }

  const table = el("table", "grid trials");
  const head = el("thead");
  const headRow = el("tr");
  for (const label of ["记录时间", "假设", "family", "状态", "n", "平均 R", "备注"]) {
    headRow.append(el("th", undefined, label));
  }
  head.append(headRow);
  const body = el("tbody");
  for (const trial of trials.records) {
    const tr = el("tr", "row");
    tr.append(
      el("td", "mono", trial.recorded_at.slice(0, 16).replace("T", " ")),
      el("td", undefined, trial.hypothesis_id),
      el("td", "sub", trial.family),
      tierCell(trial.tier),
      el("td", "num", `${trial.n}`),
      el("td", `num ${signClass(trial.mean)}`, signedR(trial.mean)),
      el("td", "sub", trial.note ?? "—"),
    );
    body.append(tr);
  }
  table.append(head, body);
  trialsEl.replaceChildren(table);
}

function tierCell(tier: Tier): HTMLElement {
  const cell = el("td");
  cell.append(tierBadge(tier, tier === "A" || tier === "B"));
  return cell;
}

function tierBadge(tier: Tier, live: boolean): HTMLElement {
  const badge = el("span", `tier tier-${tier}`, TIER_LABEL[tier]);
  if (live) {
    badge.classList.add("live");
  }
  return badge;
}

function ciBar(
  low: number,
  high: number,
  mean: number,
  width: number,
  span: [number, number] = domain,
): SVGSVGElement {
  const height = 18;
  const pad = 2;
  const [min, max] = span;
  const scale = (value: number): number =>
    pad + ((value - min) / (max - min)) * (width - pad * 2);
  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    width: `${width}`,
    height: `${height}`,
    class: "ci",
  });
  svg.append(
    svgEl("line", {
      x1: `${scale(0)}`,
      x2: `${scale(0)}`,
      y1: "1",
      y2: `${height - 1}`,
      class: "ci-zero",
    }),
    svgEl("line", {
      x1: `${scale(low)}`,
      x2: `${scale(high)}`,
      y1: `${height / 2}`,
      y2: `${height / 2}`,
      class: "ci-range",
    }),
    svgEl("circle", {
      cx: `${scale(mean)}`,
      cy: `${height / 2}`,
      r: "3",
      class: mean >= 0 ? "ci-dot positive" : "ci-dot negative",
    }),
  );
  return svg;
}

function splitBar(
  train: number | null,
  holdout: number | null,
): DocumentFragment {
  const fragment = document.createDocumentFragment();
  if (train === null || holdout === null) {
    fragment.append(el("span", "sub", "—"));
    return fragment;
  }
  fragment.append(
    el("span", signClass(train), formatR(train)),
    el("span", "arrow", "→"),
    el("span", signClass(holdout), formatR(holdout)),
  );
  return fragment;
}

function updateStatus(dataEnd: string, asOf: string, attempts: number): void {
  statusEl.classList.remove("error");
  if (dataEnd === "") {
    statusEl.textContent = "尚无证据文件";
    return;
  }
  statusEl.replaceChildren(
    el("span", undefined, `数据截止 ${dataEnd.slice(0, 10)}`),
    el("span", "sub", ageLabel(dataEnd)),
    el("span", "sub", `生成 ${asOf.slice(0, 16).replace("T", " ")}`),
    el("span", "sub", `M=${attempts}`),
  );
}

function ageLabel(iso: string): string {
  const timestamp = Date.parse(iso);
  if (Number.isNaN(timestamp)) {
    return "";
  }
  const days = Math.floor((Date.now() - timestamp) / 86_400_000);
  if (days <= 0) {
    return "今天";
  }
  return days === 1 ? "1 天前" : `${days} 天前`;
}

function emptyState(): HTMLElement {
  const box = el("div", "empty-state");
  box.append(
    el("p", undefined, "还没有统一证据文件。"),
    el("p", "sub", "生成方式："),
    el(
      "code",
      undefined,
      "uv run python -m chart_pattern_recognition.evaluation.setup_report",
    ),
    el(
      "code",
      undefined,
      "uv run python -m chart_pattern_recognition.evaluation.zone_entry_report",
    ),
  );
  return box;
}

function signedR(value: number | null): string {
  if (value === null) {
    return "—";
  }
  const sign = value >= 0 ? "+" : "";
  return `${sign}${value.toFixed(2)}`;
}

function formatR(value: number | null): string {
  return value === null ? "—" : `${value >= 0 ? "+" : ""}${value.toFixed(2)}`;
}

function formatP(value: number | null): string {
  return value === null ? "—" : value.toFixed(3);
}

function formatPercent(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(1)}%`;
}

function formatBool(value: boolean | null): string {
  if (value === null) {
    return "—";
  }
  return value ? "一致" : "不一致";
}

function formatDate(iso: string): string {
  return iso === "" ? "—" : iso.slice(0, 10);
}

function signClass(value: number): string {
  return value > 0 ? "positive" : value < 0 ? "negative" : "neutral";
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

function svgEl<K extends keyof SVGElementTagNameMap>(
  tag: K,
  attrs: Record<string, string>,
): SVGElementTagNameMap[K] {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) {
    node.setAttribute(key, value);
  }
  return node;
}

function requireElement<T extends HTMLElement>(selector: string): T {
  const node = document.querySelector(selector);
  if (node === null) {
    throw new Error(`缺少元素 ${selector}`);
  }
  return node as T;
}

searchEl.addEventListener("input", () => {
  query = searchEl.value;
  renderTable();
});

samplesCloseEl.addEventListener("click", () => {
  samplesEl.hidden = true;
  samples = null;
});

hideFutureEl.addEventListener("change", () => {
  if (samples === null || samples.detail === null || samples.chart === null) {
    return;
  }
  samples.hideFuture = hideFutureEl.checked;
  samples.chart.render(
    samples.detail.sample,
    samples.detail.chart,
    samples.hideFuture,
  );
});

document.addEventListener("keydown", (event) => {
  if (samples === null || samplesEl.hidden) {
    return;
  }
  const tag = (event.target as HTMLElement | null)?.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA") {
    return;
  }
  if (!["ArrowDown", "ArrowUp", "j", "k"].includes(event.key)) {
    return;
  }
  event.preventDefault();
  const items = visibleSamples();
  const index = items.findIndex((item) => item.sample_id === samples?.selectedId);
  const next =
    event.key === "ArrowDown" || event.key === "j" ? index + 1 : index - 1;
  const target = items[Math.max(0, Math.min(items.length - 1, next))];
  if (target !== undefined) {
    void selectSample(target.sample_id, true);
  }
});

detailCloseEl.addEventListener("click", () => {
  selectedId = null;
  detailEl.hidden = true;
  document.body.classList.remove("has-detail");
  renderTable();
});

void boot();
