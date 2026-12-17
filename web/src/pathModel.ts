/** 路径页签的纯计算：散点样本、分位数、滚动中位数与形态计数。 */

import type {
  BacktestPathShape,
  BacktestPathUnit,
  BacktestTrade,
} from "./types.ts";

export interface PathPoint {
  /** 该笔在回测交易清单中的原始序号，从 1 开始。 */
  index: number;
  trade: BacktestTrade;
  /** 最大逆势热度，取 |mae|。 */
  heat: number;
  mfe: number;
  capture: number | null;
  giveback: number;
  /** 最终结果：R 口径用 r_net，百分比口径用 net。 */
  result: number;
  shape: BacktestPathShape;
  barsToMfe: number | null;
  barsToMae: number | null;
}

export interface PathSeries {
  unit: BacktestPathUnit;
  points: PathPoint[];
  /** 部分成交有止损、部分没有；此时统一退回百分比口径。 */
  mixed: boolean;
}

function hasR(trade: BacktestTrade): boolean {
  return trade.mfe_r !== null && trade.mae_r !== null && trade.r_net !== null;
}

export interface RollingPoint {
  index: number;
  median: number;
  low: number;
  high: number;
}

export type PathField = "capture" | "heat" | "mfe";

export const PATH_SHAPE_LABELS: Record<BacktestPathShape, string> = {
  adverse_first: "先逆后顺",
  favorable_first: "先顺后逆",
  same_bar: "同根双极值",
  adverse_only: "全程逆势",
  favorable_only: "全程顺势",
  flat: "无明显偏移",
};

const SHAPE_ORDER: BacktestPathShape[] = [
  "adverse_first",
  "favorable_first",
  "same_bar",
  "adverse_only",
  "favorable_only",
  "flat",
];

/** 路径统计只需要入场与出场；有止损用 R，无止损退回入场价百分比。 */
export function buildPathPoints(trades: BacktestTrade[]): PathSeries {
  const withR = trades.filter(hasR).length;
  const unit: BacktestPathUnit =
    trades.length > 0 && withR === trades.length ? "r" : "pct";
  const points: PathPoint[] = [];

  for (let index = 0; index < trades.length; index += 1) {
    const trade = trades[index];
    if (trade === undefined) {
      continue;
    }
    if (unit === "r") {
      if (trade.mfe_r === null || trade.mae_r === null || trade.r_net === null) {
        continue;
      }
      points.push({
        index: index + 1,
        trade,
        heat: Math.abs(trade.mae_r),
        mfe: Math.max(0, trade.mfe_r),
        capture: trade.capture,
        giveback: trade.giveback_r ?? trade.mfe_r - trade.r_net,
        result: trade.r_net,
        shape: trade.path_shape,
        barsToMfe: trade.bars_to_mfe,
        barsToMae: trade.bars_to_mae,
      });
      continue;
    }

    const mfe = Math.max(0, trade.mfe_pct);
    points.push({
      index: index + 1,
      trade,
      heat: Math.abs(trade.mae_pct),
      mfe,
      capture: mfe > 0 ? trade.net / mfe : null,
      giveback: mfe - trade.net,
      result: trade.net,
      shape: trade.path_shape,
      barsToMfe: trade.bars_to_mfe,
      barsToMae: trade.bars_to_mae,
    });
  }

  return { unit, points, mixed: withR > 0 && withR < trades.length };
}

/** 线性插值分位数，与 numpy.percentile 默认口径一致。 */
export function quantile(values: number[], q: number): number | null {
  if (values.length === 0) {
    return null;
  }
  if (q < 0 || q > 1) {
    throw new Error(`q 必须在 [0, 1] 内，实际 ${q}`);
  }
  const sorted = [...values].sort((left, right) => left - right);
  const position = (sorted.length - 1) * q;
  const base = Math.floor(position);
  const rest = position - base;
  const lower = sorted[base];
  const upper = sorted[base + 1];
  if (lower === undefined) {
    return null;
  }
  if (upper === undefined) {
    return lower;
  }
  return lower + rest * (upper - lower);
}

/**
 * 按交易序列滚动中位数与 IQR；横轴是原始交易序号，不是日历时间。
 * `capture` 为 null 的样本跳过，不参与窗口。
 */
export function rollingMedian(
  points: PathPoint[],
  field: PathField,
  window: number,
): RollingPoint[] {
  if (window < 2) {
    throw new Error(`window 必须 >= 2，实际 ${window}`);
  }
  const samples: Array<{ index: number; value: number }> = [];
  for (const point of points) {
    const value = point[field];
    if (value === null) {
      continue;
    }
    samples.push({ index: point.index, value });
  }

  const result: RollingPoint[] = [];
  for (let index = 0; index < samples.length; index += 1) {
    const sample = samples[index];
    if (sample === undefined) {
      continue;
    }
    const start = Math.max(0, index - window + 1);
    const values = samples.slice(start, index + 1).map((item) => item.value);
    const median = quantile(values, 0.5);
    const low = quantile(values, 0.25);
    const high = quantile(values, 0.75);
    if (median === null || low === null || high === null) {
      continue;
    }
    result.push({ index: sample.index, median, low, high });
  }
  return result;
}

export interface ShapeCount {
  shape: BacktestPathShape;
  label: string;
  count: number;
}

export function pathShapeCounts(points: PathPoint[]): ShapeCount[] {
  const counts = new Map<BacktestPathShape, number>();
  for (const point of points) {
    counts.set(point.shape, (counts.get(point.shape) ?? 0) + 1);
  }
  return SHAPE_ORDER.map((shape) => ({
    shape,
    label: PATH_SHAPE_LABELS[shape],
    count: counts.get(shape) ?? 0,
  }));
}

export interface PathBounds {
  maxHeat: number;
  maxMfe: number;
}

/** 散点坐标上限取 95 分位，避免单笔极端值压扁其余样本。 */
export function pathBounds(points: PathPoint[], q = 0.95): PathBounds {
  const heat = quantile(
    points.map((point) => point.heat),
    q,
  );
  const mfe = quantile(
    points.map((point) => point.mfe),
    q,
  );
  return {
    maxHeat: Math.max(1, heat ?? 0),
    maxMfe: Math.max(1, mfe ?? 0),
  };
}
