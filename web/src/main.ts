import "./style.css";

import { fetchChart } from "./api";
import { ChartView } from "./chart";
import {
  createChartViewStateStore,
  loadPrefs,
  savePrefs,
} from "./prefs";
import type { ChartResponse, Market, Pattern } from "./types";

const LIMIT = 1000;

const MARKET_LABELS: Record<Market, string> = {
  spot: "现货",
  futures: "合约",
};

const DIRECTION_LABELS: Record<Pattern["direction"], string> = {
  bullish: "看涨",
  bearish: "看跌",
  neutral: "中性",
};

const STATUS_LABELS: Record<Pattern["status"], string> = {
  confirmed: "已确认",
  forming: "形成中",
};

const FORMING_TITLES: Record<
  NonNullable<Pattern["forming_reason"]>,
  string
> = {
  unconfirmed_vertex: "末个折点尚未确认，形态可能变化",
  no_breakout: "结构已完成，等待突破确认",
};

function requireElement<T extends Element>(selector: string): T {
  const element = document.querySelector<T>(selector);
  if (element === null) {
    throw new Error(`页面缺少元素：${selector}`);
  }
  return element;
}

const form = requireElement<HTMLFormElement>("#controls");
const symbolInput = requireElement<HTMLInputElement>("#symbol");
const intervalSelect = requireElement<HTMLSelectElement>("#interval");
const submitButton = requireElement<HTMLButtonElement>("#load");
const chartContainer = requireElement<HTMLDivElement>("#chart");
const legend = requireElement<HTMLDivElement>("#legend");
const jumpLatest = requireElement<HTMLButtonElement>("#jump-latest");
const status = requireElement<HTMLDivElement>("#status");
const errorBox = requireElement<HTMLDivElement>("#error");
const patternSearch = requireElement<HTMLInputElement>("#pattern-search");
const patternList = requireElement<HTMLUListElement>("#pattern-list");
const patternCount = requireElement<HTMLSpanElement>("#pattern-count");
const patternEmpty = requireElement<HTMLParagraphElement>("#pattern-empty");

const view = new ChartView({
  container: chartContainer,
  legend,
  jumpLatest,
  viewStore: createChartViewStateStore(),
});

let patterns: Pattern[] = [];
let activeId: string | null = null;

/** 恢复上次选择的交易对与周期；周期不在下拉选项内时保持默认。 */
function restorePrefs(): void {
  const prefs = loadPrefs();
  if (prefs === null) {
    return;
  }
  symbolInput.value = prefs.symbol;
  const intervals = Array.from(
    intervalSelect.options,
    (option) => option.value,
  );
  if (intervals.includes(prefs.interval)) {
    intervalSelect.value = prefs.interval;
  }
}

function setLoading(loading: boolean): void {
  submitButton.disabled = loading;
  submitButton.textContent = loading ? "加载中…" : "加载";
}

function showError(message: string): void {
  errorBox.textContent = message;
  errorBox.hidden = false;
}

function formatRange(seconds: number): string {
  const iso = new Date(seconds * 1000).toISOString();
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)}`;
}

function createPatternItem(pattern: Pattern): HTMLLIElement {
  const item = document.createElement("li");

  const button = document.createElement("button");
  button.type = "button";
  button.className = "pattern-item";
  button.dataset.id = pattern.id;
  if (pattern.id === activeId) {
    button.classList.add("active");
  }

  const top = document.createElement("span");
  top.className = "pattern-row";

  const name = document.createElement("span");
  name.className = "pattern-name";
  name.textContent = pattern.name;

  const direction = document.createElement("span");
  direction.className = `badge ${pattern.direction}`;
  direction.textContent = DIRECTION_LABELS[pattern.direction];

  const statusBadge = document.createElement("span");
  statusBadge.className = `badge ${pattern.status}`;
  statusBadge.textContent = STATUS_LABELS[pattern.status];
  if (pattern.forming_reason !== null) {
    statusBadge.title = FORMING_TITLES[pattern.forming_reason];
  }
  top.append(name, direction, statusBadge);

  const meta = document.createElement("span");
  meta.className = "pattern-meta";
  meta.textContent =
    `${formatRange(pattern.start_time)} → ${formatRange(pattern.end_time)}` +
    ` · 匹配 ${pattern.score.toFixed(2)}`;

  button.append(top, meta);
  button.addEventListener("click", () => {
    activeId = pattern.id;
    for (const element of patternList.querySelectorAll<HTMLButtonElement>(
      ".pattern-item",
    )) {
      element.classList.toggle("active", element.dataset.id === activeId);
    }
    view.focusPattern(pattern);
  });

  item.append(button);
  return item;
}

function applyFilter(): void {
  const query = patternSearch.value.trim().toLowerCase();
  const filtered = patterns.filter(
    (pattern) =>
      pattern.name.toLowerCase().includes(query) ||
      pattern.kind.includes(query),
  );
  patternCount.textContent =
    patterns.length === 0 ? "" : `${filtered.length}/${patterns.length}`;
  patternList.replaceChildren();

  if (
    activeId !== null &&
    filtered.every((pattern) => pattern.id !== activeId)
  ) {
    activeId = null;
    view.clearPattern();
  }

  if (filtered.length === 0) {
    patternEmpty.hidden = false;
    patternEmpty.textContent =
      patterns.length === 0 ? "当前周期未识别到形态" : "没有匹配的形态";
    return;
  }

  patternEmpty.hidden = true;
  const fragment = document.createDocumentFragment();
  for (const pattern of filtered) {
    fragment.append(createPatternItem(pattern));
  }
  patternList.append(fragment);
}

function renderPatterns(next: Pattern[]): void {
  patterns = next;
  activeId = null;
  applyFilter();
}

async function load(): Promise<void> {
  const symbol = symbolInput.value.trim().toUpperCase();
  symbolInput.value = symbol;
  if (!/^[A-Z0-9]{5,20}$/.test(symbol)) {
    showError("交易对只能包含字母和数字，长度 5-20，例如 BTCUSDT");
    return;
  }

  savePrefs({ symbol, interval: intervalSelect.value });
  setLoading(true);
  errorBox.hidden = true;
  try {
    const data: ChartResponse = await fetchChart({
      symbol,
      interval: intervalSelect.value,
      limit: LIMIT,
    });
    view.render(data);
    renderPatterns(data.patterns);
    status.textContent =
      `${data.symbol} · ${data.interval} · ${MARKET_LABELS[data.market]} · ` +
      `${data.bars.length} 根 K 线 · ${data.pivots.length} 个折点 · ` +
      `${data.patterns.length} 个形态`;
  } catch (error) {
    status.textContent = "";
    showError(error instanceof Error ? error.message : String(error));
  } finally {
    setLoading(false);
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  void load();
});
intervalSelect.addEventListener("change", () => {
  void load();
});
patternSearch.addEventListener("input", () => {
  applyFilter();
});

restorePrefs();
void load();
