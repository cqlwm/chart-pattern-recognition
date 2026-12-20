import {
  DEFAULT_BACKTEST_BARS,
  DEFAULT_FEE_PERCENT,
  DEFAULT_SLIPPAGE_PERCENT,
  accountRequest,
  clampAccountSettings,
  clampPercentValue,
  defaultBacktestSettings,
  type BacktestSettings,
} from "./backtestSettings.ts";
import {
  createRestoredStrategy,
  mergeParamValues,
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

function assertDeepEqual(actual: unknown, expected: unknown, message: string): void {
  const actualText = JSON.stringify(actual);
  const expectedText = JSON.stringify(expected);
  assert(
    actualText === expectedText,
    `${message}；期望 ${expectedText}，实际 ${actualText}`,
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

const storedBacktest: BacktestSettings = {
  ...defaultBacktestSettings(),
  range: { mode: "days", days: 7 },
  segment: "train",
  feePercent: 0.1,
  slippagePercent: Number.NaN,
  account: {
    initialCapital: 50_000,
    sizing: "fixed_notional",
    orderNotional: 25_000,
    leverageLong: 2,
    leverageShort: 1,
  },
};
const stored: StoredStrategyState = {
  id: "st-1",
  color: "#fff",
  params: { period: 50, mult: 3 },
  backtest: storedBacktest,
  visible: false,
};

const restored = createRestoredStrategy(row, stored, 5000);
assertEqual(restored.row, row, "保留策略目录行");
assertEqual(restored.color, "#fff", "保留颜色");
assertEqual(restored.params["period"], 50, "恢复合法参数");
assertDeepEqual(restored.backtest.range, { mode: "days", days: 7 }, "恢复统一区间模型");
assertEqual(restored.backtest.segment, "train", "保留回测段");
assertEqual(restored.backtest.feePercent, 0.1, "保留合法手续费");
assertEqual(
  restored.backtest.slippagePercent,
  DEFAULT_SLIPPAGE_PERCENT,
  "非法滑点回退默认",
);
assertEqual(restored.backtest.account.initialCapital, 50_000, "保留初始资金");
assertEqual(restored.backtest.account.orderNotional, 25_000, "保留每笔名义");
assertEqual(restored.visible, false, "保留可见性");
assertEqual(restored.running, false, "运行态初始为 false");
assertEqual(restored.error, null, "错误初始为 null");
assertEqual(restored.run, null, "回测结果初始为 null");
assertEqual(restored.seq, 0, "序列号初始为 0");

const customBars = createRestoredStrategy(
  row,
  {
    ...stored,
    backtest: {
      ...storedBacktest,
      range: { mode: "bars", bars: 12345 },
      feePercent: 999,
      slippagePercent: 0.03,
      segment: "holdout",
    },
  },
  5000,
);
assertDeepEqual(
  customBars.backtest.range,
  { mode: "bars", bars: 12345 },
  "任意正整数根数保持",
);
assertEqual(customBars.backtest.feePercent, 10, "超限手续费夹到上限");
assertEqual(customBars.backtest.slippagePercent, 0.03, "合法滑点保持");
assertEqual(customBars.backtest.segment, "holdout", "保留 holdout 段");

const invalidBars = createRestoredStrategy(
  row,
  { ...stored, backtest: { ...storedBacktest, range: { mode: "bars", bars: 0 } } },
  5000,
);
assertDeepEqual(
  invalidBars.backtest.range,
  { mode: "bars", bars: DEFAULT_BACKTEST_BARS },
  "非法根数回退默认根数",
);

// 默认设置每次返回独立副本
const defaultsA = defaultBacktestSettings();
const defaultsB = defaultBacktestSettings();
defaultsA.range = { mode: "bars", bars: 1 };
defaultsA.account.initialCapital = 1;
assertDeepEqual(
  defaultsB.account,
  {
    initialCapital: 100_000,
    sizing: "fixed_notional",
    orderNotional: 100_000,
    leverageLong: 1,
    leverageShort: 1,
  },
  "默认账户不被其他副本修改",
);
assertDeepEqual(
  defaultsB.range,
  { mode: "bars", bars: DEFAULT_BACKTEST_BARS },
  "默认区间不被其他副本修改",
);
assertEqual(DEFAULT_FEE_PERCENT, 0.05, "默认手续费");
assertEqual(DEFAULT_SLIPPAGE_PERCENT, 0.02, "默认滑点");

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
