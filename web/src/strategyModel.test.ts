/** 策略工作区模型：参数校正、成本夹取与恢复对象构造。 */

import {
  accountRequest,
  clampAccountSettings,
  clampPercentValue,
  createRestoredStrategy,
  mergeParamValues,
  resolveBacktestWindow,
  type ParamDefinition,
} from "./strategyModel.ts";
import type { StoredStrategyState } from "./prefs.ts";
import type { StrategyRow } from "./types.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`strategyModel: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

const defs: ParamDefinition[] = [
  { name: "period", kind: "int", default: 20, min: 5, max: 100 },
  { name: "mult", kind: "float", default: 2.0, min: 0.5, max: 5 },
];

const merged = mergeParamValues(defs, { period: 33.6, mult: 9, stale: 123 });
assertEqual(merged["period"], 34, "int 参数四舍五入");
assertEqual(merged["mult"], 5, "float 参数夹到上限");
assertEqual("stale" in merged, false, "丢弃目录外的参数");

const fallback = mergeParamValues(defs, { period: Number.NaN, mult: 0.1 });
assertEqual(fallback["period"], 20, "NaN 回退默认值");
assertEqual(fallback["mult"], 0.5, "低于下限夹到 min");

assertEqual(clampPercentValue(0.05, 1), 0.05, "有限值保持");
assertEqual(clampPercentValue(Number.NaN, 0.05), 0.05, "NaN 回退默认值");
assertEqual(clampPercentValue(99, 0.05), 10, "超过上限夹到 MAX_COST_PERCENT");
assertEqual(clampPercentValue(-1, 0.05), 0, "低于 0 夹到 0");

const row: StrategyRow = {
  id: "st-1",
  name: "测试策略",
  description: "",
  version: "1",
  family: "test",
  intervals: ["1h"],
  requires_htf: false,
  exit_mode: "hybrid",
  params: [
    { ...defs[0]!, label: "周期", step: 1 },
    { ...defs[1]!, label: "倍数", step: 0.1 },
  ],
};

const stored: StoredStrategyState = {
  id: "st-1",
  color: "#fff",
  params: { period: 50, mult: 3 },
  bars: 20000,
  segment: "train",
  feePercent: 0.1,
  slippagePercent: Number.NaN,
  rangeMode: "days7",
  rangeStart: "",
  rangeEnd: "",
  account: {
    initialCapital: 50_000,
    sizing: "fixed_notional",
    orderNotional: 25_000,
    leverageLong: 2,
    leverageShort: 1,
  },
  visible: false,
};

const restored = createRestoredStrategy(row, stored, 5000);
assertEqual(restored.row, row, "保留策略目录行");
assertEqual(restored.color, "#fff", "保留颜色");
assertEqual(restored.params["period"], 50, "恢复合法参数");
assertEqual(restored.bars, 20000, "合法 bar 数保持");
assertEqual(restored.segment, "train", "保留回测段");
assertEqual(restored.feePercent, 0.1, "保留合法手续费");
assertEqual(restored.slippagePercent, 0.02, "非法滑点回退默认");
assertEqual(restored.rangeMode, "days7", "保留测试期模式");
assertEqual(restored.account.initialCapital, 50_000, "保留初始资金");
assertEqual(restored.account.orderNotional, 25_000, "保留每笔名义");
assertEqual(restored.visible, false, "保留可见性");
assertEqual(restored.running, false, "运行态初始为 false");
assertEqual(restored.error, null, "错误初始为 null");
assertEqual(restored.run, null, "回测结果初始为 null");
assertEqual(restored.seq, 0, "序列号初始为 0");

const invalidBars = createRestoredStrategy(
  row,
  { ...stored, bars: 123, feePercent: 999, slippagePercent: 0.03 },
  5000,
);
assertEqual(invalidBars.bars, 5000, "不在选项中的 bar 数回退默认");
assertEqual(invalidBars.feePercent, 10, "超限手续费夹到上限");
assertEqual(invalidBars.slippagePercent, 0.03, "合法滑点保持");

// 账户设置夹取
const clamped = clampAccountSettings({
  initialCapital: 0,
  sizing: "strategy_notional",
  orderNotional: Number.NaN,
  leverageLong: 0,
  leverageShort: 500,
});
assertEqual(clamped.initialCapital, 100_000, "初始资金非法回退默认");
assertEqual(clamped.sizing, "strategy_notional", "仓位模式保留");
assertEqual(clamped.orderNotional, 100_000, "每笔名义非法回退默认");
assertEqual(clamped.leverageLong, 1, "杠杆低于 1 夹到 1");
assertEqual(clamped.leverageShort, 100, "杠杆高于 100 夹到 100");

// 请求账户参数映射
const accountBody = accountRequest({
  initialCapital: 50_000,
  sizing: "fixed_notional",
  orderNotional: 25_000,
  leverageLong: 2,
  leverageShort: 3,
});
assertEqual(accountBody.initial_capital, 50_000, "映射初始资金");
assertEqual(accountBody.sizing, "fixed_notional", "映射仓位模式");
assertEqual(accountBody.order_notional, 25_000, "映射每笔名义");
assertEqual(accountBody.leverage_long, 2, "映射多头杠杆");
assertEqual(accountBody.leverage_short, 3, "映射空头杠杆");

function assertJsonEqual(actual: unknown, expected: unknown, label: string): void {
  const actualText = JSON.stringify(actual);
  const expectedText = JSON.stringify(expected);
  if (actualText !== expectedText) {
    throw new Error(`${label}：期望 ${expectedText}，实际 ${actualText}`);
  }
}

const baseWindow = { bars: 5000, rangeStart: "", rangeEnd: "" };
const firstTime = Date.UTC(2026, 0, 1) / 1000;
const lastTime = Date.UTC(2026, 0, 10, 12) / 1000;

assertJsonEqual(
  resolveBacktestWindow({ ...baseWindow, rangeMode: "bars" }, firstTime, lastTime),
  { bars: 5000, start: null, end: null, all_history: false },
  "默认按根数",
);
assertJsonEqual(
  resolveBacktestWindow({ ...baseWindow, rangeMode: "all" }, firstTime, lastTime),
  { bars: 5000, start: null, end: null, all_history: true },
  "整个历史只开 all_history",
);
assertJsonEqual(
  resolveBacktestWindow({ ...baseWindow, rangeMode: "days7" }, firstTime, lastTime),
  { bars: 5000, start: "2026-01-03", end: "2026-01-10", all_history: false },
  "过去 7 天以最新 K 线为锚",
);
assertJsonEqual(
  resolveBacktestWindow({ ...baseWindow, rangeMode: "days7" }, firstTime, null),
  { bars: 5000, start: null, end: null, all_history: false },
  "缺少锚点回退默认",
);
assertJsonEqual(
  resolveBacktestWindow({ ...baseWindow, rangeMode: "chart" }, firstTime, lastTime),
  { bars: 5000, start: "2026-01-01", end: "2026-01-10", all_history: false },
  "可用图表范围",
);
assertJsonEqual(
  resolveBacktestWindow(
    {
      ...baseWindow,
      rangeMode: "custom",
      rangeStart: "2026-01-02",
      rangeEnd: "2026-01-09",
    },
    firstTime,
    lastTime,
  ),
  { bars: 5000, start: "2026-01-02", end: "2026-01-09", all_history: false },
  "自定义日期范围",
);
assertJsonEqual(
  resolveBacktestWindow(
    {
      ...baseWindow,
      rangeMode: "custom",
      rangeStart: "2026-01-09",
      rangeEnd: "2026-01-02",
    },
    firstTime,
    lastTime,
  ),
  { bars: 5000, start: null, end: null, all_history: false },
  "自定义倒置区间回退默认",
);
assertJsonEqual(
  resolveBacktestWindow(
    { ...baseWindow, rangeMode: "custom", rangeStart: "", rangeEnd: "" },
    firstTime,
    lastTime,
  ),
  { bars: 5000, start: null, end: null, all_history: false },
  "自定义缺失日期回退默认",
);
