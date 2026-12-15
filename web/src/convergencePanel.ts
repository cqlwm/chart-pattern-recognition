/**
 * 收敛监控面板：后台扫描产出的候选板。
 *
 * 数据流：打开面板 → 拉一次候选 + 状态 → 订阅 SSE → 有事件时防抖刷新；
 * 关闭面板 → 中止请求、断开事件流。面板不重算几何，也不产生交易信号。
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
  type ConvergenceSort,
  type ConvergenceStatus,
} from "./convergenceApi";
import {
  breakoutLabel,
  distanceLabel,
  distanceTone,
  dispositionLabel,
  formatBreakoutTime,
  formatPriceValue,
  formatQuoteVolume,
  formatScore,
  formatWidthRatio,
  levelLabel,
  selectCandidates,
  stateLabel,
  type LevelFilter,
} from "./convergenceModel";
import type { ConfirmRequest } from "./confirmDialog";
import { displayAlias } from "./instrument";

export interface ConvergencePanelOptions {
  /** 点击候选卡：把图表切到该品种 + 周期。 */
  openCandidate: (candidate: ConvergenceCandidate) => void;
  /** 打开扫描设置弹窗。 */
  openSettings: () => void;
  /** 复用页面统一的确认弹窗。 */
  confirm: (request: ConfirmRequest) => Promise<boolean>;
}

const AUTO_REFRESH_MS = 15_000;
const STREAM_DEBOUNCE_MS = 300;
const NEW_FLASH_MS = 4_000;

export class ConvergencePanel {
  private readonly options: ConvergencePanelOptions;
  private readonly statusEl: HTMLElement;
  private readonly summaryEl: HTMLElement;
  private readonly listEl: HTMLUListElement;
  private readonly emptyEl: HTMLElement;
  private readonly filtersEl: HTMLElement;
  private readonly sortEl: HTMLElement;
  private readonly activeToggle: HTMLInputElement;
  private readonly refreshButton: HTMLButtonElement;
  private readonly settingsButton: HTMLButtonElement;
  private readonly cleanupButton: HTMLButtonElement;

  private mounted = false;
  private open = false;
  private filter: LevelFilter = "all";
  private sort: ConvergenceSort = "volume";
  private candidates: ConvergenceCandidate[] = [];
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
    this.listEl = requireElement<HTMLUListElement>(root, "#convergence-list");
    this.emptyEl = requireElement<HTMLElement>(root, "#convergence-empty");
    this.filtersEl = requireElement<HTMLElement>(root, "#convergence-filters");
    this.sortEl = requireElement<HTMLElement>(root, "#convergence-sort");
    this.activeToggle = requireElement<HTMLInputElement>(
      root,
      "#convergence-active-only",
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
      if (value === undefined) {
        return;
      }
      this.filter = value as LevelFilter;
      this.syncFilters();
      this.renderList();
    });
    this.sortEl.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) {
        return;
      }
      const value = target.dataset["sort"];
      if (value !== "volume" && value !== "time") {
        return;
      }
      if (value === this.sort) {
        return;
      }
      this.sort = value;
      this.syncSort();
      this.renderList();
      void this.refresh();
    });
    this.activeToggle.addEventListener("change", () => {
      void this.refresh();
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

    try {
      const [candidates, status] = await Promise.all([
        fetchConvergenceCandidates(
          { activeOnly: this.activeToggle.checked, sort: this.sort },
          controller.signal,
        ),
        fetchConvergenceStatus(controller.signal),
      ]);
      if (seq !== this.seq) {
        return;
      }
      this.candidates = candidates;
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
    this.summaryEl.textContent =
      `监控中 ${status.active} · 已突破 ${status.broken_out} · 共 ${status.total}` +
      ` · 事件 #${status.last_event_id}`;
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

  private renderList(): void {
    const rows = selectCandidates(this.candidates, this.filter, this.sort);
    this.listEl.replaceChildren(...rows.map((row) => this.renderCard(row)));
    this.emptyEl.hidden = rows.length > 0;
    this.emptyEl.textContent =
      this.candidates.length === 0
        ? "暂无收敛候选，扫描进程会在新结构出现时推送到这里"
        : "当前筛选下没有候选";
    for (const row of rows) {
      this.knownIds.add(row.id);
    }
    this.primed = true;
    this.syncFilters();
    this.syncSort();
  }

  private renderCard(candidate: ConvergenceCandidate): HTMLLIElement {
    const item = document.createElement("li");
    item.className = `convergence-card ${candidate.state}`;
    item.classList.toggle("is-favorite", candidate.favorite);
    item.dataset["id"] = String(candidate.id);
    if (this.primed && !this.knownIds.has(candidate.id)) {
      item.classList.add("new");
      window.setTimeout(() => item.classList.remove("new"), NEW_FLASH_MS);
    }
    const previousStage = this.knownStages.get(candidate.id) ?? 0;
    if (this.primed && candidate.breakout_stage > previousStage) {
      item.classList.add("breakout");
      window.setTimeout(
        () => item.classList.remove("breakout"),
        NEW_FLASH_MS,
      );
    }
    this.knownStages.set(candidate.id, candidate.breakout_stage);

    const main = document.createElement("button");
    main.type = "button";
    main.className = "convergence-main";
    main.title = `切换到 ${displayAlias(candidate)} · ${candidate.interval}`;
    main.addEventListener("click", () => {
      this.options.openCandidate(candidate);
    });

    const head = document.createElement("span");
    head.className = "convergence-head";
    head.append(
      textSpan("convergence-symbol", displayAlias(candidate)),
      textSpan("convergence-interval", candidate.interval),
      textSpan(
        `convergence-badge level ${candidate.level}`,
        levelLabel(candidate.level),
      ),
      textSpan(
        `convergence-badge state ${candidate.state}`,
        stateText(candidate),
      ),
    );

    const facts = document.createElement("span");
    facts.className = "convergence-facts";
    facts.append(
      textSpan(
        `convergence-fact ${distanceTone(candidate.bars_to_apex)}`,
        distanceLabel(candidate.bars_to_apex),
      ),
      textSpan(
        "convergence-fact",
        `成交额 ${formatQuoteVolume(candidate.volume)}`,
      ),
      textSpan("convergence-fact", `评分 ${formatScore(candidate.score)}`),
      textSpan(
        "convergence-fact",
        `收缩 ${formatWidthRatio(candidate)}`,
      ),
      textSpan(
        "convergence-fact",
        `边界 ${formatPriceValue(candidate.lower_price)} – ` +
          `${formatPriceValue(candidate.upper_price)}`,
      ),
    );
    if (candidate.breakout_at !== null) {
      facts.append(
        textSpan(
          "convergence-fact breakout",
          `突破 ${formatBreakoutTime(candidate.breakout_at)} UTC`,
        ),
      );
    }

    main.append(head, facts);
    item.append(main, this.renderActions(candidate));
    return item;
  }

  private renderActions(candidate: ConvergenceCandidate): HTMLElement {
    const actions = document.createElement("div");
    actions.className = "convergence-actions";
    const closed =
      candidate.state === "expired" || candidate.state === "invalidated";
    const current = candidate.disposition;
    const star = document.createElement("button");
    star.type = "button";
    star.className = "ghost-btn convergence-action convergence-star";
    star.dataset["action"] = "favorite";
    star.textContent = candidate.favorite ? "★" : "☆";
    star.title = candidate.favorite ? "取消关注" : "关注（置顶）";
    star.setAttribute("aria-pressed", String(candidate.favorite));
    star.classList.toggle("active", candidate.favorite);
    actions.append(
      star,
      actionButton("handled", "已处理", current === "handled", closed),
      actionButton("ignored", "忽略", current === "ignored", closed),
    );
    if (current !== "none") {
      actions.append(
        textSpan(
          "convergence-disposition",
          dispositionLabel(current),
        ),
      );
    }
    actions.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLButtonElement)) {
        return;
      }
      const action = target.dataset["action"];
      if (action === "favorite") {
        void this.toggleFavorite(candidate);
        return;
      }
      if (action !== "handled" && action !== "ignored") {
        return;
      }
      void this.dispose(candidate, action);
    });
    return actions;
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

  private syncFilters(): void {
    for (const button of this.filtersEl.querySelectorAll<HTMLButtonElement>(
      "button[data-level]",
    )) {
      button.classList.toggle(
        "active",
        button.dataset["level"] === this.filter,
      );
    }
  }

  private syncSort(): void {
    for (const button of this.sortEl.querySelectorAll<HTMLButtonElement>(
      "button[data-sort]",
    )) {
      button.classList.toggle(
        "active",
        button.dataset["sort"] === this.sort,
      );
    }
  }

  private renderError(message: string): void {
    this.statusEl.textContent = message;
    this.statusEl.classList.add("warn");
  }
}

function stateText(candidate: ConvergenceCandidate): string {
  const breakout = breakoutLabel(candidate);
  if (breakout !== null) {
    return breakout;
  }
  const label = stateLabel(candidate.state);
  if (candidate.state === "broken_out" && candidate.direction !== null) {
    return `${label} ${candidate.direction === "up" ? "↑" : "↓"}`;
  }
  return label;
}

function actionButton(
  action: Exclude<ConvergenceAction, "none">,
  label: string,
  active: boolean,
  disabled: boolean,
): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "ghost-btn convergence-action";
  button.dataset["action"] = action;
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
