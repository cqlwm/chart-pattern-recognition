/**
 * 图例实时读数：把可见叠加线在给定时点的值按指标实例聚合。
 *
 * 纯函数，不 import chart / DOM。连续指标（AlphaTrend、EMA、通道线）取该时点
 * 之前最近的一个点；Zigzag 等稀疏线因此显示"最近折点"。调用方负责把原始数值
 * 格式化为价格或成交量，并按实例 id 更新图例行。
 */

export type ReadoutFormat = "price" | "volume";

export interface ReadoutPoint {
  time: number;
  value: number;
  /** 折点标签（HH/HL 等）；只用于展示。 */
  label?: string;
  /** 预格式化文本（缠论方向/中枢区间等）；存在时忽略 value 的数字格式化。 */
  text?: string;
}

export interface ReadoutLine {
  owner?: string;
  readout: boolean;
  visible?: boolean;
  /** 同一实例多条线时的短标签，如 下沿 / 上沿 / Vol。 */
  readoutLabel?: string;
  format?: ReadoutFormat;
  /** 必须按 time 升序。 */
  points: readonly ReadoutPoint[];
}

export interface RawReadoutEntry {
  label: string;
  value: number;
  format: ReadoutFormat;
  tag?: string;
  /** 预格式化文本；存在时调用方直接展示，不再按价格/成交量格式化。 */
  text?: string;
}

/** 已格式化的图例读数；ChartView 产出，main.ts 直接渲染。 */
export interface IndicatorReadoutValue {
  label: string;
  text: string;
}

/** 按 owner 聚合；owner 首次出现的顺序即实例顺序，组内保持输入线序。 */
export function buildIndicatorReadouts(
  lines: readonly ReadoutLine[],
  time: number,
): Map<string, RawReadoutEntry[]> {
  const result = new Map<string, RawReadoutEntry[]>();
  for (const line of lines) {
    if (
      !line.readout ||
      line.visible === false ||
      line.owner === undefined ||
      line.points.length === 0
    ) {
      continue;
    }
    const point = latestPointAtOrBefore(line.points, time);
    if (point === null) {
      continue;
    }
    const entry: RawReadoutEntry = {
      label: line.readoutLabel ?? "",
      value: point.value,
      format: line.format ?? "price",
    };
    if (point.text !== undefined) {
      entry.text = point.text;
    } else if (point.label !== undefined && point.label !== "NA") {
      entry.tag = point.label;
    }
    const entries = result.get(line.owner);
    if (entries === undefined) {
      result.set(line.owner, [entry]);
    } else {
      entries.push(entry);
    }
  }
  return result;
}

function latestPointAtOrBefore(
  points: readonly ReadoutPoint[],
  time: number,
): ReadoutPoint | null {
  let low = 0;
  let high = points.length - 1;
  let found = -1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    const point = points[middle];
    if (point === undefined) {
      break;
    }
    if (point.time <= time) {
      found = middle;
      low = middle + 1;
    } else {
      high = middle - 1;
    }
  }
  return found < 0 ? null : (points[found] ?? null);
}
