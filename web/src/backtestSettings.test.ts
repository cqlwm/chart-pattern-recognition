import {
  DEFAULT_BACKTEST_BARS,
  DEFAULT_FEE_PERCENT,
  DEFAULT_SLIPPAGE_PERCENT,
  MAX_BACKTEST_BARS,
  buildBacktestRange,
  clampBacktestSettings,
  defaultBacktestSettings,
  normalizeBacktestRange,
  rangeChoice,
  resolveBacktestWindow,
  type BacktestRange,
} from "./backtestSettings.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`backtestSettings: ${message}`);
  }
}

function assertDeepEqual(actual: unknown, expected: unknown, label: string): void {
  const actualText = JSON.stringify(actual);
  const expectedText = JSON.stringify(expected);
  assert(
    actualText === expectedText,
    `${label}：期望 ${expectedText}，实际 ${actualText}`,
  );
}

const firstTime = Date.UTC(2026, 0, 1) / 1000;
const lastTime = Date.UTC(2026, 0, 10, 12) / 1000;

// resolveBacktestWindow：最近 N 根
assertDeepEqual(
  resolveBacktestWindow({ mode: "bars", bars: 5000 }, firstTime, lastTime),
  { bars: 5000, start: null, end: null, all_history: false },
  "默认按根数",
);
assertDeepEqual(
  resolveBacktestWindow({ mode: "bars", bars: 12345 }, firstTime, lastTime),
  { bars: 12345, start: null, end: null, all_history: false },
  "自定义根数",
);

// 整个历史
assertDeepEqual(
  resolveBacktestWindow({ mode: "all" }, firstTime, lastTime),
  { bars: DEFAULT_BACKTEST_BARS, start: null, end: null, all_history: true },
  "整个历史只开 all_history",
);

// 过去 N 天
assertDeepEqual(
  resolveBacktestWindow({ mode: "days", days: 7 }, firstTime, lastTime),
  { bars: DEFAULT_BACKTEST_BARS, start: "2026-01-03", end: "2026-01-10", all_history: false },
  "过去 7 天以最新 K 线为锚",
);
assertDeepEqual(
  resolveBacktestWindow({ mode: "days", days: 30 }, firstTime, null),
  { bars: DEFAULT_BACKTEST_BARS, start: null, end: null, all_history: false },
  "缺少锚点回退默认根数",
);

// 当前图表可见区间
assertDeepEqual(
  resolveBacktestWindow({ mode: "chart" }, firstTime, lastTime),
  { bars: DEFAULT_BACKTEST_BARS, start: "2026-01-01", end: "2026-01-10", all_history: false },
  "当前图表可见区间",
);
assertDeepEqual(
  resolveBacktestWindow({ mode: "chart" }, null, lastTime),
  { bars: DEFAULT_BACKTEST_BARS, start: null, end: null, all_history: false },
  "图表首根缺失回退默认根数",
);

// 自定义日期范围
assertDeepEqual(
  resolveBacktestWindow(
    { mode: "custom", start: "2026-01-02", end: "2026-01-09" },
    firstTime,
    lastTime,
  ),
  { bars: DEFAULT_BACKTEST_BARS, start: "2026-01-02", end: "2026-01-09", all_history: false },
  "自定义日期范围",
);
assertDeepEqual(
  resolveBacktestWindow(
    { mode: "custom", start: "2026-01-09", end: "2026-01-02" },
    firstTime,
    lastTime,
  ),
  { bars: DEFAULT_BACKTEST_BARS, start: null, end: null, all_history: false },
  "自定义倒置区间回退默认",
);
assertDeepEqual(
  resolveBacktestWindow({ mode: "custom", start: "", end: "" }, firstTime, lastTime),
  { bars: DEFAULT_BACKTEST_BARS, start: null, end: null, all_history: false },
  "自定义缺失日期回退默认",
);

// buildBacktestRange：表单单选 + 草稿值收束
const draft = { bars: "12345", start: "2026-01-02", end: "2026-01-09" };
assertDeepEqual(
  buildBacktestRange("bars", { ...draft, bars: "800" }),
  { mode: "bars", bars: 800 },
  "最近 N 根接受任意正整数",
);
assertDeepEqual(
  buildBacktestRange("bars", { ...draft, bars: "0" }),
  { mode: "bars", bars: DEFAULT_BACKTEST_BARS },
  "非法根数回退默认",
);
assertDeepEqual(
  buildBacktestRange("bars", { ...draft, bars: "999999" }),
  { mode: "bars", bars: MAX_BACKTEST_BARS },
  "根数夹到上限",
);
assertDeepEqual(buildBacktestRange("days30", draft), { mode: "days", days: 30 }, "过去 30 天");
assertDeepEqual(buildBacktestRange("days365", draft), { mode: "days", days: 365 }, "过去 365 天");
assertDeepEqual(buildBacktestRange("chart", draft), { mode: "chart" }, "图表范围");
assertDeepEqual(buildBacktestRange("all", draft), { mode: "all" }, "整个历史");
assertDeepEqual(
  buildBacktestRange("custom", draft),
  { mode: "custom", start: "2026-01-02", end: "2026-01-09" },
  "自定义日期合法",
);
assertDeepEqual(
  buildBacktestRange("custom", { ...draft, start: "2026-01-09", end: "2026-01-02" }),
  { mode: "bars", bars: 12345 },
  "自定义倒置回退草稿根数",
);
assertDeepEqual(
  buildBacktestRange("custom", { ...draft, start: "", end: "" }),
  { mode: "bars", bars: 12345 },
  "自定义缺日期回退草稿根数",
);

// rangeChoice 映射回下拉值
const choices: Array<[BacktestRange, string]> = [
  [{ mode: "bars", bars: 5000 }, "bars"],
  [{ mode: "days", days: 7 }, "days7"],
  [{ mode: "days", days: 90 }, "days90"],
  [{ mode: "chart" }, "chart"],
  [{ mode: "all" }, "all"],
  [{ mode: "custom", start: "2026-01-01", end: "2026-01-02" }, "custom"],
];
for (const [range, expected] of choices) {
  assert(rangeChoice(range) === expected, `rangeChoice ${JSON.stringify(range)}`);
}

// normalizeBacktestRange：持久化恢复与非法回退
assertDeepEqual(
  normalizeBacktestRange({ mode: "bars", bars: "oops" }, 3000),
  { mode: "bars", bars: 3000 },
  "非法 bars 回退默认根数",
);
assertDeepEqual(
  normalizeBacktestRange({ mode: "days", days: 30 }, 3000),
  { mode: "days", days: 30 },
  "合法 days",
);
assertDeepEqual(
  normalizeBacktestRange({ mode: "days", days: 15 }, 3000),
  { mode: "bars", bars: 3000 },
  "非法 days 回退",
);
assertDeepEqual(
  normalizeBacktestRange({ mode: "custom", start: "2026-01-01", end: "2026-01-03" }),
  { mode: "custom", start: "2026-01-01", end: "2026-01-03" },
  "合法 custom",
);
assertDeepEqual(
  normalizeBacktestRange({ mode: "custom", start: "bad", end: "2026-01-03" }),
  { mode: "bars", bars: DEFAULT_BACKTEST_BARS },
  "非法 custom 回退",
);
assertDeepEqual(
  normalizeBacktestRange(null),
  { mode: "bars", bars: DEFAULT_BACKTEST_BARS },
  "空值回退默认",
);

// clampBacktestSettings：统一夹取公共设置
const clamped = clampBacktestSettings({
  ...defaultBacktestSettings(),
  range: { mode: "bars", bars: -1 },
  segment: "bogus" as never,
  feePercent: 99,
  slippagePercent: -1,
  account: {
    initialCapital: 0,
    sizing: "strategy_notional",
    orderNotional: Number.NaN,
    leverageLong: 0,
    leverageShort: 500,
  },
});
assertDeepEqual(
  clamped,
  {
    range: { mode: "bars", bars: DEFAULT_BACKTEST_BARS },
    segment: "full",
    feePercent: 10,
    slippagePercent: 0,
    account: {
      initialCapital: 100_000,
      sizing: "strategy_notional",
      orderNotional: 100_000,
      leverageLong: 1,
      leverageShort: 100,
    },
  },
  "公共设置统一夹取",
);
assert(
  DEFAULT_FEE_PERCENT === 0.05 && DEFAULT_SLIPPAGE_PERCENT === 0.02,
  "成本默认值保持不变",
);
