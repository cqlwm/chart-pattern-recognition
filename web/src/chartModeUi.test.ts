/** 图表模式视图：标题/状态栏、趋势渲染与时间/趋势容器显隐。 */

import {
  ChartModeUi,
  type ChartModeElements,
  type ChartModeFeedbackPort,
  type ChartModeHost,
  type TrendChartPort,
} from "./chartModeUi.ts";
import type { ChartPane } from "./chartWorkspace.ts";
import type { TrendParams } from "./prefs.ts";
import type { ChartResponse, TrendBarsResponse } from "./types.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`chartModeUi: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

interface FakeClassList {
  toggle(name: string, force?: boolean): boolean;
  add(name: string): void;
  remove(name: string): void;
  contains(name: string): boolean;
}

interface ClassListState {
  classList: FakeClassList;
  names: Set<string>;
}

function createClassList(): ClassListState {
  const names = new Set<string>();
  return {
    names,
    classList: {
      toggle(name: string, force?: boolean): boolean {
        const next = force ?? !names.has(name);
        if (next) {
          names.add(name);
        } else {
          names.delete(name);
        }
        return next;
      },
      add(name: string): void {
        names.add(name);
      },
      remove(name: string): void {
        names.delete(name);
      },
      contains(name: string): boolean {
        return names.has(name);
      },
    },
  };
}

interface FakeElement {
  textContent: string;
  hidden: boolean;
  value: string;
  checked: boolean;
  className: string;
  readonly dataset: Record<string, string>;
  readonly classList: FakeClassList;
  querySelectorAll: (selector: string) => unknown[];
}

function fakeElement(): FakeElement {
  const { classList } = createClassList();
  return {
    textContent: "",
    hidden: false,
    value: "",
    checked: false,
    className: "",
    dataset: {},
    classList,
    querySelectorAll: () => [],
  };
}

function trendResponse(
  overrides: Partial<TrendBarsResponse> = {},
): TrendBarsResponse {
  return {
    symbol: "BTCUSDT",
    interval: "1h",
    market: "spot",
    atr_period: 8,
    atr_multiple: 1,
    generated_at: 0,
    warmup_bars: 0,
    bars: [],
    stale: false,
    last_bar_time: null,
    data_age_seconds: null,
    warning: null,
    ...overrides,
  };
}

function chartResponse(
  overrides: Partial<ChartResponse> = {},
): ChartResponse {
  return {
    symbol: "BTCUSDT",
    interval: "1h",
    market: "spot",
    bars: [],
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

interface PaneState {
  interactions: boolean[];
  layoutRefreshes: number;
  pane: ChartPane;
}

interface TrendViewState {
  visible: boolean;
  renders: Array<{
    data: TrendBarsResponse;
    showIncomplete: boolean;
    resetView: boolean;
  }>;
}

interface Harness {
  ui: ChartModeUi;
  elements: Record<
    | "body"
    | "chartGrid"
    | "chartHeader"
    | "trendContainer"
    | "trendReadout"
    | "chartSymbol"
    | "chartInterval"
    | "chartMarket"
    | "chartModeBadge"
    | "chartStatus"
    | "chartStatusText"
    | "viewSwitch"
    | "trendControls"
    | "trendPeriodInput"
    | "trendMultipleInput"
    | "trendIncompleteToggle"
    | "trendJumpLatest",
    FakeElement
  >;
  viewButtons: FakeElement[];
  panes: PaneState[];
  trendViews: TrendViewState[];
  feedbackEvents: string[];
  actions: string[];
  frames: Array<() => void>;
  setTrendMode(value: boolean): void;
}

function createHarness(options: { panes?: number } = {}): Harness {
  const keys = [
    "body",
    "chartGrid",
    "chartHeader",
    "trendContainer",
    "trendReadout",
    "chartSymbol",
    "chartInterval",
    "chartMarket",
    "chartModeBadge",
    "chartStatus",
    "chartStatusText",
    "viewSwitch",
    "trendControls",
    "trendPeriodInput",
    "trendMultipleInput",
    "trendIncompleteToggle",
    "trendJumpLatest",
  ] as const;
  const elements = Object.fromEntries(
    keys.map((key) => [key, fakeElement()]),
  ) as Harness["elements"];

  const timeButton = fakeElement();
  timeButton.dataset["view"] = "time";
  const trendButton = fakeElement();
  trendButton.dataset["view"] = "trend";
  elements.viewSwitch.querySelectorAll = (selector: string) =>
    selector === "button" ? [timeButton, trendButton] : [];

  const panes: PaneState[] = [];
  const paneCount = options.panes ?? 2;
  for (let index = 0; index < paneCount; index += 1) {
    const state: PaneState = {
      interactions: [],
      layoutRefreshes: 0,
      pane: null as unknown as ChartPane,
    };
    state.pane = {
      id: `p${index}`,
      view: {
        setInteractionEnabled(enabled: boolean): void {
          state.interactions.push(enabled);
        },
        refreshLayout(): void {
          state.layoutRefreshes += 1;
        },
      },
    } as unknown as ChartPane;
    panes.push(state);
  }

  const feedbackEvents: string[] = [];
  const feedback: ChartModeFeedbackPort = {
    showError(message: string): void {
      feedbackEvents.push(`error:${message}`);
    },
    hideError(): void {
      feedbackEvents.push("hideError");
    },
  };

  const trendViews: TrendViewState[] = [];
  const actions: string[] = [];
  const frames: Array<() => void> = [];
  let trendMode = false;

  const host: ChartModeHost = {
    isTrendMode: () => trendMode,
    visiblePanes: () => panes.map((state) => state.pane),
    feedback,
    setDrawingEnabled: (enabled) => {
      actions.push(`drawing:${String(enabled)}`);
    },
    closeLayoutMenu: () => {
      actions.push("closeLayoutMenu");
    },
    cancelRangeSelection: () => {
      actions.push("cancelRangeSelection");
    },
    clearAllSelection: () => {
      actions.push("clearAllSelection");
    },
    closeAddMenu: () => {
      actions.push("closeAddMenu");
    },
    hideResults: () => {
      actions.push("hideResults");
    },
    showEmptySidePanel: () => {
      actions.push("showEmptySidePanel");
    },
    requestFrame: (callback) => {
      frames.push(callback);
    },
    createTrendView: (): TrendChartPort => {
      const state: TrendViewState = { visible: false, renders: [] };
      trendViews.push(state);
      return {
        setVisible(visible: boolean): void {
          state.visible = visible;
        },
        render(data, showIncomplete, resetView): void {
          state.renders.push({ data, showIncomplete, resetView });
        },
      };
    },
  };

  const ui = new ChartModeUi(
    elements as unknown as ChartModeElements,
    host,
  );
  return {
    ui,
    elements,
    viewButtons: [timeButton, trendButton],
    panes,
    trendViews,
    feedbackEvents,
    actions,
    frames,
    setTrendMode(value: boolean): void {
      trendMode = value;
    },
  };
}

// --- syncTrendHeader ---------------------------------------------------

{
  const harness = createHarness();
  harness.ui.syncTrendHeader(
    trendResponse({
      market: "usdm",
      symbol: "ETHUSDT",
      interval: "4h",
      bars: [
        { is_complete: true },
        { is_complete: false },
      ] as unknown as TrendBarsResponse["bars"],
    }),
  );
  assertEqual(harness.elements.chartSymbol.textContent, "ETHUSDT.P", "永续显示别名");
  assertEqual(harness.elements.chartInterval.textContent, "4h", "展示响应周期");
  assertEqual(
    harness.elements.chartMarket.textContent,
    "U 本位永续",
    "展示市场标签",
  );
  assertEqual(
    harness.elements.chartStatusText.textContent,
    "2 段 · 1 完成",
    "图表内状态显示总段数与已完成段数",
  );
  assertEqual(
    harness.elements.chartStatus.classList.contains("error"),
    false,
    "正常趋势数据非错误态",
  );
  assert(harness.feedbackEvents.includes("hideError"), "非缓存数据隐藏错误条");

  harness.ui.syncTrendHeader(trendResponse({ warmup_bars: 5 }));
  assertEqual(
    harness.elements.chartStatusText.textContent,
    "预热中 · 前 5 根",
    "无段时显示预热进度",
  );

  harness.ui.setStatus("加载失败", "error");
  assertEqual(
    harness.elements.chartStatusText.textContent,
    "加载失败",
    "setStatus 可直接更新趋势状态",
  );
  assert(
    harness.elements.chartStatus.classList.contains("error"),
    "错误态添加 error 类",
  );
  harness.ui.setStatus("加载中…", "busy");
  assert(
    harness.elements.chartStatus.classList.contains("busy"),
    "加载态添加 busy 类",
  );
  assert(
    !harness.elements.chartStatus.classList.contains("error"),
    "加载态清除 error 类",
  );
}

{
  const harness = createHarness();
  harness.ui.syncTrendHeader(
    trendResponse({ stale: true, warning: "行情源不可用" }),
  );
  assertEqual(
    harness.elements.chartStatusText.textContent,
    "缓存数据",
    "缓存数据覆盖趋势计数",
  );
  assert(
    harness.elements.chartStatus.classList.contains("error"),
    "缓存数据状态标红",
  );
  assert(
    harness.feedbackEvents.includes("error:行情源不可用"),
    "缓存数据展示后端警告",
  );

  harness.feedbackEvents.length = 0;
  harness.ui.syncTrendHeader(trendResponse({ stale: true, warning: null }));
  assert(
    harness.feedbackEvents.includes("error:行情源不可用，当前显示缓存数据。"),
    "缺少警告时使用默认文案",
  );
}

// --- syncTimeHeader ----------------------------------------------------

{
  const harness = createHarness();
  harness.ui.syncTimeHeader(
    chartResponse({
      bars: [{}, {}] as unknown as ChartResponse["bars"],
      pivots: [{}, {}, {}] as unknown as ChartResponse["pivots"],
      patterns: [{}, {}, {}, {}] as unknown as ChartResponse["patterns"],
    }),
  );
  // 时间图计数由各面板头部自己维护，活动面板同步只负责错误条。
  assertEqual(
    harness.elements.chartStatusText.textContent,
    "",
    "syncTimeHeader 不改写趋势图状态",
  );
  assert(harness.feedbackEvents.includes("hideError"), "正常数据隐藏错误条");

  harness.feedbackEvents.length = 0;
  harness.ui.syncTimeHeader(
    chartResponse({ stale: true, warning: "上游超时" }),
  );
  assert(harness.feedbackEvents.includes("error:上游超时"), "时间图展示警告");
}

// --- renderTrend / applyTrendInputs ------------------------------------

{
  const harness = createHarness();
  const data = trendResponse();
  const params: TrendParams = {
    period: 8,
    multiple: 1,
    showIncomplete: false,
  };
  harness.ui.renderTrend(data, params, true);
  assertEqual(harness.trendViews.length, 0, "非趋势模式不创建趋势视图");

  harness.setTrendMode(true);
  harness.ui.renderTrend(data, params, true);
  assertEqual(harness.trendViews.length, 1, "趋势模式懒创建趋势视图");
  const view = harness.trendViews[0];
  if (view === undefined) {
    throw new Error("chartModeUi: 缺少趋势视图");
  }
  assert(view.visible, "展示趋势图前先解除隐藏");
  assertEqual(view.renders.length, 1, "首帧渲染一次");
  assertEqual(view.renders[0]?.data, data, "传入同一份趋势数据");
  assertEqual(view.renders[0]?.showIncomplete, false, "透传未完成段开关");
  assertEqual(view.renders[0]?.resetView, true, "透传重置视野");

  harness.ui.renderTrend(data, { ...params, showIncomplete: true }, false);
  assertEqual(harness.trendViews.length, 1, "再次渲染复用视图");
  assertEqual(view.renders.length, 2, "再次渲染追加一帧");
  assertEqual(view.renders[1]?.showIncomplete, true, "未完成段开关实时生效");
  assertEqual(view.renders[1]?.resetView, false, "刷新不重置视野");

  harness.ui.applyTrendInputs({
    period: 12,
    multiple: 2.5,
    showIncomplete: false,
  });
  assertEqual(harness.elements.trendPeriodInput.value, "12", "回填周期输入框");
  assertEqual(harness.elements.trendMultipleInput.value, "2.5", "回填倍数输入框");
  assertEqual(
    harness.elements.trendIncompleteToggle.checked,
    false,
    "回填未完成段开关",
  );
}

// --- applyModeUi -------------------------------------------------------

{
  const harness = createHarness();
  harness.setTrendMode(true);
  harness.ui.applyModeUi("trend");

  assert(
    harness.elements.body.classList.contains("trend-mode"),
    "body 标记趋势模式",
  );
  assertEqual(harness.elements.trendControls.hidden, false, "趋势控件可见");
  assertEqual(harness.elements.chartModeBadge.hidden, false, "模式徽标可见");
  assertEqual(harness.elements.chartHeader.hidden, false, "全局标题可见");
  assertEqual(harness.elements.chartGrid.hidden, true, "时间网格隐藏");
  assertEqual(harness.elements.trendContainer.hidden, false, "趋势容器可见");
  assertEqual(harness.elements.trendReadout.hidden, false, "趋势读数可见");
  assertEqual(harness.elements.trendJumpLatest.hidden, false, "回到最新按钮保留原状");
  assert(harness.viewButtons[0]?.dataset["view"] === "time", "时间按钮存在");
  assertEqual(
    harness.viewButtons[0]?.classList.contains("active"),
    false,
    "时间按钮取消激活",
  );
  assertEqual(
    harness.viewButtons[1]?.classList.contains("active"),
    true,
    "趋势按钮激活",
  );
  for (const state of harness.panes) {
    assertEqual(
      state.interactions.at(-1),
      false,
      "趋势模式禁用时间图交互",
    );
  }
  assert(harness.actions.includes("drawing:false"), "趋势模式禁用绘图");
  for (const action of [
    "closeLayoutMenu",
    "cancelRangeSelection",
    "clearAllSelection",
    "closeAddMenu",
    "hideResults",
    "showEmptySidePanel",
  ]) {
    assert(harness.actions.includes(action), `趋势模式执行 ${action}`);
  }
  assertEqual(harness.trendViews.length, 1, "趋势模式创建趋势视图");
  assertEqual(harness.trendViews[0]?.visible, true, "趋势视图可见");
  assertEqual(harness.frames.length, 0, "趋势模式不刷新时间图布局");
}

{
  const harness = createHarness();
  harness.ui.applyModeUi("time");

  assert(
    !harness.elements.body.classList.contains("trend-mode"),
    "时间模式移除 body 标记",
  );
  assertEqual(harness.elements.trendControls.hidden, true, "趋势控件隐藏");
  assertEqual(harness.elements.chartModeBadge.hidden, true, "模式徽标隐藏");
  assertEqual(harness.elements.chartHeader.hidden, true, "全局标题隐藏");
  assertEqual(harness.elements.chartGrid.hidden, false, "时间网格可见");
  assertEqual(harness.elements.trendContainer.hidden, true, "趋势容器隐藏");
  assertEqual(harness.elements.trendReadout.hidden, true, "趋势读数隐藏");
  assertEqual(harness.elements.trendJumpLatest.hidden, true, "时间模式隐藏回最新按钮");
  assertEqual(
    harness.viewButtons[0]?.classList.contains("active"),
    true,
    "时间按钮激活",
  );
  assertEqual(
    harness.viewButtons[1]?.classList.contains("active"),
    false,
    "趋势按钮取消激活",
  );
  for (const state of harness.panes) {
    assertEqual(
      state.interactions.at(-1),
      true,
      "时间模式启用时间图交互",
    );
  }
  assert(harness.actions.includes("drawing:true"), "时间模式启用绘图");
  assertEqual(harness.trendViews.length, 0, "时间模式不创建趋势视图");
  assertEqual(harness.frames.length, 1, "时间模式延后刷新布局");
  if (harness.frames[0] !== undefined) {
    harness.frames[0]();
  }
  for (const state of harness.panes) {
    assertEqual(state.layoutRefreshes, 1, "时间模式刷新每个可见面板布局");
  }
}
