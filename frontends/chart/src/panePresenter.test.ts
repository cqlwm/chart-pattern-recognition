/** 单面板数据渲染：只更新 pane 自身状态，活动面板同步交给宿主回调。 */

import { PanePresenter } from "./panePresenter.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`panePresenter: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

interface FakePane {
  query: unknown;
  data: unknown;
  instrument: unknown;
  interval: string;
  studyWorkspace: { seq: number; datasets: Map<string, unknown>; scopeKey: string | null };
  studyAbort: { abort: () => void } | null;
  readonly view: { render: (data: unknown) => void; rendered: unknown[] };
  headerUpdates: number;
  loadMoreUpdates: number;
  statuses: Array<{ text: string; tone: string | undefined }>;
  updateHeader: () => void;
  updateLoadMore: () => void;
  setStatus: (text: string, tone?: string) => void;
}

function fakePane(): FakePane {
  const rendered: unknown[] = [];
  return {
    query: null,
    data: null,
    instrument: null,
    interval: "",
    studyWorkspace: { seq: 4, datasets: new Map([["x", 1]]), scopeKey: "old" },
    studyAbort: null,
    view: {
      render: (data: unknown) => {
        rendered.push(data);
      },
      rendered,
    },
    headerUpdates: 0,
    loadMoreUpdates: 0,
    statuses: [],
    updateHeader(): void {
      this.headerUpdates += 1;
    },
    updateLoadMore(): void {
      this.loadMoreUpdates += 1;
    },
    setStatus(text: string, tone?: string): void {
      this.statuses.push({ text, tone });
    },
  };
}

function data(symbol: string, interval: string): {
  market: "spot";
  symbol: string;
  interval: string;
  bars: unknown[];
  pivots: unknown[];
  patterns: unknown[];
  stale: boolean;
} {
  return {
    market: "spot",
    symbol,
    interval,
    bars: [{}, {}, {}],
    pivots: [{}, {}],
    patterns: [{}],
    stale: false,
  };
}

function query(symbol: string, interval: string): {
  market: "spot";
  symbol: string;
  interval: string;
  limit: number;
} {
  return { market: "spot", symbol, interval, limit: 1000 };
}

const calls: string[] = [];
const presenter = new PanePresenter({
  onPaneUpdated: () => calls.push("updated"),
  applyIndicators: () => calls.push("indicators"),
  syncStudies: () => calls.push("studies"),
});

const pane = fakePane();
let aborted = 0;
pane.studyAbort = {
  abort: () => {
    aborted += 1;
  },
};

const first = presenter.apply(
  pane as never,
  data("BTCUSDT", "1h") as never,
  query("BTCUSDT", "1h") as never,
);
assertEqual(first, false, "首次加载不算同 scope");
assertEqual(aborted, 1, "scope 变化时中止旧 study");
assert(pane.studyAbort === null, "中止后清空 studyAbort");
assertEqual(pane.studyWorkspace.seq, 0, "scope 变化重置 studyWorkspace");
assertEqual(pane.studyWorkspace.datasets.size, 0, "重置后数据集为空");
assertEqual(pane.interval, "1h", "更新 pane 周期");
assertEqual(
  (pane.instrument as { symbol: string }).symbol,
  "BTCUSDT",
  "更新 pane 标的",
);
assertEqual(pane.headerUpdates, 1, "刷新面板 header");
assertEqual(pane.loadMoreUpdates, 1, "刷新加载更多按钮");
assertEqual(
  pane.statuses.at(-1)?.text,
  "3 根 · 2 折点 · 1 形态",
  "按本面板数据更新面板内状态",
);
assertEqual(pane.statuses.at(-1)?.tone, "ok", "正常数据为普通态");
assertEqual(pane.view.rendered.length, 1, "渲染一次数据");
assertEqual(calls.join(","), "updated,indicators,studies", "回调顺序正确");

assert(pane.query !== null, "写入 query");
const keptWorkspace = pane.studyWorkspace;
const second = presenter.apply(
  pane as never,
  data("BTCUSDT", "1h") as never,
  query("BTCUSDT", "1h") as never,
);
assertEqual(second, true, "同标的同周期返回 sameScope=true");
assertEqual(aborted, 1, "同 scope 不再中止 study");
assert(pane.studyWorkspace === keptWorkspace, "同 scope 保留 studyWorkspace");
assertEqual(pane.view.rendered.length, 2, "第二次渲染追加");

const third = presenter.apply(
  pane as never,
  data("BTCUSDT", "4h") as never,
  query("BTCUSDT", "4h") as never,
);
assertEqual(third, false, "周期变化不算同 scope");
assert(pane.studyWorkspace !== keptWorkspace, "周期变化重建 studyWorkspace");
assertEqual(pane.studyWorkspace.seq, 0, "重建后 seq 归零");
assertEqual(pane.interval, "4h", "周期更新为 4h");

// 没有 studyAbort 时 scope 变化也不报错。
pane.studyAbort = null;
const fourth = presenter.apply(
  pane as never,
  data("BTCUSDT", "15m") as never,
  query("BTCUSDT", "15m") as never,
);
assertEqual(fourth, false, "无 studyAbort 时仍正常重置");

// 缓存数据覆盖计数并标为错误态。
presenter.apply(
  pane as never,
  { ...data("BTCUSDT", "15m"), stale: true } as never,
  query("BTCUSDT", "15m") as never,
);
assertEqual(pane.statuses.at(-1)?.text, "缓存数据", "缓存数据状态文案");
assertEqual(pane.statuses.at(-1)?.tone, "error", "缓存数据标为错误态");
