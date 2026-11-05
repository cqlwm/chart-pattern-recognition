/** 主图时间区间框选：拖拽时吸附到 K 线，结束时交给周期菜单。 */

import { intervalSeconds } from "./timeframes";
import type { Bar } from "./types";

export interface RangeSelection {
  startIndex: number;
  endIndex: number;
  /** 选区第一根 K 线的开盘时间（UTC 秒）。 */
  startTime: number;
  /** 选区最后一根 K 线的开盘时间（UTC 秒）。 */
  endTime: number;
  /** 选区覆盖的右边界（不含），即最后一根 K 线的收盘时间。 */
  coverEndTime: number;
  bars: number;
  interval: string;
}

export interface RangeSelectionOptions {
  container: HTMLElement;
  capture: HTMLElement;
  hint: HTMLElement;
  getBars: () => Bar[];
  getInterval: () => string;
  logicalAtX: (x: number) => number | null;
  setInteractionEnabled: (enabled: boolean) => void;
  setRange: (from: number, to: number) => void;
  clearRange: () => void;
  onSelect: (selection: RangeSelection) => void;
  onCancel: () => void;
  onModeChange: (active: boolean) => void;
}

export class RangeSelectionController {
  private readonly options: RangeSelectionOptions;
  private active = false;
  private dragging = false;
  private startIndex: number | null = null;
  private currentIndex: number | null = null;
  private pointerId: number | null = null;

  constructor(options: RangeSelectionOptions) {
    this.options = options;
  }

  get isActive(): boolean {
    return this.active;
  }

  setActive(active: boolean): void {
    if (this.active === active) {
      return;
    }
    this.active = active;
    if (active) {
      this.options.clearRange();
      this.options.container.classList.add("range-selecting");
      this.options.capture.hidden = false;
      this.options.hint.hidden = false;
      this.options.setInteractionEnabled(false);
      // 透明捕获层盖住图表，拖拽完全绕开 lightweight-charts 的指针处理。
      this.options.capture.addEventListener(
        "pointerdown",
        this.handlePointerDown,
      );
      this.options.capture.addEventListener(
        "pointermove",
        this.handlePointerMove,
      );
      this.options.capture.addEventListener("pointerup", this.handlePointerUp);
      this.options.capture.addEventListener(
        "pointercancel",
        this.handlePointerCancel,
      );
      // 部分自动化/辅助环境只派发 click；单击退化为选择单根 K 线。
      this.options.capture.addEventListener("click", this.handleClick);
      document.addEventListener("keydown", this.handleKeyDown);
    } else {
      this.options.container.classList.remove("range-selecting");
      this.options.capture.hidden = true;
      this.options.hint.hidden = true;
      this.options.setInteractionEnabled(true);
      this.options.capture.removeEventListener(
        "pointerdown",
        this.handlePointerDown,
      );
      this.options.capture.removeEventListener(
        "pointermove",
        this.handlePointerMove,
      );
      this.options.capture.removeEventListener("pointerup", this.handlePointerUp);
      this.options.capture.removeEventListener(
        "pointercancel",
        this.handlePointerCancel,
      );
      this.options.capture.removeEventListener("click", this.handleClick);
      document.removeEventListener("keydown", this.handleKeyDown);
      this.dragging = false;
      this.startIndex = null;
      this.currentIndex = null;
      this.releasePointer();
    }
    this.options.onModeChange(active);
  }

  /** 关闭框选并清空选区；不触发 onCancel。 */
  clear(): void {
    this.setActive(false);
    this.options.clearRange();
  }

  /** 用户主动取消（Esc、点空白、关闭菜单）。 */
  cancel(): void {
    this.clear();
    this.options.onCancel();
  }

  private readonly handleKeyDown = (event: KeyboardEvent): void => {
    if (event.key === "Escape") {
      event.preventDefault();
      this.cancel();
    }
  };

  private readonly handlePointerDown = (event: PointerEvent): void => {
    if (!this.active || event.button !== 0) {
      return;
    }
    const bars = this.options.getBars();
    if (bars.length === 0) {
      return;
    }
    const index = this.indexAtClientX(event.clientX, bars.length);
    if (index === null) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    this.dragging = true;
    this.pointerId = event.pointerId;
    this.startIndex = index;
    this.currentIndex = index;
    this.options.capture.setPointerCapture(event.pointerId);
    this.updateBand();
  };

  private readonly handlePointerMove = (event: PointerEvent): void => {
    if (!this.dragging) {
      return;
    }
    const bars = this.options.getBars();
    const index = this.indexAtClientX(event.clientX, bars.length);
    if (index === null) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    this.currentIndex = index;
    this.updateBand();
  };

  private readonly handlePointerUp = (event: PointerEvent): void => {
    if (!this.dragging) {
      return;
    }
    const bars = this.options.getBars();
    const index = this.indexAtClientX(event.clientX, bars.length) ??
      this.currentIndex;
    event.preventDefault();
    event.stopPropagation();
    this.dragging = false;
    this.releasePointer();
    if (index === null || this.startIndex === null || bars.length === 0) {
      this.clear();
      return;
    }
    const from = Math.min(this.startIndex, index);
    const to = Math.max(this.startIndex, index);
    this.finalizeSelection(from, to);
  };

  private readonly handleClick = (event: MouseEvent): void => {
    if (!this.active || this.dragging) {
      return;
    }
    const bars = this.options.getBars();
    const index = this.indexAtClientX(event.clientX, bars.length);
    if (index === null) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    this.finalizeSelection(index, index);
  };

  private finalizeSelection(from: number, to: number): void {
    const bars = this.options.getBars();
    const startBar = bars[from];
    const endBar = bars[to];
    if (startBar === undefined || endBar === undefined) {
      this.clear();
      return;
    }
    const interval = this.options.getInterval();
    const step = intervalSeconds(interval);
    const selection: RangeSelection = {
      startIndex: from,
      endIndex: to,
      startTime: startBar.time,
      endTime: endBar.time,
      coverEndTime: endBar.time + step,
      bars: to - from + 1,
      interval,
    };
    this.startIndex = null;
    this.currentIndex = null;
    this.setActive(false);
    this.options.onSelect(selection);
  }

  private readonly handlePointerCancel = (): void => {
    if (!this.dragging) {
      return;
    }
    this.clear();
  };

  private indexAtClientX(clientX: number, length: number): number | null {
    if (length <= 0) {
      return null;
    }
    const rect = this.options.container.getBoundingClientRect();
    const x = clientX - rect.left;
    const logical = this.options.logicalAtX(x);
    if (logical === null) {
      return null;
    }
    return Math.min(length - 1, Math.max(0, Math.round(logical)));
  }

  private updateBand(): void {
    if (this.startIndex === null || this.currentIndex === null) {
      this.options.clearRange();
      return;
    }
    this.options.setRange(this.startIndex, this.currentIndex);
  }

  private releasePointer(): void {
    if (this.pointerId === null) {
      return;
    }
    if (this.options.capture.hasPointerCapture(this.pointerId)) {
      this.options.capture.releasePointerCapture(this.pointerId);
    }
    this.pointerId = null;
  }
}
