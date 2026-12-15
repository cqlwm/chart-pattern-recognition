/** 活动图表上下文：暂存面板切换与数据更新后的活动视图状态。 */

import { ActiveChartSession } from "./activeChartSession.ts";
import type { ChartPane } from "./chartWorkspace.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`activeChartSession: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

interface FakeView {
  readonly name: string;
}

const viewA: FakeView = { name: "view-a" };
const viewB: FakeView = { name: "view-b" };
const dataA = { market: "spot", symbol: "BTCUSDT", interval: "1h" };
const dataB = { market: "spot", symbol: "ETHUSDT", interval: "4h" };

const paneA = {
  id: "a",
  view: viewA,
  instrument: { market: "spot", symbol: "BTCUSDT" },
  interval: "1h",
  data: dataA,
} as unknown as ChartPane;
const paneB = {
  id: "b",
  view: viewB,
  instrument: { market: "spot", symbol: "ETHUSDT" },
  interval: "4h",
  data: dataB,
} as unknown as ChartPane;

const session = new ActiveChartSession(paneA);
assertEqual(session.activePane.id, "a", "初始活动面板");
assertEqual((session.view as unknown as FakeView).name, "view-a", "初始活动视图");
assertEqual(session.instrument?.symbol, "BTCUSDT", "初始标的");
assertEqual(session.interval, "1h", "初始周期");
assert(session.data === dataA, "初始数据");

session.setInstrument({ market: "spot", symbol: "SOLUSDT" });
assertEqual(session.instrument?.symbol, "SOLUSDT", "单独更新标的");
session.setInterval("15m");
assertEqual(session.interval, "15m", "单独更新周期");

session.setActivePane(paneB);
assertEqual(session.activePane.id, "b", "切换活动面板");
assertEqual((session.view as unknown as FakeView).name, "view-b", "切换活动视图");
assertEqual(session.instrument?.symbol, "ETHUSDT", "切换后标的同步");
assertEqual(session.interval, "4h", "切换后周期同步");
assert(session.data === dataB, "切换后数据同步");

const nextData = { market: "spot", symbol: "ETHUSDT", interval: "1h" };
const nextPane = {
  ...paneB,
  interval: "1h",
  data: nextData,
} as unknown as ChartPane;
session.updateActiveData(nextPane, nextData as never);
assertEqual(session.activePane.id, "b", "数据更新后活动面板不变");
assert(session.data === nextData, "数据更新写入上下文");
assertEqual(session.interval, "1h", "数据更新后周期取数据周期");
