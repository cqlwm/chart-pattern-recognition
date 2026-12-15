/** 界面反馈层：加载态、状态栏、错误条与 Toast 状态同步。 */

import { FeedbackUi, errorMessage } from "./feedback.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`feedback: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

interface FakeElement {
  textContent: string;
  hidden: boolean;
  disabled: boolean;
  readonly classes: Set<string>;
  classList: {
    add: (name: string) => void;
    remove: (name: string) => void;
    toggle: (name: string, force?: boolean) => void;
  };
}

function fakeElement(): FakeElement {
  const classes = new Set<string>();
  return {
    textContent: "",
    hidden: false,
    disabled: false,
    classes,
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
  };
}

interface Timer {
  callback: () => void;
  delayMs: number;
}

class FakeTimers {
  private nextId = 1;
  readonly pending = new Map<number, Timer>();

  setTimeout(callback: () => void, delayMs: number): number {
    const id = this.nextId++;
    this.pending.set(id, { callback, delayMs });
    return id;
  }

  clearTimeout(handle: number): void {
    this.pending.delete(handle);
  }

  fireAll(): void {
    const timers = [...this.pending.values()];
    this.pending.clear();
    for (const timer of timers) {
      timer.callback();
    }
  }
}

assertEqual(errorMessage(new Error("加载失败")), "加载失败", "Error 取 message");
assertEqual(errorMessage("纯文本错误"), "纯文本错误", "非 Error 直接转字符串");

const timers = new FakeTimers();
const submit = fakeElement();
const rangeTool = fakeElement();
const statusText = fakeElement();
const statusWrap = fakeElement();
const errorBox = fakeElement();
const toast = fakeElement();
let hasData = false;
const ui = new FeedbackUi(
  {
    submitButton: submit as unknown as HTMLButtonElement,
    rangeToolButton: rangeTool as unknown as HTMLButtonElement,
    statusText: statusText as unknown as HTMLElement,
    statusWrap: statusWrap as unknown as HTMLElement,
    errorBox: errorBox as unknown as HTMLElement,
    toast: toast as unknown as HTMLElement,
  },
  {
    hasData: () => hasData,
    setTimeout: (callback, delayMs) => timers.setTimeout(callback, delayMs),
    clearTimeout: (handle) => timers.clearTimeout(handle),
  },
);

assertEqual(ui.isLoading, false, "初始非加载态");
ui.setLoading(true);
assertEqual(ui.isLoading, true, "setLoading(true) 标记加载态");
assertEqual(submit.disabled, true, "加载时提交按钮禁用");
assertEqual(submit.textContent, "加载中…", "加载时按钮文案");
assertEqual(rangeTool.disabled, true, "加载时框选按钮禁用");
assertEqual(statusText.textContent, "加载中…", "加载时状态文案");
assertEqual(statusWrap.classes.has("busy"), true, "加载时状态栏 busy");
assertEqual(statusWrap.classes.has("error"), false, "加载时清除 error");

ui.setLoading(false);
assertEqual(ui.isLoading, false, "setLoading(false) 解除加载态");
assertEqual(submit.disabled, false, "结束后提交按钮可用");
assertEqual(submit.textContent, "加载", "结束后按钮文案恢复");
assertEqual(rangeTool.disabled, true, "无数据时框选按钮仍禁用");
hasData = true;
ui.setLoading(false);
assertEqual(rangeTool.disabled, false, "有数据且非加载时框选按钮可用");

ui.setStatus("已就绪");
assertEqual(statusText.textContent, "已就绪", "状态文本更新");
assertEqual(statusWrap.classes.has("busy"), false, "设置状态清除 busy");
assertEqual(statusWrap.classes.has("error"), false, "默认非错误态");
ui.setStatus("加载失败", true);
assertEqual(statusWrap.classes.has("error"), true, "错误状态添加 error");

ui.showError("网络错误");
assertEqual(errorBox.hidden, false, "showError 显示错误条");
assertEqual(errorBox.textContent, "网络错误", "showError 写入文本");
ui.hideError();
assertEqual(errorBox.hidden, true, "hideError 隐藏错误条");
assertEqual(errorBox.textContent, "", "hideError 清空文本");

ui.showToast("提示一");
assertEqual(toast.hidden, false, "showToast 显示提示");
assertEqual(toast.textContent, "提示一", "showToast 写入文本");
assertEqual(timers.pending.size, 1, "showToast 注册一个计时器");
ui.showToast("提示二");
assertEqual(timers.pending.size, 1, "连续 Toast 替换旧计时器");
timers.fireAll();
assertEqual(toast.hidden, true, "计时结束后隐藏提示");
