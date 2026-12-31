/** 侧栏面板路由：一次只开一个面板，统一同步 hidden/active/aria 与面板生命周期。 */

export type SidePanel =
  | "overview"
  | "convergence"
  | "patterns"
  | "watchlist"
  | "speed"
  | "trading"
  | "replay"
  | "social"
  | "none";

export type OpenSidePanel = Exclude<SidePanel, "none">;

export interface SidePanelElements {
  side: HTMLElement;
  appRoot: HTMLElement;
  panels: Record<OpenSidePanel, HTMLElement>;
  rails: Record<OpenSidePanel, HTMLElement>;
  tradingToggle: HTMLElement;
}

export interface SidePanelHooks {
  onWatchlistOpen: () => void;
  onPatternsOpen: () => void;
  onTradingActive: (active: boolean) => void;
  onOverviewActive: (active: boolean) => void;
  onConvergenceActive: (active: boolean) => void;
  onSocialActive: (active: boolean) => void;
  onReplayLeave: () => void;
  onTrendSpeedVisible: (visible: boolean) => void;
}

const PANEL_NAMES: readonly OpenSidePanel[] = [
  "overview",
  "convergence",
  "patterns",
  "watchlist",
  "speed",
  "trading",
  "replay",
  "social",
];

const SIDE_CLASS_PANELS = [
  "watchlist",
  "trading",
  "replay",
  "overview",
  "convergence",
  "social",
] as const satisfies readonly OpenSidePanel[];

export function nextSidePanel(
  current: SidePanel,
  target: OpenSidePanel,
): SidePanel {
  return current === target ? "none" : target;
}

export class SidePanelRouter {
  private currentPanel: SidePanel = "none";

  private readonly elements: SidePanelElements;
  private readonly hooks: SidePanelHooks;

  constructor(elements: SidePanelElements, hooks: SidePanelHooks) {
    this.elements = elements;
    this.hooks = hooks;
  }

  get current(): SidePanel {
    return this.currentPanel;
  }

  show(next: SidePanel): void {
    this.currentPanel = next;
    const { side, appRoot, panels, rails, tradingToggle } = this.elements;
    side.hidden = next === "none";
    for (const name of SIDE_CLASS_PANELS) {
      side.classList.toggle(`${name}-active`, next === name);
    }
    appRoot.classList.toggle("replay-panel-open", next === "replay");
    for (const name of PANEL_NAMES) {
      panels[name].hidden = next !== name;
      rails[name].classList.toggle("active", next === name);
      rails[name].setAttribute("aria-expanded", String(next === name));
    }
    tradingToggle.classList.toggle("active", next === "trading");
    this.hooks.onTrendSpeedVisible(next === "speed");
    if (next === "watchlist") {
      this.hooks.onWatchlistOpen();
    }
    if (next === "patterns") {
      this.hooks.onPatternsOpen();
    }
    this.hooks.onTradingActive(next === "trading");
    this.hooks.onOverviewActive(next === "overview");
    this.hooks.onConvergenceActive(next === "convergence");
    this.hooks.onSocialActive(next === "social");
    if (next !== "replay") {
      this.hooks.onReplayLeave();
    }
  }

  toggle(target: OpenSidePanel): void {
    this.show(nextSidePanel(this.currentPanel, target));
  }

  /** 绑定侧栏按钮：各 rail 与交易按钮切换对应面板，关闭按钮收起侧栏。 */
  bindTriggers(closeButtons: Iterable<HTMLElement> = []): void {
    for (const name of PANEL_NAMES) {
      this.elements.rails[name].addEventListener("click", () => {
        this.toggle(name);
      });
    }
    this.elements.tradingToggle.addEventListener("click", () => {
      this.toggle("trading");
    });
    for (const button of closeButtons) {
      button.addEventListener("click", () => this.show("none"));
    }
  }
}
