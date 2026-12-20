/** 策略工作台：目录恢复、策略增删/设置/回测、结果面板与图例/覆盖层同步。 */

import { STRATEGY_COLORS } from "./indicators.ts";
import { percent } from "./numberFormat.ts";
import type {
  StoredStrategyState,
  StoredStrategyWorkspace,
} from "./prefs.ts";
import {
  DEFAULT_BACKTEST_BARS,
  DEFAULT_FEE_PERCENT,
  DEFAULT_SLIPPAGE_PERCENT,
  defaultBacktestSettings,
  type BacktestSettings,
} from "./backtestSettings.ts";
import {
  StrategyDesk,
  type StrategyChartPort,
  type StrategyDeskHost,
  type StrategyDeskOptions,
  type StrategyResultsPort,
  type StrategyStorage,
  type StrategyWorkspacePort,
} from "./strategyDesk.ts";
import type { ActiveStrategy } from "./strategyModel.ts";
import type {
  BacktestRequest,
  BacktestResponse,
  BacktestTrade,
  ChartResponse,
  StrategyRow,
  TrialRow,
} from "./types.ts";
import type { ChartPane } from "./chartWorkspace.ts";
import type { Instrument } from "./instrument.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`strategyDesk: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

function assertDeepEqual(actual: unknown, expected: unknown, message: string): void {
  const left = JSON.stringify(actual);
  const right = JSON.stringify(expected);
  assert(left === right, `${message}；期望 ${right}，实际 ${left}`);
}

function deferred<T>(): {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (error: unknown) => void;
} {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function flush(): Promise<void> {
  for (let i = 0; i < 8; i += 1) {
    await Promise.resolve();
  }
}

const STRATEGY_A: StrategyRow = {
  id: "a",
  name: "策略A",
  description: "A 描述",
  version: "1",
  family: "test",
  intervals: ["1h", "4h"],
  requires_htf: false,
  exit_mode: "hybrid",
  params: [
    { name: "period", label: "周期", kind: "int", default: 10, min: 2, max: 100, step: 1 },
  ],
};

const STRATEGY_B: StrategyRow = {
  id: "b",
  name: "策略B",
  description: "B 描述",
  version: "1",
  family: "test",
  intervals: ["1h"],
  requires_htf: false,
  exit_mode: "static",
  params: [
    { name: "mult", label: "倍数", kind: "float", default: 1.5, min: 0.1, max: 5, step: 0.1 },
  ],
};

const TRADE: BacktestTrade = {
  entry_time: 50,
  exit_time: 60,
  direction: 1,
  entry: 1,
  exit: 2,
  bars: 2,
  net: 0.1,
  mfe: 1,
  mae: 0.2,
  exit_kind: "tp",
} as unknown as BacktestTrade;

function chart(overrides: {
  market?: "spot";
  symbol?: string;
  interval?: string;
  bars?: ChartResponse["bars"];
} = {}): ChartResponse {
  return {
    market: overrides.market ?? "spot",
    symbol: overrides.symbol ?? "BTCUSDT",
    interval: overrides.interval ?? "1h",
    bars:
      overrides.bars ??
      [
        { time: 100, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
        { time: 200, open: 2, high: 3, low: 1.5, close: 2.5, volume: 20 },
      ],
    pivots: [],
    patterns: [],
    smc: null,
    trend_speed: null,
    stale: false,
    last_bar_time: null,
    data_age_seconds: null,
    warning: null,
  } as unknown as ChartResponse;
}

function backtest(overrides: {
  recorded?: boolean;
  net?: number;
  n?: number;
  trades?: BacktestTrade[];
  openPositions?: unknown[];
} = {}): BacktestResponse {
  return {
    strategy_id: "a",
    strategy_name: "策略A",
    market: "spot",
    symbol: "BTCUSDT",
    interval: "1h",
    segment: "full",
    params: {},
    window: {},
    metrics: { total_net: overrides.net ?? 0.1, n: overrides.n ?? 5 },
    equity: [],
    trades: overrides.trades ?? [],
    open_positions: overrides.openPositions ?? [],
    trades_truncated: false,
    ledger: { recorded: overrides.recorded ?? false },
    tier: "",
    tier_reason: "",
    warnings: [],
  } as unknown as BacktestResponse;
}

function makePane(id: string): { pane: ChartPane; overlays: unknown[][] } {
  const overlays: unknown[][] = [];
  const pane = {
    id,
    view: {
      setStrategyOverlays(value: unknown): void {
        overlays.push([value]);
      },
    },
  };
  return { pane: pane as unknown as ChartPane, overlays };
}

function makeStorage(
  initial: StoredStrategyWorkspace | null = null,
): {
  storage: StrategyStorage;
  saves: StoredStrategyWorkspace[];
  value: StoredStrategyWorkspace | null;
} {
  const state: {
    value: StoredStrategyWorkspace | null;
    saves: StoredStrategyWorkspace[];
  } = {
    value: initial,
    saves: [],
  };
  return {
    get value(): StoredStrategyWorkspace | null {
      return state.value;
    },
    saves: state.saves,
    storage: {
      load: () => state.value,
      save: (workspace) => {
        const snapshot = JSON.parse(
          JSON.stringify(workspace),
        ) as StoredStrategyWorkspace;
        state.saves.push(snapshot);
        state.value = snapshot;
      },
    },
  };
}

interface ChartFake {
  port: StrategyChartPort;
  state: {
    data: ChartResponse | null;
    instrument: Instrument | null;
    interval: string;
    first: number | null;
    last: number | null;
    hasBarTime: boolean;
    focusCalls: BacktestTrade[];
  };
}

function makeChart(overrides: {
  data?: ChartResponse | null;
  instrument?: Instrument | null;
  interval?: string;
  first?: number | null;
  last?: number | null;
  hasBarTime?: boolean;
} = {}): ChartFake {
  const state = {
    data: "data" in overrides ? (overrides.data ?? null) : chart(),
    instrument:
      "instrument" in overrides
        ? (overrides.instrument ?? null)
        : ({ market: "spot", symbol: "BTCUSDT" } as Instrument),
    interval: overrides.interval ?? "1h",
    first: "first" in overrides ? overrides.first ?? null : 100,
    last: "last" in overrides ? overrides.last ?? null : 200,
    hasBarTime: overrides.hasBarTime ?? true,
    focusCalls: [] as BacktestTrade[],
  };
  const port: StrategyChartPort = {
    get data(): ChartResponse | null {
      return state.data;
    },
    get instrument(): Instrument | null {
      return state.instrument;
    },
    get interval(): string {
      return state.interval;
    },
    firstBarTime: () => state.first,
    lastBarTime: () => state.last,
    focusTrade: (trade: BacktestTrade): void => {
      state.focusCalls.push(trade);
    },
    hasBarTime: () => state.hasBarTime,
  };
  return { port, state };
}

interface ResultsFake {
  port: StrategyResultsPort;
  calls: string[];
}

function makeResults(): ResultsFake {
  const calls: string[] = [];
  return {
    calls,
    port: {
      hide: () => {
        calls.push("hide");
      },
      setTabs: (tabs, activeId) => {
        calls.push(
          `tabs:${activeId ?? "null"}:${tabs.map((tab) => tab.id).join("|")}`,
        );
      },
      showRunning: (tab) => {
        calls.push(`running:${tab.id}`);
      },
      showError: (tab, message) => {
        calls.push(`error:${tab.id}:${message}`);
      },
      show: (tab, run) => {
        calls.push(`show:${tab.id}:${String(run.metrics.total_net)}:${run.metrics.n}`);
      },
      setTrials: (records, error) => {
        calls.push(`trials:${records.length}:${error ?? "null"}`);
      },
    },
  };
}

interface HarnessOptions {
  storage?: ReturnType<typeof makeStorage>;
  chart?: ReturnType<typeof makeChart>;
  reviewActive?: boolean;
  strategiesHandler?: () => Promise<{ strategies: StrategyRow[] }>;
  backtestHandler?: (
    body: BacktestRequest,
    attempt: number,
  ) => Promise<BacktestResponse>;
  trialsHandler?: () => Promise<{ records: TrialRow[] }>;
  contextHandler?: (
    instrument: Instrument,
    interval: string,
    start: number,
  ) => Promise<ChartResponse | null>;
}

interface Harness {
  desk: StrategyDesk;
  chart: ChartFake;
  results: ResultsFake;
  storage: ReturnType<typeof makeStorage>;
  overlays: unknown[][];
  toasts: string[];
  errors: string[];
  openedSettings: ActiveStrategy[];
  catalogLoaded: StrategyRow[][];
  catalogErrors: string[];
  backtestRequests: BacktestRequest[];
  legendRefreshes: number;
  trialFetches: number;
  contextCalls: Array<{
    instrument: Instrument;
    interval: string;
    start: number;
  }>;
  reviewState: { active: boolean };
}

function createHarness(options: HarnessOptions = {}): Harness {
  const created = makePane("active");
  const panes: ChartPane[] = [created.pane];
  const workspace: StrategyWorkspacePort = {
    get active(): ChartPane {
      return panes[0]!;
    },
    visiblePanes: () => panes,
  };
  const chart = options.chart ?? makeChart();
  const results = makeResults();
  const storage = options.storage ?? makeStorage();
  const toasts: string[] = [];
  const errors: string[] = [];
  const openedSettings: ActiveStrategy[] = [];
  const catalogLoaded: StrategyRow[][] = [];
  const catalogErrors: string[] = [];
  const backtestRequests: BacktestRequest[] = [];
  const contextCalls: Harness["contextCalls"] = [];
  const reviewState = { active: options.reviewActive ?? false };
  const counts = { legendRefreshes: 0, trialFetches: 0 };
  let backtestAttempt = 0;

  const host: StrategyDeskHost = {
    workspace,
    chart: chart.port,
    results: results.port,
    isReviewActive: () => reviewState.active,
    showToast: (message) => {
      toasts.push(message);
    },
    showError: (message) => {
      errors.push(message);
    },
    onLegendChanged: () => {
      counts.legendRefreshes += 1;
    },
    openSettings: (strategy) => {
      openedSettings.push(strategy);
    },
    onCatalogLoaded: (rows) => {
      catalogLoaded.push([...rows]);
    },
    onCatalogError: (message) => {
      catalogErrors.push(message);
    },
    fetchStrategies:
      options.strategiesHandler ??
      (() => Promise.resolve({ strategies: [STRATEGY_A, STRATEGY_B] })),
    runBacktest: (body) => {
      backtestAttempt += 1;
      backtestRequests.push(body);
      if (options.backtestHandler !== undefined) {
        return options.backtestHandler(body, backtestAttempt);
      }
      return Promise.resolve(backtest());
    },
    fetchTrials: () => {
      counts.trialFetches += 1;
      if (options.trialsHandler !== undefined) {
        return options.trialsHandler();
      }
      return Promise.resolve({ records: [] });
    },
    loadContextWindow: (instrument, interval, start) => {
      contextCalls.push({ instrument, interval, start });
      if (options.contextHandler !== undefined) {
        return options.contextHandler(instrument, interval, start);
      }
      return Promise.resolve(null);
    },
  };

  const deskOptions: StrategyDeskOptions = { storage: storage.storage };
  const desk = new StrategyDesk(host, deskOptions);

  return {
    desk,
    chart,
    results,
    storage,
    overlays: created.overlays,
    toasts,
    errors,
    openedSettings,
    catalogLoaded,
    catalogErrors,
    backtestRequests,
    contextCalls,
    reviewState,
    get legendRefreshes(): number {
      return counts.legendRefreshes;
    },
    get trialFetches(): number {
      return counts.trialFetches;
    },
  };
}

function settingsWith(overrides: Partial<BacktestSettings> = {}): BacktestSettings {
  const base = defaultBacktestSettings();
  return {
    ...base,
    ...overrides,
    account: overrides.account ?? base.account,
  };
}

function storedState(
  overrides: Partial<StoredStrategyState> = {},
): StoredStrategyState {
  return {
    id: "a",
    color: "#123456",
    params: { period: 50 },
    backtest: settingsWith({
      range: { mode: "bars", bars: 20000 },
      segment: "train",
      feePercent: 0.1,
      slippagePercent: 0.02,
    }),
    visible: false,
    ...overrides,
  };
}

// --- init / restore -----------------------------------------------------

{
  const storage = makeStorage({
    selectedId: "a",
    strategies: [storedState(), storedState({ id: "missing" })],
  });
  const harness = createHarness({ storage });
  await harness.desk.init();
  await flush();
  assertEqual(harness.catalogLoaded.length, 1, "目录加载成功后通知宿主");
  assertDeepEqual(
    harness.catalogLoaded[0]?.map((row) => row.id),
    ["a", "b"],
    "通知完整的策略目录",
  );
  assertEqual(harness.desk.activeStrategies.length, 1, "只恢复仍存在的策略");
  const restored = harness.desk.activeStrategies[0];
  assertEqual(restored?.color, "#123456", "恢复颜色");
  assertEqual(restored?.params["period"], 50, "恢复合法参数");
  assertDeepEqual(
    restored?.backtest.range,
    { mode: "bars", bars: 20000 },
    "恢复回测区间",
  );
  assertEqual(restored?.backtest.segment, "train", "恢复回测段");
  assertEqual(restored?.visible, false, "恢复可见性");
  assertEqual(harness.desk.selectedStrategyId, "a", "恢复选中策略");
  assert(storage.saves.length >= 1, "恢复后先持久化一次");
  assertEqual(
    harness.backtestRequests.length,
    1,
    "有行情时恢复后自动重跑策略",
  );
  assertEqual(harness.backtestRequests[0]?.strategy_id, "a", "重跑恢复的策略");
  assertEqual(
    harness.backtestRequests[0]?.bars,
    20000,
    "重跑使用恢复的 bar 数",
  );
  assertDeepEqual(
    harness.backtestRequests[0]?.params,
    { period: 50 },
    "重跑使用校正后的参数",
  );
  assert(harness.legendRefreshes >= 1, "恢复后刷新图例");
  assert(
    harness.results.calls.some((call) => call.startsWith("show:a")),
    "回测完成后展示结果",
  );
}

{
  const storage = makeStorage({
    selectedId: null,
    strategies: [storedState(), storedState()],
  });
  const harness = createHarness({ storage, chart: makeChart({ data: null }) });
  await harness.desk.init();
  await flush();
  assertEqual(harness.desk.activeStrategies.length, 1, "重复策略只恢复一次");
  assertEqual(harness.desk.selectedStrategyId, null, "保留用户关闭抽屉后的空选中");
  assertEqual(harness.backtestRequests.length, 0, "无行情时不自动重跑");
  assert(harness.results.calls.includes("hide"), "空选中隐藏结果抽屉");
}

{
  const storage = makeStorage({
    selectedId: "ghost",
    strategies: [storedState()],
  });
  const harness = createHarness({ storage, chart: makeChart({ data: null }) });
  await harness.desk.init();
  assertEqual(harness.desk.selectedStrategyId, "a", "选中项失效时回退到首个策略");
}

{
  const storage = makeStorage({
    selectedId: "a",
    strategies: [storedState()],
  });
  const harness = createHarness({
    storage,
    strategiesHandler: () => Promise.reject(new Error("目录不可用")),
  });
  await harness.desk.init();
  assertDeepEqual(harness.catalogErrors, ["目录不可用"], "目录失败通知宿主");
  assertEqual(harness.catalogLoaded.length, 0, "目录失败不通知目录");
  assertEqual(harness.desk.activeStrategies.length, 0, "目录失败不恢复策略");
}

{
  const storage = makeStorage({
    selectedId: "a",
    strategies: [storedState()],
  });
  const harness = createHarness({ storage });
  harness.desk.add(STRATEGY_A);
  await flush();
  assertEqual(storage.saves.length, 0, "目录恢复前不覆盖已持久化配置");
}

{
  const harness = createHarness({ reviewActive: true });
  await harness.desk.init();
  await flush();
  assertEqual(harness.backtestRequests.length, 0, "复盘模式不自动重跑");
}

// --- add / validations --------------------------------------------------

{
  const harness = createHarness({ reviewActive: true });
  harness.desk.add(STRATEGY_A);
  assertDeepEqual(
    harness.toasts,
    ["复盘模式暂不支持策略回测，请退出后运行"],
    "复盘模式拒绝添加策略",
  );
  assertEqual(harness.desk.activeStrategies.length, 0, "拒绝后没有活动策略");
}

{
  const harness = createHarness({ chart: makeChart({ data: null }) });
  harness.desk.add(STRATEGY_A);
  assertDeepEqual(
    harness.toasts,
    ["图表尚未加载完成，请稍后再添加策略"],
    "图表未加载时拒绝添加策略",
  );
}

{
  const harness = createHarness({
    chart: makeChart({ data: chart({ interval: "15m" }) }),
  });
  harness.desk.add(STRATEGY_A);
  assertDeepEqual(
    harness.toasts,
    ["策略A 不支持 15m 周期"],
    "不支持当前周期时拒绝添加策略",
  );
  assertEqual(harness.backtestRequests.length, 0, "被拒绝的策略不发起回测");
}

// --- add success / runStrategy -----------------------------------------

{
  const pending = deferred<BacktestResponse>();
  const harness = createHarness({
    backtestHandler: () => pending.promise,
  });
  harness.desk.add(STRATEGY_A);
  const strategy = harness.desk.activeStrategies[0];
  assertEqual(harness.desk.activeStrategies.length, 1, "添加策略");
  assertEqual(harness.desk.selectedStrategyId, "a", "新策略自动选中");
  assertEqual(strategy?.color, STRATEGY_COLORS[0], "选择首个未用颜色");
  assertDeepEqual(strategy?.params, { period: 10 }, "参数使用目录默认值");
  assertDeepEqual(
    strategy?.backtest.range,
    { mode: "bars", bars: DEFAULT_BACKTEST_BARS },
    "默认回测区间为最近 5000 根",
  );
  assertEqual(strategy?.backtest.segment, "full", "默认整段回测");
  assertEqual(strategy?.backtest.feePercent, DEFAULT_FEE_PERCENT, "默认手续费");
  assertEqual(
    strategy?.backtest.slippagePercent,
    DEFAULT_SLIPPAGE_PERCENT,
    "默认滑点",
  );
  assertEqual(strategy?.visible, true, "默认可见");
  assertEqual(strategy?.running, true, "回测开始标记运行中");
  assert(harness.results.calls.includes("running:a"), "结果面板显示运行中");
  assert(
    harness.results.calls.includes("tabs:a:a"),
    "结果面板页签同步当前选中",
  );
  assert(
    harness.legendRefreshes >= 2,
    "添加与运行状态变化都会刷新图例",
  );
  assertDeepEqual(
    harness.backtestRequests[0],
    {
      strategy_id: "a",
      market: "spot",
      symbol: "BTCUSDT",
      interval: "1h",
      params: { period: 10 },
      bars: DEFAULT_BACKTEST_BARS,
      segment: "full",
      start: null,
      end: null,
      all_history: false,
      marker_start: 100,
      marker_end: 200,
      acknowledge_holdout: false,
      fee: DEFAULT_FEE_PERCENT / 100,
      slippage: DEFAULT_SLIPPAGE_PERCENT / 100,
      account: {
        initial_capital: 100_000,
        sizing: "fixed_notional",
        order_notional: 100_000,
        leverage_long: 1,
        leverage_short: 1,
      },
    },
    "回测请求体字段完整",
  );
  assertEqual(
    strategy?.backtest.account.initialCapital,
    100_000,
    "默认初始资金",
  );
  const activeOverlays = harness.overlays.at(-1)?.[0] as Array<{
    key: string;
    visible: boolean;
  }>;
  assertEqual(activeOverlays[0]?.key, "a", "覆盖层按策略 id 标识");
  assertEqual(activeOverlays[0]?.visible, true, "覆盖层跟随可见性");

  pending.resolve(backtest({ recorded: true, net: 0.2, n: 7 }));
  await flush();
  assertEqual(strategy?.running, false, "回测完成清除运行中");
  assertEqual(strategy?.run?.metrics.n, 7, "保存回测结果");
  assertEqual(harness.trialFetches, 1, "入账回测触发研究记录刷新");
  assert(
    harness.results.calls.some((call) => call.startsWith("show:a:")),
    "完成后展示结果",
  );
  assert(
    harness.results.calls.some((call) => call.startsWith("trials:")),
    "刷新研究记录写入结果面板",
  );

  harness.desk.add(STRATEGY_B);
  assertEqual(harness.desk.activeStrategies.length, 2, "可添加第二个策略");
  assertEqual(
    harness.desk.activeStrategies[1]?.color,
    STRATEGY_COLORS[1],
    "第二个策略使用下一个颜色",
  );
  const beforeDuplicate = harness.backtestRequests.length;
  harness.desk.add(STRATEGY_A);
  assertEqual(harness.desk.activeStrategies.length, 2, "重复策略被忽略");
  assertEqual(harness.backtestRequests.length, beforeDuplicate, "重复添加不重跑");
  await flush();
}

{
  const harness = createHarness({
    backtestHandler: () => Promise.reject(new Error("回测失败")),
  });
  harness.desk.add(STRATEGY_A);
  await flush();
  const strategy = harness.desk.activeStrategies[0];
  assertEqual(strategy?.running, false, "失败后清除运行中");
  assertEqual(strategy?.error, "回测失败", "记录回测错误");
  assertEqual(strategy?.run, null, "失败清空结果");
  assert(harness.results.calls.includes("error:a:回测失败"), "结果面板显示错误");
}

{
  const harness = createHarness();
  harness.desk.add(STRATEGY_A);
  await flush();
  harness.chart.state.data = chart({ interval: "15m" });
  harness.desk.rerunStrategies();
  await flush();
  const strategy = harness.desk.activeStrategies[0];
  assertEqual(strategy?.error, "策略A 不支持 15m", "重跑时不支持周期写入错误");
  assertEqual(strategy?.running, false, "不支持周期不保持运行中");
  assertEqual(harness.backtestRequests.length, 1, "不支持周期不发起新回测");
}

{
  const first = deferred<BacktestResponse>();
  const second = deferred<BacktestResponse>();
  const harness = createHarness({
    backtestHandler: (_body, attempt) =>
      attempt === 1 ? first.promise : second.promise,
  });
  harness.desk.add(STRATEGY_A);
  harness.desk.applySettings(
    "a",
    { period: 20 },
    settingsWith({
      range: { mode: "bars", bars: 20000 },
      segment: "holdout",
      feePercent: 0.1,
      slippagePercent: 0.05,
    }),
  );
  const strategy = harness.desk.activeStrategies[0];
  assertEqual(strategy?.params["period"], 20, "设置更新参数");
  assertDeepEqual(
    strategy?.backtest.range,
    { mode: "bars", bars: 20000 },
    "设置更新回测区间",
  );
  assertEqual(strategy?.backtest.segment, "holdout", "设置更新回测段");
  assertEqual(strategy?.backtest.feePercent, 0.1, "设置更新手续费");
  assertEqual(strategy?.backtest.slippagePercent, 0.05, "设置更新滑点");
  assertEqual(
    harness.backtestRequests[1]?.acknowledge_holdout,
    true,
    "holdout 回测确认消费",
  );
  assertEqual(harness.backtestRequests[1]?.bars, 20000, "新回测使用新设置");

  first.resolve(backtest({ net: 0.01 }));
  await flush();
  assertEqual(strategy?.run, null, "过期回测结果被丢弃");
  assertEqual(strategy?.running, true, "过期结果不改变运行中状态");

  second.resolve(backtest({ net: 0.02, n: 3 }));
  await flush();
  assertEqual(strategy?.run?.metrics.total_net, 0.02, "最新回测结果生效");
  assertEqual(strategy?.running, false, "最新回测完成清除运行中");
}

{
  const harness = createHarness();
  harness.desk.add(STRATEGY_A);
  await flush();
  const requestsBefore = harness.backtestRequests.length;
  harness.desk.applySettings(
    "a",
    { period: 20 },
    settingsWith({ segment: "holdout" }),
  );
  assertDeepEqual(
    harness.desk.activeStrategies[0]?.backtest.range,
    { mode: "bars", bars: DEFAULT_BACKTEST_BARS },
    "默认区间保持最近 5000 根",
  );
  assertEqual(
    harness.desk.activeStrategies[0]?.backtest.segment,
    "holdout",
    "提交段生效",
  );
  assertEqual(
    harness.desk.activeStrategies[0]?.backtest.feePercent,
    DEFAULT_FEE_PERCENT,
    "缺省手续费回退默认",
  );
  assertEqual(harness.backtestRequests.length, requestsBefore + 1, "设置提交后重跑");
  await flush();
  harness.desk.applySettings("missing", { period: 1 }, defaultBacktestSettings());
  assertEqual(
    harness.backtestRequests.length,
    requestsBefore + 1,
    "未知策略设置提交被忽略",
  );

  harness.desk.rerunStrategies();
  await flush();
  const holdout = harness.desk.activeStrategies[0];
  assertEqual(
    harness.backtestRequests.length,
    requestsBefore + 1,
    "holdout 不自动重跑",
  );
  assertEqual(holdout?.error, "Holdout 不自动重跑，请在设置中手动运行", "holdout 标记错误");
  assertEqual(holdout?.run, null, "holdout 清空旧结果");
}

// --- remove / select / toggle / close ------------

{
  const pendingA = deferred<BacktestResponse>();
  const pendingB = deferred<BacktestResponse>();
  const harness = createHarness({
    backtestHandler: (body, attempt) => {
      void body;
      return attempt === 1 ? pendingA.promise : pendingB.promise;
    },
  });
  harness.desk.add(STRATEGY_A);
  harness.desk.add(STRATEGY_B);
  assertEqual(harness.desk.selectedStrategyId, "b", "后添加的策略选中");
  harness.desk.remove("b");
  assertEqual(harness.desk.activeStrategies.length, 1, "移除选中策略");
  assertEqual(harness.desk.selectedStrategyId, "a", "移除后选中剩余策略");
  pendingB.resolve(backtest({ net: 99 }));
  await flush();
  assertEqual(
    harness.desk.activeStrategies[0]?.row.id,
    "a",
    "被移除策略的迟到结果不影响列表",
  );
  const callsBefore = harness.results.calls.length;
  harness.desk.remove("missing");
  assertEqual(harness.results.calls.length, callsBefore, "移除未知策略无副作用");
  pendingA.resolve(backtest({ net: 0.1 }));
  await flush();
  harness.desk.remove("a");
  assertEqual(harness.desk.selectedStrategyId, null, "移除最后一个策略清空选中");
  assert(harness.results.calls.at(-1) === "hide", "无选中策略时隐藏结果抽屉");
}

{
  const harness = createHarness();
  harness.desk.add(STRATEGY_A);
  await flush();
  harness.desk.applySettings("a", { period: 25 }, defaultBacktestSettings());
  harness.desk.select("a");
  assertEqual(harness.desk.selectedStrategyId, "a", "选择策略");
  harness.desk.select("missing");
  assertEqual(harness.desk.selectedStrategyId, "a", "选择未知策略保持原选中");
  harness.desk.closeResults();
  assertEqual(harness.desk.selectedStrategyId, null, "关闭结果抽屉清空选中");
  assert(harness.results.calls.includes("hide"), "关闭抽屉后隐藏结果");
  harness.desk.toggleVisible("a");
  assertEqual(harness.desk.activeStrategies[0]?.visible, false, "切换策略可见性");
  const overlays = harness.overlays.at(-1)?.[0] as Array<{ visible: boolean }>;
  assertEqual(overlays[0]?.visible, false, "覆盖层同步可见性");
  harness.desk.toggleVisible("missing");
  assertEqual(harness.desk.activeStrategies[0]?.visible, false, "未知策略可见性不变");
  assertEqual(harness.desk.has("a"), true, "has 识别活动策略");
  assertEqual(harness.desk.has("missing"), false, "has 不识别未知策略");
}

{
  const harness = createHarness();
  harness.desk.add(STRATEGY_A);
  await flush();
  const savesBefore = harness.storage.saves.length;
  const refreshesBefore = harness.legendRefreshes;
  const overlaysBefore = harness.overlays.length;
  harness.reviewState.active = true;
  harness.desk.updateWorkspace();
  assertEqual(harness.storage.saves.length, savesBefore, "复盘模式不写策略缓存");
  assertEqual(harness.legendRefreshes, refreshesBefore, "复盘模式不刷新策略图例");
  assertEqual(harness.overlays.length, overlaysBefore, "复盘模式不写策略覆盖层");
  assert(harness.results.calls.at(-1) === "hide", "复盘模式隐藏结果抽屉");
  harness.desk.select("a");
  assert(harness.results.calls.at(-1) === "hide", "复盘模式选择也保持隐藏");
}

// --- legendRows ---------------------------------------------------------

{
  const pending = deferred<BacktestResponse>();
  const harness = createHarness({
    backtestHandler: () => pending.promise,
  });
  harness.desk.add(STRATEGY_A);
  const runningRows = harness.desk.legendRows();
  assertDeepEqual(
    {
      key: runningRows[0]?.key,
      color: runningRows[0]?.color,
      name: runningRows[0]?.name,
      meta: runningRows[0]?.meta,
      visible: runningRows[0]?.visible,
      active: runningRows[0]?.active,
      warning: runningRows[0]?.warning,
      hasValueHost: runningRows[0]?.valueHostKey !== undefined,
    },
    {
      key: "strategy:a",
      color: STRATEGY_COLORS[0],
      name: "策略A",
      meta: "运行中…",
      visible: true,
      active: true,
      warning: false,
      hasValueHost: false,
    },
    "运行中策略图例行字段",
  );
  pending.resolve(backtest({ net: 0.12, n: 20 }));
  await flush();
  const completedRows = harness.desk.legendRows();
  assertEqual(
    completedRows[0]?.meta,
    `${percent(0.12)} · 20 笔`,
    "完成策略 meta 展示收益与笔数",
  );
  completedRows[0]?.onMain();
  assertEqual(harness.desk.selectedStrategyId, "a", "点击图例选中策略");
  completedRows[0]?.onToggle();
  assertEqual(harness.desk.activeStrategies[0]?.visible, false, "图例按钮切换可见性");
  completedRows[0]?.onSettings();
  assertEqual(harness.openedSettings.length, 1, "图例齿轮打开设置");
  completedRows[0]?.onRemove();
  assertEqual(harness.desk.activeStrategies.length, 0, "图例移除删除策略");

  harness.reviewState.active = true;
  assertEqual(harness.desk.legendRows().length, 0, "复盘模式不提供策略图例行");
}

{
  const harness = createHarness({
    backtestHandler: () => Promise.reject(new Error("失败")),
  });
  harness.desk.add(STRATEGY_A);
  await flush();
  const row = harness.desk.legendRows()[0];
  assertEqual(row?.meta, "回测失败", "失败策略 meta 显示回测失败");
  assertEqual(row?.warning, true, "失败策略图例标记警告");
  assertEqual(harness.results.calls.at(-1), "error:a:失败", "失败结果写入抽屉");
}

// --- 测试期与账户参数：设置后进入回测请求 ---------------------------------

{
  const harness = createHarness();
  harness.desk.add(STRATEGY_A);
  await flush();
  harness.desk.applySettings(
    "a",
    { period: 20 },
    settingsWith({
      range: { mode: "all" },
      account: {
        initialCapital: 50_000,
        sizing: "strategy_notional",
        orderNotional: 25_000,
        leverageLong: 2,
        leverageShort: 3,
      },
    }),
  );
  await flush();
  const request = harness.backtestRequests.at(-1);
  assertEqual(request?.all_history, true, "整个历史模式传 all_history");
  assertEqual(request?.start, null, "整个历史不带 start");
  assertEqual(request?.end, null, "整个历史不带 end");
  assertDeepEqual(
    request?.account,
    {
      initial_capital: 50_000,
      sizing: "strategy_notional",
      order_notional: 25_000,
      leverage_long: 2,
      leverage_short: 3,
    },
    "账户参数映射进请求",
  );

  harness.desk.applySettings(
    "a",
    { period: 20 },
    settingsWith({
      range: { mode: "custom", start: "2026-01-01", end: "2026-02-01" },
    }),
  );
  await flush();
  const custom = harness.backtestRequests.at(-1);
  assertEqual(custom?.start, "2026-01-01", "自定义开始日期");
  assertEqual(custom?.end, "2026-02-01", "自定义结束日期");
  assertEqual(custom?.all_history, false, "自定义范围不传 all_history");

  harness.desk.applySettings(
    "a",
    { period: 20 },
    settingsWith({ range: { mode: "days", days: 7 } }),
  );
  await flush();
  const days = harness.backtestRequests.at(-1);
  assertEqual(days?.start, "1969-12-25", "过去 7 天以最新 K 线为锚");
  assertEqual(days?.end, "1970-01-01", "过去 7 天结束日期");

  harness.desk.applySettings(
    "a",
    { period: 20 },
    settingsWith({ range: { mode: "bars", bars: 12345 } }),
  );
  await flush();
  const bars = harness.backtestRequests.at(-1);
  assertEqual(bars?.bars, 12345, "最近 N 根支持任意正整数");
  assertEqual(bars?.start, null, "根数模式不带 start");
  assertEqual(bars?.end, null, "根数模式不带 end");
  assertEqual(bars?.all_history, false, "根数模式不传 all_history");
}

// --- focusTrade ---------------------------------------------------------

{
  const contextData = chart({
    bars: [
      { time: 0, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
      { time: 100, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
    ],
  });
  const harness = createHarness({
    contextHandler: () => Promise.resolve(contextData),
  });
  harness.desk.add(STRATEGY_A);
  await flush();
  await harness.desk.focusTrade(TRADE);
  assertDeepEqual(harness.contextCalls, [
    {
      instrument: { market: "spot", symbol: "BTCUSDT" },
      interval: "1h",
      start: 50 - 300 * 3600,
    },
  ], "交易早于当前视野时加载前文上下文");
  assertEqual(harness.chart.state.focusCalls[0], TRADE, "数据覆盖后定位到交易");
  assertEqual(harness.errors.length, 0, "定位成功不报错");
}

{
  const harness = createHarness({
    contextHandler: () =>
      Promise.resolve(
        chart({
          bars: [
            { time: 0, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
          ],
        }),
      ),
  });
  harness.desk.add(STRATEGY_A);
  await flush();
  harness.chart.state.hasBarTime = false;
  await harness.desk.focusTrade(TRADE);
  assertEqual(harness.chart.state.focusCalls.length, 0, "未覆盖交易时不定位");
  assertDeepEqual(
    harness.errors,
    ["已加载 1 根 K 线仍无法覆盖该笔交易，可能超出交易所可提供的历史"],
    "上下文仍无法覆盖时提示用户",
  );
}

{
  const harness = createHarness();
  harness.desk.add(STRATEGY_A);
  await flush();
  harness.chart.state.first = 40;
  await harness.desk.focusTrade(TRADE);
  assertEqual(harness.contextCalls.length, 0, "交易已在当前视野时不加载上下文");
  assertEqual(harness.chart.state.focusCalls[0], TRADE, "直接定位到交易");

  harness.chart.state.first = null;
  await harness.desk.focusTrade(TRADE);
  assertEqual(harness.contextCalls.length, 0, "无首根时间时直接定位");
  assertEqual(harness.chart.state.focusCalls.length, 2, "无首根时间也调用定位");
}

{
  const harness = createHarness();
  harness.desk.add(STRATEGY_A);
  await flush();
  harness.desk.toggleVisible("a");
  assertEqual(harness.desk.activeStrategies[0]?.visible, false, "准备隐藏策略");
  const refreshes = harness.legendRefreshes;
  harness.chart.state.first = 40;
  await harness.desk.focusTrade(TRADE);
  assertEqual(harness.desk.activeStrategies[0]?.visible, true, "定位交易时自动显示策略");
  assert(harness.legendRefreshes > refreshes, "显示策略后刷新工作区");
}

{
  const harness = createHarness({
    contextHandler: () => Promise.resolve(null),
  });
  harness.desk.add(STRATEGY_A);
  await flush();
  await harness.desk.focusTrade(TRADE);
  assertEqual(harness.chart.state.focusCalls.length, 0, "上下文加载被丢弃时不定位");
  assertEqual(harness.errors.length, 0, "上下文被丢弃不报错");
}

{
  const harness = createHarness({
    contextHandler: () => Promise.reject(new Error("定位加载失败")),
  });
  harness.desk.add(STRATEGY_A);
  await flush();
  await harness.desk.focusTrade(TRADE);
  assertDeepEqual(harness.errors, ["定位加载失败"], "定位加载失败提示错误");
}

{
  const harness = createHarness({
    chart: makeChart({ first: 100, last: 200 }),
  });
  // 没有选中策略时点击交易直接忽略。
  await harness.desk.focusTrade(TRADE);
  assertEqual(harness.contextCalls.length, 0, "未选中策略时不加载上下文");
  assertEqual(harness.chart.state.focusCalls.length, 0, "未选中策略时不定位");

  harness.desk.add(STRATEGY_A);
  await flush();
  harness.chart.state.instrument = null;
  harness.chart.state.first = 100;
  await harness.desk.focusTrade(TRADE);
  assertEqual(harness.contextCalls.length, 0, "无当前标的不加载上下文");
}

// --- refreshTrials ------------------------------------------------------

{
  const trial = {
    trial_id: "t1",
    spec_hash: "h",
    hypothesis_id: "x",
    family: "f",
    version: "1",
    tier: "T1",
    n: 10,
    mean: 0.1,
    ci_low: 0,
    ci_high: 0.2,
    p_adjusted: 0.5,
    data_start: "",
    data_end: "",
    recorded_at: "",
    note: null,
  } as TrialRow;
  let fail = false;
  const harness = createHarness({
    trialsHandler: () => {
      if (fail) {
        return Promise.reject(new Error("台账不可用"));
      }
      return Promise.resolve({ records: [trial] });
    },
  });
  await harness.desk.refreshTrials();
  assert(
    harness.results.calls.includes("trials:1:null"),
    "研究记录成功写入结果面板",
  );
  fail = true;
  await harness.desk.refreshTrials();
  assert(
    harness.results.calls.includes("trials:1:台账不可用"),
    "失败保留旧记录并展示错误",
  );
}

