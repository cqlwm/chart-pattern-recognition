/**
 * 浏览器本地缓存：刷新后恢复上次的交易对/周期，以及每个交易对+周期自己的时间轴视图。
 *
 * 缓存只是体验优化，localStorage 不可用（隐私模式、配额不足、禁用）时必须静默降级，
 * 不能影响页面主流程。
 */

import {
  instrumentKey,
  isSupportedMarket,
  type Instrument,
} from "./instrument.ts";
import {
  isAutoRefreshSeconds,
  type AutoRefreshSeconds,
} from "./autoRefresh.ts";
import { parseDrawing, type Drawing } from "./drawings.ts";
import type { StoredIndicatorInstance } from "./indicatorInstances";
import {
  DEFAULT_BACKTEST_BARS,
  DEFAULT_FEE_PERCENT,
  DEFAULT_SLIPPAGE_PERCENT,
  clampAccountSettings,
  clampBacktestBars,
  clampPercentValue,
  normalizeBacktestRange,
  type AccountSettings,
  type BacktestRange,
  type BacktestSettings,
} from "./backtestSettings.ts";
import { parseWorkspaceState, type StoredWorkspaceState } from "./workspaceState.ts";

export interface ChartPrefs extends Instrument {
  interval: string;
}

export type ChartMode = "time" | "trend";

export interface TrendParams {
  period: number;
  multiple: number;
  showIncomplete: boolean;
}

export const DEFAULT_TREND_PARAMS: TrendParams = {
  period: 8,
  multiple: 1,
  showIncomplete: true,
};

/** 时间轴视图：barSpacing 是缩放精度（每根 K 线占的像素），rightOffset 是相对最新 K 线的横向滚动位置。 */
export interface ChartViewState {
  barSpacing: number;
  rightOffset: number;
}

export interface ChartViewStateStore {
  load(key: string): ChartViewState | null;
  save(key: string, state: ChartViewState): void;
}

const PREFS_KEY = "cpr.prefs.v1";
const VIEW_KEY_PREFIX = "cpr.view.v1:";
const WATCHLIST_KEY = "cpr.watchlist.v1";
const PATTERN_STRICTNESS_KEY = "cpr.pattern-strictness.v1";
const DRAWINGS_KEY_PREFIX = "cpr.drawings.v2:";
const LEGACY_DRAWINGS_KEY_PREFIX = "cpr.drawings.v1:";
const DRAWING_MAGNET_KEY = "cpr.drawing-magnet.v1";
const AUTO_REFRESH_KEY = "cpr.auto-refresh.v2";
const CHART_MODE_KEY = "cpr.chart-mode.v1";
const TREND_PARAMS_KEY = "cpr.trend-params.v1";
const INDICATORS_KEY_V2 = "cpr.indicators.v2";
const LEGACY_INDICATORS_KEY_V1 = "cpr.indicators.v1";
const STRATEGIES_KEY = "cpr.strategies.v1";
const WORKSPACE_KEY = "cpr.workspace.v1";

export const DEFAULT_PATTERN_MIN_SCORE = 0.45;

const SYMBOL_PATTERN = /^[A-Z0-9]{5,20}$/;

function readJson(key: string): unknown {
  try {
    const raw = window.localStorage.getItem(key);
    return raw === null ? null : (JSON.parse(raw) as unknown);
  } catch {
    return null;
  }
}

function writeJson(key: string, value: unknown): boolean {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    // 隐私模式 / 配额不足：直接放弃写入
    return false;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

/**
 * 兼容旧值：`futures` 是旧前端的 U 本位叫法；缺省 market 的旧缓存按现货处理。
 */
function normalizeStoredMarket(value: unknown): "spot" | "usdm" | null {
  if (value === undefined || value === null || value === "spot") {
    return "spot";
  }
  if (value === "futures" || value === "usdm") {
    return "usdm";
  }
  return null;
}

function normalizeStoredSymbol(value: unknown): string | null {
  if (typeof value !== "string") {
    return null;
  }
  const symbol = value.trim().toUpperCase();
  return SYMBOL_PATTERN.test(symbol) ? symbol : null;
}

function storedInstrument(value: unknown): Instrument | null {
  if (!isRecord(value)) {
    return null;
  }
  const market = normalizeStoredMarket(value["market"]);
  const symbol = normalizeStoredSymbol(value["symbol"]);
  if (market === null || symbol === null) {
    return null;
  }
  return { market, symbol };
}

/** 读取上次使用的交易对与周期；内容缺失或损坏时返回 null。 */
export function loadPrefs(): ChartPrefs | null {
  const value = readJson(PREFS_KEY);
  if (!isRecord(value)) {
    return null;
  }
  const { interval } = value;
  if (typeof interval !== "string") {
    return null;
  }
  const instrument = storedInstrument(value);
  if (instrument === null || !isSupportedMarket(instrument.market)) {
    return null;
  }
  const normalized: ChartPrefs = { ...instrument, interval };
  if (
    value["market"] !== normalized.market ||
    value["symbol"] !== normalized.symbol
  ) {
    writeJson(PREFS_KEY, normalized);
  }
  return normalized;
}

export function savePrefs(prefs: ChartPrefs): void {
  writeJson(PREFS_KEY, prefs);
}

/** 多图工作区：布局、slot 配置、活动面板与联动开关；损坏时返回 null。 */
export function loadWorkspaceState(): StoredWorkspaceState | null {
  return parseWorkspaceState(readJson(WORKSPACE_KEY));
}

export function saveWorkspaceState(state: StoredWorkspaceState): void {
  writeJson(WORKSPACE_KEY, state);
}

/** 自选列表的默认品种：只放主流 USDT 现货交易对，用户可自行增删。 */
export const DEFAULT_WATCHLIST: readonly Instrument[] = [
  { market: "spot", symbol: "BTCUSDT" },
  { market: "spot", symbol: "ETHUSDT" },
  { market: "spot", symbol: "SOLUSDT" },
  { market: "spot", symbol: "BNBUSDT" },
  { market: "spot", symbol: "XRPUSDT" },
  { market: "spot", symbol: "DOGEUSDT" },
  { market: "spot", symbol: "ADAUSDT" },
  { market: "spot", symbol: "AVAXUSDT" },
];

/** 自选列表上限：避免一次打开面板就发起过多行情请求。 */
export const MAX_WATCHLIST = 20;

/**
 * 读取自选列表；从未保存过时返回默认列表，用户主动清空则保留空列表。
 *
 * 旧版本存的是裸 symbol 数组，读取时按现货迁移并写回新结构。
 */
export function loadWatchlist(): Instrument[] {
  const value = readJson(WATCHLIST_KEY);
  if (!Array.isArray(value)) {
    return [...DEFAULT_WATCHLIST];
  }
  const items: Instrument[] = [];
  const seen = new Set<string>();
  let migrated = false;
  for (const item of value) {
    const instrument =
      typeof item === "string"
        ? stringInstrument(item)
        : storedInstrument(item);
    if (instrument === null || !isSupportedMarket(instrument.market)) {
      continue;
    }
    if (
      typeof item === "string" ||
      !isRecord(item) ||
      item["market"] !== instrument.market
    ) {
      migrated = true;
    }
    const key = instrumentKey(instrument);
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    items.push(instrument);
    if (items.length >= MAX_WATCHLIST) {
      break;
    }
  }
  if (migrated) {
    writeJson(WATCHLIST_KEY, items);
  }
  return items;
}

function stringInstrument(value: string): Instrument | null {
  const symbol = normalizeStoredSymbol(value);
  return symbol === null ? null : { market: "spot", symbol };
}

export function saveWatchlist(items: readonly Instrument[]): void {
  writeJson(WATCHLIST_KEY, items.slice(0, MAX_WATCHLIST));
}

/** 形态最低评分；缺失或损坏时回到默认严格度。 */
export function loadPatternMinScore(): number {
  const value = readJson(PATTERN_STRICTNESS_KEY);
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return DEFAULT_PATTERN_MIN_SCORE;
  }
  return Math.min(1, Math.max(0, value));
}

export function savePatternMinScore(value: number): void {
  writeJson(PATTERN_STRICTNESS_KEY, Math.min(1, Math.max(0, value)));
}

/** 时间轴视图按 market+symbol+interval 分开缓存：切换周期后各自回到自己的缩放与位置。 */
export function chartViewKey(
  instrument: Instrument,
  interval: string,
): string {
  return `${instrument.market}:${instrument.symbol}:${interval}`;
}

/** 绘图按 market+symbol 共享：同一标的的所有周期共用一份绘图。 */
export function drawingScopeKey(instrument: Instrument): string {
  return `${instrument.market}:${instrument.symbol}`;
}

export function createChartViewStateStore(): ChartViewStateStore {
  return {
    load(key) {
      const value = readJson(VIEW_KEY_PREFIX + key);
      if (!isRecord(value)) {
        return null;
      }
      const { barSpacing, rightOffset } = value;
      if (
        typeof barSpacing !== "number" ||
        !Number.isFinite(barSpacing) ||
        barSpacing <= 0 ||
        typeof rightOffset !== "number" ||
        !Number.isFinite(rightOffset)
      ) {
        return null;
      }
      return { barSpacing, rightOffset };
    },
    save(key, state) {
      writeJson(VIEW_KEY_PREFIX + key, state);
    },
  };
}

export interface DrawingStateStore {
  load(scope: string): Drawing[];
  save(scope: string, drawings: readonly Drawing[]): void;
}

function parseDrawings(value: unknown): Drawing[] {
  if (!Array.isArray(value)) {
    return [];
  }
  const drawings: Drawing[] = [];
  for (const item of value) {
    const drawing = parseDrawing(item);
    if (drawing !== null) {
      drawings.push(drawing);
    }
  }
  return drawings;
}

function removeStorageKeys(keys: readonly string[]): void {
  for (const key of keys) {
    try {
      window.localStorage.removeItem(key);
    } catch {
      // 隐私模式 / 配额不足：忽略
    }
  }
}

/**
 * v1 按 `market:symbol:interval` 分 key；第一次读取某标的时把各周期绘图合并，
 * 统一按「全部周期可见」迁移到 v2，写入成功后再删除旧 key。
 */
function migrateLegacyDrawings(scope: string): Drawing[] {
  const prefix = `${LEGACY_DRAWINGS_KEY_PREFIX}${scope}:`;
  const keys: string[] = [];
  try {
    for (let index = 0; index < window.localStorage.length; index += 1) {
      const key = window.localStorage.key(index);
      if (key !== null && key.startsWith(prefix)) {
        keys.push(key);
      }
    }
  } catch {
    return [];
  }
  if (keys.length === 0) {
    return [];
  }

  const merged: Drawing[] = [];
  const seen = new Set<string>();
  for (const key of keys) {
    for (const drawing of parseDrawings(readJson(key))) {
      if (seen.has(drawing.id)) {
        continue;
      }
      seen.add(drawing.id);
      merged.push(drawing);
    }
  }
  if (merged.length > 0 && !writeJson(DRAWINGS_KEY_PREFIX + scope, merged)) {
    return merged;
  }
  removeStorageKeys(keys);
  return merged;
}

/** 绘图按标的共享；读取时自动迁移 v1 的按周期数据。 */
export function createDrawingStateStore(): DrawingStateStore {
  return {
    load(scope) {
      const value = readJson(DRAWINGS_KEY_PREFIX + scope);
      if (value !== null) {
        return parseDrawings(value);
      }
      return migrateLegacyDrawings(scope);
    },
    save(scope, drawings) {
      if (drawings.length === 0) {
        try {
          window.localStorage.removeItem(DRAWINGS_KEY_PREFIX + scope);
        } catch {
          // 隐私模式 / 配额不足：放弃清理，保留旧值不影响当前会话
        }
        return;
      }
      writeJson(DRAWINGS_KEY_PREFIX + scope, drawings);
    },
  };
}

/** OHLC 磁吸默认开启，用户手动关闭后记住选择。 */
export const DEFAULT_DRAWING_MAGNET = true;

export function loadDrawingMagnet(): boolean {
  const value = readJson(DRAWING_MAGNET_KEY);
  return typeof value === "boolean" ? value : DEFAULT_DRAWING_MAGNET;
}

export function saveDrawingMagnet(enabled: boolean): void {
  writeJson(DRAWING_MAGNET_KEY, enabled);
}

/** 自动刷新默认每 30 秒一次，用户切换的间隔（0 表示不刷新）会被记住。 */
export const DEFAULT_AUTO_REFRESH_SECONDS: AutoRefreshSeconds = 30;

export function loadAutoRefreshInterval(): AutoRefreshSeconds {
  const value = readJson(AUTO_REFRESH_KEY);
  return isAutoRefreshSeconds(value) ? value : DEFAULT_AUTO_REFRESH_SECONDS;
}

export function saveAutoRefreshInterval(seconds: AutoRefreshSeconds): void {
  writeJson(AUTO_REFRESH_KEY, seconds);
}

/** 策略配置：只持久化可重放的参数，不保存回测结果（刷新后按当前行情重跑）。 */
export interface StoredStrategyState {
  id: string;
  color: string;
  params: Record<string, number>;
  backtest: BacktestSettings;
  visible: boolean;
}

export interface StoredStrategyWorkspace {
  selectedId: string | null;
  strategies: StoredStrategyState[];
}

function numberRecord(value: unknown): Record<string, number> | null {
  if (!isRecord(value)) {
    return null;
  }
  const result: Record<string, number> = {};
  for (const [key, item] of Object.entries(value)) {
    if (typeof item === "number" && Number.isFinite(item)) {
      result[key] = item;
    }
  }
  return result;
}

/**
 * 指标配置的原始存储：current 为 v2，legacy 为待迁移的 v1。
 * 解析/迁移/校验由 `indicatorInstances.ts` 完成，这里只负责读写。
 */
export interface IndicatorStorage {
  current: unknown | null;
  legacy: unknown | null;
}

export function loadIndicatorStorage(): IndicatorStorage {
  return {
    current: readJson(INDICATORS_KEY_V2),
    legacy: readJson(LEGACY_INDICATORS_KEY_V1),
  };
}

/** 写入 v2；成功后再删除 v1，避免迁移中途失败丢失旧配置。 */
export function saveIndicatorInstances(
  states: readonly StoredIndicatorInstance[],
): void {
  if (writeJson(INDICATORS_KEY_V2, states)) {
    removeStorageKeys([LEGACY_INDICATORS_KEY_V1]);
  }
}

function storedStrategyState(value: unknown): StoredStrategyState | null {
  if (!isRecord(value)) {
    return null;
  }
  const id = value["id"];
  const color = value["color"];
  const visible = value["visible"];
  if (
    typeof id !== "string" ||
    id.length === 0 ||
    typeof color !== "string" ||
    color.length === 0 ||
    typeof visible !== "boolean"
  ) {
    return null;
  }
  const backtest = storedBacktestSettings(value);
  if (backtest === null) {
    return null;
  }
  return {
    id,
    color,
    params: numberRecord(value["params"]) ?? {},
    backtest,
    visible,
  };
}

/** 新存储优先读 `backtest.range`；旧缓存按旧字段迁移为统一区间模型。 */
function storedBacktestSettings(
  value: Record<string, unknown>,
): BacktestSettings | null {
  const raw = value["backtest"];
  if (isRecord(raw)) {
    const segment = raw["segment"];
    const feePercent = raw["feePercent"];
    const slippagePercent = raw["slippagePercent"];
    if (
      (segment !== "full" && segment !== "train" && segment !== "holdout") ||
      typeof feePercent !== "number" ||
      !Number.isFinite(feePercent) ||
      feePercent < 0 ||
      typeof slippagePercent !== "number" ||
      !Number.isFinite(slippagePercent) ||
      slippagePercent < 0
    ) {
      return null;
    }
    return {
      range: normalizeBacktestRange(raw["range"], DEFAULT_BACKTEST_BARS),
      segment,
      feePercent: clampPercentValue(feePercent, DEFAULT_FEE_PERCENT),
      slippagePercent: clampPercentValue(slippagePercent, DEFAULT_SLIPPAGE_PERCENT),
      account: storedAccountSettings(raw["account"]),
    };
  }

  const bars = value["bars"];
  const segment = value["segment"];
  const feePercent = value["feePercent"];
  const slippagePercent = value["slippagePercent"];
  if (
    typeof bars !== "number" ||
    !Number.isFinite(bars) ||
    bars <= 0 ||
    (segment !== "full" && segment !== "train" && segment !== "holdout") ||
    typeof feePercent !== "number" ||
    !Number.isFinite(feePercent) ||
    feePercent < 0 ||
    typeof slippagePercent !== "number" ||
    !Number.isFinite(slippagePercent) ||
    slippagePercent < 0
  ) {
    return null;
  }
  const inheritedBars = clampBacktestBars(bars, DEFAULT_BACKTEST_BARS);
  return {
    range: normalizeBacktestRange(
      legacyRange(
        value["rangeMode"],
        inheritedBars,
        value["rangeStart"],
        value["rangeEnd"],
      ),
      inheritedBars,
    ),
    segment,
    feePercent: clampPercentValue(feePercent, DEFAULT_FEE_PERCENT),
    slippagePercent: clampPercentValue(slippagePercent, DEFAULT_SLIPPAGE_PERCENT),
    account: storedAccountSettings(value["account"]),
  };
}

function legacyRange(
  mode: unknown,
  bars: number,
  startValue: unknown,
  endValue: unknown,
): BacktestRange {
  switch (mode) {
    case "days7":
      return { mode: "days", days: 7 };
    case "days30":
      return { mode: "days", days: 30 };
    case "days90":
      return { mode: "days", days: 90 };
    case "days365":
      return { mode: "days", days: 365 };
    case "chart":
      return { mode: "chart" };
    case "all":
      return { mode: "all" };
    case "custom":
      return {
        mode: "custom",
        start: typeof startValue === "string" ? startValue : "",
        end: typeof endValue === "string" ? endValue : "",
      };
    default:
      return { mode: "bars", bars };
  }
}

function storedAccountSettings(value: unknown): AccountSettings {
  const raw = isRecord(value) ? value : {};
  const numeric = (key: string): number => {
    const item = raw[key];
    return typeof item === "number" ? item : Number.NaN;
  };
  return clampAccountSettings({
    initialCapital: numeric("initialCapital"),
    sizing:
      raw["sizing"] === "strategy_notional"
        ? "strategy_notional"
        : "fixed_notional",
    orderNotional: numeric("orderNotional"),
    leverageLong: numeric("leverageLong"),
    leverageShort: numeric("leverageShort"),
  });
}

/** 从未保存过返回 null（不使用任何策略）；用户移除全部策略时返回空列表。 */
export function loadStrategyWorkspace(): StoredStrategyWorkspace | null {
  const value = readJson(STRATEGIES_KEY);
  if (!isRecord(value) || !Array.isArray(value["strategies"])) {
    return null;
  }
  const selected = value["selectedId"];
  return {
    selectedId:
      typeof selected === "string" && selected.length > 0 ? selected : null,
    strategies: value["strategies"].flatMap((item) => {
      const state = storedStrategyState(item);
      return state === null ? [] : [state];
    }),
  };
}

export function saveStrategyWorkspace(workspace: StoredStrategyWorkspace): void {
  writeJson(STRATEGIES_KEY, workspace);
}

/** 图表模式：默认时间 K 线；缓存缺失或损坏时回到默认。 */
export function loadChartMode(): ChartMode {
  return readJson(CHART_MODE_KEY) === "trend" ? "trend" : "time";
}

export function saveChartMode(mode: ChartMode): void {
  writeJson(CHART_MODE_KEY, mode);
}

/** 趋势模式参数；数值越界时夹取到合法范围，布尔值缺失时保留默认。 */
export function loadTrendParams(): TrendParams {
  const value = readJson(TREND_PARAMS_KEY);
  if (!isRecord(value)) {
    return { ...DEFAULT_TREND_PARAMS };
  }
  const period = value["period"];
  const multiple = value["multiple"];
  const showIncomplete = value["showIncomplete"];
  return {
    period:
      typeof period === "number" && Number.isFinite(period)
        ? Math.min(200, Math.max(2, Math.round(period)))
        : DEFAULT_TREND_PARAMS.period,
    multiple:
      typeof multiple === "number" && Number.isFinite(multiple)
        ? Math.min(10, Math.max(0.1, multiple))
        : DEFAULT_TREND_PARAMS.multiple,
    showIncomplete:
      typeof showIncomplete === "boolean"
        ? showIncomplete
        : DEFAULT_TREND_PARAMS.showIncomplete,
  };
}

export function saveTrendParams(params: TrendParams): void {
  writeJson(TREND_PARAMS_KEY, params);
}
