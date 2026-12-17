/** 自动刷新下拉菜单：开合、间隔选择、倒计时数字显示与刷新动画重播。 */

import {
  isAutoRefreshSeconds,
  type AutoRefreshSeconds,
} from "./autoRefresh.ts";

export interface AutoRefreshMenuElements {
  toggle: HTMLButtonElement;
  menu: HTMLElement;
  options: HTMLButtonElement[];
  countdown: HTMLElement;
}

export interface AutoRefreshMenuHost {
  isLocked(): boolean;
  onSelect: (seconds: AutoRefreshSeconds) => void;
}

export class AutoRefreshMenuController {
  private readonly elements: AutoRefreshMenuElements;
  private readonly host: AutoRefreshMenuHost;
  private selected: AutoRefreshSeconds = 0;

  constructor(elements: AutoRefreshMenuElements, host: AutoRefreshMenuHost) {
    this.elements = elements;
    this.host = host;
  }

  get isOpen(): boolean {
    return !this.elements.menu.hidden;
  }

  setOpen(open: boolean): void {
    const { menu, toggle } = this.elements;
    menu.hidden = !open;
    toggle.classList.toggle("active", open);
    toggle.setAttribute("aria-expanded", String(open));
  }

  /** 同步当前间隔的选中态与按钮高亮。 */
  setSelected(seconds: AutoRefreshSeconds): void {
    this.selected = seconds;
    const { options, toggle } = this.elements;
    const value = String(seconds);
    for (const option of options) {
      option.classList.toggle("active", option.dataset["autoRefresh"] === value);
    }
    toggle.classList.toggle("on", seconds > 0);
    toggle.title =
      seconds > 0 ? `每 ${seconds} 秒自动刷新 K 线` : "自动刷新已关闭";
  }

  /** 更新按钮上的倒计时数字；null 表示关闭、隐藏数字。 */
  setCountdown(seconds: number | null): void {
    const { countdown, toggle } = this.elements;
    if (seconds === null) {
      countdown.hidden = true;
      countdown.textContent = "";
      return;
    }
    countdown.hidden = false;
    countdown.textContent = `${seconds}s`;
    toggle.title = `每 ${this.selected} 秒自动刷新，${seconds} 秒后刷新`;
  }

  /** 重播按钮刷新动画：移除类、强制回流、再加类，确保每次刷新都能看到动画。 */
  playRefreshAnimation(): void {
    const { toggle } = this.elements;
    toggle.classList.remove("refreshing");
    void toggle.offsetWidth;
    toggle.classList.add("refreshing");
  }

  bindTriggers(doc: Document = document): void {
    const { toggle, menu, options } = this.elements;
    toggle.addEventListener("click", () => {
      this.setOpen(!this.isOpen);
    });
    for (const option of options) {
      option.addEventListener("click", () => {
        const raw = option.dataset["autoRefresh"];
        if (!this.host.isLocked() && raw !== undefined) {
          const seconds = Number(raw);
          if (isAutoRefreshSeconds(seconds)) {
            this.host.onSelect(seconds);
          }
        }
        this.setOpen(false);
      });
    }
    doc.addEventListener("pointerdown", (event) => {
      if (menu.hidden) {
        return;
      }
      const target = event.target;
      if (
        typeof target === "object" &&
        target !== null &&
        "nodeType" in target &&
        (menu.contains(target as Node) || toggle.contains(target as Node))
      ) {
        return;
      }
      this.setOpen(false);
    });
    doc.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !menu.hidden) {
        this.setOpen(false);
      }
    });
  }
}

