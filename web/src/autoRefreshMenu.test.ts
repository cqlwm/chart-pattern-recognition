/** 自动刷新下拉菜单：开合、间隔选择、倒计时显示与刷新动画重播。 */

import { AutoRefreshMenuController } from "./autoRefreshMenu.ts";
import type { AutoRefreshSeconds } from "./autoRefresh.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`autoRefreshMenu: ${message}`);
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
  title: string;
  textContent: string;
  readonly classes: Set<string>;
  readonly attrs: Map<string, string>;
  readonly dataset: Record<string, string>;
  readonly listeners: Map<string, (event: unknown) => void>;
  reflows: number;
  readonly offsetWidth: number;
  classList: {
    add: (name: string) => void;
    remove: (name: string) => void;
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
  const element: FakeElement = {
    hidden: false,
    title: "",
    textContent: "",
    classes,
    attrs,
    dataset: {},
    listeners,
    reflows: 0,
    get offsetWidth(): number {
      element.reflows += 1;
      return 120;
    },
    classList: {
      add(name: string): void {
        classes.add(name);
      },
      remove(name: string): void {
        classes.delete(name);
      },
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
  return element;
}

function fakeDoc(): FakeElement {
  return fakeElement();
}

const toggle = fakeElement();
const menu = fakeElement();
const countdown = fakeElement();
const option30 = fakeElement();
option30.dataset["autoRefresh"] = "30";
const option60 = fakeElement();
option60.dataset["autoRefresh"] = "60";
const optionOff = fakeElement();
optionOff.dataset["autoRefresh"] = "0";
const optionInvalid = fakeElement();
optionInvalid.dataset["autoRefresh"] = "15";
const options = [option30, option60, optionOff, optionInvalid];
const doc = fakeDoc();

const events: string[] = [];
let locked = false;
const controller = new AutoRefreshMenuController(
  {
    toggle: toggle as unknown as HTMLButtonElement,
    menu: menu as unknown as HTMLElement,
    options: options as unknown as HTMLButtonElement[],
    countdown: countdown as unknown as HTMLElement,
  },
  {
    isLocked: () => locked,
    onSelect: (seconds: AutoRefreshSeconds) => {
      events.push(`select:${seconds}`);
    },
  },
);

// 菜单开合。
controller.setOpen(true);
assertEqual(menu.hidden, false, "setOpen(true) 显示菜单");
assertEqual(toggle.classes.has("active"), true, "打开时按钮高亮");
assertEqual(toggle.attrs.get("aria-expanded"), "true", "打开时 aria-expanded=true");
controller.setOpen(false);
assertEqual(menu.hidden, true, "setOpen(false) 隐藏菜单");
assertEqual(toggle.attrs.get("aria-expanded"), "false", "关闭时 aria-expanded=false");

// 选中态高亮。
controller.setSelected(30);
assertEqual(option30.classes.has("active"), true, "30 秒选项高亮");
assertEqual(option60.classes.has("active"), false, "60 秒选项不高亮");
assertEqual(optionOff.classes.has("active"), false, "不刷新选项不高亮");
assertEqual(toggle.classes.has("on"), true, "启用时按钮为高亮态");
assertEqual(toggle.title, "每 30 秒自动刷新 K 线", "启用时更新提示");

controller.setSelected(0);
assertEqual(option30.classes.has("active"), false, "切到不刷新后 30 秒取消高亮");
assertEqual(optionOff.classes.has("active"), true, "不刷新选项高亮");
assertEqual(toggle.classes.has("on"), false, "不刷新时按钮不高亮");
assertEqual(toggle.title, "自动刷新已关闭", "关闭时更新提示");

// 倒计时数字。
controller.setSelected(60);
controller.setCountdown(60);
assertEqual(countdown.hidden, false, "倒计时显示");
assertEqual(countdown.textContent, "60s", "倒计时文本为 60s");
controller.setCountdown(59);
assertEqual(countdown.textContent, "59s", "倒计时逐秒更新");
assertEqual(toggle.title, "每 60 秒自动刷新，59 秒后刷新", "倒计时写入提示");
controller.setCountdown(null);
assertEqual(countdown.hidden, true, "关闭后隐藏倒计时");
assertEqual(countdown.textContent, "", "关闭后清空倒计时文本");

// 刷新动画：每次触发都移除类、强制回流、重新加类以重播。
toggle.classes.add("refreshing");
controller.playRefreshAnimation();
assertEqual(toggle.classes.has("refreshing"), true, "播放后保留动画类");
assert(toggle.reflows >= 1, "重播前应强制回流");
const reflowsBefore = toggle.reflows;
controller.playRefreshAnimation();
assert(toggle.reflows > reflowsBefore, "再次播放应再次强制回流");

// 触发绑定：开合、选择、非法值、锁定。
controller.bindTriggers(doc as unknown as Document);
toggle.emit("click");
assertEqual(menu.hidden, false, "点击按钮打开菜单");
toggle.emit("click");
assertEqual(menu.hidden, true, "再次点击关闭菜单");

toggle.emit("click");
option60.emit("click");
assertEqual(events.includes("select:60"), true, "选择 60 秒触发回调");
assertEqual(menu.hidden, true, "选择后关闭菜单");

events.length = 0;
toggle.emit("click");
optionInvalid.emit("click");
assertEqual(events.length, 0, "非法间隔不触发回调");
assertEqual(menu.hidden, true, "点击非法选项仍关闭菜单");

toggle.emit("click");
optionOff.emit("click");
assertEqual(events.includes("select:0"), true, "选择不刷新触发回调");

events.length = 0;
locked = true;
toggle.emit("click");
option30.emit("click");
assertEqual(events.length, 0, "锁定状态不触发回调");
assertEqual(menu.hidden, true, "锁定状态仍关闭菜单");
locked = false;

// 外部点击与 Escape 关闭，菜单内部点击不关闭。
toggle.emit("click");
doc.emit("pointerdown", { target: {} });
assertEqual(menu.hidden, true, "点击外部关闭菜单");

toggle.emit("click");
const inside = { nodeType: 1 };
menu.setChild(inside);
doc.emit("pointerdown", { target: inside });
assertEqual(menu.hidden, false, "点击菜单内部不关闭");

doc.emit("keydown", { key: "Escape" });
assertEqual(menu.hidden, true, "Escape 关闭菜单");