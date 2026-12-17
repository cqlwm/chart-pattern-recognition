/** 策略工作区模型：参数校正、成本夹取、测试期/账户配置与恢复对象构造。 */

import type { StoredStrategyState } from "./prefs.ts";
import {
  BARS_OPTIONS,
  DEFAULT_ACCOUNT_SETTINGS,
  DEFAULT_FEE_PERCENT,
  DEFAULT_RANGE_MODE,
  DEFAULT_SLIPPAGE_PERCENT,
  MAX_COST_PERCENT,
  type AccountSettings,
  type RangeMode,
} from "./settingsDialog.ts";
import type {
  BacktestAccountConfig,
  BacktestResponse,
  BacktestSegment,
  StrategyRow,
} from "./types.ts";

export const DEFAULT_STRATEGY_BARS = 5000;

const DAY_SECONDS = 86_400;
const RANGE_MODES: readonly RangeMode[] = [
  "bars",
  "days7",
  "days30",
  "days90",
  "days365",
  "chart",
  "all",
  "custom",
];

export interface ParamDefinition {
  name: string;
  kind: "int" | "float" | "bool";
  default: number;
  min: number;
  max: number;
}

export interface ActiveStrategy {
  row: StrategyRow;
  color: string;
  params: Record<string, number>;
  bars: number;
  segment: BacktestSegment;
  feePercent: number;
  slippagePercent: number;
  rangeMode: RangeMode;
  rangeStart: string;
  rangeEnd: string;
  account: AccountSettings;
  visible: boolean;
  running: boolean;
  error: string | null;
  run: BacktestResponse | null;
  seq: number;
}

export interface ResolvedWindow {
  bars: number;
  start: string | null;
  end: string | null;
  all_history: boolean;
}

export function normalizeRangeMode(value: RangeMode): RangeMode {
  return RANGE_MODES.includes(value) ? value : DEFAULT_RANGE_MODE;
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

function utcDate(seconds: number): string {
  return new Date(seconds * 1000).toISOString().slice(0, 10);
}

function isDateString(value: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(value);
}

/** 把测试期模式换算成回测请求窗口；日期类范围以最新已收盘 K 线为锚。 */
export function resolveBacktestWindow(
  strategy: Pick<ActiveStrategy, "bars" | "rangeMode" | "rangeStart" | "rangeEnd">,
  chartFirstTime: number | null,
  chartLastTime: number | null,
): ResolvedWindow {
  const fallback: ResolvedWindow = {
    bars: strategy.bars,
    start: null,
    end: null,
    all_history: false,
  };
  switch (strategy.rangeMode) {
    case "all":
      return { ...fallback, all_history: true };
    case "days7":
    case "days30":
    case "days90":
    case "days365": {
      if (chartLastTime === null) {
        return fallback;
      }
      const days =
        strategy.rangeMode === "days7"
          ? 7
          : strategy.rangeMode === "days30"
            ? 30
            : strategy.rangeMode === "days90"
              ? 90
              : 365;
      return {
        bars: strategy.bars,
        start: utcDate(chartLastTime - days * DAY_SECONDS),
        end: utcDate(chartLastTime),
        all_history: false,
      };
    }
    case "chart": {
      if (chartFirstTime === null || chartLastTime === null) {
        return fallback;
      }
      return {
        bars: strategy.bars,
        start: utcDate(chartFirstTime),
        end: utcDate(chartLastTime),
        all_history: false,
      };
    }
    case "custom": {
      if (
        !isDateString(strategy.rangeStart) ||
        !isDateString(strategy.rangeEnd) ||
        strategy.rangeStart > strategy.rangeEnd
      ) {
        return fallback;
      }
      return {
        bars: strategy.bars,
        start: strategy.rangeStart,
        end: strategy.rangeEnd,
        all_history: false,
      };
    }
    default:
      return fallback;
  }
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

/** 用当前参数目录校正缓存值：缺失/非法回默认，越界夹到范围内，int 取整。 */
export function mergeParamValues(
  defs: readonly ParamDefinition[],
  values: Record<string, number>,
): Record<string, number> {
  const merged: Record<string, number> = {};
  for (const def of defs) {
    const raw = values[def.name];
    const base =
      typeof raw === "number" && Number.isFinite(raw) ? raw : def.default;
    const clamped = Math.min(def.max, Math.max(def.min, base));
    merged[def.name] = def.kind === "int" ? Math.round(clamped) : clamped;
  }
  return merged;
}

export function clampPercentValue(value: number, fallback: number): number {
  if (!Number.isFinite(value)) {
    return fallback;
  }
  return Math.min(MAX_COST_PERCENT, Math.max(0, value));
}

/** 按当前策略目录行恢复一个持久化策略项；运行时字段一律重置。 */
export function createRestoredStrategy(
  row: StrategyRow,
  item: StoredStrategyState,
  defaultBars: number,
): ActiveStrategy {
  return {
    row,
    color: item.color,
    params: mergeParamValues(row.params, item.params),
    bars: BARS_OPTIONS.includes(item.bars) ? item.bars : defaultBars,
    segment: item.segment,
    feePercent: clampPercentValue(item.feePercent, DEFAULT_FEE_PERCENT),
    slippagePercent: clampPercentValue(
      item.slippagePercent,
      DEFAULT_SLIPPAGE_PERCENT,
    ),
    rangeMode: normalizeRangeMode(item.rangeMode),
    rangeStart: item.rangeStart,
    rangeEnd: item.rangeEnd,
    account: clampAccountSettings(item.account),
    visible: item.visible,
    running: false,
    error: null,
    run: null,
    seq: 0,
  };
}
