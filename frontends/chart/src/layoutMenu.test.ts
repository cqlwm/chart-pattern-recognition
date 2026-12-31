/** 布局菜单：菜单开合、布局切换、同步开关与外部点击关闭。 */

import { LayoutMenuController } from "./layoutMenu.ts";
import type { LayoutId } from "./layout.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`layoutMenu: ${message}`);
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
  checked: boolean;
  readonly classes: Set<string>;
  readonly attrs: Map<string, string>;
  readonly dataset: Record<string, string>;
  readonly listeners: Map<string, (event: unknown) => void>;
  classList: {
    toggle: (name: string, force?: boolean) => void;
  };
  setAttribute: (name: string, value: string) => void;
  addEventListener: (type: string, listener: (event: unknown) => void) => void;
  contains: (target: unknown) => boolean;
  emit: (type: string, event?: unknown) => void;
  setChild: (value: unknown) => void;
}

function fakeElement(): FakeElement {
  const classes = new Set<string>();
  const attrs = new Map<string, string>();
  const listeners = new Map<string, (event: unknown) => void>();
  let child: unknown = null;
  return {
    hidden: false,
    checked: false,
    classes,
    attrs,
    dataset: {},
    listeners,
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
    addEventListener(type: string, listener: (event: unknown) => void): void {
      listeners.set(type, listener);
    },
    contains(target: unknown): boolean {
      return target === child || target === this;
    },
    emit(type: string, event: unknown = {}): void {
      listeners.get(type)?.(event);
    },
    setChild(value: unknown): void {
      child = value;
    },
  };
}

function fakeDoc(): FakeElement {
  return fakeElement();
}

const toggle = fakeElement();
const menu = fakeElement();
const syncCrosshair = fakeElement();
const syncTime = fakeElement();
const buttonOne = fakeElement();
buttonOne.dataset["layout"] = "2x2";
const buttonInvalid = fakeElement();
buttonInvalid.dataset["layout"] = "9x9";
const buttons = [buttonOne, buttonInvalid];
const doc = fakeDoc();

const events: string[] = [];
let locked = false;
let layout = "2x2";
let sync = { crosshair: true, timeRange: false };
const controller = new LayoutMenuController(
  {
    toggle: toggle as unknown as HTMLButtonElement,
    menu: menu as unknown as HTMLElement,
    buttons: buttons as unknown as HTMLButtonElement[],
    syncCrosshair: syncCrosshair as unknown as HTMLInputElement,
    syncTime: syncTime as unknown as HTMLInputElement,
  },
  {
    currentLayout: () => layout,
    syncState: () => sync,
    isLocked: () => locked,
    onLayout: (next: LayoutId) => {
      layout = next;
      events.push(`layout:${next}`);
    },
    onSync: (patch) => {
      sync = { ...sync, ...patch };
      events.push(`sync:${JSON.stringify(patch)}`);
    },
  },
);

controller.setOpen(true);
assertEqual(menu.hidden, false, "setOpen(true) 显示菜单");
assertEqual(toggle.classes.has("active"), true, "打开时按钮高亮");
assertEqual(toggle.attrs.get("aria-expanded"), "true", "打开时 aria-expanded=true");
controller.setOpen(false);
assertEqual(menu.hidden, true, "setOpen(false) 隐藏菜单");
assertEqual(toggle.attrs.get("aria-expanded"), "false", "关闭时 aria-expanded=false");

controller.update();
assertEqual(buttonOne.classes.has("active"), true, "当前布局按钮高亮");
assertEqual(buttonInvalid.classes.has("active"), false, "非当前布局按钮不高亮");
assertEqual(syncCrosshair.checked, true, "同步十字线状态同步");
assertEqual(syncTime.checked, false, "同步时间状态同步");

controller.bindTriggers(doc as unknown as Document);
toggle.emit("click");
assertEqual(menu.hidden, false, "点击按钮打开菜单");
toggle.emit("click");
assertEqual(menu.hidden, true, "再次点击关闭菜单");

toggle.emit("click");
buttonOne.emit("click");
assertEqual(events.includes("layout:2x2"), true, "有效布局回调触发");
assertEqual(menu.hidden, true, "选择布局后关闭菜单");

events.length = 0;
toggle.emit("click");
buttonInvalid.emit("click");
assertEqual(events.length, 0, "非法布局不触发回调");
assertEqual(menu.hidden, true, "点击非法布局仍关闭菜单");

locked = true;
toggle.emit("click");
buttonOne.emit("click");
assertEqual(events.length, 0, "锁定状态不触发布局回调");
assertEqual(menu.hidden, true, "锁定状态仍关闭菜单");
locked = false;

syncCrosshair.emit("change");
assertEqual(sync.crosshair, true, "同步十字线开关回调");
assertEqual(events.some((item) => item.includes('"crosshair":true')), true, "记录同步十字线");
syncTime.checked = true;
syncTime.emit("change");
assertEqual(sync.timeRange, true, "同步时间开关回调");

toggle.emit("click");
const outside = {};
doc.emit("pointerdown", { target: outside });
assertEqual(menu.hidden, true, "点击外部关闭菜单");

toggle.emit("click");
const inside = { nodeType: 1 };
menu.setChild(inside);
doc.emit("pointerdown", { target: inside });
assertEqual(menu.hidden, false, "点击菜单内部不关闭");

doc.emit("keydown", { key: "Escape" });
assertEqual(menu.hidden, true, "Escape 关闭菜单");
