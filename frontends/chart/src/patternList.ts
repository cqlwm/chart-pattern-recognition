/** 形态清单面板：列表渲染、搜索过滤、选中高亮与严格度持久化。 */

import { loadPatternMinScore, savePatternMinScore } from "./prefs.ts";
import { formatRangeTime } from "./timeframes.ts";
import type { Pattern } from "./types";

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

export interface PatternListElements {
  search: HTMLInputElement;
  list: HTMLUListElement;
  count: HTMLElement;
  empty: HTMLParagraphElement;
  strictness: HTMLInputElement;
  strictnessValue: HTMLElement;
}

export interface PatternListHooks {
  focusPattern: (pattern: Pattern) => void;
  clearPattern: () => void;
  reloadPatterns: () => void;
}

export function filterPatterns(
  patterns: readonly Pattern[],
  query: string,
): Pattern[] {
  const needle = query.trim().toLowerCase();
  return patterns.filter(
    (pattern) =>
      pattern.name.toLowerCase().includes(needle) ||
      pattern.kind.includes(needle),
  );
}

export function strictnessLabel(score: number): string {
  return String(Math.round(score * 100));
}

export class PatternListController {
  minScore: number;
  private patterns: Pattern[] = [];
  private activeId: string | null = null;

  private readonly elements: PatternListElements;
  private readonly hooks: PatternListHooks;

  constructor(elements: PatternListElements, hooks: PatternListHooks) {
    this.elements = elements;
    this.hooks = hooks;
    this.minScore = loadPatternMinScore();
    elements.strictness.value = strictnessLabel(this.minScore);
    elements.strictnessValue.textContent = `${elements.strictness.value}%`;
    elements.search.addEventListener("input", () => this.applyFilter());
    elements.strictness.addEventListener("input", () => {
      elements.strictnessValue.textContent = `${elements.strictness.value}%`;
    });
    elements.strictness.addEventListener("change", () => {
      const next = Number(elements.strictness.value) / 100;
      savePatternMinScore(next);
      this.minScore = next;
      this.hooks.reloadPatterns();
    });
  }

  /** 形态清单随数据重绘；同标的同周期刷新时，仍在结果里的选中项保持高亮。 */
  render(next: Pattern[], preserveSelection: boolean): void {
    this.patterns = next;
    const active =
      !preserveSelection || this.activeId === null
        ? null
        : (next.find((pattern) => pattern.id === this.activeId) ?? null);
    this.activeId = active?.id ?? null;
    if (active !== null) {
      this.hooks.focusPattern(active);
    } else {
      this.hooks.clearPattern();
    }
    this.applyFilter();
  }

  applyFilter(): void {
    const { search, list, count, empty } = this.elements;
    const filtered = filterPatterns(this.patterns, search.value);
    count.textContent =
      this.patterns.length === 0
        ? ""
        : `${filtered.length}/${this.patterns.length}`;
    list.replaceChildren();

    if (
      this.activeId !== null &&
      filtered.every((pattern) => pattern.id !== this.activeId)
    ) {
      this.activeId = null;
      this.hooks.clearPattern();
    }

    if (filtered.length === 0) {
      empty.hidden = false;
      empty.textContent =
        this.patterns.length === 0 ? "当前周期未识别到形态" : "没有匹配的形态";
      return;
    }

    empty.hidden = true;
    const fragment = document.createDocumentFragment();
    for (const pattern of filtered) {
      fragment.append(this.createItem(pattern));
    }
    list.append(fragment);
  }

  private createItem(pattern: Pattern): HTMLLIElement {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "pattern-item";
    button.dataset["id"] = pattern.id;
    if (pattern.id === this.activeId) {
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
      `${formatRangeTime(pattern.start_time)} → ${formatRangeTime(pattern.end_time)}` +
      ` · 匹配 ${pattern.score.toFixed(2)}`;

    button.append(top, meta);
    button.addEventListener("click", () => {
      this.activeId = pattern.id;
      for (const element of this.elements.list.querySelectorAll<HTMLButtonElement>(
        ".pattern-item",
      )) {
        element.classList.toggle(
          "active",
          element.dataset["id"] === this.activeId,
        );
      }
      this.hooks.focusPattern(pattern);
    });
    item.append(button);
    return item;
  }
}
