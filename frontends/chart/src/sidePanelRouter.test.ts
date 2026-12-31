/** 侧栏面板路由：一次只开一个面板，同步 hidden/active/aria 与生命周期回调。 */

import {
  SidePanelRouter,
  nextSidePanel,
  type OpenSidePanel,
} from "./sidePanelRouter.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`sidePanelRouter: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

interface FakeElement {
  hidden: boolean;
  readonly classes: Set<string>;
  readonly attrs: Map<string, string>;
  readonly listeners: Map<string, () => void>;
  classList: {
    toggle: (name: string, force?: boolean) => void;
  };
  setAttribute: (name: string, value: string) => void;
  addEventListener: (type: string, listener: () => void) => void;
  click: () => void;
}

function fakeElement(): FakeElement {
  const classes = new Set<string>();
  const attrs = new Map<string, string>();
  return {
    hidden: false,
    classes,
    attrs,
    listeners: new Map<string, () => void>(),
    classList: {
      toggle(name: string, force?: boolean): void {
        if (force === true) {
          classes.add(name);
        } else if (force === false) {
          classes.delete(name);
        } else if (classes.has(name)) {
          classes.delete(name);
        } else {
          classes.add(name);
        }
      },
    },
    setAttribute(name: string, value: string): void {
      attrs.set(name, value);
    },
    addEventListener(type: string, listener: () => void): void {
      this.listeners.set(type, listener);
    },
    click(): void {
      this.listeners.get("click")?.();
    },
  };
}

const names: OpenSidePanel[] = [
  "overview",
  "convergence",
  "patterns",
  "watchlist",
  "speed",
  "trading",
  "replay",
  "social",
];
const side = fakeElement();
const appRoot = fakeElement();
const tradingToggle = fakeElement();
const panels = Object.fromEntries(
  names.map((name) => [name, fakeElement()]),
) as Record<OpenSidePanel, FakeElement>;
const rails = Object.fromEntries(
  names.map((name) => [name, fakeElement()]),
) as Record<OpenSidePanel, FakeElement>;

const calls: string[] = [];
const router = new SidePanelRouter(
  {
    side: side as unknown as HTMLElement,
    appRoot: appRoot as unknown as HTMLElement,
    panels: Object.fromEntries(
      names.map((name) => [name, panels[name] as unknown as HTMLElement]),
    ) as Record<OpenSidePanel, HTMLElement>,
    rails: Object.fromEntries(
      names.map((name) => [name, rails[name] as unknown as HTMLElement]),
    ) as Record<OpenSidePanel, HTMLElement>,
    tradingToggle: tradingToggle as unknown as HTMLElement,
  },
  {
    onWatchlistOpen: () => calls.push("watchlist"),
    onPatternsOpen: () => calls.push("patterns"),
    onTradingActive: (active) => calls.push(`trading:${String(active)}`),
    onOverviewActive: (active) => calls.push(`overview:${String(active)}`),
    onConvergenceActive: (active) => calls.push(`convergence:${String(active)}`),
    onSocialActive: (active) => calls.push(`social:${String(active)}`),
    onReplayLeave: () => calls.push("replay-leave"),
    onTrendSpeedVisible: (visible) => calls.push(`speed:${String(visible)}`),
  },
);

assertEqual(nextSidePanel("none", "watchlist"), "watchlist", "首次点击应打开");
assertEqual(nextSidePanel("watchlist", "watchlist"), "none", "再次点击应收起");
assertEqual(nextSidePanel("watchlist", "patterns"), "patterns", "切换其他面板应直接打开");

router.show("watchlist");
assertEqual(router.current, "watchlist", "当前面板应为 watchlist");
assertEqual(side.hidden, false, "打开面板时侧栏可见");
assertEqual(side.classes.has("watchlist-active"), true, "侧栏带 watchlist-active");
assertEqual(panels.watchlist.hidden, false, "watchlist 面板可见");
assertEqual(panels.overview.hidden, true, "其他面板隐藏");
assertEqual(rails.watchlist.classes.has("active"), true, "对应 rail 高亮");
assertEqual(rails.watchlist.attrs.get("aria-expanded"), "true", "对应 rail aria-expanded");
assertEqual(rails.overview.attrs.get("aria-expanded"), "false", "其他 rail aria-expanded");
assertEqual(tradingToggle.classes.has("active"), false, "交易按钮不高亮");
assertEqual(calls.includes("watchlist"), true, "打开自选应触发刷新回调");
assertEqual(calls.includes("replay-leave"), true, "离开 replay 状态应中止回放");

router.toggle("watchlist");
assertEqual(router.current, "none", "再次 toggle 应收起");
assertEqual(side.hidden, true, "收起后侧栏隐藏");
assertEqual(panels.watchlist.hidden, true, "收起后 watchlist 面板隐藏");
assertEqual(rails.watchlist.attrs.get("aria-expanded"), "false", "收起后 aria-expanded=false");

calls.length = 0;
router.show("trading");
assertEqual(tradingToggle.classes.has("active"), true, "打开交易面板时按钮高亮");
assertEqual(calls.includes("trading:true"), true, "应启动交易面板");
assertEqual(calls.includes("trading:false"), false, "不应停止交易面板");

calls.length = 0;
router.show("social");
assertEqual(calls.includes("social:true"), true, "应启动发帖队列面板");
assertEqual(calls.includes("social:false"), false, "不应停止发帖队列面板");
assertEqual(side.classes.has("social-active"), true, "侧栏带 social-active");

calls.length = 0;
router.show("replay");
assertEqual(appRoot.classes.has("replay-panel-open"), true, "打开 replay 时 app 带 replay-panel-open");
assertEqual(calls.includes("replay-leave"), false, "当前就是 replay 时不应中止回放");
assertEqual(side.classes.has("replay-active"), true, "侧栏带 replay-active");

calls.length = 0;
router.show("none");
assertEqual(appRoot.classes.has("replay-panel-open"), false, "关闭 replay 时移除 app class");
assertEqual(calls.includes("replay-leave"), true, "关闭 replay 时应中止回放");

const closeButton = fakeElement();
router.bindTriggers([closeButton as unknown as HTMLElement]);
rails.watchlist.click();
assertEqual(router.current, "watchlist", "点击 rail 应打开对应面板");
rails.watchlist.click();
assertEqual(router.current, "none", "再次点击同一 rail 应收起");
rails.speed.click();
assertEqual(router.current, "speed", "点击其他 rail 应切换面板");
tradingToggle.click();
assertEqual(router.current, "trading", "点击交易按钮应切换到交易面板");
closeButton.click();
assertEqual(router.current, "none", "点击关闭按钮应收起侧栏");
