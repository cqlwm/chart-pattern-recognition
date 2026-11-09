/**
 * 浏览器本地缓存：刷新后恢复上次的交易对/周期，以及每个交易对+周期自己的时间轴视图。
 *
 * 缓存只是体验优化，localStorage 不可用（隐私模式、配额不足、禁用）时必须静默降级，
 * 不能影响页面主流程。
 */

export interface ChartPrefs {
  symbol: string;
  interval: string;
}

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

function readJson(key: string): unknown {
  try {
    const raw = window.localStorage.getItem(key);
    return raw === null ? null : (JSON.parse(raw) as unknown);
  } catch {
    return null;
  }
}

function writeJson(key: string, value: unknown): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // 隐私模式 / 配额不足：直接放弃写入
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

/** 读取上次使用的交易对与周期；内容缺失或损坏时返回 null。 */
export function loadPrefs(): ChartPrefs | null {
  const value = readJson(PREFS_KEY);
  if (!isRecord(value)) {
    return null;
  }
  const { symbol, interval } = value;
  if (typeof symbol !== "string" || typeof interval !== "string") {
    return null;
  }
  return { symbol, interval };
}

export function savePrefs(prefs: ChartPrefs): void {
  writeJson(PREFS_KEY, prefs);
}

/** 自选列表的默认品种：只放主流 USDT 交易对，用户可自行增删。 */
export const DEFAULT_WATCHLIST: readonly string[] = [
  "BTCUSDT",
  "ETHUSDT",
  "SOLUSDT",
  "BNBUSDT",
  "XRPUSDT",
  "DOGEUSDT",
  "ADAUSDT",
  "AVAXUSDT",
];

/** 自选列表上限：避免一次打开面板就发起过多行情请求。 */
export const MAX_WATCHLIST = 20;

const SYMBOL_PATTERN = /^[A-Z0-9]{5,20}$/;

/** 读取自选列表；从未保存过时返回默认列表，用户主动清空则保留空列表。 */
export function loadWatchlist(): string[] {
  const value = readJson(WATCHLIST_KEY);
  if (!Array.isArray(value)) {
    return [...DEFAULT_WATCHLIST];
  }
  const symbols: string[] = [];
  for (const item of value) {
    if (typeof item !== "string") {
      continue;
    }
    const symbol = item.trim().toUpperCase();
    if (!SYMBOL_PATTERN.test(symbol) || symbols.includes(symbol)) {
      continue;
    }
    symbols.push(symbol);
    if (symbols.length >= MAX_WATCHLIST) {
      break;
    }
  }
  return symbols;
}

export function saveWatchlist(symbols: readonly string[]): void {
  writeJson(WATCHLIST_KEY, symbols.slice(0, MAX_WATCHLIST));
}

/** 时间轴视图按 symbol+interval 分开缓存：切换周期后各自回到自己的缩放与位置。 */
export function chartViewKey(symbol: string, interval: string): string {
  return `${symbol}:${interval}`;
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
