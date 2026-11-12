/** 图表右键菜单：复制光标处的价格与时间（UTC）。 */

import type { IChartApi, ISeriesApi, Time } from "lightweight-charts";

import { copyText } from "./clipboard";

export interface ChartContextMenuOptions {
  chart: IChartApi;
  candles: ISeriesApi<"Candlestick">;
  container: HTMLElement;
  notify: (message: string) => void;
}

interface MenuEntry {
  button: HTMLButtonElement;
  value: HTMLSpanElement;
  text: string | null;
}

export class ChartContextMenu {
  private readonly options: ChartContextMenuOptions;
  private readonly root: HTMLDivElement;
  private readonly priceEntry: MenuEntry;
  private readonly timeEntry: MenuEntry;

  constructor(options: ChartContextMenuOptions) {
    this.options = options;
    this.root = document.createElement("div");
    this.root.className = "chart-context-menu";
    this.root.hidden = true;
    this.root.setAttribute("role", "menu");
    this.root.setAttribute("aria-label", "图表操作");
    this.priceEntry = this.createEntry("价格");
    this.timeEntry = this.createEntry("时间");
    this.root.append(this.priceEntry.button, this.timeEntry.button);
    document.body.append(this.root);

    options.container.addEventListener("contextmenu", this.handleContextMenu);
    options.container.addEventListener("wheel", this.handleWheel, {
      passive: true,
    });
  }

  close(): void {
    if (this.root.hidden) {
      return;
    }
    this.root.hidden = true;
    this.setEntry(this.priceEntry, null);
    this.setEntry(this.timeEntry, null);
    document.removeEventListener("pointerdown", this.handleOutside, true);
    document.removeEventListener("keydown", this.handleKeyDown);
  }

  /** 光标处价格只取主图（pane 0）的行；时间只取时间轴覆盖的列。 */
  private readonly handleContextMenu = (event: MouseEvent): void => {
    event.preventDefault();
    const rect = this.options.container.getBoundingClientRect();
    const x = event.clientX - rect.left;
    const y = event.clientY - rect.top;
    const paneHeight = this.options.chart.panes()[0]?.getHeight() ?? 0;
    const price =
      y >= 0 && y <= paneHeight
        ? this.options.candles.coordinateToPrice(y)
        : null;
    const time =
      x >= 0 && x <= this.options.chart.timeScale().width()
        ? this.options.chart.timeScale().coordinateToTime(x)
        : null;

    if (price === null && time === null) {
      this.close();
      return;
    }

    this.setEntry(
      this.priceEntry,
      price === null ? null : this.options.candles.priceFormatter().format(price),
    );
    this.setEntry(this.timeEntry, time === null ? null : formatCopyTime(time));

    this.root.hidden = false;
    this.position(event.clientX, event.clientY);
    document.addEventListener("pointerdown", this.handleOutside, true);
    document.addEventListener("keydown", this.handleKeyDown);
  };

  /** 靠近视口右/下边缘时向左/上翻转，整体不越界。 */
  private position(clientX: number, clientY: number): void {
    const gap = 8;
    const width = this.root.offsetWidth;
    const height = this.root.offsetHeight;
    let left = clientX;
    let top = clientY;
    if (left + width > window.innerWidth - gap) {
      left = clientX - width;
    }
    if (top + height > window.innerHeight - gap) {
      top = clientY - height;
    }
    left = Math.max(gap, left);
    top = Math.max(gap, top);
    this.root.style.left = `${Math.round(left)}px`;
    this.root.style.top = `${Math.round(top)}px`;
  }

  private createEntry(name: string): MenuEntry {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chart-context-menu-item";
    button.setAttribute("role", "menuitem");

    const label = document.createElement("span");
    label.className = "chart-context-menu-label";
    label.textContent = `复制${name}`;
    const value = document.createElement("span");
    value.className = "chart-context-menu-value";
    button.append(label, value);

    const entry: MenuEntry = { button, value, text: null };
    button.addEventListener("click", () => {
      void this.copy(entry, name);
    });
    return entry;
  }

  private setEntry(entry: MenuEntry, text: string | null): void {
    entry.text = text;
    entry.button.disabled = text === null;
    entry.value.textContent = text ?? "—";
  }

  private async copy(entry: MenuEntry, name: string): Promise<void> {
    const text = entry.text;
    this.close();
    if (text === null) {
      return;
    }
    try {
      await copyText(text);
      this.options.notify(`已复制${name} ${text}`);
    } catch {
      this.options.notify("复制失败，请检查剪贴板权限");
    }
  }

  private readonly handleOutside = (event: PointerEvent): void => {
    const target = event.target;
    if (target instanceof Node && this.root.contains(target)) {
      return;
    }
    this.close();
  };

  private readonly handleKeyDown = (event: KeyboardEvent): void => {
    if (event.key === "Escape") {
      event.preventDefault();
      this.close();
    }
  };

  private readonly handleWheel = (): void => {
    this.close();
  };
}

/** 与图例读数的时间格式一致：`YYYY-MM-DD HH:MM UTC`。 */
function formatCopyTime(time: Time): string {
  if (typeof time === "number") {
    const iso = new Date(time * 1000).toISOString();
    return `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;
  }
  if (typeof time === "string") {
    return time;
  }
  const month = String(time.month).padStart(2, "0");
  const day = String(time.day).padStart(2, "0");
  return `${time.year}-${month}-${day}`;
}
