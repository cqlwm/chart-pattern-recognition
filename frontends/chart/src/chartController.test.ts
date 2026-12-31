/** 图表加载控制器：模式切换、请求守卫、趋势参数与时间图加载/刷新。 */

import type { ChartQuery, TrendBarsQuery } from "./api.ts";
import {
  ChartController,
  type ChartControllerHost,
  type ChartFeedbackPort,
  type ChartSessionPort,
  type ChartWorkspacePort,
} from "./chartController.ts";
import type { ChartPane } from "./chartWorkspace.ts";
import type { Instrument } from "./instrument.ts";
import { DEFAULT_TREND_PARAMS, type ChartMode, type TrendParams } from "./prefs.ts";
import type { ChartResponse, Market, TrendBarsResponse } from "./types.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`chartController: ${message}`);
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

const SPOT_BTC: Instrument = { market: "spot", symbol: "BTCUSDT" };
const SPOT_ETH: Instrument = { market: "spot", symbol: "ETHUSDT" };

function chartData(overrides: {
  market?: Market;
  symbol?: string;
  interval?: string;
  firstTime?: number;
  bars?: ChartResponse["bars"];
} = {}): ChartResponse {
  const firstTime = overrides.firstTime ?? 1_700_000_000;
  return {
    market: overrides.market ?? "spot",
    symbol: overrides.symbol ?? "BTCUSDT",
    interval: overrides.interval ?? "1h",
    bars:
      overrides.bars ??
      ([
        {
          time: firstTime,
          open: 1,
          high: 2,
          low: 0.5,
          close: 1.5,
          volume: 10,
          is_complete: true,
        },
      ] as unknown as ChartResponse["bars"]),
    pivots: [],
    patterns: [],
    trend_speed: null,
    stale: false,
  } as unknown as ChartResponse;
}

function trendData(overrides: {
  market?: Market;
  symbol?: string;
  interval?: string;
  atrPeriod?: number;
  atrMultiple?: number;
} = {}): TrendBarsResponse {
  return {
    market: overrides.market ?? "spot",
    symbol: overrides.symbol ?? "BTCUSDT",
    interval: overrides.interval ?? "1h",
    atr_period: overrides.atrPeriod ?? 8,
    atr_multiple: overrides.atrMultiple ?? 1,
    bars: [],
    warmup_bars: 0,
    stale: false,
  } as unknown as TrendBarsResponse;
}

interface PaneOptions {
  id?: string;
  instrument?: Instrument;
  interval?: string;
  data?: ChartResponse | null;
}

function makePane(options: PaneOptions = {}): ChartPane {
  const pane = {
    id: options.id ?? "p1",
    instrument: options.instrument ?? SPOT_BTC,
    interval: options.interval ?? "1h",
    data: options.data ?? null,
    query: null,
    studyWorkspace: null,
    studyAbort: null,
    refreshWindow: null,
    seq: 0,
    loading: false,
    loadingMore: false,
    historyExhausted: false,
    readoutEl: { textContent: "" },
    updateLoadMoreCount: 0,
    statuses: [] as Array<{ text: string; tone: string | undefined }>,
    updateHeader(): void {},
    updateLoadMore(): void {
      this.updateLoadMoreCount += 1;
    },
    setStatus(text: string, tone?: string): void {
      this.statuses.push({ text, tone });
    },
  };
  return pane as unknown as ChartPane;
}

function paneLoadMoreUpdates(pane: ChartPane): number {
  const target = pane as unknown as { updateLoadMoreCount?: number };
  return target.updateLoadMoreCount ?? 0;
}

function paneStatus(pane: ChartPane): {
  text: string;
  tone: string | undefined;
} | undefined {
  const target = pane as unknown as {
    statuses?: Array<{ text: string; tone: string | undefined }>;
  };
  return target.statuses?.at(-1);
}

interface FeedbackFake {
  port: ChartFeedbackPort;
  events: string[];
  loadingStates: boolean[];
}

function makeFeedback(): FeedbackFake {
  let loading = false;
  const events: string[] = [];
  const loadingStates: boolean[] = [];
  return {
    events,
    loadingStates,
    port: {
      get isLoading(): boolean {
        return loading;
      },
      setLoading(next: boolean): void {
        loading = next;
        loadingStates.push(next);
        events.push(`loading:${String(next)}`);
      },
      hideError(): void {
        events.push("hideError");
      },
      showError(message: string): void {
        events.push(`error:${message}`);
      },
      showToast(message: string): void {
        events.push(`toast:${message}`);
      },
    },
  };
}

interface HarnessOptions {
  mode?: ChartMode;
  trendParams?: TrendParams;
  panes?: ChartPane[];
  instrument?: Instrument | null;
  locked?: boolean;
  minScore?: number;
  sessionData?: ChartResponse | null;
  chartHandler?: (query: ChartQuery, attempt: number) => Promise<ChartResponse>;
  trendHandler?: (
    query: TrendBarsQuery,
    attempt: number,
  ) => Promise<TrendBarsResponse>;
}

interface Harness {
  controller: ChartController;
  panes: ChartPane[];
  feedback: FeedbackFake;
  session: ChartSessionPort;
  sessionIntevalChanges: string[];
  chartFetches: ChartQuery[];
  trendFetches: TrendBarsQuery[];
  applyPane: Array<{
    pane: ChartPane;
    data: ChartResponse;
    rerun: boolean;
    query: ChartQuery;
  }>;
  showTrend: Array<{
    data: TrendBarsResponse;
    resetView: boolean;
    syncScope: boolean;
  }>;
  showTimeMode: ChartResponse[];
  modeUi: ChartMode[];
  trendInputs: TrendParams[];
  loadStarts: Array<{ instrument: Instrument; mode: ChartMode }>;
  activeIntervalChanges: Array<{ pane: ChartPane; interval: string }>;
  trendStatuses: Array<{ text: string; tone: string }>;
  setInstruments: Instrument[];
  timers: Map<number, { callback: () => void; delayMs: number }>;
  runTimers(): void;
  counts: {
    abortReplay: number;
    schedule: number;
    runTask: number;
    resolveSymbol: number;
  };
}

function createHarness(options: HarnessOptions = {}): Harness {
  const panes = options.panes ?? [makePane({ data: chartData() })];
  const feedback = makeFeedback();
  const chartFetches: ChartQuery[] = [];
  const trendFetches: TrendBarsQuery[] = [];
  const applyPane: Harness["applyPane"] = [];
  const showTrend: Harness["showTrend"] = [];
  const showTimeMode: ChartResponse[] = [];
  const modeUi: ChartMode[] = [];
  const trendInputs: TrendParams[] = [];
  const loadStarts: Harness["loadStarts"] = [];
  const activeIntervalChanges: Harness["activeIntervalChanges"] = [];
  const trendStatuses: Harness["trendStatuses"] = [];
  const setInstruments: Instrument[] = [];
  const timers = new Map<number, { callback: () => void; delayMs: number }>();
  const sessionIntervalChanges: string[] = [];
  const counts = { abortReplay: 0, schedule: 0, runTask: 0, resolveSymbol: 0 };
  let nextTimer = 1;
  let chartAttempt = 0;
  let trendAttempt = 0;
  let currentInterval = panes[0]?.interval ?? "1h";

  const workspace: ChartWorkspacePort = {
    get active(): ChartPane {
      const active = panes[0];
      if (active === undefined) {
        throw new Error("测试工作区没有活动面板");
      }
      return active;
    },
    visiblePanes: () => panes,
    setInstrument: (instrument: Instrument): void => {
      setInstruments.push(instrument);
    },
  };

  const session: ChartSessionPort = {
    data: options.sessionData ?? null,
    get interval(): string {
      return currentInterval;
    },
    setInterval(interval: string): void {
      currentInterval = interval;
      sessionIntervalChanges.push(interval);
    },
  };

  const host: ChartControllerHost = {
    workspace,
    session,
    feedback: feedback.port,
    fetchChart: (query: ChartQuery): Promise<ChartResponse> => {
      chartAttempt += 1;
      chartFetches.push(query);
      if (options.chartHandler !== undefined) {
        return options.chartHandler(query, chartAttempt);
      }
      return Promise.resolve(
        chartData({
          market: query.market,
          symbol: query.symbol,
          interval: query.interval,
        }),
      );
    },
    fetchTrendBars: (
      query: TrendBarsQuery,
    ): Promise<TrendBarsResponse> => {
      trendAttempt += 1;
      trendFetches.push(query);
      if (options.trendHandler !== undefined) {
        return options.trendHandler(query, trendAttempt);
      }
      return Promise.resolve(
        trendData({
          market: query.market,
          symbol: query.symbol,
          interval: query.interval,
          atrPeriod: query.atrPeriod,
          atrMultiple: query.atrMultiple,
        }),
      );
    },
    resolveSymbol: (): Instrument | null => {
      counts.resolveSymbol += 1;
      return options.instrument === undefined
        ? SPOT_BTC
        : options.instrument;
    },
    isLocked: () => options.locked ?? false,
    patternMinScore: () => options.minScore ?? 0.45,
    applyPane: (pane, data, rerun, query): void => {
      applyPane.push({ pane, data, rerun, query });
      pane.data = data;
      pane.instrument = { market: data.market, symbol: data.symbol };
      pane.interval = data.interval;
    },
    abortReplay: (): void => {
      counts.abortReplay += 1;
    },
    onLoadStart: (instrument, mode): void => {
      loadStarts.push({ instrument, mode });
    },
    scheduleAutoRefresh: (): void => {
      counts.schedule += 1;
    },
    runAutoRefreshTask: (task: () => Promise<void>): Promise<void> => {
      counts.runTask += 1;
      return task();
    },
    applyModeUi: (mode): void => {
      modeUi.push(mode);
    },
    applyTrendInputs: (params): void => {
      trendInputs.push(params);
    },
    showTrend: (data, resetView, syncScope): void => {
      showTrend.push({ data, resetView, syncScope });
    },
    setTrendStatus: (text, tone): void => {
      trendStatuses.push({ text, tone });
    },
    showTimeMode: (data): void => {
      showTimeMode.push(data);
    },
    onActiveIntervalChanged: (_pane, interval): void => {
      const pane = panes[0];
      if (pane !== undefined) {
        activeIntervalChanges.push({ pane, interval });
      }
    },
    setTimer: (callback, delayMs): number => {
      const handle = nextTimer;
      nextTimer += 1;
      timers.set(handle, { callback, delayMs });
      return handle;
    },
    clearTimer: (handle): void => {
      timers.delete(handle);
    },
  };

  const controller = new ChartController(host, {
    mode: options.mode ?? "time",
    trendParams: options.trendParams ?? { ...DEFAULT_TREND_PARAMS },
  });

  return {
    controller,
    panes,
    feedback,
    trendStatuses,
    session,
    sessionIntevalChanges: sessionIntervalChanges,
    chartFetches,
    trendFetches,
    applyPane,
    showTrend,
    showTimeMode,
    modeUi,
    trendInputs,
    loadStarts,
    activeIntervalChanges,
    setInstruments,
    timers,
    runTimers(): void {
      const pending = [...timers.values()];
      timers.clear();
      for (const timer of pending) {
        timer.callback();
      }
    },
    counts,
  };
}

// --- load ---------------------------------------------------------------

{
  const paneA = makePane({ id: "a", data: null, interval: "1h" });
  const paneB = makePane({
    id: "b",
    data: null,
    instrument: SPOT_ETH,
    interval: "4h",
  });
  const harness = createHarness({ panes: [paneA, paneB], minScore: 0.6 });
  await harness.controller.load();
  assertEqual(harness.chartFetches.length, 2, "时间模式加载所有可见面板");
  assertDeepEqual(
    {
      market: harness.chartFetches[0]?.market,
      symbol: harness.chartFetches[0]?.symbol,
      interval: harness.chartFetches[0]?.interval,
      limit: harness.chartFetches[0]?.limit,
      patternMinScore: harness.chartFetches[0]?.patternMinScore,
    },
    {
      market: "spot",
      symbol: "BTCUSDT",
      interval: "1h",
      limit: 1000,
      patternMinScore: 0.6,
    },
    "加载查询包含当前面板标的、周期、批次与形态阈值",
  );
  assertEqual(harness.applyPane.length, 2, "每个面板各应用一次数据");
  assertEqual(harness.applyPane[0]?.rerun, true, "活动面板加载后重跑策略");
  assertEqual(harness.applyPane[1]?.rerun, false, "非活动面板不重跑策略");
  assertDeepEqual(harness.feedback.loadingStates, [true, false], "加载态切换");
  assertEqual(harness.counts.abortReplay, 1, "手动加载前中止回放");
  assertEqual(harness.counts.schedule, 1, "加载后重排自动刷新");
  assertDeepEqual(
    harness.loadStarts.map((item) => item.mode),
    ["time"],
    "时间模式通知加载开始",
  );
}

{
  const harness = createHarness({ instrument: null });
  await harness.controller.load();
  assertEqual(harness.counts.abortReplay, 1, "非法标的也先中止回放");
  assertEqual(harness.chartFetches.length, 0, "非法标的不发请求");
  assertDeepEqual(harness.feedback.loadingStates, [], "非法标的不切换加载态");
}

{
  const harness = createHarness({
    mode: "trend",
    trendParams: { period: 10, multiple: 2.5, showIncomplete: false },
  });
  await harness.controller.load();
  assertEqual(harness.chartFetches.length, 0, "趋势模式不加载时间图");
  assertDeepEqual(harness.trendFetches[0], {
    market: "spot",
    symbol: "BTCUSDT",
    interval: "1h",
    limit: 1000,
    atrPeriod: 10,
    atrMultiple: 2.5,
  }, "趋势查询使用当前参数");
  assertEqual(harness.showTrend.length, 1, "趋势数据只展示一次");
  assertEqual(harness.showTrend[0]?.resetView, true, "手动加载重置视野");
  assertEqual(harness.showTrend[0]?.syncScope, true, "手动加载同步标的与周期");
  assertDeepEqual(harness.feedback.loadingStates, [true, false], "趋势加载态切换");
  assertEqual(harness.counts.schedule, 1, "趋势加载后重排自动刷新");
}

{
  const harness = createHarness({
    mode: "trend",
    trendHandler: () => Promise.reject(new Error("boom")),
  });
  await harness.controller.load();
  assertDeepEqual(harness.feedback.loadingStates, [true, false], "失败也复位加载态");
  assertEqual(
    harness.trendStatuses.at(-1)?.text,
    "加载失败",
    "失败写入趋势图内状态",
  );
  assertEqual(harness.trendStatuses.at(-1)?.tone, "error", "失败标为错误态");
  assert(harness.feedback.events.includes("error:boom"), "失败显示错误消息");
  assertEqual(harness.counts.schedule, 1, "失败后也重排自动刷新");
}

{
  const first = deferred<TrendBarsResponse>();
  const second = deferred<TrendBarsResponse>();
  const harness = createHarness({
    mode: "trend",
    trendHandler: (_query, attempt) =>
      attempt === 1 ? first.promise : second.promise,
  });
  const firstLoad = harness.controller.load();
  const secondLoad = harness.controller.load();
  second.resolve(trendData());
  await secondLoad;
  first.resolve(trendData({ symbol: "ETHUSDT" }));
  await firstLoad;
  assertEqual(harness.showTrend.length, 1, "旧趋势响应到达后被丢弃");
  assertEqual(harness.showTrend[0]?.data.symbol, "BTCUSDT", "只展示最新请求结果");
}

{
  const pending = deferred<TrendBarsResponse>();
  const harness = createHarness({
    mode: "trend",
    trendHandler: () => pending.promise,
    sessionData: chartData(),
  });
  const loading = harness.controller.load();
  await flush();
  harness.controller.switchMode("time");
  await flush();
  pending.resolve(trendData());
  await loading;
  assertEqual(harness.showTrend.length, 0, "切回时间模式后丢弃在途趋势响应");
  assertEqual(harness.controller.mode, "time", "模式已切换到时间图");
}

// --- loadPane -----------------------------------------------------------

{
  const existing = chartData({ firstTime: 1_600_000_000 });
  const pane = makePane({ id: "a", data: existing });
  pane.refreshWindow = { start: 123, data: existing };
  pane.loadingMore = true;
  pane.historyExhausted = true;
  const harness = createHarness({ panes: [pane] });
  await harness.controller.loadPane(pane);
  assertEqual(pane.loading, false, "加载完成后清除 loading");
  assertEqual(pane.loadingMore, false, "加载会清除加载更多标记");
  assertEqual(pane.historyExhausted, false, "加载会清除历史耗尽标记");
  assertEqual(pane.refreshWindow, null, "加载完成后清空刷新窗口");
  assertEqual(harness.applyPane.length, 1, "成功加载应用数据");
  assertEqual(harness.applyPane[0]?.rerun, false, "默认不重跑策略");
  assertEqual(paneLoadMoreUpdates(pane), 2, "加载开始与结束各刷新一次底部按钮");
}

{
  const rejected = deferred<ChartResponse>();
  const pane = makePane({ id: "active" });
  const harness = createHarness({
    panes: [pane],
    chartHandler: () => rejected.promise,
  });
  const loading = harness.controller.loadPane(pane);
  assertEqual(pane.loading, true, "请求期间 loading 为 true");
  assertEqual(paneStatus(pane)?.text, "加载中…", "请求期间面板状态为加载中");
  assertEqual(paneStatus(pane)?.tone, "busy", "请求期间面板状态为 busy");
  rejected.reject(new Error("网络失败"));
  await loading;
  assertEqual(pane.loading, false, "失败后复位 loading");
  assertEqual(paneStatus(pane)?.text, "加载失败", "活动面板失败写入面板内状态");
  assertEqual(paneStatus(pane)?.tone, "error", "失败状态标为错误态");
  assert(harness.feedback.events.includes("error:网络失败"), "活动面板显示错误");
}

{
  const inactive = makePane({ id: "other" });
  const active = makePane({ id: "active" });
  const rejected = deferred<ChartResponse>();
  const harness = createHarness({
    panes: [active, inactive],
    chartHandler: () => rejected.promise,
  });
  const loading = harness.controller.loadPane(inactive);
  rejected.reject(new Error("网络失败"));
  await loading;
  assertEqual(paneStatus(inactive)?.text, "加载失败", "非活动面板只改自身状态");
  assertEqual(paneStatus(inactive)?.tone, "error", "非活动面板失败标为错误态");
  assertEqual(
    harness.feedback.events.some((event) => event.startsWith("error:")),
    false,
    "非活动面板失败不弹全局错误",
  );
  assertEqual(inactive.loading, false, "非活动面板失败后复位 loading");
}

{
  const pending = deferred<ChartResponse>();
  const pane = makePane({ id: "a" });
  const harness = createHarness({
    panes: [pane],
    chartHandler: () => pending.promise,
  });
  const loading = harness.controller.loadPane(pane);
  pane.seq += 1;
  pane.loading = false;
  pending.resolve(chartData());
  await loading;
  assertEqual(harness.applyPane.length, 0, "seq 变化后丢弃旧响应");
}

{
  const pending = deferred<ChartResponse>();
  const pane = makePane({ id: "a" });
  const harness = createHarness({
    panes: [pane],
    chartHandler: () => pending.promise,
  });
  const loading = harness.controller.loadPane(pane);
  harness.controller.switchMode("trend");
  pending.resolve(chartData());
  await loading;
  assertEqual(harness.applyPane.length, 0, "切到趋势模式后丢弃时间图响应");
  assertEqual(pane.loading, false, "被丢弃的时间图请求仍复位 loading");
}

{
  const harness = createHarness({ mode: "trend" });
  const pane = harness.panes[0]!;
  await harness.controller.loadPane(pane);
  assertEqual(harness.chartFetches.length, 0, "趋势模式加载单面板直接跳过");
  assertEqual(pane.loading, false, "跳过时不改 loading");
}

// --- switchMode ---------------------------------------------------------

{
  const harness = createHarness({ locked: true });
  harness.controller.switchMode("trend");
  assertEqual(harness.controller.mode, "time", "复盘锁定模式不改图表模式");
  assertEqual(harness.modeUi.length, 0, "锁定时不刷新模式界面");
}

{
  const harness = createHarness();
  harness.controller.switchMode("time");
  assertEqual(harness.modeUi.length, 0, "相同模式不重复切换");
  assertEqual(harness.counts.resolveSymbol, 0, "相同模式不解析标的");
}

{
  const harness = createHarness({ mode: "trend" });
  await harness.controller.load();
  assertEqual(harness.trendFetches.length, 1, "首次进入趋势模式请求一次");
  harness.session.data = chartData();
  harness.panes[0]!.data = chartData();
  harness.controller.switchMode("time");
  await flush();
  assertEqual(harness.controller.mode, "time", "切换到时间模式");
  assertDeepEqual(harness.modeUi, ["time"], "刷新模式界面");
  assertEqual(harness.trendFetches.length, 1, "切回时间模式不重新请求趋势");
  harness.controller.switchMode("trend");
  assertEqual(harness.trendFetches.length, 1, "同范围缓存命中时不重新请求");
  assertEqual(harness.showTrend.length, 2, "缓存命中直接展示");
  assertEqual(harness.showTrend[1]?.resetView, false, "缓存展示不重置视野");
  assertEqual(harness.showTrend[1]?.syncScope, false, "缓存展示不同步标的");
}

{
  const harness = createHarness({
    mode: "trend",
    trendParams: { period: 8, multiple: 1, showIncomplete: true },
  });
  await harness.controller.load();
  harness.session.data = chartData();
  harness.panes[0]!.data = chartData();
  harness.controller.switchMode("time");
  await flush();
  harness.session.setInterval("4h");
  harness.controller.switchMode("trend");
  assertEqual(harness.trendFetches.length, 2, "趋势范围不匹配时重新请求");
  assertEqual(harness.trendFetches[1]?.interval, "4h", "重载使用新周期");
}

{
  const data = chartData();
  const harness = createHarness({
    mode: "trend",
    sessionData: data,
    panes: [makePane({ data })],
  });
  harness.controller.switchMode("time");
  await flush();
  assertEqual(harness.showTimeMode.length, 1, "时间图数据匹配时复用当前面板");
  assertEqual(harness.counts.runTask, 1, "切回时间图静默刷新一次");
  assertEqual(harness.chartFetches.length, 1, "只刷新活动面板");
  assertEqual(harness.loadStarts.length, 0, "数据匹配时不走完整加载");
}

{
  const data = chartData();
  const harness = createHarness({
    mode: "trend",
    sessionData: data,
    panes: [
      makePane({ id: "a", data }),
      makePane({ id: "b", data: null }),
    ],
  });
  harness.controller.switchMode("time");
  await flush();
  assertEqual(harness.showTimeMode.length, 1, "活动数据匹配时先刷新顶栏");
  assertEqual(harness.loadStarts.length, 1, "存在空面板时回到完整加载");
  assertEqual(harness.chartFetches.length, 2, "完整加载拉取所有可见面板");
}

// --- updateTrendParams --------------------------------------------------

{
  const harness = createHarness({ mode: "trend" });
  harness.controller.updateTrendParams(300, 0.01, false);
  assertDeepEqual(harness.controller.params, {
    period: 200,
    multiple: 0.1,
    showIncomplete: false,
  }, "趋势参数越界夹取");
  assertDeepEqual(harness.trendInputs, [
    { period: 200, multiple: 0.1, showIncomplete: false },
  ], "参数变化立即回填输入框");
  assertEqual(harness.trendFetches.length, 0, "重算类参数防抖后再请求");
  assertEqual(harness.timers.size, 1, "安排一次防抖定时器");
  assertEqual([...harness.timers.values()][0]?.delayMs, 300, "防抖延迟 300ms");
  harness.runTimers();
  await flush();
  assertEqual(harness.trendFetches.length, 1, "防抖到期后重新加载趋势");
  assertDeepEqual(
    {
      atrPeriod: harness.trendFetches[0]?.atrPeriod,
      atrMultiple: harness.trendFetches[0]?.atrMultiple,
    },
    { atrPeriod: 200, atrMultiple: 0.1 },
    "重载使用夹取后的参数",
  );
}

{
  const harness = createHarness({ mode: "trend" });
  harness.controller.updateTrendParams(Number.NaN, Number.NaN, true);
  assertDeepEqual(
    harness.trendInputs[0],
    { ...DEFAULT_TREND_PARAMS },
    "非数字输入回退默认参数",
  );
}

{
  const harness = createHarness({ mode: "time" });
  harness.controller.updateTrendParams(12, 3, false);
  assertEqual(harness.trendFetches.length, 0, "时间模式参数变化不发请求");
  assertEqual(harness.timers.size, 0, "时间模式不安排趋势防抖");
  assertDeepEqual(harness.trendInputs[0], {
    period: 12,
    multiple: 3,
    showIncomplete: false,
  }, "时间模式仍保存并回填参数");
}

{
  const harness = createHarness({ mode: "trend" });
  await harness.controller.load();
  const fetched = harness.trendFetches.length;
  const data = harness.controller.currentTrendData;
  harness.controller.updateTrendParams(8, 1, false);
  assertEqual(harness.trendFetches.length, fetched, "仅切换完整性不重算");
  assertEqual(harness.timers.size, 0, "仅切换完整性不防抖");
  assertEqual(harness.showTrend.length, 2, "仅切换完整性直接重绘");
  assertEqual(harness.showTrend[1]?.data, data, "使用缓存趋势数据重绘");
  assertEqual(harness.showTrend[1]?.resetView, false, "重绘不重置视野");
}

{
  const pending = deferred<TrendBarsResponse>();
  const harness = createHarness({
    mode: "trend",
    trendHandler: () => pending.promise,
  });
  const loading = harness.controller.load();
  await flush();
  harness.controller.updateTrendParams(9, 1, true);
  assertEqual(harness.controller.currentTrendData, null, "重算参数清空趋势缓存");
  pending.resolve(trendData());
  await loading;
  assertEqual(harness.showTrend.length, 0, "重算参数作废旧参数的在途趋势请求");
  assertEqual(harness.timers.size, 1, "清空缓存后安排重新加载");
}

// --- switchMode restart / reloadTrend ----------------------------------

{
  const rejected = deferred<TrendBarsResponse>();
  const harness = createHarness({
    trendHandler: () => rejected.promise,
  });
  harness.controller.switchMode("trend");
  await flush();
  assertEqual(harness.trendFetches.length, 1, "切到趋势模式触发加载");
  assertDeepEqual(harness.feedback.loadingStates, [true], "加载中");
  rejected.reject(new Error("源不可用"));
  await flush();
  assertDeepEqual(harness.feedback.loadingStates, [true, false], "失败复位加载态");
  assertEqual(
    harness.trendStatuses.at(-1)?.text,
    "加载失败",
    "切模式加载失败写入趋势状态",
  );
  assertEqual(harness.trendStatuses.at(-1)?.tone, "error", "切模式失败标为错误态");
  assert(harness.feedback.events.includes("error:源不可用"), "切模式加载失败显示错误");
}

// --- handlePaneIntervalChange ------------------------------------------

{
  const harness = createHarness({ locked: true });
  assertEqual(
    harness.controller.handlePaneIntervalChange(harness.panes[0]!, "4h"),
    false,
    "锁定状态拒绝切换周期",
  );
  assertEqual(harness.sessionIntevalChanges.length, 0, "拒绝时不改会话周期");
  assertEqual(harness.chartFetches.length, 0, "拒绝时不加载");
}

{
  const active = makePane({ id: "a" });
  const other = makePane({ id: "b", instrument: SPOT_ETH });
  const harness = createHarness({ panes: [active, other] });
  const handled = harness.controller.handlePaneIntervalChange(active, "4h");
  assertEqual(handled, true, "时间模式接受活动面板周期切换");
  assertEqual(harness.sessionIntevalChanges[0], "4h", "更新会话周期");
  assertEqual(harness.activeIntervalChanges.length, 1, "只同步活动面板周期界面");
  await flush();
  assertEqual(harness.chartFetches.length, 1, "活动面板周期切换只重载活动面板");
  assertEqual(harness.applyPane[0]?.pane, active, "重载活动面板");
  assertEqual(harness.applyPane[0]?.rerun, true, "重载活动面板后重跑策略");
}

{
  const active = makePane({ id: "a" });
  const other = makePane({ id: "b", instrument: SPOT_ETH });
  const harness = createHarness({ panes: [active, other] });
  harness.controller.handlePaneIntervalChange(other, "4h");
  assertEqual(harness.activeIntervalChanges.length, 0, "非活动面板周期不写活动界面");
  await flush();
  assertEqual(harness.chartFetches.length, 1, "非活动面板周期只加载该面板");
  assertEqual(harness.chartFetches[0]?.symbol, "ETHUSDT", "加载非活动面板自身标的");
  assertEqual(harness.applyPane[0]?.rerun, false, "非活动面板不重跑策略");
  assertEqual(harness.feedback.loadingStates.length, 0, "非活动面板周期切换不切换全局加载态");
}

{
  const active = makePane({ id: "a" });
  const other = makePane({ id: "b", instrument: SPOT_ETH });
  const harness = createHarness({
    mode: "trend",
    panes: [active, other],
  });
  await harness.controller.load();
  const initialFetches = harness.trendFetches.length;
  harness.controller.handlePaneIntervalChange(other, "4h");
  assertEqual(harness.trendFetches.length, initialFetches, "趋势模式非活动面板切周期不重载趋势");
  harness.controller.handlePaneIntervalChange(active, "4h");
  await flush();
  assertEqual(harness.trendFetches.length, initialFetches + 1, "趋势模式活动面板切周期重载趋势");
  assertEqual(
    harness.trendFetches[harness.trendFetches.length - 1]?.interval,
    "4h",
    "趋势重载使用新周期",
  );
}

// --- reloadPatterns -----------------------------------------------------

{
  const existing = chartData({ firstTime: 1_700_000_000 });
  const withData = makePane({ id: "a", data: existing });
  const empty = makePane({ id: "b", data: null });
  const harness = createHarness({
    panes: [withData, empty],
    minScore: 0.7,
  });
  await harness.controller.reloadPatterns();
  assertEqual(harness.chartFetches.length, 1, "只刷新已有数据的面板");
  assertDeepEqual(harness.chartFetches[0], {
    market: "spot",
    symbol: "BTCUSDT",
    interval: "1h",
    limit: 1000,
    patternMinScore: 0.7,
    start: 1_700_000_000,
  }, "形态刷新从当前首根开始");
  assertEqual(harness.applyPane[0]?.pane, withData, "应用到原面板");
  assertEqual(harness.applyPane[0]?.rerun, false, "形态刷新不重跑策略");
}

{
  const existing = chartData({ firstTime: 1_700_000_000 });
  const pane = makePane({ id: "a", data: existing });
  const pending = deferred<ChartResponse>();
  const harness = createHarness({
    panes: [pane],
    chartHandler: () => pending.promise,
  });
  const loading = harness.controller.reloadPanePatterns(pane);
  pane.data = chartData({ firstTime: 1_500_000_000 });
  pending.resolve(chartData());
  await loading;
  assertEqual(harness.applyPane.length, 0, "面板数据已变化时丢弃形态刷新结果");
}

{
  const pane = makePane({ id: "a", data: chartData() });
  const harness = createHarness({
    panes: [pane],
    chartHandler: () => Promise.reject(new Error("刷新失败")),
  });
  await harness.controller.reloadPanePatterns(pane);
  assert(
    harness.feedback.events.includes("toast:刷新失败"),
    "形态刷新失败用 Toast 提示",
  );
}

// --- loadMoreHistory ----------------------------------------------------

{
  const oldFirst = 1_700_000_000;
  const earlierFirst = 1_600_000_000;
  const existing = chartData({ firstTime: oldFirst });
  const pane = makePane({ id: "a", data: existing });
  const harness = createHarness({
    panes: [pane],
    chartHandler: (query) =>
      Promise.resolve(
        chartData({
          market: query.market,
          symbol: query.symbol,
          interval: query.interval,
          firstTime: earlierFirst,
        }),
      ),
  });
  const loading = harness.controller.loadMoreHistory(pane);
  assertEqual(pane.loadingMore, true, "加载更多期间标记 loadingMore");
  await loading;
  assertDeepEqual(harness.chartFetches[0], {
    market: "spot",
    symbol: "BTCUSDT",
    interval: "1h",
    limit: 1000,
    patternMinScore: 0.45,
    start: oldFirst - 1000 * 3600,
  }, "加载更多向前扩一页");
  assertEqual(pane.loadingMore, false, "完成后清除 loadingMore");
  assertEqual(pane.historyExhausted, false, "历史仍可扩展");
  assertEqual(harness.applyPane.length, 1, "扩展成功应用数据");
  assertEqual(harness.applyPane[0]?.rerun, false, "加载更多不重跑策略");
}

{
  const existing = chartData({ firstTime: 1_700_000_000 });
  const pane = makePane({ id: "a", data: existing });
  const harness = createHarness({
    panes: [pane],
    chartHandler: (query) =>
      Promise.resolve(
        chartData({
          market: query.market,
          symbol: query.symbol,
          interval: query.interval,
          firstTime: 1_700_000_000,
        }),
      ),
  });
  await harness.controller.loadMoreHistory(pane);
  assertEqual(pane.historyExhausted, true, "无更早数据时标记历史耗尽");
  assertEqual(pane.loadingMore, false, "耗尽时也复位 loadingMore");
  assertEqual(harness.applyPane.length, 0, "未扩展历史不应用数据");
  assert(
    harness.feedback.events.includes("toast:已到该周期可提供的最早历史"),
    "耗尽时提示用户",
  );
}

{
  const existing = chartData({ firstTime: 1_700_000_000 });
  const pane = makePane({ id: "a", data: existing });
  pane.loadingMore = true;
  const harness = createHarness({ panes: [pane] });
  await harness.controller.loadMoreHistory(pane);
  assertEqual(harness.chartFetches.length, 0, "加载更多进行中不重复请求");

  const pane2 = makePane({ id: "b", data: existing });
  pane2.loading = true;
  const harness2 = createHarness({ panes: [pane2] });
  await harness2.controller.loadMoreHistory(pane2);
  assertEqual(harness2.chartFetches.length, 0, "面板加载中不请求加载更多");

  const pane3 = makePane({ id: "c", data: existing });
  pane3.historyExhausted = true;
  const harness3 = createHarness({ panes: [pane3] });
  await harness3.controller.loadMoreHistory(pane3);
  assertEqual(harness3.chartFetches.length, 0, "历史耗尽后不再请求加载更多");

  const pane4 = makePane({ id: "d", data: existing });
  const harness4 = createHarness({ mode: "trend", panes: [pane4] });
  await harness4.controller.loadMoreHistory(pane4);
  assertEqual(harness4.chartFetches.length, 0, "趋势模式不请求加载更多");
}

{
  const existing = chartData({ firstTime: 1_700_000_000 });
  const pane = makePane({ id: "a", data: existing });
  const harness = createHarness({
    panes: [pane],
    chartHandler: () => Promise.reject(new Error("超时")),
  });
  await harness.controller.loadMoreHistory(pane);
  assertEqual(pane.loadingMore, false, "失败后复位 loadingMore");
  assert(
    harness.feedback.events.includes("toast:加载更多失败：超时"),
    "加载更多失败用 Toast 提示",
  );
}

// --- loadContextWindow -------------------------------------------------

{
  const pane = makePane({ data: chartData() });
  const harness = createHarness({
    panes: [pane],
    chartHandler: (query) =>
      Promise.resolve(
        chartData({
          market: query.market,
          symbol: query.symbol,
          interval: query.interval,
          firstTime: query.start ?? 1_600_000_000,
        }),
      ),
  });
  const result = await harness.controller.loadContextWindow(
    SPOT_BTC,
    "1h",
    1_600_000_000,
  );
  assert(result !== null, "上下文窗口返回数据");
  assertDeepEqual(
    harness.chartFetches[0],
    {
      market: "spot",
      symbol: "BTCUSDT",
      interval: "1h",
      limit: 1000,
      start: 1_600_000_000,
    },
    "上下文窗口查询只带起点，不附加形态阈值",
  );
  assertEqual(harness.applyPane.length, 1, "上下文窗口应用到活动面板");
  assertEqual(harness.applyPane[0]?.pane, pane, "应用目标是活动面板");
  assertEqual(harness.applyPane[0]?.rerun, false, "上下文加载不重跑策略");
}

{
  const harness = createHarness({
    panes: [makePane({ data: chartData() })],
    chartHandler: () =>
      Promise.resolve(chartData({ symbol: "ETHUSDT", firstTime: 1_600_000_000 })),
  });
  const result = await harness.controller.loadContextWindow(
    SPOT_BTC,
    "1h",
    1_600_000_000,
  );
  assertEqual(result, null, "上下文响应身份不符时返回 null");
  assertEqual(harness.applyPane.length, 0, "身份不符不应用上下文数据");
}

{
  const pending = deferred<ChartResponse>();
  const pane = makePane({ id: "a", data: chartData() });
  const harness = createHarness({
    panes: [pane],
    chartHandler: (_query, attempt) =>
      attempt === 1 ? pending.promise : Promise.resolve(chartData()),
  });
  const focusing = harness.controller.loadContextWindow(
    SPOT_BTC,
    "1h",
    1_600_000_000,
  );
  await harness.controller.load();
  pending.resolve(chartData({ firstTime: 1_600_000_000 }));
  assertEqual(await focusing, null, "完整加载作废进行中的上下文定位");
  assert(
    harness.applyPane.every((call) => call.query.start === undefined),
    "被作废的上下文结果不应用",
  );
}

{
  const pending = deferred<ChartResponse>();
  const harness = createHarness({
    panes: [makePane({ data: chartData() })],
    chartHandler: (_query, attempt) =>
      attempt === 1 ? pending.promise : Promise.resolve(chartData()),
  });
  const focusing = harness.controller.loadContextWindow(
    SPOT_BTC,
    "1h",
    1_600_000_000,
  );
  await harness.controller.load();
  pending.reject(new Error("旧请求失败"));
  assertEqual(await focusing, null, "被作废的上下文请求失败时静默返回 null");
}

{
  const harness = createHarness({
    panes: [makePane({ data: chartData() })],
    chartHandler: () => Promise.reject(new Error("网络失败")),
  });
  let caught = "";
  try {
    await harness.controller.loadContextWindow(SPOT_BTC, "1h", 1_600_000_000);
  } catch (error) {
    caught = error instanceof Error ? error.message : String(error);
  }
  assertEqual(caught, "网络失败", "当前上下文请求失败向上抛出");
}

// --- refreshPane / refreshTrend / refreshForTimer -----------------------

{
  const oldFirst = 1_700_000_000;
  const existing = chartData({ firstTime: oldFirst });
  const pane = makePane({ id: "a", data: existing });
  const harness = createHarness({
    panes: [pane],
    chartHandler: (query) =>
      Promise.resolve(
        chartData({
          market: query.market,
          symbol: query.symbol,
          interval: query.interval,
          firstTime: query.start ?? oldFirst,
        }),
      ),
  });
  await harness.controller.refreshPane(pane);
  assertEqual(harness.chartFetches[0]?.start, oldFirst, "首次刷新从首根开始");
  assertEqual(harness.applyPane.length, 1, "刷新成功应用数据");
  assertDeepEqual(
    {
      start: pane.refreshWindow?.start,
      first: pane.refreshWindow?.data.bars[0]?.time,
    },
    { start: oldFirst, first: oldFirst },
    "保存刷新窗口起点",
  );

  // 第二次刷新沿用首次起点，避免窗口逐轮变长。
  await harness.controller.refreshPane(pane);
  assertEqual(
    harness.chartFetches[1]?.start,
    oldFirst,
    "刷新窗口未变时沿用第一次起点",
  );
}

{
  const existing = chartData({ firstTime: 1_700_000_000 });
  const pane = makePane({ id: "a", data: existing });
  const pending = deferred<ChartResponse>();
  const harness = createHarness({
    panes: [pane],
    chartHandler: () => pending.promise,
  });
  const refreshing = harness.controller.refreshPane(pane);
  harness.controller.switchMode("trend");
  pending.resolve(chartData());
  await refreshing;
  assertEqual(harness.applyPane.length, 0, "刷新结果在切到趋势后丢弃");
}

{
  const existing = chartData({ firstTime: 1_700_000_000 });
  const pane = makePane({ id: "a", data: existing });
  const harness = createHarness({
    panes: [pane],
    chartHandler: () =>
      Promise.resolve(chartData({ symbol: "ETHUSDT" })),
  });
  await harness.controller.refreshPane(pane);
  assertEqual(harness.applyPane.length, 0, "刷新返回身份不一致时丢弃");
}

{
  const existing = chartData({ firstTime: 1_700_000_000 });
  const pane = makePane({ id: "a", data: existing });
  const harness = createHarness({
    panes: [pane],
    chartHandler: () => Promise.reject(new Error("网络抖动")),
  });
  await harness.controller.refreshPane(pane);
  assert(
    harness.feedback.events.every(
      (event) => !event.startsWith("error:") && !event.startsWith("toast:"),
    ),
    "后台刷新失败保持静默",
  );
}

{
  const harness = createHarness({
    mode: "trend",
    trendHandler: (query) =>
      Promise.resolve(
        trendData({
          atrPeriod: query.atrPeriod,
          atrMultiple: query.atrMultiple,
        }),
      ),
  });
  await harness.controller.load();
  const firstData = harness.controller.currentTrendData;
  assert(firstData !== null, "首次加载缓存趋势数据");
  await harness.controller.refreshTrend();
  assertEqual(harness.trendFetches.length, 2, "刷新趋势再请求一次");
  assert(
    harness.controller.currentTrendData !== null &&
      harness.controller.currentTrendData !== firstData,
    "刷新替换趋势缓存",
  );
  assertEqual(harness.showTrend.length, 2, "刷新重绘趋势图");
  assertEqual(harness.showTrend[1]?.resetView, false, "刷新不重置视野");
  assertEqual(harness.showTrend[1]?.syncScope, false, "刷新不同步标的与会话");
}

{
  const harness = createHarness({
    mode: "trend",
    trendHandler: (_query, attempt) =>
      Promise.resolve(
        trendData(
          attempt === 1
            ? {}
            : { symbol: "ETHUSDT" },
        ),
      ),
  });
  await harness.controller.load();
  const firstData = harness.controller.currentTrendData;
  await harness.controller.refreshTrend();
  assertEqual(harness.showTrend.length, 1, "返回标的不同的刷新结果被丢弃");
  assert(
    harness.controller.currentTrendData === firstData,
    "身份不一致时保留原趋势缓存",
  );
}

{
  const pending = deferred<TrendBarsResponse>();
  const harness = createHarness({
    mode: "trend",
    trendHandler: (query, attempt) =>
      attempt === 1
        ? Promise.resolve(
            trendData({
              atrPeriod: query.atrPeriod,
              atrMultiple: query.atrMultiple,
            }),
          )
        : pending.promise,
    sessionData: chartData(),
  });
  await harness.controller.load();
  const refreshing = harness.controller.refreshTrend();
  await flush();
  harness.controller.switchMode("time");
  await flush();
  pending.resolve(trendData());
  await refreshing;
  assertEqual(harness.showTrend.length, 1, "切走后的趋势刷新结果被丢弃");
}

{
  const existing = chartData({ firstTime: 1_700_000_000 });
  const pane = makePane({ id: "a", data: existing });
  const harness = createHarness({
    mode: "time",
    panes: [pane],
    chartHandler: () =>
      Promise.resolve(chartData({ firstTime: 1_700_000_000 })),
  });
  await harness.controller.refreshForTimer();
  assertEqual(harness.chartFetches.length, 1, "时间模式定时刷新所有可见面板");
}

{
  const harness = createHarness({ mode: "trend" });
  await harness.controller.load();
  const fetched = harness.trendFetches.length;
  harness.runTimers();
  await harness.controller.refreshForTimer();
  assertEqual(harness.trendFetches.length, fetched + 1, "趋势模式定时刷新趋势图");
  assertEqual(harness.showTrend.length, 2, "定时刷新重绘趋势图");
}

{
  const existing = chartData({ firstTime: 1_700_000_000 });
  const pane = makePane({ id: "a", data: existing });
  const harness = createHarness({
    panes: [pane],
    chartHandler: () =>
      Promise.resolve(chartData({ firstTime: 1_700_000_000 })),
  });
  await harness.controller.refreshChart();
  assertEqual(harness.counts.runTask, 1, "静默刷新标记自动刷新互斥");
  assertEqual(harness.chartFetches.length, 1, "静默刷新只刷新活动面板");
}

