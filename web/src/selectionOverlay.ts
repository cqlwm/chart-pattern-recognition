/** 主图二维选区矩形：DOM 层绘制，按时间与价格定位并跟随图表重算。 */

export interface SelectionOverlayOptions {
  root: HTMLElement;
  timeToX: (time: number) => number | null;
  priceToY: (price: number) => number | null;
  barSpacing: () => number;
  subscribe: (callback: () => void) => () => void;
}

interface SelectionRect {
  fromTime: number;
  toTime: number;
  topPrice: number;
  bottomPrice: number;
}

export class SelectionOverlay {
  private readonly options: SelectionOverlayOptions;
  private state: SelectionRect | null = null;

  constructor(options: SelectionOverlayOptions) {
    this.options = options;
    options.subscribe(() => this.refresh());
  }

  show(
    fromTime: number,
    toTime: number,
    topPrice: number,
    bottomPrice: number,
  ): void {
    this.state = {
      fromTime: Math.min(fromTime, toTime),
      toTime: Math.max(fromTime, toTime),
      topPrice: Math.max(topPrice, bottomPrice),
      bottomPrice: Math.min(topPrice, bottomPrice),
    };
    this.refresh();
  }

  hide(): void {
    this.state = null;
    this.options.root.hidden = true;
  }

  private refresh(): void {
    const state = this.state;
    if (state === null) {
      return;
    }
    const halfBar = Math.max(0.5, this.options.barSpacing()) / 2;
    const fromX = this.options.timeToX(state.fromTime);
    const toX = this.options.timeToX(state.toTime);
    const left = fromX === null ? null : fromX - halfBar;
    const right = toX === null ? null : toX + halfBar;
    const top = this.options.priceToY(state.topPrice);
    const bottom = this.options.priceToY(state.bottomPrice);
    if (left === null || right === null || top === null || bottom === null) {
      this.options.root.hidden = true;
      return;
    }
    const parent = this.options.root.parentElement;
    const maxWidth = parent?.clientWidth ?? Number.POSITIVE_INFINITY;
    const maxHeight = parent?.clientHeight ?? Number.POSITIVE_INFINITY;
    const leftPx = Math.max(0, Math.min(maxWidth, Math.min(left, right)));
    const rightPx = Math.max(0, Math.min(maxWidth, Math.max(left, right)));
    const topPx = Math.max(0, Math.min(maxHeight, Math.min(top, bottom)));
    const bottomPx = Math.max(0, Math.min(maxHeight, Math.max(top, bottom)));
    this.options.root.style.left = `${Math.round(leftPx)}px`;
    this.options.root.style.top = `${Math.round(topPx)}px`;
    this.options.root.style.width = `${Math.max(1, Math.round(rightPx - leftPx))}px`;
    this.options.root.style.height = `${Math.max(1, Math.round(bottomPx - topPx))}px`;
    this.options.root.hidden = false;
  }
}
