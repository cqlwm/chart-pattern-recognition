/**
 * 跨周期联动的纯计算：逻辑索引区间 → UTC 时间窗口，以及时间 → 最近 K 线索引。
 *
 * 时间轴联动不能直接复制 logical range：不同周期的根数不同，必须换算成
 * 共同的墙钟时间窗口。右侧留白区没有 K 线，用周期步长外推。
 */

export interface BarWindow {
  from: number;
  to: number;
}

export interface TimeWindow {
  fromTime: number;
  toTime: number;
}

/** 「加载更多」每次向前扩展的 K 线根数。 */
export const HISTORY_PAGE_BARS = 1000;

/** 以当前首根为锚点，向前推一页历史窗口的起点。 */
export function earlierHistoryStart(
  firstBarTime: number,
  seconds: number,
  bars = HISTORY_PAGE_BARS,
): number {
  return firstBarTime - bars * seconds;
}

/** 只有新响应的首根严格早于旧首根，才算真正扩展了历史。 */
export function historyExtends(
  previousFirst: number,
  nextFirst: number | null | undefined,
): boolean {
  return nextFirst !== null && nextFirst !== undefined && nextFirst < previousFirst;
}

/** 把 lightweight-charts 的可见逻辑区间换算成时间窗口；空数据或倒置区间返回 null。 */
export function resolveVisibleWindow(
  range: BarWindow,
  times: readonly number[],
  seconds: number,
): TimeWindow | null {
  if (times.length === 0 || range.from >= range.to) {
    return null;
  }
  const fromTime = timeAtLogical(range.from, times, seconds);
  const toTime = timeAtLogical(range.to, times, seconds);
  if (
    !Number.isFinite(fromTime) ||
    !Number.isFinite(toTime) ||
    toTime <= fromTime
  ) {
    return null;
  }
  return { fromTime, toTime };
}

/** 时间吸附到最近的 K 线开盘时间；空数组返回 null。 */
export function nearestBarIndex(
  time: number,
  times: readonly number[],
): number | null {
  if (times.length === 0) {
    return null;
  }
  let low = 0;
  let high = times.length - 1;
  while (low < high) {
    const mid = Math.floor((low + high) / 2);
    if (times[mid]! < time) {
      low = mid + 1;
    } else {
      high = mid;
    }
  }
  if (low > 0 && Math.abs(times[low - 1]! - time) <= Math.abs(times[low]! - time)) {
    return low - 1;
  }
  return low;
}

function timeAtLogical(
  index: number,
  times: readonly number[],
  seconds: number,
): number {
  const last = times.length - 1;
  if (index <= 0) {
    return times[0]! + index * seconds;
  }
  if (index >= last) {
    return times[last]! + (index - last) * seconds;
  }
  const base = Math.floor(index);
  const fraction = index - base;
  const start = times[base]!;
  const end = times[base + 1]!;
  return start + (end - start) * fraction;
}
