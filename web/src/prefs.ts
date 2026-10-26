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
