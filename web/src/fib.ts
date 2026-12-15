/** 斐波那契回撤的纯计算：级别价格、比例文案与标签降级。 */

import type { DrawingPoint } from "./drawings.ts";

/** 0% 在第二锚点、100% 在第一锚点，与 TradingView 的约定一致。 */
export const FIB_RATIOS = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1] as const;

/** 黄金区间：两条级别线之间做淡填充。 */
export const FIB_ZONE: readonly [number, number] = [0.5, 0.618];

/** 级别线配色：关键位琥珀、辅助位浅蓝、0/1 中性灰。 */
export const FIB_KEY_COLOR = "#f5a524";
export const FIB_MINOR_COLOR = "#7dd3fc";
export const FIB_EDGE_COLOR = "#8b97a6";

export interface FibLevel {
  ratio: number;
  price: number;
  /** 关键位在渲染时加粗高亮。 */
  key: boolean;
}

const KEY_RATIOS: readonly number[] = [0.382, 0.5, 0.618];

export function fibLevels(points: readonly DrawingPoint[]): FibLevel[] {
  const start = points[0];
  const end = points[1];
  if (start === undefined || end === undefined) {
    return [];
  }
  return FIB_RATIOS.map((ratio) => ({
    ratio,
    price: end.price + (start.price - end.price) * ratio,
    key: KEY_RATIOS.includes(ratio),
  }));
}

/** 比例文案：0 与 1 不带小数，其余去掉末尾 0（0.5 而不是 0.500）。 */
export function fibRatioLabel(ratio: number): string {
  if (ratio === 0 || ratio === 1) {
    return String(ratio);
  }
  return ratio.toFixed(3).replace(/0+$/, "");
}

/** 级别标签的屏幕占位：宽度与纵向范围（像素）。 */
export interface FibChipBand {
  ratio: number;
  key: boolean;
  width: number;
  top: number;
  bottom: number;
}

/** 标签能否同时塞进图内：不越过可用宽度，且纵向互不重叠（贴边允许）。 */
export function fibChipsFit(
  bands: readonly FibChipBand[],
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

/**
 * 标签降级：放不下时先只保留 0/1 与关键位，再不行只留 0/1，仍放不下则隐藏。
 * 选中态始终全量显示，便于拖动时读数。
 */
export function fibChipPlan<T extends FibChipBand>(
  bands: readonly T[],
  boxWidth: number,
  margin: number,
  selected: boolean,
): readonly T[] {
  if (selected) {
    return bands;
  }
  const candidates: readonly (readonly T[])[] = [
    bands,
    bands.filter(
      (band) => band.key || band.ratio === 0 || band.ratio === 1,
    ),
    bands.filter((band) => band.ratio === 0 || band.ratio === 1),
  ];
  for (const candidate of candidates) {
    if (candidate.length > 0 && fibChipsFit(candidate, boxWidth, margin)) {
      return candidate;
    }
  }
  return [];
}
