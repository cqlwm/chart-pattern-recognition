/**
 * 收敛监控面板：一行一个「市场 + 标的」，展开后按周期 tab 查看详情。
 *
 * 数据流：打开面板 → 拉一次候选 + 状态 → 订阅 SSE → 有事件时防抖刷新；
 * 关闭面板 → 中止请求、断开事件流。状态筛选走服务端参数收窄数据量，
 * 其余筛选、分组、表头排序与周期 tab 切换都在本地完成；
 * 面板不重算几何，也不产生交易信号。
 */

import {
  cleanupConvergenceCandidates,
  fetchConvergenceCandidates,
  fetchConvergenceStatus,
  openConvergenceStream,
  setConvergenceDisposition,
  setConvergenceFavorite,
  type ConvergenceAction,
  type ConvergenceCandidate,
  type ConvergenceStatus,
} from "./convergenceApi";
import {
  DEFAULT_CONVERGENCE_FILTER,
  buildCandidatesQuery,
  buildDetailView,
  convergenceIntervals,
  dispositionLabel,
  distanceLabel,
  distanceTone,
  filterCandidates,
  formatQuoteVolume,
  formatScore,
  formatUtcTime,
  groupCandidates,
  hasActiveFilter,
  isConvergenceSortKey,
  levelLabel,
  levelShortLabel,
  sortGroups,
  stateDisplayLabel,
  toggleConvergenceSort,
  type ConvergenceDispositionFilter,
  type ConvergenceFilter,
  type ConvergenceSortState,
  type ConvergenceStatusFilter,
  type ConvergenceSymbolGroup,
  type LevelFilter,
  type SortDirection,
} from "./convergenceModel";
import type { ConfirmRequest } from "./confirmDialog";
import { displayAlias } from "./instrument";

export interface ConvergencePanelOptions {
  /** 详情里点击「在图表查看」：把图表切到该品种 + 周期。 */
  openCandidate: (candidate: ConvergenceCandidate) => void;
  /** 打开扫描设置弹窗。 */
  openSettings: () => void;
  /** 复用页面统一的确认弹窗。 */
  confirm: (request: ConfirmRequest) => Promise<boolean>;
}

const AUTO_REFRESH_MS = 15_000;
const STREAM_DEBOUNCE_MS = 300;
const NEW_FLASH_MS = 4_000;
const TABLE_COLUMN_COUNT = 7;
const ROW_STATE_CLASSES = [
  "forming",
  "approaching",
  "broken_out",
  "invalidated",
  "expired",
] as const;

export class ConvergencePanel {
  private readonly options: ConvergencePanelOptions;
  private readonly statusEl: HTMLElement;
  private readonly summaryEl: HTMLElement;
  private readonly rowsEl: HTMLTableSectionElement;
  private readonly emptyEl: HTMLElement;
  private readonly filtersEl: HTMLElement;
  private readonly searchEl: HTMLInputElement;
  private readonly statusFilterEl: HTMLSelectElement;
  private readonly intervalFilterEl: HTMLSelectElement;
  private readonly dispositionFilterEl: HTMLSelectElement;
  private readonly favoritesEl: HTMLInputElement;
  private readonly clearFiltersButton: HTMLButtonElement;
  private readonly refreshButton: HTMLButtonElement;
  private readonly settingsButton: HTMLButtonElement;
  private readonly cleanupButton: HTMLButtonElement;
  private readonly sortButtons: HTMLButtonElement[];

  private mounted = false;
  private open = false;
  private filter: ConvergenceFilter = { ...DEFAULT_CONVERGENCE_FILTER };
  private sort: ConvergenceSortState | null = null;
  /** 展开的 symbol 分组键；null 表示全部收起。 */
  private expandedKey: string | null = null;
  /** 展开分组里选中的周期候选 id；默认与刷新回落都由代表候选决定。 */
  private selectedId: number | null = null;
  private candidates: ConvergenceCandidate[] = [];
  private status: ConvergenceStatus | null = null;
  private visibleGroups = 0;
  private visibleCandidates = 0;
  private lastLimit = 0;
  private intervalSignature = "";
  private readonly rowEls = new Map<string, HTMLTableRowElement>();
  private detailEl: HTMLTableRowElement | null = null;
  private detailGroupKey: string | null = null;
  private controller: AbortController | null = null;
  private pollTimer: number | null = null;
  private debounceTimer: number | null = null;
  private streamClose: (() => void) | null = null;
  private streamCursor = 0;
  private seq = 0;
  private primed = false;
  private knownIds = new Set<number>();
  private knownStages = new Map<number, number>();

  constructor(root: HTMLElement, options: ConvergencePanelOptions) {
    this.options = options;
    this.statusEl = requireElement<HTMLElement>(root, "#convergence-status");
    this.summaryEl = requireElement<HTMLElement>(root, "#convergence-summary");
    this.rowsEl = requireElement<HTMLTableSectionElement>(
      root,
      "#convergence-rows",
    );
    this.emptyEl = requireElement<HTMLElement>(root, "#convergence-empty");
    this.filtersEl = requireElement<HTMLElement>(root, "#convergence-filters");
    this.searchEl = requireElement<HTMLInputElement>(
      root,
      "#convergence-search",
    );
    this.statusFilterEl = requireElement<HTMLSelectElement>(
      root,
      "#convergence-status-filter",
    );
    this.intervalFilterEl = requireElement<HTMLSelectElement>(
      root,
      "#convergence-interval-filter",
    );
    this.dispositionFilterEl = requireElement<HTMLSelectElement>(
      root,
      "#convergence-disposition-filter",
    );
    this.favoritesEl = requireElement<HTMLInputElement>(
      root,
      "#convergence-favorites-only",
    );
    this.clearFiltersButton = requireElement<HTMLButtonElement>(
      root,
      "#convergence-clear-filters",
    );
    this.refreshButton = requireElement<HTMLButtonElement>(
      root,
      "#convergence-refresh",
    );
    this.settingsButton = requireElement<HTMLButtonElement>(
      root,
      "#convergence-settings",
    );
    this.cleanupButton = requireElement<HTMLButtonElement>(
      root,
      "#convergence-cleanup",
    );
    this.sortButtons = Array.from(
      root.querySelectorAll<HTMLButtonElement>("button[data-sort-key]"),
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
    this.settingsButton.addEventListener("click", () => {
      this.options.openSettings();
    });
    this.cleanupButton.addEventListener("click", () => {
      void this.cleanup();
    });
    this.filtersEl.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) {
        return;
      }
      const value = target.dataset["level"];
      if (
        value !== "all" &&
        value !== "confirmed_6pt" &&
        value !== "warning_4pt"
      ) {
        return;
      }
      this.filter = { ...this.filter, level: value as LevelFilter };
      this.renderList();
    });
    const onSearchInput = (): void => {
      this.filter = { ...this.filter, search: this.searchEl.value };
      this.renderList();
    };
    this.searchEl.addEventListener("input", onSearchInput);
    this.searchEl.addEventListener("search", onSearchInput);
    this.statusFilterEl.addEventListener("change", () => {
      const value = parseStatusFilter(this.statusFilterEl.value);
      if (value === null) {
        return;
      }
      this.filter = { ...this.filter, status: value };
      this.renderList();
      void this.refresh();
    });
    this.intervalFilterEl.addEventListener("change", () => {
      const value = this.intervalFilterEl.value;
      this.filter = {
        ...this.filter,
        interval: value === "all" ? null : value,
      };
      this.renderList();
    });
    this.dispositionFilterEl.addEventListener("change", () => {
      const value = parseDispositionFilter(this.dispositionFilterEl.value);
      if (value === null) {
        return;
      }
      this.filter = { ...this.filter, disposition: value };
      this.renderList();
    });
    this.favoritesEl.addEventListener("change", () => {
      this.filter = { ...this.filter, favoritesOnly: this.favoritesEl.checked };
      this.renderList();
    });
    this.clearFiltersButton.addEventListener("click", () => {
      const previousStatus = this.filter.status;
      this.filter = { ...DEFAULT_CONVERGENCE_FILTER };
      this.renderList();
      if (previousStatus !== this.filter.status) {
        void this.refresh();
      }
    });
    for (const button of this.sortButtons) {
      button.addEventListener("click", () => {
        const key = button.dataset["sortKey"];
        if (key === undefined || !isConvergenceSortKey(key)) {
          return;
        }
        this.sort = toggleConvergenceSort(this.sort, key);
        this.renderList();
      });
    }
    this.rowsEl.addEventListener("click", (event) => {
      this.handleRowsClick(event);
    });
    this.rowsEl.addEventListener("keydown", (event) => {
      this.handleRowsKeyDown(event);
    });
  }

  start(): void {
    if (this.open) {
      return;
    }
    this.open = true;
    void this.refresh();
    this.connectStream();
    this.pollTimer = window.setInterval(() => {
      void this.refresh();
    }, AUTO_REFRESH_MS);
  }

  stop(): void {
    this.open = false;
    this.controller?.abort();
    this.controller = null;
    if (this.pollTimer !== null) {
      window.clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
    if (this.debounceTimer !== null) {
      window.clearTimeout(this.debounceTimer);
      this.debounceTimer = null;
    }
    this.streamClose?.();
    this.streamClose = null;
  }

  private connectStream(): void {
    this.streamClose?.();
    this.streamClose = openConvergenceStream(this.streamCursor, {
      onEvent: (event) => {
        this.streamCursor = Math.max(this.streamCursor, event.id);
        this.scheduleRefresh();
      },
    });
  }

  private scheduleRefresh(): void {
    if (this.debounceTimer !== null) {
      window.clearTimeout(this.debounceTimer);
    }
    this.debounceTimer = window.setTimeout(() => {
      this.debounceTimer = null;
      void this.refresh();
    }, STREAM_DEBOUNCE_MS);
  }

  async refresh(): Promise<void> {
    this.controller?.abort();
    const controller = new AbortController();
    this.controller = controller;
    const seq = ++this.seq;
    const query = buildCandidatesQuery(this.filter);

    try {
      const [candidates, status] = await Promise.all([
        fetchConvergenceCandidates(query, controller.signal),
        fetchConvergenceStatus(controller.signal),
      ]);
      if (seq !== this.seq) {
        return;
      }
      this.candidates = candidates;
      this.lastLimit = query.limit ?? 0;
      this.status = status;
      this.streamCursor = Math.max(this.streamCursor, status.last_event_id);
      this.renderStatus(status);
      this.renderList();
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

  private async cleanup(): Promise<void> {
    const confirmed = await this.options.confirm({
      title: "清理已处置候选",
      message: "将清理所有已处理/已忽略的候选；事件记录会保留。是否继续？",
      confirmLabel: "清理",
    });
    if (!confirmed) {
      return;
    }
    try {
      const archived = await cleanupConvergenceCandidates();
      await this.refresh();
      this.statusEl.textContent = `已清理 ${archived} 条已处置候选`;
    } catch (error) {
      this.renderError(errorMessage(error));
    }
  }

  private renderStatus(status: ConvergenceStatus): void {
    const heartbeat = status.heartbeat;
    if (heartbeat === null) {
      this.statusEl.textContent = "扫描进程未启动：cpr scan run";
      this.statusEl.classList.add("warn");
      return;
    }
    const age = Math.max(0, status.at - heartbeat.at);
    const parts = [
      `扫描 ${formatClock(heartbeat.at)} UTC`,
      `${heartbeat.scanned}/${heartbeat.due} 对`,
    ];
    if (heartbeat.rate > 0) {
      parts.push(`${heartbeat.rate.toFixed(1)} 对/秒`);
    }
    if (heartbeat.breakouts > 0) {
      parts.push(`突破 ${heartbeat.breakouts}`);
    }
    if (heartbeat.failed > 0) {
      parts.push(`失败 ${heartbeat.failed}`);
    }
    if (heartbeat.error !== null) {
      parts.push(heartbeat.error);
    }
    this.statusEl.textContent = parts.join(" · ");
    this.statusEl.classList.toggle(
      "warn",
      heartbeat.error !== null || age > 180,
    );
  }

  private renderSummary(): void {
    const status = this.status;
    if (status === null) {
      this.summaryEl.textContent = "";
      return;
    }
    const parts = [
      `显示 ${this.visibleGroups} 个标的`,
      `${this.visibleCandidates} 个周期`,
    ];
    if (this.lastLimit > 0 && this.candidates.length >= this.lastLimit) {
      parts.push(`已达上限 ${this.lastLimit}`);
    }
    parts.push(
      `监控中 ${status.active}`,
      `已突破 ${status.broken_out}`,
      `总 ${status.total}`,
      `事件 #${status.last_event_id}`,
    );
    this.summaryEl.textContent = parts.join(" · ");
  }

  /**
   * 重绘表格。focusOverride 用于周期 tab 的键盘 / 点击切换：焦点应落到新选中的 tab，
   * 而不是捕获到的旧 tab 键；其余入口沿用捕获当前焦点的默认行为。
   */
  private renderList(focusOverride: string | null = null): void {
    const filtered = filterCandidates(this.candidates, this.filter);
    const groups = sortGroups(groupCandidates(filtered), this.sort);
    const visibleKeys = new Set(groups.map((group) => group.key));
    if (this.expandedKey !== null && !visibleKeys.has(this.expandedKey)) {
      this.expandedKey = null;
      this.selectedId = null;
    }

    let selected: ConvergenceCandidate | null = null;
    if (this.expandedKey !== null) {
      const group = groups.find((item) => item.key === this.expandedKey);
      if (group === undefined) {
        this.expandedKey = null;
        this.selectedId = null;
      } else {
        selected =
          group.candidates.find((row) => row.id === this.selectedId) ??
          group.representative;
        this.selectedId = selected.id;
      }
    }

    const focusKey = focusOverride ?? captureFocusKey();
    const desired: HTMLElement[] = [];
    let detailUsed = false;
    for (const group of groups) {
      let el = this.rowEls.get(group.key);
      if (el === undefined) {
        el = document.createElement("tr");
        el.className = "convergence-row";
        this.rowEls.set(group.key, el);
      }
      const expanded = group.key === this.expandedKey;
      this.updateRow(el, group, expanded);
      desired.push(el);
      if (expanded && selected !== null) {
        desired.push(this.ensureDetailRow(group, selected));
        detailUsed = true;
      }
    }
    for (const [key, el] of this.rowEls) {
      if (!visibleKeys.has(key)) {
        el.remove();
        this.rowEls.delete(key);
      }
    }
    if (!detailUsed) {
      this.detailEl?.remove();
      this.detailEl = null;
      this.detailGroupKey = null;
    }
    if (!hasSameChildren(this.rowsEl, desired)) {
      this.rowsEl.replaceChildren(...desired);
    }

    for (const group of groups) {
      for (const row of group.candidates) {
        this.knownIds.add(row.id);
      }
    }
    this.primed = true;
    this.visibleGroups = groups.length;
    this.visibleCandidates = filtered.length;
    this.renderEmpty(groups.length);
    this.syncControls();
    this.renderSummary();
    restoreFocusKey(focusKey);
  }

  private renderEmpty(visible: number): void {
    const isEmpty = visible === 0;
    this.emptyEl.hidden = !isEmpty;
    if (!isEmpty) {
      return;
    }
    this.emptyEl.textContent = hasActiveFilter(this.filter)
      ? "当前筛选下没有候选"
      : "暂无收敛候选，扫描进程会在新结构出现时推送到这里";
  }

  private updateRow(
    el: HTMLTableRowElement,
    group: ConvergenceSymbolGroup,
    expanded: boolean,
  ): void {
    const representative = group.representative;
    for (const state of ROW_STATE_CLASSES) {
      el.classList.toggle(state, representative.state === state);
    }
    el.classList.toggle("is-favorite", representative.favorite);
    el.classList.toggle("is-expanded", expanded);
    el.dataset["id"] = String(representative.id);
    el.dataset["groupKey"] = group.key;

    if (this.primed && group.candidates.some((c) => !this.knownIds.has(c.id))) {
      el.classList.add("new");
      window.setTimeout(() => el.classList.remove("new"), NEW_FLASH_MS);
    }
    let breakout = false;
    for (const candidate of group.candidates) {
      const previousStage = this.knownStages.get(candidate.id) ?? 0;
      if (this.primed && candidate.breakout_stage > previousStage) {
        breakout = true;
      }
      this.knownStages.set(candidate.id, candidate.breakout_stage);
    }
    if (breakout) {
      el.classList.add("breakout");
      window.setTimeout(() => el.classList.remove("breakout"), NEW_FLASH_MS);
    }

    const alias = displayAlias(representative);
    const symbolCell = document.createElement("td");
    symbolCell.className = "convergence-cell-symbol";
    symbolCell.title =
      `${alias} · ` + group.candidates.map((row) => row.interval).join(" / ");

    const symbolLine = document.createElement("div");
    symbolLine.className = "convergence-symbol-line";
    symbolLine.append(textSpan("convergence-symbol", alias));
    if (representative.favorite) {
      const favorite = textSpan("convergence-fav", "★");
      favorite.title = "已关注";
      symbolLine.append(favorite);
    }

    const metaLine = document.createElement("div");
    metaLine.className = "convergence-symbol-meta";
    for (const candidate of group.candidates) {
      const chip = textSpan(
        candidate.id === representative.id
          ? "convergence-interval-chip is-active"
          : "convergence-interval-chip",
        candidate.interval,
      );
      chip.title =
        `${candidate.interval} · ${levelLabel(candidate.level)} · ` +
        stateDisplayLabel(candidate);
      metaLine.append(chip);
    }
    const level = textSpan(
      `convergence-level-tag ${representative.level}`,
      levelShortLabel(representative.level),
    );
    level.title = levelLabel(representative.level);
    metaLine.append(level);
    symbolCell.append(symbolLine, metaLine);

    const stateCell = document.createElement("td");
    const stateBadge = textSpan(
      `convergence-badge state ${representative.state}`,
      stateDisplayLabel(representative),
    );
    stateBadge.title = stateDisplayLabel(representative);
    stateCell.append(stateBadge);

    const distanceCell = document.createElement("td");
    distanceCell.append(
      textSpan(
        `convergence-distance ${distanceTone(representative.bars_to_apex)}`,
        distanceLabel(representative.bars_to_apex),
      ),
    );

    const scoreCell = document.createElement("td");
    scoreCell.className = "convergence-col-num";
    scoreCell.textContent = formatScore(representative.score);

    const volumeCell = document.createElement("td");
    volumeCell.className = "convergence-col-num";
    volumeCell.textContent = formatQuoteVolume(representative.volume);

    const knownCell = document.createElement("td");
    knownCell.className = "convergence-cell-known";
    knownCell.textContent = formatUtcTime(representative.known_at);

    const expandCell = document.createElement("td");
    expandCell.className = "convergence-expand-col";
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "convergence-row-toggle";
    toggle.dataset["focusKey"] = rowToggleFocusKey(group.key);
    toggle.setAttribute("aria-expanded", String(expanded));
    toggle.setAttribute("aria-controls", detailRowId(group.key));
    toggle.setAttribute(
      "aria-label",
      `${expanded ? "收起" : "展开"} ${alias} 周期详情`,
    );
    toggle.textContent = "▸";
    expandCell.append(toggle);

    el.replaceChildren(
      symbolCell,
      stateCell,
      distanceCell,
      scoreCell,
      volumeCell,
      knownCell,
      expandCell,
    );
  }

  private ensureDetailRow(
    group: ConvergenceSymbolGroup,
    selected: ConvergenceCandidate,
  ): HTMLTableRowElement {
    if (this.detailEl === null || this.detailGroupKey !== group.key) {
      this.detailEl?.remove();
      const row = document.createElement("tr");
      row.className = "convergence-detail-row";
      row.id = detailRowId(group.key);
      row.dataset["detailFor"] = group.key;
      const cell = document.createElement("td");
      cell.colSpan = TABLE_COLUMN_COUNT;
      row.append(cell);
      this.detailEl = row;
      this.detailGroupKey = group.key;
    }
    const cell = this.detailEl.firstElementChild;
    if (cell instanceof HTMLTableCellElement) {
      cell.replaceChildren(buildGroupDetail(group, selected));
    }
    return this.detailEl;
  }

  private handleRowsClick(event: MouseEvent): void {
    const target = event.target;
    if (!(target instanceof Element)) {
      return;
    }
    const actionButton = target.closest<HTMLButtonElement>(
      "button[data-detail-action]",
    );
    if (actionButton !== null) {
      this.handleDetailAction(actionButton);
      return;
    }
    const tab = target.closest<HTMLButtonElement>("button[data-tab-id]");
    if (tab !== null) {
      this.handleTabClick(tab);
      return;
    }
    const row = target.closest<HTMLTableRowElement>("tr.convergence-row");
    if (row === null) {
      return;
    }
    const key = row.dataset["groupKey"];
    if (key === undefined) {
      return;
    }
    if (this.expandedKey === key) {
      this.expandedKey = null;
      this.selectedId = null;
    } else {
      this.expandedKey = key;
      this.selectedId = null;
    }
    this.renderList();
  }

  private handleTabClick(button: HTMLButtonElement): void {
    const id = Number(button.dataset["tabId"]);
    const key = button.dataset["groupKey"];
    if (
      !Number.isInteger(id) ||
      key === undefined ||
      key !== this.expandedKey
    ) {
      return;
    }
    if (this.selectedId === id) {
      return;
    }
    const focusKey = button.dataset["focusKey"] ?? null;
    this.selectedId = id;
    this.renderList(focusKey);
  }

  private handleRowsKeyDown(event: KeyboardEvent): void {
    if (event.altKey || event.ctrlKey || event.metaKey) {
      return;
    }
    const target = event.target;
    if (!(target instanceof Element)) {
      return;
    }
    const tab = target.closest<HTMLButtonElement>('button[role="tab"]');
    if (tab === null || tab.dataset["groupKey"] !== this.expandedKey) {
      return;
    }
    const tablist = tab.closest('[role="tablist"]');
    if (tablist === null) {
      return;
    }
    const tabs = Array.from(
      tablist.querySelectorAll<HTMLButtonElement>('button[role="tab"]'),
    );
    const index = tabs.indexOf(tab);
    if (index < 0) {
      return;
    }
    let nextIndex: number;
    switch (event.key) {
      case "ArrowRight":
        nextIndex = (index + 1) % tabs.length;
        break;
      case "ArrowLeft":
        nextIndex = (index - 1 + tabs.length) % tabs.length;
        break;
      case "Home":
        nextIndex = 0;
        break;
      case "End":
        nextIndex = tabs.length - 1;
        break;
      default:
        return;
    }
    const next = tabs[nextIndex];
    if (next === undefined) {
      return;
    }
    const id = Number(next.dataset["tabId"]);
    if (!Number.isInteger(id)) {
      return;
    }
    event.preventDefault();
    this.selectedId = id;
    this.renderList(next.dataset["focusKey"] ?? null);
  }

  private handleDetailAction(button: HTMLButtonElement): void {
    const id = Number(button.dataset["id"]);
    if (!Number.isInteger(id)) {
      return;
    }
    const candidate = this.candidates.find((row) => row.id === id);
    if (candidate === undefined) {
      return;
    }
    const action = button.dataset["detailAction"];
    switch (action) {
      case "open":
        this.options.openCandidate(candidate);
        return;
      case "favorite":
        void this.toggleFavorite(candidate);
        return;
      case "handled":
      case "ignored":
        void this.dispose(candidate, action);
        return;
      default:
        return;
    }
  }

  private async dispose(
    candidate: ConvergenceCandidate,
    action: Exclude<ConvergenceAction, "none">,
  ): Promise<void> {
    const next: ConvergenceAction =
      candidate.disposition === action ? "none" : action;
    try {
      const updated = await setConvergenceDisposition(candidate.id, next);
      this.candidates = this.candidates.map((row) =>
        row.id === updated.id ? updated : row,
      );
      this.renderList();
    } catch (error) {
      this.renderError(errorMessage(error));
    }
  }

  private async toggleFavorite(
    candidate: ConvergenceCandidate,
  ): Promise<void> {
    try {
      const updated = await setConvergenceFavorite(
        candidate.id,
        !candidate.favorite,
      );
      this.candidates = this.candidates.map((row) =>
        row.id === updated.id ? updated : row,
      );
      this.renderList();
    } catch (error) {
      this.renderError(errorMessage(error));
    }
  }

  private syncControls(): void {
    for (const button of this.filtersEl.querySelectorAll<HTMLButtonElement>(
      "button[data-level]",
    )) {
      const active = button.dataset["level"] === this.filter.level;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    }
    if (this.searchEl.value !== this.filter.search) {
      this.searchEl.value = this.filter.search;
    }
    if (this.statusFilterEl.value !== this.filter.status) {
      this.statusFilterEl.value = this.filter.status;
    }
    this.syncIntervalOptions();
    const intervalValue = this.filter.interval ?? "all";
    if (this.intervalFilterEl.value !== intervalValue) {
      this.intervalFilterEl.value = intervalValue;
    }
    if (this.dispositionFilterEl.value !== this.filter.disposition) {
      this.dispositionFilterEl.value = this.filter.disposition;
    }
    this.favoritesEl.checked = this.filter.favoritesOnly;
    this.clearFiltersButton.hidden = !hasActiveFilter(this.filter);

    for (const button of this.sortButtons) {
      const key = button.dataset["sortKey"];
      const header = button.closest("th");
      let direction: SortDirection | null = null;
      if (this.sort !== null && this.sort.key === key) {
        direction = this.sort.direction;
      }
      if (header !== null) {
        header.setAttribute(
          "aria-sort",
          direction === "asc"
            ? "ascending"
            : direction === "desc"
              ? "descending"
              : "none",
        );
      }
      button.classList.toggle("active", direction !== null);
      const icon = button.querySelector<HTMLElement>(
        ".convergence-sort-icon",
      );
      if (icon !== null) {
        icon.textContent =
          direction === "asc" ? "↑" : direction === "desc" ? "↓" : "";
      }
    }
  }

  private syncIntervalOptions(): void {
    const intervals = convergenceIntervals(this.candidates);
    const selected = this.filter.interval;
    if (selected !== null && !intervals.includes(selected)) {
      intervals.push(selected);
    }
    const signature = intervals.join("|");
    if (signature === this.intervalSignature) {
      return;
    }
    this.intervalSignature = signature;
    const options = [new Option("全部", "all")];
    for (const interval of intervals) {
      options.push(new Option(interval, interval));
    }
    this.intervalFilterEl.replaceChildren(...options);
  }

  private renderError(message: string): void {
    this.statusEl.textContent = message;
    this.statusEl.classList.add("warn");
  }
}

/** 展开区：周期 tab 栏 + 当前选中周期的详情（12 项事实、动作、锚点、元信息）。 */
function buildGroupDetail(
  group: ConvergenceSymbolGroup,
  selected: ConvergenceCandidate,
): HTMLElement {
  const wrap = document.createElement("div");
  wrap.className = "convergence-detail";

  const tabs = document.createElement("div");
  tabs.className = "convergence-tabs";
  tabs.setAttribute("role", "tablist");
  tabs.setAttribute("aria-label", `${displayAlias(selected)} 周期`);
  const panelId = tabPanelId(group.key);
  // 同一标的同一周期可能并存多条结构（旧结构过期、新结构突破）：标签加序号区分。
  const intervalCounts = new Map<string, number>();
  for (const candidate of group.candidates) {
    intervalCounts.set(
      candidate.interval,
      (intervalCounts.get(candidate.interval) ?? 0) + 1,
    );
  }
  const intervalOrdinals = new Map<string, number>();
  for (const candidate of group.candidates) {
    const ordinal = (intervalOrdinals.get(candidate.interval) ?? 0) + 1;
    intervalOrdinals.set(candidate.interval, ordinal);
    const duplicated = (intervalCounts.get(candidate.interval) ?? 0) > 1;
    const active = candidate.id === selected.id;
    const tab = document.createElement("button");
    tab.type = "button";
    tab.className = "convergence-tab";
    tab.id = tabId(group.key, candidate.id);
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-selected", String(active));
    tab.setAttribute("aria-controls", panelId);
    tab.tabIndex = active ? 0 : -1;
    tab.dataset["tabId"] = String(candidate.id);
    tab.dataset["groupKey"] = group.key;
    tab.dataset["focusKey"] = tabFocusKey(group.key, candidate.id);
    tab.title =
      `${candidate.interval} · ${levelLabel(candidate.level)} · ` +
      stateDisplayLabel(candidate);
    const dot = document.createElement("span");
    dot.className = `convergence-tab-dot ${candidate.state}`;
    dot.setAttribute("aria-hidden", "true");
    const label = duplicated
      ? `${candidate.interval}·${ordinal}`
      : candidate.interval;
    tab.append(
      textSpan("convergence-tab-label", label),
      dot,
      textSpan(
        `convergence-tab-level ${candidate.level}`,
        levelShortLabel(candidate.level),
      ),
    );
    tabs.append(tab);
  }

  const panel = document.createElement("div");
  panel.className = "convergence-tab-panel";
  panel.id = panelId;
  panel.setAttribute("role", "tabpanel");
  panel.setAttribute("aria-labelledby", tabId(group.key, selected.id));
  panel.append(...buildDetailBody(selected));

  wrap.append(tabs, panel);
  return wrap;
}

function buildDetailBody(candidate: ConvergenceCandidate): HTMLElement[] {
  const view = buildDetailView(candidate);

  const grid = document.createElement("dl");
  grid.className = "convergence-detail-grid";
  for (const item of view.items) {
    const cell = document.createElement("div");
    cell.className = "convergence-detail-item";
    const label = document.createElement("dt");
    label.textContent = item.label;
    const value = document.createElement("dd");
    value.textContent = item.value;
    cell.append(label, value);
    grid.append(cell);
  }

  const actions = document.createElement("div");
  actions.className = "convergence-detail-actions";
  const closed =
    candidate.state === "expired" || candidate.state === "invalidated";

  const open = document.createElement("button");
  open.type = "button";
  open.className = "primary-btn convergence-detail-open";
  open.dataset["detailAction"] = "open";
  open.textContent = "在图表查看 ↗";
  open.title = `切换到 ${displayAlias(candidate)} · ${candidate.interval}`;

  const favorite = detailActionButton(
    "favorite",
    candidate.favorite ? "★ 取消关注" : "☆ 关注",
    candidate.favorite,
    false,
  );
  favorite.title = candidate.favorite ? "取消关注" : "关注（置顶）";
  favorite.setAttribute("aria-pressed", String(candidate.favorite));

  const handled = detailActionButton(
    "handled",
    "已处理",
    candidate.disposition === "handled",
    closed,
  );
  const ignored = detailActionButton(
    "ignored",
    "忽略",
    candidate.disposition === "ignored",
    closed,
  );

  for (const button of [open, favorite, handled, ignored]) {
    button.dataset["id"] = String(candidate.id);
    button.dataset["focusKey"] = detailFocusKey(
      candidate.id,
      button.dataset["detailAction"] ?? "",
    );
  }
  actions.append(open, favorite, handled, ignored);
  if (candidate.disposition !== "none") {
    actions.append(
      textSpan("convergence-disposition", dispositionLabel(candidate.disposition)),
    );
  }

  const anchors = document.createElement("div");
  anchors.className = "convergence-anchors";
  anchors.append(textSpan("convergence-anchors-label", "锚点"));
  if (view.anchors.length === 0) {
    anchors.append(textSpan("convergence-anchors-empty", "—"));
  }
  for (const anchor of view.anchors) {
    const chip = document.createElement("span");
    chip.className = `convergence-anchor ${anchor.kind}`;
    chip.append(
      textSpan("convergence-anchor-kind", anchor.kindLabel),
      textSpan("convergence-anchor-price", anchor.price),
      textSpan("convergence-anchor-time", anchor.time),
    );
    anchors.append(chip);
  }

  const meta = document.createElement("p");
  meta.className = "convergence-detail-meta";
  meta.textContent = view.meta;

  return [grid, actions, anchors, meta];
}

function detailActionButton(
  action: "favorite" | Exclude<ConvergenceAction, "none">,
  label: string,
  active: boolean,
  disabled: boolean,
): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "ghost-btn convergence-action";
  button.dataset["detailAction"] = action;
  button.textContent = label;
  button.classList.toggle("active", active);
  button.disabled = disabled;
  return button;
}

function textSpan(className: string, text: string): HTMLSpanElement {
  const span = document.createElement("span");
  span.className = className;
  span.textContent = text;
  return span;
}

function parseStatusFilter(value: string): ConvergenceStatusFilter | null {
  return value === "active" ||
    value === "broken_out" ||
    value === "closed" ||
    value === "all"
    ? value
    : null;
}

function parseDispositionFilter(
  value: string,
): ConvergenceDispositionFilter | null {
  return value === "all" ||
    value === "none" ||
    value === "handled" ||
    value === "ignored"
    ? value
    : null;
}

function domToken(value: string): string {
  return value.replace(/[^a-zA-Z0-9_-]+/g, "-");
}

function detailRowId(groupKey: string): string {
  return `convergence-detail-${domToken(groupKey)}`;
}

function tabPanelId(groupKey: string): string {
  return `convergence-tabpanel-${domToken(groupKey)}`;
}

function tabId(groupKey: string, candidateId: number): string {
  return `convergence-tab-${domToken(groupKey)}-${candidateId}`;
}

function rowToggleFocusKey(groupKey: string): string {
  return `row-toggle:${groupKey}`;
}

function tabFocusKey(groupKey: string, candidateId: number): string {
  return `tab:${groupKey}:${candidateId}`;
}

function detailFocusKey(candidateId: number, action: string): string {
  return `detail:${candidateId}:${action}`;
}

function captureFocusKey(): string | null {
  const active = document.activeElement;
  if (active instanceof HTMLElement) {
    const key = active.dataset["focusKey"];
    return key === undefined ? null : key;
  }
  return null;
}

function restoreFocusKey(key: string | null): void {
  if (key === null) {
    return;
  }
  const active = document.activeElement;
  if (active !== null && active !== document.body) {
    return;
  }
  const next = document.querySelector<HTMLElement>(
    `[data-focus-key="${key}"]`,
  );
  next?.focus();
}

function hasSameChildren(
  parent: Element,
  desired: readonly Element[],
): boolean {
  if (parent.children.length !== desired.length) {
    return false;
  }
  for (let index = 0; index < desired.length; index += 1) {
    if (parent.children[index] !== desired[index]) {
      return false;
    }
  }
  return true;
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

function formatClock(seconds: number): string {
  return new Date(seconds * 1000).toISOString().slice(11, 16);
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