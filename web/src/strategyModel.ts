/** 策略工作区模型：参数校正、成本夹取与恢复对象构造。 */

import type { StoredStrategyState } from "./prefs.ts";
import {
  BARS_OPTIONS,
  DEFAULT_FEE_PERCENT,
  DEFAULT_SLIPPAGE_PERCENT,
  MAX_COST_PERCENT,
} from "./settingsDialog.ts";
import type {
  BacktestResponse,
  BacktestSegment,
  StrategyRow,
} from "./types.ts";

export const DEFAULT_STRATEGY_BARS = 5000;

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
  visible: boolean;
  running: boolean;
  error: string | null;
  run: BacktestResponse | null;
  seq: number;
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
    visible: item.visible,
    running: false,
    error: null,
    run: null,
    seq: 0,
  };
}
