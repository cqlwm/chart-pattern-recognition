/**
 * 做多 / 做空仓位工具的纯计算：盈亏点数、百分比、盈亏比与标签文案。
 * 只依赖锚点价格，不接触 DOM 与画布，便于 Node 测试脚本直接断言。
 */

import type { DrawingPoint } from "./drawings.ts";
import { formatSignedPercent } from "./measure.ts";
import { formatPrice } from "./priceFormat.ts";

export interface PositionStats {
  /** 入场价。 */
  entry: number;
  /** 止盈价。 */
  target: number;
  /** 止损价。 */
  stop: number;
  /** 止盈方向的绝对值点数。 */
  reward: number;
  /** 止损方向的绝对值点数。 */
  risk: number;
  /** 盈亏比 = reward / risk；risk 为 0 时为 null，避免除以零。 */
  ratio: number | null;
  /** 止盈相对入场价的百分比（带符号，向上为正）。 */
  targetPercent: number | null;
  /** 止损相对入场价的百分比（带符号，向上为正）。 */
  stopPercent: number | null;
}

/** 相对入场价的百分比；入场价为 0 时返回 null。 */
function percentFrom(entry: number, level: number): number | null {
  return entry === 0 ? null : ((level - entry) / entry) * 100;
}

/** 三个锚点必须齐全，缺一个就返回 null，避免半成品草稿算出误导性数字。 */
export function positionStats(
  points: readonly DrawingPoint[],
): PositionStats | null {
  if (points.length < 3) {
    return null;
  }
  const entryPoint = points[0];
  const targetPoint = points[1];
  const stopPoint = points[2];
  if (
    entryPoint === undefined ||
    targetPoint === undefined ||
    stopPoint === undefined
  ) {
    return null;
  }
  const entry = entryPoint.price;
  const target = targetPoint.price;
  const stop = stopPoint.price;
  const reward = Math.abs(target - entry);
  const risk = Math.abs(entry - stop);
  return {
    entry,
    target,
    stop,
    reward,
    risk,
    ratio: risk === 0 ? null : reward / risk,
    targetPercent: percentFrom(entry, target),
    stopPercent: percentFrom(entry, stop),
  };
}

/** 带符号百分比文案；入场价为 0 时退化为纯价格，不显示百分比。 */
function percentLabel(percent: number | null): string | null {
  return percent === null ? null : formatSignedPercent(percent);
}

export interface PositionLabels {
  /** 入场标签，例如 `入场 43210.5`。 */
  entry: string;
  /** 止盈标签，例如 `止盈 44100.0 (+2.06%)`。 */
  target: string;
  /** 止损标签，例如 `止损 42700.0 (-1.18%)`。 */
  stop: string;
  /** 盈亏比标签；风险为 0 时为 `盈亏比 —`。 */
  ratio: string;
}

/** 标签块的屏幕占位：宽度与纵向范围（像素）。 */
export interface PositionLabelBand {
  width: number;
  top: number;
  bottom: number;
}

/**
 * 判断全部标签能否同时塞进盒体：右对齐后不越过左边界，且纵向互不重叠
 * （贴边允许）。放不下时渲染层只在选中态显示标签。
 */
export function positionLabelsFit(
  bands: readonly PositionLabelBand[],
  boxWidth: number,
  margin: number,
): boolean {
  for (const band of bands) {
    if (band.width + margin > boxWidth) {
      return false;
    }
  }
  const sorted = [...bands].sort((a, b) => a.top - b.top);
  let previousBottom = Number.NEGATIVE_INFINITY;
  for (const band of sorted) {
    if (band.top < previousBottom) {
      return false;
    }
    previousBottom = Math.max(previousBottom, band.bottom);
  }
  return true;
}

export function positionLabels(
  points: readonly DrawingPoint[],
  precision: number,
): PositionLabels | null {
  const stats = positionStats(points);
  if (stats === null) {
    return null;
  }
  const price = (value: number): string => formatPrice(value, precision);
  const targetPercent = percentLabel(stats.targetPercent);
  const stopPercent = percentLabel(stats.stopPercent);
  return {
    entry: `入场 ${price(stats.entry)}`,
    target:
      targetPercent === null
        ? `止盈 ${price(stats.target)}`
        : `止盈 ${price(stats.target)} (${targetPercent})`,
    stop:
      stopPercent === null
        ? `止损 ${price(stats.stop)}`
        : `止损 ${price(stats.stop)} (${stopPercent})`,
    ratio:
      stats.ratio === null ? "盈亏比 —" : `盈亏比 ${stats.ratio.toFixed(2)}`,
  };
}
