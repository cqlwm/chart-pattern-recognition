/** 指标控制器：实例增删改、图例行模型与 study 拉取/缓存/竞态守卫。 */

import type { ChartQuery } from "./api.ts";
import {
  IndicatorController,
  type IndicatorControllerHost,
  type IndicatorWorkspacePort,
} from "./indicatorController.ts";
import {
  createIndicatorInstance,
  type IndicatorInstance,
} from "./indicatorInstances.ts";
import { studyKey, type StudiesRequest } from "./indicatorStudies.ts";
import { getIndicator, type IndicatorDef } from "./indicators.ts";
import { createStudyWorkspace } from "./studyWorkspace.ts";
import type {
  ChartResponse,
  StudiesResponse,
  StudyDataset,
} from "./types.ts";
import type { ChartPane } from "./chartWorkspace.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`indicatorController: ${message}`);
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

function def(id: string): IndicatorDef {
  const found = getIndicator(id);
  if (found === null) {
    throw new Error(`测试指标不存在：${id}`);
  }
  return found;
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

interface ViewCalls {
  overlays: Array<{ prefix: string; value: unknown }>;
  markers: Array<{ prefix: string; value: unknown }>;
  chanlun: Array<{ prefix: string; value: unknown }>;
  legChips: Array<{ prefix: string; value: unknown }>;
  readouts: unknown[];
  smcVisible: boolean[];
  sessionVisible: Array<{ visible: boolean; showAsiaRange: boolean }>;
  structureHealth: Array<{ points: unknown; visible: boolean }>;
  volume: Array<{ visible: boolean; bars: unknown; instanceId: unknown }>;
  dailyOhlc: Array<{ bars: unknown; visible: boolean }>;
  squeezeMomentum: Array<{
    visible: boolean;
    bars: unknown;
    stateMarkers: unknown;
  }>;
}

function makePane(options: {
  id?: string;
  data?: ChartResponse | null;
} = {}): { pane: ChartPane; calls: ViewCalls } {
  const calls: ViewCalls = {
    overlays: [],
    markers: [],
    chanlun: [],
    legChips: [],
    readouts: [],
    smcVisible: [],
    sessionVisible: [],
    structureHealth: [],
    volume: [],
    dailyOhlc: [],
    squeezeMomentum: [],
  };
  const pane = {
    id: options.id ?? "p1",
    instrument: { market: "spot", symbol: "BTCUSDT" },
    interval: "1h",
    data: options.data ?? null,
    query: null,
    studyWorkspace: createStudyWorkspace(),
    studyAbort: null,
    view: {
      syncOverlays(prefix: string, value: unknown): void {
        calls.overlays.push({ prefix, value });
      },
      syncMarkerContributions(prefix: string, value: unknown): void {
        calls.markers.push({ prefix, value });
      },
      syncChanlunLayers(prefix: string, value: unknown): void {
        calls.chanlun.push({ prefix, value });
      },
      syncLegChipLayers(prefix: string, value: unknown): void {
        calls.legChips.push({ prefix, value });
      },
      setSupplementalReadouts(value: unknown): void {
        calls.readouts.push(value);
      },
      setSmcVisible(value: boolean): void {
        calls.smcVisible.push(value);
      },
      setSessionVisible(visible: boolean, showAsiaRange: boolean): void {
        calls.sessionVisible.push({ visible, showAsiaRange });
      },
      setStructureHealth(points: unknown, visible: boolean): void {
        calls.structureHealth.push({ points, visible });
      },
      setVolume(visible: boolean, bars: unknown, instanceId: unknown): void {
        calls.volume.push({ visible, bars, instanceId });
      },
      setDailyOhlc(bars: unknown, visible: boolean): void {
        calls.dailyOhlc.push({ bars, visible });
      },
      setSqueezeMomentum(
        visible: boolean,
        bars: unknown,
        stateMarkers: unknown,
      ): void {
        calls.squeezeMomentum.push({ visible, bars, stateMarkers });
      },
    },
  };
  return { pane: pane as unknown as ChartPane, calls };
}

function chart(overrides: Partial<ChartResponse> = {}): ChartResponse {
  return {
    market: "spot",
    symbol: "BTCUSDT",
    interval: "1h",
    bars: [
      { time: 100, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10, is_complete: true },
      { time: 200, open: 2, high: 3, low: 1.5, close: 2.5, volume: 20, is_complete: true },
    ],
    pivots: [],
    patterns: [],
    smc: null,
    trend_speed: null,
    stale: false,
    last_bar_time: null,
    data_age_seconds: null,
    warning: null,
    ...overrides,
  } as unknown as ChartResponse;
}

function query(): ChartQuery {
  return {
    market: "spot",
    symbol: "BTCUSDT",
    interval: "1h",
    limit: 1000,
    patternMinScore: 0.45,
  };
}

function alphaDataset(key: string, period = 8, atrMultiple = 1): StudyDataset {
  return {
    key,
    kind: "alpha_trend",
    period,
    atr_multiple: atrMultiple,
    version: "alpha-trend-v1",
    points: [{ time: 100, value: 1 }],
  } as unknown as StudyDataset;
}

function studiesResponse(
  request: StudiesRequest,
  datasets?: StudyDataset[],
  bars: ChartResponse["bars"] = chart().bars,
): StudiesResponse {
  return {
    symbol: request.symbol,
    interval: request.interval,
    market: request.market,
    window: {
      first_time: bars[0]!.time,
      last_time: bars[bars.length - 1]!.time,
      bars: bars.length,
      settled_time: bars[0]!.time,
    },
    datasets: datasets ?? [],
  } as unknown as StudiesResponse;
}

function alphaInstance(
  instanceId = "alpha-1",
  params: Record<string, number> = { period: 8, atrMultiple: 1, lineWidth: 2 },
  visible = true,
): IndicatorInstance {
  return {
    instanceId,
    def: def("alpha_trend"),
    params,
    visible,
  };
}

interface HarnessOptions {
  panes?: ChartPane[];
  instances?: IndicatorInstance[];
  studiesHandler?: (
    request: StudiesRequest,
    attempt: number,
  ) => Promise<StudiesResponse>;
  autoRefreshRunning?: boolean;
}

interface Harness {
  controller: IndicatorController;
  panes: ChartPane[];
  studiesRequests: StudiesRequest[];
  studiesSignals: Array<AbortSignal | undefined>;
  toasts: string[];
  openedSettings: IndicatorInstance[];
  legendRefreshes: number;
}

function createHarness(options: HarnessOptions = {}): Harness {
  const panes: ChartPane[] =
    options.panes ?? [makePane().pane];

  const studiesRequests: StudiesRequest[] = [];
  const studiesSignals: Array<AbortSignal | undefined> = [];
  const toasts: string[] = [];
  const openedSettings: IndicatorInstance[] = [];
  const state = { legendRefreshes: 0 };
  let studiesAttempt = 0;

  const workspace: IndicatorWorkspacePort = {
    get active(): ChartPane {
      const active = panes[0];
      if (active === undefined) {
        throw new Error("测试工作区没有活动面板");
      }
      return active;
    },
    visiblePanes: () => panes,
  };

  const host: IndicatorControllerHost = {
    workspace,
    fetchStudies: (request, signal) => {
      studiesAttempt += 1;
      studiesRequests.push(request);
      studiesSignals.push(signal);
      if (options.studiesHandler !== undefined) {
        return options.studiesHandler(request, studiesAttempt);
      }
      return Promise.resolve(studiesResponse(request));
    },
    showToast: (message) => {
      toasts.push(message);
    },
    isAutoRefreshRunning: () => options.autoRefreshRunning ?? false,
    onLegendChanged: () => {
      state.legendRefreshes += 1;
    },
    openSettings: (instance) => {
      openedSettings.push(instance);
    },
  };

  const controller = new IndicatorController(host, {
    initialInstances: options.instances ?? [],
  });

  return {
    controller,
    panes,
    studiesRequests,
    studiesSignals,
    toasts,
    openedSettings,
    get legendRefreshes(): number {
      return state.legendRefreshes;
    },
  };
}

// --- add / remove / toggle / updateParams ------------------------------

{
  const data = chart();
  const created = makePane({ id: "active", data });
  created.pane.query = query();
  const pending = deferred<StudiesResponse>();
  const harness = createHarness({
    panes: [created.pane],
    studiesHandler: () => pending.promise,
  });
  const added = harness.controller.add(def("alpha_trend"));
  assertEqual(added, true, "可添加新指标");
  assertEqual(harness.controller.instances.length, 1, "实例列表新增一项");
  assertEqual(
    harness.controller.instances[0]?.def.id,
    "alpha_trend",
    "实例绑定对应指标定义",
  );
  assert(harness.legendRefreshes >= 1, "添加后刷新图例");
  assertEqual(
    created.calls.smcVisible.at(-1),
    false,
    "按新实例重算叠加层",
  );
  assertEqual(harness.studiesRequests.length, 1, "study 指标添加后拉取计算");
  assertDeepEqual(
    harness.studiesRequests[0]?.studies,
    [{ kind: "alpha_trend", period: 8, atr_multiple: 1 }],
    "study 请求来自实例默认参数",
  );
  assertEqual(
    created.pane.studyWorkspace.loading,
    true,
    "study 拉取中标记 loading",
  );
  const key = studyKey({ kind: "alpha_trend", period: 8, atrMultiple: 1 });
  pending.resolve(
    studiesResponse(harness.studiesRequests[0]!, [alphaDataset(key)]),
  );
  await flush();
  assertEqual(
    created.pane.studyWorkspace.loading,
    false,
    "study 完成后清除 loading",
  );
  assert(
    created.pane.studyWorkspace.datasets.has(key),
    "study 结果写入面板数据集",
  );

  const second = harness.controller.add(def("alpha_trend"));
  assertEqual(second, true, "允许多例指标再次添加");
  assertEqual(harness.controller.instances.length, 2, "多例指标生成新实例");
}

{
  const single = createIndicatorInstance(def("smc"), []);
  if (single === null) {
    throw new Error("indicatorController: 测试单例应可创建");
  }
  const harness = createHarness({ instances: [single] });
  assertEqual(
    harness.controller.canAdd(def("smc")),
    false,
    "单例指标已存在时不能再加",
  );
  assertEqual(
    harness.controller.canAdd(def("ema")),
    true,
    "其他可加指标不受影响",
  );
  assertEqual(
    harness.controller.add(def("smc")),
    false,
    "重复添加单例被拒绝",
  );
  assertEqual(harness.controller.instances.length, 1, "拒绝添加不改变实例列表");
}

{
  const instance = alphaInstance("inst-1");
  const createdA = makePane({ id: "a", data: chart() });
  const createdB = makePane({ id: "b", data: chart() });
  const harness = createHarness({
    panes: [createdA.pane, createdB.pane],
    instances: [instance],
  });
  harness.controller.toggle("inst-1");
  assertEqual(instance.visible, false, "切换可见性");
  assert(
    createdA.calls.overlays.length > 0 && createdB.calls.overlays.length > 0,
    "切换后应用到所有可见面板",
  );
  assert(harness.legendRefreshes >= 1, "切换后刷新图例");
  const before = harness.legendRefreshes;
  harness.controller.toggle("missing");
  assertEqual(harness.legendRefreshes, before, "未知实例切换无副作用");
}

{
  const instance = alphaInstance("inst-1");
  const created = makePane({ id: "a", data: chart() });
  created.pane.query = query();
  const pending = deferred<StudiesResponse>();
  const harness = createHarness({
    panes: [created.pane],
    instances: [instance],
    studiesHandler: () => pending.promise,
  });
  harness.controller.updateParams("inst-1", {
    period: 150,
    atrMultiple: 0.01,
    lineWidth: 99,
  });
  assertEqual(instance.params.period, 150, "参数按定义范围夹取");
  assertEqual(instance.params.atrMultiple, 0.1, "浮点参数按定义范围夹取");
  assertEqual(instance.params.lineWidth, 4, "线宽参数按定义范围夹取");
  assertEqual(harness.studiesRequests.length, 1, "参数更新后重新拉取 study");
  assertDeepEqual(
    harness.studiesRequests[0]?.studies,
    [{ kind: "alpha_trend", period: 150, atr_multiple: 0.1 }],
    "study 请求使用清洗后的参数",
  );
  pending.resolve(
    studiesResponse(harness.studiesRequests[0]!, [
      alphaDataset(studyKey({ kind: "alpha_trend", period: 150, atrMultiple: 0.1 }), 150, 0.1),
    ]),
  );
  await flush();
  assert(harness.legendRefreshes >= 2, "参数更新与 study 状态变化刷新图例");

  harness.controller.updateParams("missing", { period: 5 });
  assertEqual(harness.studiesRequests.length, 1, "未知实例参数更新被忽略");
}

{
  const a = alphaInstance("a");
  const b = alphaInstance("b");
  const created = makePane({ id: "p", data: chart() });
  const harness = createHarness({
    panes: [created.pane],
    instances: [a, b],
  });
  harness.controller.remove("a");
  assertDeepEqual(
    harness.controller.instances.map((item) => item.instanceId),
    ["b"],
    "移除指定实例",
  );
  assert(harness.legendRefreshes >= 1, "移除后刷新图例");
  const refreshes = harness.legendRefreshes;
  harness.controller.remove("missing");
  assertEqual(harness.controller.instances.length, 1, "移除未知实例无副作用");
  assertEqual(harness.legendRefreshes, refreshes, "移除未知实例不刷新图例");
}

// --- applyToPane --------------------------------------------------------

{
  const created = makePane({ id: "empty", data: null });
  const harness = createHarness({
    panes: [created.pane],
    instances: [alphaInstance()],
  });
  harness.controller.applyToPane(created.pane);
  assertDeepEqual(created.calls.overlays.at(-1), { prefix: "ind:", value: [] }, "无数据清空叠加层");
  assertDeepEqual(created.calls.markers.at(-1), { prefix: "ind:", value: [] }, "无数据清空标记");
  assertDeepEqual(created.calls.chanlun.at(-1), { prefix: "ind:", value: [] }, "无数据清空缠论层");
  assertEqual(created.calls.smcVisible.at(-1), false, "无数据关闭 SMC");
  assertDeepEqual(
    created.calls.sessionVisible.at(-1),
    { visible: false, showAsiaRange: true },
    "无数据关闭时段层",
  );
  assertDeepEqual(
    created.calls.structureHealth.at(-1),
    { points: [], visible: false },
    "无数据结构健康为空",
  );
  assertDeepEqual(
    created.calls.volume.at(-1),
    { visible: false, bars: [], instanceId: null },
    "无数据关闭成交量",
  );
  assertDeepEqual(
    created.calls.dailyOhlc.at(-1),
    { bars: [], visible: false },
    "无数据清空日线 OHLC",
  );
}

// --- daily_ohlc --------------------------------------------------------
{
  const data = chart();
  const created = makePane({ id: "active", data });
  created.pane.query = query();
  const daily = createIndicatorInstance(def("daily_ohlc"), []);
  if (daily === null) {
    throw new Error("indicatorController: daily_ohlc 实例应可创建");
  }
  const key = studyKey({ kind: "daily_ohlc", period: 8, atrMultiple: 1 });
  const dataset: StudyDataset = {
    key,
    kind: "daily_ohlc",
    period: 8,
    atr_multiple: 1,
    version: "daily-ohlc-v1",
    bars: [{ time: 1_699_920_000, open: 100, high: 110, low: 90, close: 105 }],
  };
  const harness = createHarness({
    panes: [created.pane],
    instances: [daily],
    studiesHandler: (request) =>
      Promise.resolve(studiesResponse(request, [dataset])),
  });
  harness.controller.applyToPane(created.pane);
  assertDeepEqual(
    created.calls.dailyOhlc.at(-1),
    { bars: [], visible: false },
    "dataset 未到达前不显示日线 OHLC",
  );
  await harness.controller.syncStudies(created.pane, data, query());
  assertDeepEqual(
    harness.studiesRequests[0]?.studies,
    [{ kind: "daily_ohlc", period: 8, atr_multiple: 1 }],
    "daily_ohlc 使用默认 study 规格",
  );
  assertDeepEqual(
    created.calls.dailyOhlc.at(-1),
    { bars: dataset.bars, visible: true },
    "dataset 到达后绘制日线 OHLC",
  );
  harness.controller.toggle(daily.instanceId);
  assertDeepEqual(
    created.calls.dailyOhlc.at(-1),
    { bars: [], visible: false },
    "隐藏实例清空日线 OHLC",
  );
  harness.controller.toggle(daily.instanceId);
  assertDeepEqual(
    created.calls.dailyOhlc.at(-1),
    { bars: dataset.bars, visible: true },
    "重新显示后恢复日线 OHLC",
  );
}

// --- squeeze_momentum ---------------------------------------------------
{
  const data = chart();
  const created = makePane({ id: "active", data });
  created.pane.query = query();
  const squeeze = createIndicatorInstance(def("squeeze_momentum"), []);
  if (squeeze === null) {
    throw new Error("indicatorController: squeeze_momentum 实例应可创建");
  }
  const key = studyKey({
    kind: "squeeze_momentum",
    bbLength: 20,
    bbMultiple: 1.5,
    kcLength: 20,
    kcMultiple: 1.5,
    useTrueRange: true,
  });
  const dataset: StudyDataset = {
    key,
    kind: "squeeze_momentum",
    period: 8,
    atr_multiple: 1,
    version: "squeeze-momentum-v1",
    points: [
      { time: 100, momentum: 0.5, state: 0 },
      { time: 200, momentum: 1.5, state: 1 },
    ],
  };
  const harness = createHarness({
    panes: [created.pane],
    instances: [squeeze],
    studiesHandler: (request) =>
      Promise.resolve(studiesResponse(request, [dataset])),
  });
  harness.controller.applyToPane(created.pane);
  assertDeepEqual(
    created.calls.squeezeMomentum.at(-1),
    { visible: false, bars: [], stateMarkers: [] },
    "dataset 未到达前不显示挤压动量",
  );

  await harness.controller.syncStudies(created.pane, data, query());
  assertDeepEqual(
    harness.studiesRequests[0]?.studies,
    [
      {
        kind: "squeeze_momentum",
        bb_length: 20,
        bb_multiple: 1.5,
        kc_length: 20,
        kc_multiple: 1.5,
        use_true_range: true,
      },
    ],
    "挤压动量按五个参数请求 study",
  );
  const applied = created.calls.squeezeMomentum.at(-1);
  assertEqual(applied?.visible, true, "dataset 到达后显示挤压动量");
  const bars = applied?.bars as Array<{
    time: number;
    value: number;
    color: string;
  }>;
  assertDeepEqual(
    bars.map((bar) => [bar.time, bar.value]),
    [
      [100, 0.5],
      [200, 1.5],
    ],
    "柱体逐根对应 dataset 动量",
  );
  const stateMarkers = applied?.stateMarkers as Array<{
    time: number;
    color: string;
  }>;
  assertDeepEqual(
    stateMarkers.map((marker) => marker.time),
    [100, 200],
    "每个有效点生成零轴圆点",
  );

  const readouts = created.calls.readouts.at(-1) as Array<{
    owner?: string;
    readoutLabel?: string;
    points: Array<{ time: number; text?: string }>;
  }>;
  const squeezeReadout = readouts.find(
    (line) => line.owner === squeeze.instanceId,
  );
  assertEqual(squeezeReadout?.readoutLabel, "动量", "挤压动量图例读数标签");
  assertDeepEqual(
    squeezeReadout?.points.map((point) => point.text),
    ["0.50 · 无挤压", "1.50 · 挤压中"],
    "读数带状态文案",
  );

  harness.controller.toggle(squeeze.instanceId);
  assertDeepEqual(
    created.calls.squeezeMomentum.at(-1),
    { visible: false, bars: [], stateMarkers: [] },
    "隐藏实例关闭挤压动量副图",
  );
  harness.controller.toggle(squeeze.instanceId);
  assertEqual(
    created.calls.squeezeMomentum.at(-1)?.visible,
    true,
    "重新显示恢复挤压动量副图",
  );
}

// --- syncStudies --------------------------------------------------------

{
  const data = chart();
  const created = makePane({ id: "active", data });
  const instance = alphaInstance();
  const key = studyKey({ kind: "alpha_trend", period: 8, atrMultiple: 1 });
  let studiesAttempt = 0;
  const harness = createHarness({
    panes: [created.pane],
    instances: [instance],
    studiesHandler: (request) => {
      studiesAttempt += 1;
      const bars =
        studiesAttempt === 1
          ? data.bars
          : [
              { time: 100, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
              { time: 300, open: 2, high: 3, low: 1.5, close: 2.5, volume: 20 },
            ];
      return Promise.resolve(
        studiesResponse(request, [alphaDataset(key)], bars),
      );
    },
  });
  created.pane.query = query();
  await harness.controller.syncStudies(created.pane, data, query());
  assertEqual(harness.studiesRequests.length, 1, "首次同步拉取 study");
  assertEqual(
    created.pane.studyWorkspace.loading,
    false,
    "同步完成后 loading 结束",
  );
  assert(created.pane.studyWorkspace.datasets.has(key), "dataset 按 studyKey 索引");
  assert(harness.legendRefreshes >= 2, "同步开始与完成刷新图例");

  await harness.controller.syncStudies(created.pane, data, query());
  assertEqual(harness.studiesRequests.length, 1, "同一 scope/frame 且数据齐全时复用缓存");

  const nextData = chart({
    bars: [
      { time: 100, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
      { time: 300, open: 2, high: 3, low: 1.5, close: 2.5, volume: 20 },
    ],
  });
  created.pane.data = nextData;
  await harness.controller.syncStudies(created.pane, nextData, query());
  assertEqual(harness.studiesRequests.length, 2, "行情帧变化后重新拉取 study");
  assertEqual(created.pane.studyWorkspace.error, null, "新帧 study 成功写入");
}

{
  const data = chart();
  const created = makePane({ id: "active", data });
  const first = deferred<StudiesResponse>();
  const second = deferred<StudiesResponse>();
  const harness = createHarness({
    panes: [created.pane],
    instances: [alphaInstance()],
    studiesHandler: (_request, attempt) =>
      attempt === 1 ? first.promise : second.promise,
  });
  const firstCall = harness.controller.syncStudies(created.pane, data, query());
  const nextData = chart({
    bars: [
      { time: 100, open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 },
      { time: 300, open: 2, high: 3, low: 1.5, close: 2.5, volume: 20 },
    ],
  });
  created.pane.data = nextData;
  const secondCall = harness.controller.syncStudies(created.pane, nextData, query());
  const key = studyKey({ kind: "alpha_trend", period: 8, atrMultiple: 1 });
  first.resolve(studiesResponse(harness.studiesRequests[0]!, []));
  await firstCall;
  assertEqual(
    created.pane.studyWorkspace.loading,
    true,
    "旧响应不覆盖新请求的 loading",
  );
  second.resolve(
    studiesResponse(
      harness.studiesRequests[1]!,
      [alphaDataset(key)],
      nextData.bars,
    ),
  );
  await secondCall;
  assert(created.pane.studyWorkspace.datasets.has(key), "只应用最新 study 响应");
}

{
  const data = chart();
  const created = makePane({ id: "active", data });
  const harness = createHarness({
    panes: [created.pane],
    instances: [alphaInstance()],
    studiesHandler: () => Promise.reject(new Error("计算超时")),
  });
  await harness.controller.syncStudies(created.pane, data, query());
  assertEqual(created.pane.studyWorkspace.error, "计算超时", "失败记录估算错误");
  assertEqual(created.pane.studyWorkspace.loading, false, "失败清除 loading");
  assert(harness.toasts.includes("指标计算失败：计算超时"), "失败弹出提示");
  assert(harness.legendRefreshes >= 2, "失败后刷新图例状态");
}

{
  const data = chart();
  const created = makePane({ id: "active", data });
  const harness = createHarness({
    panes: [created.pane],
    instances: [alphaInstance()],
    studiesHandler: () => Promise.reject(new Error("后台失败")),
    autoRefreshRunning: true,
  });
  await harness.controller.syncStudies(created.pane, data, query());
  assertEqual(created.pane.studyWorkspace.error, "后台失败", "后台失败仍记录错误");
  assert(harness.toasts.length === 0, "自动刷新期间失败不吐 Toast");
}

{
  const data = chart();
  const created = makePane({ id: "active", data });
  const harness = createHarness({
    panes: [created.pane],
    instances: [alphaInstance()],
    studiesHandler: (request) =>
      Promise.resolve(
        studiesResponse({ ...request, symbol: "ETHUSDT" } as StudiesRequest, []),
      ),
  });
  await harness.controller.syncStudies(created.pane, data, query());
  assertEqual(
    created.pane.studyWorkspace.error,
    "指标窗口与行情窗口不一致，请重新加载",
    "响应身份不一致按失败处理",
  );
}

{
  const created = makePane({ id: "active", data: null });
  const harness = createHarness({
    panes: [created.pane],
    instances: [alphaInstance()],
  });
  created.pane.studyWorkspace = {
    ...createStudyWorkspace(),
    scopeKey: "old",
    seq: 3,
  };
  await harness.controller.syncStudies(created.pane, null, null);
  assertEqual(created.pane.studyWorkspace.scopeKey, null, "空数据重置 study 工作区");
  assertEqual(created.pane.studyWorkspace.seq, 0, "空数据重置序号");
  assert(harness.legendRefreshes >= 1, "空数据重置后刷新图例");
  assertEqual(harness.studiesRequests.length, 0, "空数据不发 study 请求");
}

{
  const data = chart();
  const created = makePane({ id: "active", data });
  const harness = createHarness({
    panes: [created.pane],
    instances: [],
  });
  await harness.controller.syncStudies(created.pane, data, query());
  assertEqual(harness.studiesRequests.length, 0, "没有 study 指标时不发请求");
  assert(harness.legendRefreshes >= 1, "无 study 指标时也刷新图例");
}

// --- legendRows ---------------------------------------------------------

{
  const data = chart();
  const created = makePane({ id: "active", data });
  created.pane.studyWorkspace = {
    ...createStudyWorkspace(),
    loading: true,
  };
  const instance = alphaInstance("inst-1");
  const harness = createHarness({
    panes: [created.pane],
    instances: [instance],
  });
  const loadingRows = harness.controller.legendRows();
  assertEqual(loadingRows.length, 1, "每个实例生成一行图例");
  assertDeepEqual(
    {
      key: loadingRows[0]?.key,
      valueHostKey: loadingRows[0]?.valueHostKey,
      color: loadingRows[0]?.color,
      name: loadingRows[0]?.name,
      active: loadingRows[0]?.active,
      warning: loadingRows[0]?.warning,
    },
    {
      key: "indicator:inst-1",
      valueHostKey: "inst-1",
      color: instance.def.color,
      name: instance.def.name,
      active: false,
      warning: false,
    },
    "图例行核心字段来自实例定义",
  );
  assert(
    (loadingRows[0]?.meta ?? "").endsWith(" · 计算中"),
    "study loading 时 meta 显示计算中",
  );

  created.pane.studyWorkspace = {
    ...createStudyWorkspace(),
    loading: false,
    error: "失败",
  };
  const errorRows = harness.controller.legendRows();
  assertEqual(errorRows[0]?.warning, true, "study 失败标红图例行");
  assert(
    (errorRows[0]?.meta ?? "").endsWith(" · 计算失败"),
    "study 失败时 meta 显示计算失败",
  );

  errorRows[0]?.onMain();
  errorRows[0]?.onSettings();
  assertEqual(harness.openedSettings.length, 2, "点击主区域与齿轮都打开设置");
  assertEqual(harness.openedSettings[0], instance, "设置回调收到实例");
  errorRows[0]?.onToggle();
  assertEqual(instance.visible, false, "图例开关切换实例可见性");
  errorRows[0]?.onRemove();
  assertEqual(harness.controller.instances.length, 0, "图例移除删除实例");
}

{
  const local = {
    instanceId: "ema-1",
    def: def("ema"),
    params: { period: 20, lineWidth: 2 },
    visible: true,
  } satisfies IndicatorInstance;
  const created = makePane({ id: "active", data: chart() });
  const harness = createHarness({
    panes: [created.pane],
    instances: [local],
  });
  const rows = harness.controller.legendRows();
  assertEqual(rows.length, 1, "本地指标同样生成图例行");
  assertEqual(rows[0]?.warning, false, "本地指标无 study 错误标记");
  assert(
    !(rows[0]?.meta ?? "").includes("计算"),
    "本地指标不显示 study 状态",
  );
}

