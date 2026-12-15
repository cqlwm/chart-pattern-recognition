/** 自选列表：增删、当前项高亮与批量行情刷新。 */

import { fetchTickers, type TickerQuote } from "./api.ts";
import {
  displayAlias,
  instrumentKey,
  marketLabel,
  sameInstrument,
  type Instrument,
} from "./instrument.ts";
import {
  loadWatchlist,
  MAX_WATCHLIST,
  saveWatchlist,
} from "./prefs.ts";
import type { Market } from "./types";
import {
  groupWatchlist,
  quotesByKey,
  type WatchQuote,
} from "./watchlistQuotes.ts";

/** 自选列表行情缓存有效期。 */
export const WATCH_QUOTE_TTL_MS = 10_000;

export interface WatchlistElements {
  count: HTMLElement;
  head: HTMLElement;
  list: HTMLUListElement;
  empty: HTMLElement;
  add: HTMLButtonElement;
  refresh: HTMLButtonElement;
}

export interface WatchlistHooks {
  currentInstrument: () => Instrument | null;
  onSelect: (instrument: Instrument) => void;
  notify: (message: string) => void;
  fetchQuotes?: (
    market: Market,
    symbols: readonly string[],
  ) => Promise<TickerQuote[]>;
  now?: () => number;
}

export function formatQuotePrice(value: number): string {
  const digits = value >= 1000 ? 2 : value >= 1 ? 3 : value >= 0.01 ? 4 : 6;
  return value.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: digits,
  });
}

export function formatQuoteChange(change: number): string {
  return `${change >= 0 ? "+" : ""}${(change * 100).toFixed(2)}%`;
}

export function watchlistAddLabel(inList: boolean): string {
  return inList ? "已添加" : "+ 当前";
}

export class WatchlistController {
  private readonly items: Instrument[] = loadWatchlist();
  private readonly quoteCache = new Map<
    string,
    { quote: WatchQuote; at: number }
  >();
  private readonly quoteCells = new Map<
    string,
    { price: HTMLElement; change: HTMLElement }
  >();
  private quoteSeq = 0;

  private readonly elements: WatchlistElements;
  private readonly hooks: WatchlistHooks;

  constructor(elements: WatchlistElements, hooks: WatchlistHooks) {
    this.elements = elements;
    this.hooks = hooks;
  }

  /** 绑定「+ 当前」与刷新按钮。 */
  bindTriggers(): void {
    this.elements.add.addEventListener("click", () => this.addCurrent());
    this.elements.refresh.addEventListener("click", () => {
      void this.refresh(true);
    });
  }

  private now(): number {
    return (this.hooks.now ?? Date.now)();
  }

  private isWatched(instrument: Instrument): boolean {
    return this.items.some((item) => sameInstrument(item, instrument));
  }

  render(): void {
    const { list, count, head, empty, add } = this.elements;
    this.quoteCells.clear();
    list.replaceChildren();
    count.textContent =
      this.items.length === 0 ? "" : `${this.items.length} 个品种`;
    head.hidden = this.items.length === 0;
    empty.hidden = this.items.length !== 0;
    const current = this.hooks.currentInstrument();
    const inList = current !== null && this.isWatched(current);
    add.disabled = current === null || inList;
    add.textContent = watchlistAddLabel(inList);

    const fragment = document.createDocumentFragment();
    for (const item of this.items) {
      fragment.append(this.createRow(item));
    }
    list.append(fragment);
  }

  updateActive(): void {
    const current = this.hooks.currentInstrument();
    const key = current === null ? null : instrumentKey(current);
    for (const item of this.elements.list.querySelectorAll<HTMLElement>(
      ".watchlist-item",
    )) {
      item.classList.toggle(
        "active",
        key !== null && item.dataset["instrument"] === key,
      );
    }
    const inList = current !== null && this.isWatched(current);
    this.elements.add.disabled = current === null || inList;
    this.elements.add.textContent = watchlistAddLabel(inList);
  }

  addCurrent(): void {
    const current = this.hooks.currentInstrument();
    if (current === null) {
      this.hooks.notify("请先加载一个交易对");
      return;
    }
    if (this.isWatched(current)) {
      this.hooks.notify(`${displayAlias(current)} 已在自选列表`);
      return;
    }
    if (this.items.length >= MAX_WATCHLIST) {
      this.hooks.notify(`自选列表最多 ${MAX_WATCHLIST} 个品种`);
      return;
    }
    this.items.push(current);
    saveWatchlist(this.items);
    this.render();
    void this.refresh();
  }

  remove(instrument: Instrument): void {
    const index = this.items.findIndex((item) =>
      sameInstrument(item, instrument),
    );
    if (index < 0) {
      return;
    }
    this.items.splice(index, 1);
    saveWatchlist(this.items);
    this.render();
  }

  async refresh(force = false): Promise<void> {
    const { count, refresh } = this.elements;
    const seq = ++this.quoteSeq;
    const items = [...this.items];
    if (items.length === 0) {
      count.textContent = "";
      return;
    }
    refresh.disabled = true;
    count.textContent = "行情刷新中…";
    const fetchQuotes = this.hooks.fetchQuotes ?? fetchTickers;
    try {
      for (const group of groupWatchlist(items)) {
        if (seq !== this.quoteSeq) {
          return;
        }
        const pending = group.instruments.filter((instrument) => {
          if (force) {
            return true;
          }
          const cached = this.quoteCache.get(instrumentKey(instrument));
          return (
            cached === undefined ||
            this.now() - cached.at >= WATCH_QUOTE_TTL_MS
          );
        });
        const pendingKeys = new Set(
          pending.map((instrument) => instrumentKey(instrument)),
        );
        for (const instrument of group.instruments) {
          const key = instrumentKey(instrument);
          if (pendingKeys.has(key)) {
            continue;
          }
          const cached = this.quoteCache.get(key);
          if (cached !== undefined) {
            this.applyQuote(key, cached.quote);
          }
        }
        if (pending.length === 0) {
          continue;
        }
        try {
          const tickers = await fetchQuotes(
            group.market,
            pending.map((instrument) => instrument.symbol),
          );
          if (seq !== this.quoteSeq) {
            return;
          }
          const quotes = quotesByKey(pending, tickers);
          for (const instrument of pending) {
            const key = instrumentKey(instrument);
            const quote = quotes.get(key) ?? null;
            if (quote !== null) {
              this.quoteCache.set(key, { quote, at: this.now() });
            }
            if (this.isWatched(instrument)) {
              this.applyQuote(key, quote);
            }
          }
        } catch {
          if (seq !== this.quoteSeq) {
            return;
          }
          for (const instrument of pending) {
            if (this.isWatched(instrument)) {
              this.applyQuote(instrumentKey(instrument), null);
            }
          }
        }
      }
    } finally {
      if (seq === this.quoteSeq) {
        refresh.disabled = false;
        count.textContent =
          this.items.length === 0 ? "" : `${this.items.length} 个品种`;
      }
    }
  }

  private createRow(instrument: Instrument): HTMLLIElement {
    const key = instrumentKey(instrument);
    const alias = displayAlias(instrument);
    const current = this.hooks.currentInstrument();
    const item = document.createElement("li");
    item.className = "watchlist-item";
    item.dataset["instrument"] = key;
    if (current !== null && sameInstrument(instrument, current)) {
      item.classList.add("active");
    }

    const row = document.createElement("button");
    row.type = "button";
    row.className = "watchlist-row";
    row.title = `切换到 ${alias}（${marketLabel(instrument.market)}）`;
    row.addEventListener("click", () => {
      const active = this.hooks.currentInstrument();
      if (active !== null && sameInstrument(instrument, active)) {
        return;
      }
      this.hooks.onSelect(instrument);
    });

    const name = document.createElement("span");
    name.className = "watchlist-name";
    const symbol = document.createElement("span");
    symbol.className = "watchlist-symbol";
    symbol.textContent = alias;
    const tag = document.createElement("span");
    tag.className = `watchlist-market ${instrument.market}`;
    tag.textContent = instrument.market === "spot" ? "现货" : "永续";
    name.append(symbol, tag);

    const price = document.createElement("span");
    price.className = "watchlist-price";
    price.textContent = "—";

    const change = document.createElement("span");
    change.className = "watchlist-change";
    change.textContent = "—";

    this.quoteCells.set(key, { price, change });
    row.append(name, price, change);

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "watchlist-remove";
    remove.title = `从自选移除 ${alias}`;
    remove.setAttribute("aria-label", `从自选移除 ${alias}`);
    remove.textContent = "×";
    remove.addEventListener("click", () => {
      this.remove(instrument);
    });

    item.append(row, remove);

    const cached = this.quoteCache.get(key);
    if (cached !== undefined) {
      this.applyQuote(key, cached.quote);
    }
    return item;
  }

  private applyQuote(key: string, quote: WatchQuote | null): void {
    const cells = this.quoteCells.get(key);
    if (cells === undefined) {
      return;
    }
    if (quote === null) {
      cells.price.textContent = "—";
      cells.price.classList.remove("positive", "negative");
      cells.change.textContent = "—";
      cells.change.classList.remove("positive", "negative");
      return;
    }
    cells.price.textContent = formatQuotePrice(quote.price);
    cells.change.textContent = formatQuoteChange(quote.change);
    cells.change.classList.toggle("positive", quote.change > 0);
    cells.change.classList.toggle("negative", quote.change < 0);
  }
}
