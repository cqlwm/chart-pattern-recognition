/** 布局菜单：菜单开合、布局切换、同步开关与外部点击关闭。 */

import { requireElement } from "./dom.ts";
import { isLayoutId, type LayoutId } from "./layout.ts";

export interface LayoutMenuElements {
  toggle: HTMLButtonElement;
  menu: HTMLElement;
  buttons: HTMLButtonElement[];
  syncCrosshair: HTMLInputElement;
  syncTime: HTMLInputElement;
}

export interface LayoutMenuHost {
  currentLayout(): string;
  syncState(): { crosshair: boolean; timeRange: boolean };
  isLocked(): boolean;
  onLayout: (layout: LayoutId) => void;
  onSync: (patch: { crosshair?: boolean; timeRange?: boolean }) => void;
}

export class LayoutMenuController {
  private readonly elements: LayoutMenuElements;
  private readonly host: LayoutMenuHost;

  constructor(elements: LayoutMenuElements, host: LayoutMenuHost) {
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

  update(): void {
    const { buttons, syncCrosshair, syncTime } = this.elements;
    for (const button of buttons) {
      button.classList.toggle(
        "active",
        button.dataset["layout"] === this.host.currentLayout(),
      );
    }
    const sync = this.host.syncState();
    syncCrosshair.checked = sync.crosshair;
    syncTime.checked = sync.timeRange;
  }

  bindTriggers(doc: Document = document): void {
    const { toggle, menu, buttons, syncCrosshair, syncTime } = this.elements;
    toggle.addEventListener("click", () => {
      this.setOpen(!this.isOpen);
    });
    for (const button of buttons) {
      button.addEventListener("click", () => {
        if (!this.host.isLocked()) {
          const layout = button.dataset["layout"];
          if (layout !== undefined && isLayoutId(layout)) {
            this.host.onLayout(layout);
            this.update();
          }
        }
        this.setOpen(false);
      });
    }
    syncCrosshair.addEventListener("change", () => {
      this.host.onSync({ crosshair: syncCrosshair.checked });
    });
    syncTime.addEventListener("change", () => {
      this.host.onSync({ timeRange: syncTime.checked });
    });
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

export function createLayoutMenu(host: LayoutMenuHost): LayoutMenuController {
  const toggle = requireElement<HTMLButtonElement>("#layout-toggle");
  const menu = requireElement<HTMLElement>("#layout-menu");
  const controller = new LayoutMenuController(
    {
      toggle,
      menu,
      buttons: Array.from(
        menu.querySelectorAll<HTMLButtonElement>("[data-layout]"),
      ),
      syncCrosshair: requireElement<HTMLInputElement>("#sync-crosshair"),
      syncTime: requireElement<HTMLInputElement>("#sync-time"),
    },
    host,
  );
  controller.bindTriggers();
  return controller;
}
