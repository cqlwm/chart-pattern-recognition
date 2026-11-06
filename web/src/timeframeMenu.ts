/** 选区后的周期选择菜单：按目标周期预估根数，超限则禁用。 */

import {
  INTERVALS,
  estimateBars,
  formatRangeTime,
} from "./timeframes";
import type { RangeSelection } from "./rangeSelection";

export interface TimeframeMenuOptions {
  root: HTMLElement;
  summary: HTMLElement;
  list: HTMLElement;
  hint: HTMLElement;
  close: HTMLButtonElement;
  copyButton: HTMLButtonElement;
  buildStructureText: () => string;
  onSelect: (interval: string) => void;
  onCancel: () => void;
}

export interface TimeframeMenuOpenOptions {
  selection: RangeSelection;
  currentInterval: string;
  anchor: DOMRect;
  endX: number;
  maxBars: number;
}

const priceFormat = new Intl.NumberFormat("en-US", {
  maximumFractionDigits: 4,
});

const COPY_LABEL = "复制 Zigzag 结构";
const COPY_RESET_MS = 2600;

async function copyText(text: string): Promise<void> {
  if (navigator.clipboard !== undefined) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch {
      // 浏览器拒绝 Clipboard API 时退回 execCommand。
    }
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.readOnly = true;
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.focus();
  area.select();
  const copied = document.execCommand("copy");
  area.remove();
  if (!copied) {
    throw new Error("clipboard unavailable");
  }
}

export class TimeframeMenu {
  private readonly options: TimeframeMenuOptions;
  private copyTimer: number | null = null;

  constructor(options: TimeframeMenuOptions) {
    this.options = options;
    this.options.close.addEventListener("click", () => this.cancel());
    this.options.copyButton.addEventListener("click", () => {
      void this.handleCopy();
    });
  }

  get isOpen(): boolean {
    return !this.options.root.hidden;
  }

  open(config: TimeframeMenuOpenOptions): void {
    if (this.copyTimer !== null) {
      window.clearTimeout(this.copyTimer);
      this.copyTimer = null;
    }
    this.options.copyButton.textContent = COPY_LABEL;
    this.options.copyButton.classList.remove("copied");
    this.options.copyButton.disabled = false;
    this.options.summary.textContent =
      `${formatRangeTime(config.selection.startTime)} → ` +
      `${formatRangeTime(config.selection.coverEndTime)} · ` +
      `${config.selection.bars} 根 ${config.currentInterval}\n` +
      `价格 ${priceFormat.format(config.selection.lowPrice)} → ` +
      `${priceFormat.format(config.selection.highPrice)}`;
    this.options.hint.textContent =
      `目标周期超过 ${config.maxBars} 根时不可选；浮窗会叠加主图周期折点。`;

    const nodes = INTERVALS.filter(
      (interval) => interval !== config.currentInterval,
    ).map((interval) => this.option(interval, config.selection, config.maxBars));

    this.options.list.replaceChildren(...nodes);
    this.options.root.hidden = false;
    this.position(config.anchor, config.endX);
    document.addEventListener("pointerdown", this.handleOutside, true);
    document.addEventListener("keydown", this.handleKeyDown);
  }

  close(): void {
    this.options.root.hidden = true;
    document.removeEventListener("pointerdown", this.handleOutside, true);
    document.removeEventListener("keydown", this.handleKeyDown);
  }

  cancel(): void {
    this.close();
    this.options.onCancel();
  }

  private async handleCopy(): Promise<void> {
    const button = this.options.copyButton;
    if (this.copyTimer !== null) {
      window.clearTimeout(this.copyTimer);
      this.copyTimer = null;
    }
    const text = this.options.buildStructureText();
    if (text === "") {
      button.textContent = "当前选区没有确认 Zigzag 线段";
      this.copyTimer = window.setTimeout(() => {
        button.textContent = COPY_LABEL;
        this.copyTimer = null;
      }, COPY_RESET_MS);
      return;
    }
    button.disabled = true;
    button.classList.remove("copied");
    button.textContent = "复制中…";
    try {
      await copyText(text);
      button.textContent = "已复制 Zigzag 结构";
      button.classList.add("copied");
    } catch {
      button.textContent = "复制失败，请检查剪贴板权限";
    } finally {
      button.disabled = false;
      this.copyTimer = window.setTimeout(() => {
        button.textContent = COPY_LABEL;
        button.classList.remove("copied");
        this.copyTimer = null;
      }, COPY_RESET_MS);
    }
  }

  private option(
    interval: string,
    selection: RangeSelection,
    maxBars: number,
  ): HTMLButtonElement {
    const estimate = estimateBars(
      selection.startTime,
      selection.coverEndTime,
      interval,
    );
    const overLimit = estimate > maxBars;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "timeframe-option";
    if (overLimit) {
      button.classList.add("over-limit");
      button.disabled = true;
    }

    const label = document.createElement("span");
    label.className = "timeframe-option-label";
    label.textContent = interval;
    const bars = document.createElement("span");
    bars.className = "timeframe-option-bars";
    bars.textContent = overLimit
      ? `约 ${estimate} 根 · 超过上限`
      : `约 ${estimate} 根`;
    const action = document.createElement("span");
    action.className = "timeframe-option-action";
    action.textContent = overLimit ? "不可选" : "打开";
    button.append(label, bars, action);

    button.addEventListener("click", () => {
      this.close();
      this.options.onSelect(interval);
    });
    return button;
  }

  private position(anchor: DOMRect, endX: number): void {
    const width = 292;
    const gap = 10;
    let left = anchor.left + endX + gap;
    if (left + width > window.innerWidth - 12) {
      left = anchor.left + endX - width - gap;
    }
    left = Math.min(
      window.innerWidth - width - 12,
      Math.max(12, left),
    );
    const maxTop = Math.max(12, window.innerHeight - 330);
    const top = Math.min(maxTop, Math.max(72, anchor.top + 84));
    this.options.root.style.left = `${Math.round(left)}px`;
    this.options.root.style.top = `${Math.round(top)}px`;
  }

  private readonly handleOutside = (event: PointerEvent): void => {
    const target = event.target;
    if (target instanceof Node && this.options.root.contains(target)) {
      return;
    }
    this.cancel();
  };

  private readonly handleKeyDown = (event: KeyboardEvent): void => {
    if (event.key === "Escape") {
      event.preventDefault();
      this.cancel();
    }
  };
}
