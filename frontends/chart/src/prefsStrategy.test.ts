import {
  defaultBacktestSettings,
  type BacktestSettings,
} from "./backtestSettings.ts";
import {
  loadStrategyWorkspace,
  saveStrategyWorkspace,
  type StoredStrategyWorkspace,
} from "./prefs.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`prefsStrategy: ${message}`);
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

const memory = new Map<string, string>();
const storage = {
  getItem(key: string): string | null {
    return memory.get(key) ?? null;
  },
  setItem(key: string, value: string): void {
    memory.set(key, value);
  },
  removeItem(key: string): void {
    memory.delete(key);
  },
};
Object.defineProperty(globalThis, "window", {
  value: { localStorage: storage },
  configurable: true,
});

// 1) 旧缓存字段（bars/rangeMode/rangeStart/rangeEnd/...）迁移为统一 backtest 模型
memory.set(
  "cpr.strategies.v1",
  JSON.stringify({
    selectedId: "a",
    strategies: [
      {
        id: "a",
        color: "#123456",
        params: { period: 50 },
        bars: 20000,
        segment: "train",
        feePercent: 0.1,
        slippagePercent: 0.02,
        rangeMode: "custom",
        rangeStart: "2026-01-01",
        rangeEnd: "2026-02-01",
        account: {
          initialCapital: 50_000,
          sizing: "strategy_notional",
          orderNotional: 25_000,
          leverageLong: 2,
          leverageShort: 3,
        },
        visible: true,
      },
      {
        id: "b",
        color: "#654321",
        params: {},
        bars: 8000,
        segment: "full",
        feePercent: 0.05,
        slippagePercent: 0.02,
        rangeMode: "days7",
        rangeStart: "",
        rangeEnd: "",
        account: {
          initialCapital: 100_000,
          sizing: "fixed_notional",
          orderNotional: 100_000,
          leverageLong: 1,
          leverageShort: 1,
        },
        visible: false,
      },
    ],
  }),
);
const migrated = loadStrategyWorkspace();
if (migrated === null) {
  throw new Error("prefsStrategy: 旧缓存应成功迁移");
}
assert(migrated.strategies.length === 2, "两条旧策略都应保留");
const first = migrated.strategies[0]!;
assertDeepEqual(
  first.backtest.range,
  { mode: "custom", start: "2026-01-01", end: "2026-02-01" },
  "旧自定义区间迁移",
);
assert(first.backtest.segment === "train", "保留旧统计口径");
assert(first.backtest.feePercent === 0.1, "保留旧手续费");
assert(first.backtest.account.initialCapital === 50_000, "保留旧账户参数");
assertDeepEqual(
  migrated.strategies[1]!.backtest.range,
  { mode: "days", days: 7 },
  "旧过去 7 天迁移",
);

// 2) 新存储结构往返
const settings: BacktestSettings = {
  ...defaultBacktestSettings(),
  range: { mode: "bars", bars: 12345 },
  segment: "holdout",
  feePercent: 0.08,
  slippagePercent: 0.03,
  account: {
    initialCapital: 80_000,
    sizing: "strategy_notional",
    orderNotional: 40_000,
    leverageLong: 2,
    leverageShort: 4,
  },
};
const workspace: StoredStrategyWorkspace = {
  selectedId: "a",
  strategies: [
    {
      id: "a",
      color: "#abcdef",
      params: { period: 10 },
      backtest: settings,
      visible: true,
    },
  ],
};
saveStrategyWorkspace(workspace);
assertDeepEqual(loadStrategyWorkspace(), workspace, "新结构保存/读取一致");

// 3) 新结构缺少/破坏字段时拒绝该策略
memory.set(
  "cpr.strategies.v1",
  JSON.stringify({
    selectedId: null,
    strategies: [
      { id: "bad", color: "#fff", params: {}, backtest: { segment: "full" }, visible: true },
    ],
  }),
);
const broken = loadStrategyWorkspace();
if (broken === null) {
  throw new Error("prefsStrategy: 损坏缓存应仍返回工作区对象");
}
assert(broken.strategies.length === 0, "非法 backtest 条目被过滤");
