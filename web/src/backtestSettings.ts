/** 回测公共设置：统一区间模型、成本、统计口径与账户模拟（与策略参数分离）。 */

import type { BacktestAccountConfig, BacktestSegment } from "./types.ts";

export const DEFAULT_FEE_PERCENT = 0.05;
export const DEFAULT_SLIPPAGE_PERCENT = 0.02;
export const MAX_COST_PERCENT = 10;
export const DEFAULT_BACKTEST_BARS = 5000;
export const MAX_BACKTEST_BARS = 200_000;

const DAY_SECONDS = 86_400;

export type BacktestRange =
  | { mode: "bars"; bars: number }
  | { mode: "days"; days: 7 | 30 | 90 | 365 }
  | { mode: "chart" }
  | { mode: "all" }
  | { mode: "custom"; start: string; end: string };

export type RangeChoice =
  | "bars"
  | "days7"
  | "days30"
  | "days90"
  | "days365"
  | "chart"
  | "all"
  | "custom";

export const RANGE_OPTIONS: ReadonlyArray<readonly [RangeChoice, string]> = [
  ["bars", "最近 N 根 K 线"],
  ["days7", "过去 7 天"],
  ["days30", "过去 30 天"],
  ["days90", "过去 90 天"],
  ["days365", "过去 365 天"],
  ["chart", "当前图表可见区间"],
  ["all", "整个历史（本地缓存）"],
  ["custom", "自定义日期范围"],
];

export const RANGE_HINTS: Readonly<Record<RangeChoice, string>> = {
  bars: "取最近 N 根已收盘 K 线。",
  days7: "以最新已收盘 K 线为锚，按 UTC 闭区间换算过去 7 天。",
  days30: "以最新已收盘 K 线为锚，按 UTC 闭区间换算过去 30 天。",
  days90: "以最新已收盘 K 线为锚，按 UTC 闭区间换算过去 90 天。",
  days365: "以最新已收盘 K 线为锚，按 UTC 闭区间换算过去 365 天。",
  chart: "取当前图表已加载的首末 K 线日期。",
  all: "只读取本地缓存中的全部连续 K 线，不触网。",
  custom: "UTC 闭区间，需同时填写开始与结束日期。",
};

export const DEFAULT_BACKTEST_RANGE: BacktestRange = {
  mode: "bars",
  bars: DEFAULT_BACKTEST_BARS,
};

export interface AccountSettings {
  initialCapital: number;
  sizing: "fixed_notional" | "strategy_notional";
  orderNotional: number;
  leverageLong: number;
  leverageShort: number;
}

export const DEFAULT_ACCOUNT_SETTINGS: AccountSettings = {
  initialCapital: 100_000,
  sizing: "fixed_notional",
  orderNotional: 100_000,
  leverageLong: 1,
  leverageShort: 1,
};

export interface BacktestSettings {
  range: BacktestRange;
  segment: BacktestSegment;
  feePercent: number;
  slippagePercent: number;
  account: AccountSettings;
}

export const DEFAULT_BACKTEST_SETTINGS: BacktestSettings = {
  range: DEFAULT_BACKTEST_RANGE,
  segment: "full",
  feePercent: DEFAULT_FEE_PERCENT,
  slippagePercent: DEFAULT_SLIPPAGE_PERCENT,
  account: DEFAULT_ACCOUNT_SETTINGS,
};

/** 每个策略各自持有一份独立副本，避免共享引用被修改。 */
export function defaultBacktestSettings(): BacktestSettings {
  return {
    range: { ...DEFAULT_BACKTEST_RANGE },
    segment: "full",
    feePercent: DEFAULT_FEE_PERCENT,
    slippagePercent: DEFAULT_SLIPPAGE_PERCENT,
    account: { ...DEFAULT_ACCOUNT_SETTINGS },
  };
}

export interface ResolvedWindow {
  bars: number;
  start: string | null;
  end: string | null;
  all_history: boolean;
}

export function clampPercentValue(value: number, fallback: number): number {
  if (!Number.isFinite(value)) {
    return fallback;
  }
  return Math.min(MAX_COST_PERCENT, Math.max(0, value));
}

export function clampBacktestBars(value: number, fallback: number): number {
  if (!Number.isFinite(value) || value <= 0) {
    return fallback;
  }
  return Math.min(MAX_BACKTEST_BARS, Math.max(1, Math.round(value)));
}

export function clampAccountSettings(settings: AccountSettings): AccountSettings {
  const positive = (value: number, fallback: number): number =>
    Number.isFinite(value) && value > 0 ? value : fallback;
  const leverage = (value: number): number =>
    Number.isFinite(value) ? Math.min(100, Math.max(1, value)) : 1;
  return {
    initialCapital: positive(
      settings.initialCapital,
      DEFAULT_ACCOUNT_SETTINGS.initialCapital,
    ),
    sizing:
      settings.sizing === "strategy_notional"
        ? "strategy_notional"
        : "fixed_notional",
    orderNotional: positive(
      settings.orderNotional,
      DEFAULT_ACCOUNT_SETTINGS.orderNotional,
    ),
    leverageLong: leverage(settings.leverageLong),
    leverageShort: leverage(settings.leverageShort),
  };
}

export function accountRequest(account: AccountSettings): BacktestAccountConfig {
  return {
    initial_capital: account.initialCapital,
    sizing: account.sizing,
    order_notional: account.orderNotional,
    leverage_long: account.leverageLong,
    leverage_short: account.leverageShort,
  };
}

function utcDate(seconds: number): string {
  return new Date(seconds * 1000).toISOString().slice(0, 10);
}

function isDateString(value: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(value);
}

function validCustomRange(start: string, end: string): boolean {
  return isDateString(start) && isDateString(end) && start <= end;
}

export function rangeChoice(range: BacktestRange): RangeChoice {
  if (range.mode === "days") {
    return `days${range.days}`;
  }
  return range.mode;
}

/** 把表单的选择与草稿值收束成合法区间；自定义日期不完整时回退到最近 N 根。 */
export function buildBacktestRange(
  choice: RangeChoice,
  draft: { bars: string; start: string; end: string },
  fallbackBars = DEFAULT_BACKTEST_BARS,
): BacktestRange {
  const bars = clampBacktestBars(Number(draft.bars), fallbackBars);
  switch (choice) {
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
    case "custom": {
      const start = draft.start.trim();
      const end = draft.end.trim();
      return validCustomRange(start, end)
        ? { mode: "custom", start, end }
        : { mode: "bars", bars };
    }
    default:
      return { mode: "bars", bars };
  }
}

/** 从持久化/未知输入恢复合法区间；无法识别时回退默认根数模式。 */
export function normalizeBacktestRange(
  value: unknown,
  fallbackBars = DEFAULT_BACKTEST_BARS,
): BacktestRange {
  const fallback: BacktestRange = { mode: "bars", bars: fallbackBars };
  if (typeof value !== "object" || value === null) {
    return fallback;
  }
  const record = value as Record<string, unknown>;
  const mode = record["mode"];
  if (mode === "bars") {
    const raw = record["bars"];
    return typeof raw === "number"
      ? { mode: "bars", bars: clampBacktestBars(raw, fallbackBars) }
      : fallback;
  }
  if (mode === "days") {
    const days = record["days"];
    return days === 7 || days === 30 || days === 90 || days === 365
      ? { mode: "days", days }
      : fallback;
  }
  if (mode === "chart" || mode === "all") {
    return { mode };
  }
  if (mode === "custom") {
    const start = typeof record["start"] === "string" ? record["start"].trim() : "";
    const end = typeof record["end"] === "string" ? record["end"].trim() : "";
    return validCustomRange(start, end)
      ? { mode: "custom", start, end }
      : fallback;
  }
  return fallback;
}

/** 统一回测设置：夹取各字段并把区间收束为合法判别联合。 */
export function clampBacktestSettings(
  settings: BacktestSettings,
  fallbackBars = DEFAULT_BACKTEST_BARS,
): BacktestSettings {
  const segment: BacktestSegment =
    settings.segment === "train" || settings.segment === "holdout"
      ? settings.segment
      : "full";
  return {
    range: normalizeBacktestRange(settings.range, fallbackBars),
    segment,
    feePercent: clampPercentValue(
      settings.feePercent,
      DEFAULT_FEE_PERCENT,
    ),
    slippagePercent: clampPercentValue(
      settings.slippagePercent,
      DEFAULT_SLIPPAGE_PERCENT,
    ),
    account: clampAccountSettings(settings.account),
  };
}

/** 把回测区间换算成回测请求窗口；日期类范围以最新已收盘 K 线为锚。 */
export function resolveBacktestWindow(
  range: BacktestRange,
  chartFirstTime: number | null,
  chartLastTime: number | null,
): ResolvedWindow {
  const fallback: ResolvedWindow = {
    bars: range.mode === "bars" ? range.bars : DEFAULT_BACKTEST_BARS,
    start: null,
    end: null,
    all_history: false,
  };
  switch (range.mode) {
    case "bars":
      return fallback;
    case "all":
      return { ...fallback, all_history: true };
    case "days": {
      if (chartLastTime === null) {
        return fallback;
      }
      return {
        ...fallback,
        start: utcDate(chartLastTime - range.days * DAY_SECONDS),
        end: utcDate(chartLastTime),
      };
    }
    case "chart": {
      if (chartFirstTime === null || chartLastTime === null) {
        return fallback;
      }
      return {
        ...fallback,
        start: utcDate(chartFirstTime),
        end: utcDate(chartLastTime),
      };
    }
    case "custom": {
      if (!validCustomRange(range.start, range.end)) {
        return fallback;
      }
      return { ...fallback, start: range.start, end: range.end };
    }
  }
}
