/** 主图二维框选：第一次单击定角点，移动鼠标预览，第二次单击定对角。 */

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
  /** 选区价格上/下沿；当前只用于矩形展示，不参与周期选择。 */
  highPrice: number;
  lowPrice: number;
}

export interface RangeSelectionOptions {
  container: HTMLElement;
  capture: HTMLElement;
  hint: HTMLElement;
  getBars: () => Bar[];
  getInterval: () => string;
  logicalAtX: (x: number) => number | null;
  priceAtY: (y: number) => number | null;
  setInteractionEnabled: (enabled: boolean) => void;
  setRect: (
    from: number,
    to: number,
    topPrice: number,
    bottomPrice: number,
  ) => void;
  clearRange: () => void;
  onSelect: (selection: RangeSelection) => void;
  onCancel: () => void;
  onModeChange: (active: boolean) => void;
}

const DEFAULT_HINT = "单击选择第一个角点，移动鼠标，再次单击完成 · Esc 取消";
const SECOND_HINT = "移动鼠标调整方框，再次单击确定对角 · Esc 取消";

export class RangeSelectionController {
  private readonly options: RangeSelectionOptions;
  private active = false;
  private anchorIndex: number | null = null;
  private anchorPrice: number | null = null;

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
      this.anchorIndex = null;
      this.anchorPrice = null;
      this.options.container.classList.add("range-selecting");
      this.options.capture.hidden = false;
      this.options.hint.hidden = false;
      this.options.hint.textContent = DEFAULT_HINT;
      this.options.setInteractionEnabled(false);
      // 透明捕获层盖住图表，点击/移动完全绕开 lightweight-charts 的指针处理。
      this.options.capture.addEventListener("click", this.handleClick);
      this.options.capture.addEventListener(
        "pointermove",
        this.handlePointerMove,
      );
      document.addEventListener("keydown", this.handleKeyDown);
    } else {
      this.options.container.classList.remove("range-selecting");
      this.options.capture.hidden = true;
      this.options.hint.hidden = true;
      this.options.setInteractionEnabled(true);
      this.options.capture.removeEventListener("click", this.handleClick);
      this.options.capture.removeEventListener(
        "pointermove",
        this.handlePointerMove,
      );
      document.removeEventListener("keydown", this.handleKeyDown);
      this.anchorIndex = null;
      this.anchorPrice = null;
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

  private readonly handleClick = (event: MouseEvent): void => {
    if (!this.active) {
      return;
    }
    const bars = this.options.getBars();
    if (bars.length === 0) {
      return;
    }
    const x = this.eventX(event);
    const index = this.indexAtX(x, bars.length);
    const price = this.priceAtY(this.eventY(event));
    if (index === null || price === null) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();

    if (this.anchorIndex === null || this.anchorPrice === null) {
      this.anchorIndex = index;
      this.anchorPrice = price;
      this.options.setRect(index, index, price, price);
      this.options.hint.textContent = SECOND_HINT;
      return;
    }

    this.finalizeSelection(index, price);
  };

  private readonly handlePointerMove = (event: PointerEvent): void => {
    if (
      !this.active ||
      this.anchorIndex === null ||
      this.anchorPrice === null
    ) {
      return;
    }
    const bars = this.options.getBars();
    const x = this.eventX(event);
    const index = this.indexAtX(x, bars.length);
    const price = this.priceAtY(this.eventY(event));
    if (index === null || price === null) {
      return;
    }
    this.options.setRect(
      this.anchorIndex,
      index,
      Math.max(this.anchorPrice, price),
      Math.min(this.anchorPrice, price),
    );
  };

  private finalizeSelection(index: number, price: number): void {
    const bars = this.options.getBars();
    const anchorIndex = this.anchorIndex;
    const anchorPrice = this.anchorPrice;
    if (anchorIndex === null || anchorPrice === null) {
      return;
    }
    const from = Math.min(anchorIndex, index);
    const to = Math.max(anchorIndex, index);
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
      highPrice: Math.max(anchorPrice, price),
      lowPrice: Math.min(anchorPrice, price),
    };
    this.options.setRect(
      selection.startIndex,
      selection.endIndex,
      selection.highPrice,
      selection.lowPrice,
    );
    this.setActive(false);
    this.options.onSelect(selection);
  }

  /**
   * 真实鼠标用 clientX/clientY；部分自动化/合成 click 只填 offsetX/offsetY，
   * 此时 clientX/clientY 为 0，退回 offset 坐标。
   */
  private eventX(event: MouseEvent | PointerEvent): number {
    const rect = this.options.capture.getBoundingClientRect();
    return event.clientX !== 0 ? event.clientX - rect.left : event.offsetX;
  }

  private eventY(event: MouseEvent | PointerEvent): number {
    const rect = this.options.capture.getBoundingClientRect();
    return event.clientY !== 0 ? event.clientY - rect.top : event.offsetY;
  }

  private indexAtX(x: number, length: number): number | null {
    if (length <= 0) {
      return null;
    }
    const logical = this.options.logicalAtX(x);
    if (logical === null) {
      return null;
    }
    return Math.min(length - 1, Math.max(0, Math.round(logical)));
  }

  private priceAtY(y: number): number | null {
    return this.options.priceAtY(y);
  }

  private readonly handleKeyDown = (event: KeyboardEvent): void => {
    if (event.key === "Escape") {
      event.preventDefault();
      this.cancel();
    }
  };
}
