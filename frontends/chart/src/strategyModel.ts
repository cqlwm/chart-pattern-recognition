/** 策略工作区模型：策略参数校正、公共回测设置与恢复对象构造。 */

import {
  DEFAULT_BACKTEST_BARS,
  clampBacktestSettings,
  type BacktestSettings,
} from "./backtestSettings.ts";
import type { StoredStrategyState } from "./prefs.ts";
import type { BacktestResponse, StrategyRow } from "./types.ts";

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
  /** 策略专属参数（来自策略目录 `row.params`）。 */
  params: Record<string, number>;
  /** 公共回测设置：区间 / 统计口径 / 成本 / 账户模拟（每个策略各自保存一份）。 */
  backtest: BacktestSettings;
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

/** 按当前策略目录行恢复一个持久化策略项；运行时字段一律重置。 */
export function createRestoredStrategy(
  row: StrategyRow,
  item: StoredStrategyState,
  defaultBars: number = DEFAULT_BACKTEST_BARS,
): ActiveStrategy {
  return {
    row,
    color: item.color,
    params: mergeParamValues(row.params, item.params),
    backtest: clampBacktestSettings(item.backtest, defaultBars),
    visible: item.visible,
    running: false,
    error: null,
    run: null,
    seq: 0,
  };
}
