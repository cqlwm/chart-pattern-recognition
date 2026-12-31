/**
 * 多图工作区的纯布局模型：布局档位、单元格数量与默认周期阶梯。
 *
 * 这里不碰 DOM，也不依赖 lightweight-charts，方便 Node 直接测试。
 */

import { INTERVALS, type Interval } from "./timeframes.ts";

export type LayoutId = "1x1" | "2x1" | "1x2" | "2x2";

export interface LayoutSpec {
  columns: number;
  rows: number;
  cells: number;
}

export const LAYOUTS: Record<LayoutId, LayoutSpec> = {
  "1x1": { columns: 1, rows: 1, cells: 1 },
  "2x1": { columns: 2, rows: 1, cells: 2 },
  "1x2": { columns: 1, rows: 2, cells: 2 },
  "2x2": { columns: 2, rows: 2, cells: 4 },
};

const LAYOUT_IDS = Object.keys(LAYOUTS) as LayoutId[];

export function isLayoutId(value: unknown): value is LayoutId {
  return typeof value === "string" && LAYOUT_IDS.includes(value as LayoutId);
}

/** 未知布局（缓存损坏、旧版本）统一回退单图。 */
export function normalizeLayout(value: unknown): LayoutId {
  return isLayoutId(value) ? value : "1x1";
}

export function layoutCellCount(layout: LayoutId): number {
  return LAYOUTS[layout].cells;
}

/**
 * 新面板的默认周期阶梯。
 *
 * 以活动周期为锚点：两图取「高两级 + 当前」，四图取「高两级 + 当前 + 低两级 + 低三级」。
 * 例如 1h 的四宫格默认 4h / 1h / 15m / 5m，靠近 1m / 1M 边界时向另一侧补齐。
 */
export function defaultPaneIntervals(
  active: Interval,
  count: 1 | 2 | 4,
): Interval[] {
  const anchor = indexOf(active);
  const offsets = count === 4 ? [2, 0, -2, -3] : count === 2 ? [2, 0] : [0];
  const picked: Interval[] = [];

  const add = (interval: Interval | undefined): void => {
    if (interval !== undefined && !picked.includes(interval)) {
      picked.push(interval);
    }
  };

  for (const offset of offsets) {
    add(INTERVALS[clampIndex(anchor + offset)]);
  }

  // 锚点靠近边界时，预置偏移可能重复；向两侧按距离补齐，保证数量与唯一性。
  let distance = 1;
  while (picked.length < count && distance < INTERVALS.length) {
    add(INTERVALS[clampIndex(anchor + distance)]);
    add(INTERVALS[clampIndex(anchor - distance)]);
    distance += 1;
  }

  return picked.slice(0, count);
}

function indexOf(interval: Interval): number {
  const index = INTERVALS.indexOf(interval);
  return index < 0 ? INTERVALS.indexOf("1h") : index;
}

function clampIndex(index: number): number {
  return Math.min(INTERVALS.length - 1, Math.max(0, index));
}
