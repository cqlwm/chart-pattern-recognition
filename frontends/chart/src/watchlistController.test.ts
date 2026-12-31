/** 自选列表展示格式：价格位数、涨跌幅符号与按钮文案。 */

import {
  WatchlistController,
  formatQuoteChange,
  formatQuotePrice,
  watchlistAddLabel,
} from "./watchlistController.ts";

function assertEqual<T>(actual: T, expected: T, message: string): void {
  if (actual !== expected) {
    throw new Error(`${message}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

assertEqual(formatQuotePrice(1234.567), "1,234.57", "千元以上保留两位");
assertEqual(formatQuotePrice(12.3456), "12.346", "1-1000 保留三位");
assertEqual(formatQuotePrice(0.012345), "0.0123", "0.01-1 保留四位");
assertEqual(formatQuotePrice(0.00012345), "0.000123", "小于 0.01 保留六位");
assertEqual(formatQuoteChange(0.0123), "+1.23%", "正涨跌幅带 +");
assertEqual(formatQuoteChange(-0.015), "-1.50%", "负涨跌幅带 -");
assertEqual(formatQuoteChange(0), "+0.00%", "零涨跌幅保持原符号规则");
assertEqual(watchlistAddLabel(true), "已添加", "已自选按钮文案");
assertEqual(watchlistAddLabel(false), "+ 当前", "未自选按钮文案");


interface FakeButton {
  disabled: boolean;
  textContent: string;
  hidden: boolean;
  readonly listeners: Map<string, () => void>;
  addEventListener: (type: string, listener: () => void) => void;
  click: () => void;
}

function fakeButton(): FakeButton {
  return {
    disabled: false,
    textContent: "",
    hidden: false,
    listeners: new Map<string, () => void>(),
    addEventListener(type: string, listener: () => void): void {
      this.listeners.set(type, listener);
    },
    click(): void {
      this.listeners.get("click")?.();
    },
  };
}

async function runTriggerTest(): Promise<void> {
  const elements = {
    count: fakeButton(),
    head: fakeButton(),
    list: { replaceChildren: () => undefined } as unknown as HTMLUListElement,
    empty: fakeButton(),
    add: fakeButton(),
    refresh: fakeButton(),
  };
  const notices: string[] = [];
  let quoteRequests = 0;
  const controller = new WatchlistController(
    {
      count: elements.count as unknown as HTMLElement,
      head: elements.head as unknown as HTMLElement,
      list: elements.list,
      empty: elements.empty as unknown as HTMLElement,
      add: elements.add as unknown as HTMLButtonElement,
      refresh: elements.refresh as unknown as HTMLButtonElement,
    },
    {
      currentInstrument: () => null,
      onSelect: () => undefined,
      notify: (message) => notices.push(message),
      fetchQuotes: async () => {
        quoteRequests += 1;
        return [];
      },
    },
  );
  controller.bindTriggers();
  elements.add.click();
  assertEqual(notices[0], "请先加载一个交易对", "未加载标的时点击添加应提示");
  elements.refresh.click();
  await Promise.resolve();
  assertEqual(elements.refresh.disabled, false, "刷新结束后按钮恢复可用");
  assertEqual(quoteRequests >= 1, true, "点击刷新应强制拉取行情");
}

await runTriggerTest();
