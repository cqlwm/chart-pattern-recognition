/** 页面元素查询表：集中声明主文件所需 DOM，选择器不重复且覆盖关键入口。 */

import { queryAppElements } from "./elements.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`elements: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

const requested: string[] = [];
const fakeRoot = {
  querySelector<T extends Element>(selector: string): T | null {
    requested.push(selector);
    return {} as T;
  },
  querySelectorAll<T extends Element>(selector: string): T[] {
    requested.push(selector);
    return [] as unknown as T[];
  },
} as unknown as Document;

const elements = queryAppElements(fakeRoot);
assert(requested.length >= 85, "覆盖主文件全部页面元素查询");
assert(
  new Set(requested).size === requested.length,
  "选择器不重复查询",
);
assertEqual(elements.sideCloseButtons.length, 0, "关闭按钮按选择器批量收集");

const expectedSelectors = [
  "#controls",
  "#chart-grid",
  ".side-close",
  ".workspace",
];
for (const selector of expectedSelectors) {
  assert(
    requested.includes(selector),
    `应查询关键元素 ${selector}`,
  );
}

{
  let message = "";
  try {
    queryAppElements({
      querySelector: () => null,
      querySelectorAll: () => [],
    } as unknown as Document);
  } catch (error) {
    message = error instanceof Error ? error.message : String(error);
  }
  assertEqual(
    message,
    "页面缺少元素：#controls",
    "缺失第一个关键元素时抛出可读错误",
  );
}
