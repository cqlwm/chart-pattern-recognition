/** 行情概览面板：symbol 级、固定五周期、只渲染事实。 */

import { instrumentKey, type Instrument } from "./instrument";
import {
  buildKeyLevelTable,
  buildOverviewRows,
  toggleKeyLevelSort,
  type KeyLevelSortKey,
  type KeyLevelSortState,
  type KeyLevelTableView,
  type OverviewItem,
  type OverviewRowView,
  type OverviewSection,
} from "./overviewModel";
import type { MarketOverviewResponse } from "./types";

export interface MarketOverviewPanelOptions {
  currentInstrument: () => Instrument | null;
  load: (
    instrument: Instrument,
    signal: AbortSignal,
  ) => Promise<MarketOverviewResponse>;
}

export class MarketOverviewPanel {
  private readonly options: MarketOverviewPanelOptions;
  private readonly statusEl: HTMLElement;
  private readonly keyLevelsEl: HTMLElement;
  private readonly rowsEl: HTMLElement;
  private readonly emptyEl: HTMLElement;
  private readonly refreshButton: HTMLButtonElement;
  private mounted = false;
  private open = false;
  private seq = 0;
  private controller: AbortController | null = null;
  private lastKey: string | null = null;
  private lastResponse: MarketOverviewResponse | null = null;
  private keyLevelSort: KeyLevelSortState | null = null;

  constructor(root: HTMLElement, options: MarketOverviewPanelOptions) {
    this.options = options;
    this.statusEl = requireElement<HTMLElement>(root, "#overview-status");
    this.keyLevelsEl = requireElement<HTMLElement>(root, "#overview-key-levels");
    this.rowsEl = requireElement<HTMLElement>(root, "#overview-rows");
    this.emptyEl = requireElement<HTMLElement>(root, "#overview-empty");
    this.refreshButton = requireElement<HTMLButtonElement>(
      root,
      "#overview-refresh",
    );
  }

  mount(): void {
    if (this.mounted) {
      return;
    }
    this.mounted = true;
    this.refreshButton.addEventListener("click", () => {
      void this.refresh();
    });
  }

  /** 打开面板：总是拉一次最新事实。 */
  start(): void {
    this.open = true;
    void this.refresh();
  }

  /** 关闭面板：中止在途请求，不保留轮询。 */
  stop(): void {
    this.open = false;
    this.controller?.abort();
    this.controller = null;
  }

  /** symbol/market 变化：仅在面板打开且标的真的变化时刷新。 */
  instrumentChanged(): void {
    if (!this.open) {
      return;
    }
    const instrument = this.options.currentInstrument();
    if (instrument === null) {
      this.lastKey = null;
      this.renderEmpty("未选择标的");
      return;
    }
    if (instrumentKey(instrument) === this.lastKey) {
      return;
    }
    void this.refresh();
  }

  private async refresh(): Promise<void> {
    const instrument = this.options.currentInstrument();
    if (instrument === null) {
      this.lastKey = null;
      this.renderEmpty("未选择标的");
      return;
    }

    this.lastKey = instrumentKey(instrument);
    this.controller?.abort();
    const controller = new AbortController();
    this.controller = controller;
    const seq = ++this.seq;
    this.lastResponse = null;
    this.rowsEl.replaceChildren();
    this.keyLevelsEl.replaceChildren();
    this.emptyEl.hidden = true;
    this.setStatus("加载中…", false);

    try {
      const response = await this.options.load(instrument, controller.signal);
      if (seq !== this.seq) {
        return;
      }
      if (
        response.symbol !== instrument.symbol ||
        response.market !== instrument.market
      ) {
        throw new Error(
          `概览身份不一致：请求 ${instrument.market}:${instrument.symbol}，` +
            `返回 ${response.market}:${response.symbol}`,
        );
      }
      this.render(response);
    } catch (error) {
      if (seq !== this.seq || isAbort(error)) {
        return;
      }
      this.renderError(errorMessage(error));
    } finally {
      if (seq === this.seq) {
        this.controller = null;
      }
    }
  }

  private render(response: MarketOverviewResponse): void {
    this.lastResponse = response;
    const rows = buildOverviewRows(response);
    const errorCount = rows.filter((row) => row.status === "error").length;
    this.renderKeyLevels();
    this.rowsEl.replaceChildren(
      ...rows.map((row) => this.renderRow(row)),
    );
    this.emptyEl.hidden = rows.length > 0;
    this.setStatus(
      `${response.symbol} · ${rows.length - errorCount}/${rows.length} 周期可用 · 生成 ${formatGeneratedAt(response.generated_at)}`,
      errorCount > 0,
    );
  }

  private renderKeyLevels(): void {
    if (this.lastResponse === null) {
      this.keyLevelsEl.replaceChildren();
      return;
    }
    this.keyLevelsEl.replaceChildren(
      renderKeyLevelTable(
        buildKeyLevelTable(this.lastResponse, this.keyLevelSort),
        this.keyLevelSort,
        (key) => this.handleKeyLevelSort(key),
      ),
    );
  }

  private handleKeyLevelSort(key: KeyLevelSortKey): void {
    this.keyLevelSort = toggleKeyLevelSort(this.keyLevelSort, key);
    this.renderKeyLevels();
  }

  private renderRow(row: OverviewRowView): HTMLElement {
    const article = document.createElement("article");
    article.className = `market-overview-row ${row.status}${row.stale ? " stale" : ""}`;

    const head = document.createElement("div");
    head.className = "market-overview-row-head";
    const interval = document.createElement("span");
    interval.className = "market-overview-interval";
    interval.textContent = row.interval;
    const price = document.createElement("span");
    price.className = "market-overview-price";
    price.textContent = row.lastPrice;
    const change = document.createElement("span");
    change.className = `market-overview-change ${row.changeTone}`;
    change.textContent = row.changeText;
    const asOf = document.createElement("span");
    asOf.className = "market-overview-asof";
    asOf.textContent = row.asOf;
    head.append(interval, price, change, asOf);
    article.append(head);

    if (row.status === "error") {
      const error = document.createElement("p");
      error.className = "market-overview-row-error";
      error.textContent = row.error ?? "不可用";
      article.append(error);
      return article;
    }

    for (const section of row.sections) {
      article.append(renderSection(section));
    }
    article.append(renderItems("形态", row.patterns));
    article.append(renderItems("关键位", row.levels));

    const quality = document.createElement("p");
    quality.className =
      row.quality.length > 0
        ? "market-overview-note warn"
        : "market-overview-note";
    quality.textContent =
      row.quality.length > 0 ? row.quality.join(" · ") : "数据就绪";
    article.append(quality);
    return article;
  }

  private renderError(message: string): void {
    this.lastResponse = null;
    this.rowsEl.replaceChildren();
    this.keyLevelsEl.replaceChildren();
    this.emptyEl.hidden = true;
    this.setStatus(message, true);
  }

  private renderEmpty(message: string): void {
    this.lastResponse = null;
    this.rowsEl.replaceChildren();
    this.keyLevelsEl.replaceChildren();
    this.emptyEl.hidden = false;
    this.emptyEl.textContent = message;
    this.setStatus("", false);
  }

  private setStatus(message: string, warn: boolean): void {
    this.statusEl.textContent = message;
    this.statusEl.classList.toggle("warn", warn);
  }
}

interface KeyLevelColumn {
  key: KeyLevelSortKey;
  label: string;
}

const KEY_LEVEL_COLUMNS: readonly KeyLevelColumn[] = [
  { key: "price", label: "价格" },
  { key: "interval", label: "周期" },
  { key: "kind", label: "类型" },
  { key: "source", label: "来源" },
  { key: "distance", label: "距现价" },
  { key: "formed", label: "形成时间" },
  { key: "break", label: "突破时间" },
];

function renderKeyLevelTable(
  view: KeyLevelTableView,
  sort: KeyLevelSortState | null,
  onSort: (key: KeyLevelSortKey) => void,
): HTMLElement {
  const wrapper = document.createElement("div");
  wrapper.className = "market-overview-block market-overview-keylevels";
  const head = document.createElement("div");
  head.className = "market-overview-keylevels-head";
  const title = document.createElement("div");
  title.className = "market-overview-section-title";
  title.textContent = "关键位";
  const reference = document.createElement("span");
  reference.className = "market-overview-keylevels-ref";
  reference.textContent = `参考价（5m） ${view.referencePrice}`;
  head.append(title, reference);
  wrapper.append(head);

  if (view.rows.length === 0) {
    const none = document.createElement("p");
    none.className = "market-overview-none";
    none.textContent = "无";
    wrapper.append(none);
    return wrapper;
  }

  const scroll = document.createElement("div");
  scroll.className = "market-overview-keylevels-scroll";
  const table = document.createElement("table");
  table.className = "market-overview-keylevels-table";
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const column of KEY_LEVEL_COLUMNS) {
    const th = document.createElement("th");
    const active = sort?.key === column.key;
    th.setAttribute(
      "aria-sort",
      active && sort !== null
        ? sort.direction === "asc"
          ? "ascending"
          : "descending"
        : "none",
    );
    const button = document.createElement("button");
    button.type = "button";
    button.className = `market-overview-keylevel-sort${active ? " active" : ""}`;
    button.dataset.sortKey = column.key;
    button.title = `按${column.label}排序`;
    const label = document.createElement("span");
    label.textContent = column.label;
    const icon = document.createElement("span");
    icon.className = "market-overview-keylevel-sort-icon";
    icon.textContent = active
      ? sort.direction === "asc"
        ? "↑"
        : "↓"
      : "↕";
    button.append(label, icon);
    button.addEventListener("click", () => onSort(column.key));
    th.append(button);
    headRow.append(th);
  }
  thead.append(headRow);

  const tbody = document.createElement("tbody");
  for (const row of view.rows) {
    const tr = document.createElement("tr");
    const cells: Array<[string, string]> = [
      [row.price, "market-overview-keylevel-price"],
      [row.interval, "market-overview-keylevel-interval"],
      [row.kind, `market-overview-keylevel-kind ${row.kindTone}`],
      [row.source, "market-overview-keylevel-source"],
      [row.distance, "market-overview-keylevel-distance"],
      [row.formedAt, "market-overview-keylevel-time"],
      [row.breakAt, "market-overview-keylevel-time"],
    ];
    for (const [text, className] of cells) {
      const td = document.createElement("td");
      td.className = className;
      td.textContent = text;
      tr.append(td);
    }
    tbody.append(tr);
  }
  table.append(thead, tbody);
  scroll.append(table);
  wrapper.append(scroll);
  return wrapper;
}

function renderSection(section: OverviewSection): HTMLElement {
  const wrapper = document.createElement("div");
  wrapper.className = "market-overview-section";
  const title = document.createElement("div");
  title.className = "market-overview-section-title";
  title.textContent = section.title;
  const facts = document.createElement("dl");
  facts.className = "market-overview-facts";
  for (const fact of section.facts) {
    const label = document.createElement("dt");
    label.textContent = fact.label;
    const value = document.createElement("dd");
    value.className = `market-overview-fact ${fact.tone}`;
    value.textContent = fact.value;
    facts.append(label, value);
  }
  wrapper.append(title, facts);
  return wrapper;
}

function renderItems(titleText: string, items: OverviewItem[]): HTMLElement {
  const wrapper = document.createElement("div");
  wrapper.className = "market-overview-block";
  const title = document.createElement("div");
  title.className = "market-overview-section-title";
  title.textContent = titleText;

  if (items.length === 0) {
    const none = document.createElement("p");
    none.className = "market-overview-none";
    none.textContent = "无";
    wrapper.append(title, none);
    return wrapper;
  }

  const list = document.createElement("ul");
  list.className = "market-overview-items";
  for (const item of items) {
    const li = document.createElement("li");
    const text = document.createElement("span");
    text.className = "market-overview-item-text";
    text.textContent = item.text;
    const meta = document.createElement("span");
    meta.className = "market-overview-item-meta";
    meta.textContent = item.meta;
    li.append(text, meta);
    list.append(li);
  }
  wrapper.append(title, list);
  return wrapper;
}

function requireElement<T extends HTMLElement>(
  root: ParentNode,
  selector: string,
): T {
  const element = root.querySelector<T>(selector);
  if (element === null) {
    throw new Error(`缺少元素 ${selector}`);
  }
  return element;
}

function formatGeneratedAt(seconds: number): string {
  const iso = new Date(seconds * 1000).toISOString();
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function isAbort(error: unknown): boolean {
  return (
    typeof error === "object" &&
    error !== null &&
    "name" in error &&
    (error as { name?: unknown }).name === "AbortError"
  );
}
