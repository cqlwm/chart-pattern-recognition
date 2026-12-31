/** 图例视图：按行模型渲染、只读更新活动面板读数、清空空数据占位。 */

import {
  LegendView,
  type LegendDocument,
  type LegendRowModel,
} from "./legendView.ts";
import type { ChartPane } from "./chartWorkspace.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`legendView: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

class FakeNode {
  readonly tag: string;
  className = "";
  textContent = "";
  hidden = false;
  title = "";
  type = "";
  innerHTML = "";
  readonly style: Record<string, string> = {};
  children: FakeNode[] = [];
  readonly attrs = new Map<string, string>();
  readonly listeners = new Map<
    string,
    Array<(event?: { stopPropagation(): void }) => void>
  >();
  readonly classes = new Set<string>();
  readonly classList = {
    add: (name: string): void => {
      this.classes.add(name);
    },
    toggle: (name: string, force?: boolean): void => {
      if (force === true) {
        this.classes.add(name);
      } else if (force === false) {
        this.classes.delete(name);
      } else if (this.classes.has(name)) {
        this.classes.delete(name);
      } else {
        this.classes.add(name);
      }
    },
    contains: (name: string): boolean => this.classes.has(name),
  };

  constructor(tag: string) {
    this.tag = tag;
  }

  append(...nodes: FakeNode[]): void {
    this.children.push(...nodes);
  }

  replaceChildren(...nodes: FakeNode[]): void {
    this.children = [...nodes];
  }

  setAttribute(name: string, value: string): void {
    this.attrs.set(name, value);
  }

  addEventListener(
    type: string,
    listener: (event?: { stopPropagation(): void }) => void,
  ): void {
    const list = this.listeners.get(type) ?? [];
    list.push(listener);
    this.listeners.set(type, list);
  }

  click(): { stopped: boolean } {
    let stopped = false;
    const event = {
      stopPropagation(): void {
        stopped = true;
      },
    };
    for (const listener of this.listeners.get("click") ?? []) {
      listener(event);
    }
    return { stopped };
  }

  findAll(className: string): FakeNode[] {
    const result: FakeNode[] = [];
    const visit = (node: FakeNode): void => {
      if (node.className.split(" ").includes(className)) {
        result.push(node);
      }
      for (const child of node.children) {
        visit(child);
      }
    };
    visit(this);
    return result;
  }
}

function fakeDocument(): { document: LegendDocument; created: FakeNode[] } {
  const created: FakeNode[] = [];
  return {
    created,
    document: {
      createElement(tag: string): HTMLElement {
        const node = new FakeNode(tag);
        created.push(node);
        return node as unknown as HTMLElement;
      },
    } as unknown as LegendDocument,
  };
}

interface FakePane {
  pane: ChartPane;
  legendEl: FakeNode;
  refreshReadoutsCount: number;
}

function fakePane(id: string): FakePane {
  const legendEl = new FakeNode("div");
  const state = {
    id,
    legendEl: legendEl as unknown as HTMLElement,
    view: {
      refreshReadouts(): void {
        state.refreshReadoutsCount += 1;
      },
    },
    refreshReadoutsCount: 0,
  };
  return {
    pane: state as unknown as ChartPane,
    legendEl,
    get refreshReadoutsCount(): number {
      return state.refreshReadoutsCount;
    },
    set refreshReadoutsCount(value: number) {
      state.refreshReadoutsCount = value;
    },
  };
}

function makeRow(overrides: Partial<LegendRowModel> = {}): LegendRowModel {
  return {
    key: "indicator:ind-1",
    valueHostKey: "ind-1",
    color: "#58a6ff",
    name: "AlphaTrend",
    meta: "周期 8 · ATR 倍数 1",
    visible: true,
    active: false,
    warning: false,
    onMain: () => {},
    onToggle: () => {},
    onSettings: () => {},
    onRemove: () => {},
    ...overrides,
  };
}

{
  const active = fakePane("active");
  const other = fakePane("other");
  const doc = fakeDocument();
  const view = new LegendView(
    {
      activePane: () => active.pane,
      visiblePanes: () => [active.pane, other.pane],
    },
    doc.document,
  );
  let toggles = 0;
  let settings = 0;
  let removes = 0;
  let mains = 0;
  const first = makeRow({
    onMain: () => {
      mains += 1;
    },
    onToggle: () => {
      toggles += 1;
    },
    onSettings: () => {
      settings += 1;
    },
    onRemove: () => {
      removes += 1;
    },
  });
  const second = makeRow({
    key: "strategy:smc",
    valueHostKey: undefined,
    color: "#f0b90b",
    name: "SMC",
    meta: "运行中…",
    visible: false,
    active: true,
    warning: true,
  });
  other.legendEl.append(new FakeNode("div"));

  view.render([first, second]);
  assertEqual(active.legendEl.children.length, 2, "活动面板渲染两行图例");
  assertEqual(other.legendEl.children.length, 0, "非活动面板图例被清空");
  assertEqual(active.refreshReadoutsCount, 1, "渲染后刷新读数");

  const rows = active.legendEl.children;
  assert(rows[0]?.className.includes("legend-row") === true, "行元素使用 legend-row");
  assert(rows[0]?.classes.has("is-hidden") === false, "可见行不加 is-hidden");
  assert(rows[1]?.classes.has("is-hidden") === true, "隐藏行加 is-hidden");
  assert(rows[1]?.classes.has("is-active") === true, "选中行加 is-active");
  assert(rows[1]?.classes.has("has-warning") === true, "错误行加 has-warning");

  const main = rows[0]?.children[0];
  assertEqual(main?.className, "legend-main", "主按钮为 legend-main");
  const dot = main?.children[0];
  assertEqual(dot?.style["background"], "#58a6ff", "颜色点使用实例颜色");
  const name = main?.children[1];
  assertEqual(name?.textContent, "AlphaTrend", "名称写入 legend-name");
  const meta = main?.children[2];
  assertEqual(meta?.textContent, "周期 8 · ATR 倍数 1", "参数摘要写入 legend-meta");
  const valueHost = main?.children[3];
  assertEqual(valueHost?.className, "legend-value", "读数宿主在行主区域末尾");
  assertEqual(valueHost?.hidden, true, "读数宿主初始隐藏");

  main?.click();
  assertEqual(mains, 1, "点击主区域触发 onMain");

  const actions = rows[0]?.children[1];
  assertEqual(actions?.className, "legend-actions", "操作区为 legend-actions");
  const icons = actions?.children ?? [];
  assertEqual(icons.length, 3, "每行三个操作按钮");
  assertEqual(icons[0]?.title, "隐藏", "可见行第一个按钮为隐藏");
  assertEqual(icons[1]?.title, "设置", "第二个按钮为设置");
  assertEqual(icons[2]?.title, "移除", "第三个按钮为移除");
  assertEqual(icons[0]?.attrs.get("aria-label"), "隐藏", "按钮写入 aria-label");
  const stopResult = icons[0]?.click();
  assertEqual(stopResult?.stopped, true, "图标按钮阻止冒泡");
  assertEqual(toggles, 1, "切换按钮触发 onToggle");
  icons[1]?.click();
  assertEqual(settings, 1, "设置按钮触发 onSettings");
  icons[2]?.click();
  assertEqual(removes, 1, "移除按钮触发 onRemove");

  const hiddenIconRow = rows[1]?.children[1]?.children[0];
  assertEqual(hiddenIconRow?.title, "显示", "隐藏行第一个按钮为显示");
  assert(
    hiddenIconRow?.innerHTML.includes("<svg") === true,
    "图标按钮写入 SVG",
  );

  view.applyReadouts(
    new Map([
      [
        "ind-1",
        [
          { label: "", text: "1.23" },
          { label: "上", text: "4.5" },
        ],
      ],
    ]),
  );
  const activeHost = active.legendEl.findAll("legend-value")[0];
  if (activeHost === undefined) {
    throw new Error("legendView: 找不到读数宿主");
  }
  assertEqual(activeHost.textContent, "1.23 · 上 4.5", "读数按格式拼接");
  assertEqual(activeHost.hidden, false, "有读数时显示");

  view.applyReadouts(new Map([["ind-1", []]]));
  assertEqual(activeHost.textContent, "", "无读数时清空文本");
  assertEqual(activeHost.hidden, true, "无读数时隐藏");

  view.render([]);
  assertEqual(active.legendEl.children.length, 1, "空图例渲染单个占位");
  assertEqual(
    active.legendEl.children[0]?.className,
    "legend-empty",
    "空图例占位样式",
  );
  assertEqual(
    active.legendEl.children[0]?.textContent,
    "从右上角添加指标或策略",
    "空图例提示文案",
  );
  assertEqual(active.refreshReadoutsCount, 2, "空图例也刷新读数");

  // 重新渲染后旧读数宿主不再被写入。
  activeHost.textContent = "stale";
  view.applyReadouts(
    new Map([["ind-1", [{ label: "", text: "9.99" }]]]),
  );
  assertEqual(activeHost.textContent, "stale", "旧宿主不再接收读数");
}
