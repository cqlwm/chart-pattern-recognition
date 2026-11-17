/** 时间轴映射：任意 UTC 秒 → 主图像素横坐标。 */

export interface BarTime {
  time: number;
}

/**
 * 把任意 UTC 秒映射为像素横坐标。
 *
 * lightweight-charts 的 `timeToCoordinate` 只认已存在的 K 线时间，而
 * `logicalToCoordinate` 对非整数逻辑索引直接返回 0。跨周期后小周期锚点
 * （如 5m 的 10:35）通常不落在任何大周期 K 线上，必须自行换算：
 * 找到时间所属的 K 线（最后一个 `time <= 目标时间`），以它的坐标为基准，
 * 把不足一根的偏移按周期步长折算成像素。早于首根 / 晚于末根同样以
 * 首/末根为参考外推，画在留白区的锚点也能落回同一时间。
 */
export function mapTimeToX(
  time: number,
  bars: readonly BarTime[],
  stepSeconds: number,
  barSpacing: number,
  barToX: (barTime: number) => number | null,
): number | null {
  if (bars.length === 0 || stepSeconds <= 0) {
    return null;
  }
  if (!Number.isFinite(barSpacing) || barSpacing <= 0) {
    return null;
  }
  const index = lastBarAtOrBefore(bars, time);
  const bar = bars[Math.max(index, 0)];
  if (bar === undefined) {
    return null;
  }
  const base = barToX(bar.time);
  if (base === null) {
    return null;
  }
  return base + ((time - bar.time) / stepSeconds) * barSpacing;
}

/** 最后一个 `time <= 目标时间` 的下标；早于首根时返回 -1。 */
function lastBarAtOrBefore(
  bars: readonly BarTime[],
  time: number,
): number {
  let low = 0;
  let high = bars.length - 1;
  let found = -1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    const bar = bars[middle];
    if (bar === undefined) {
      break;
    }
    if (bar.time <= time) {
      found = middle;
      low = middle + 1;
    } else {
      high = middle - 1;
    }
  }
  return found;
}
