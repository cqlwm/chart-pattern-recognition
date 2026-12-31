/** 逐根回放时的图表数据裁剪：只保留「第 lastIndex 根及以前」已发生的事实。 */

import type { ChartResponse } from "./types";

/**
 * 把整窗行情裁到回放游标。
 *
 * 回放期间不能画「按最新一根算出来的」结构：折点、形态、SMC 与趋势速度都带未来信息，
 * 因此在回放窗口里一律清空，只留 K 线本身；需要展示的结构由该帧的 as-of 快照提供。
 */
export function sliceChartForReplay(
  data: ChartResponse,
  lastIndex: number,
): ChartResponse {
  const limit = Math.min(Math.max(lastIndex, 0), data.bars.length - 1);
  return {
    ...data,
    bars: data.bars.slice(0, limit + 1),
    pivots: [],
    patterns: [],
    smc: {
      version: data.smc.version,
      as_of_time: data.bars[limit]?.time ?? data.smc.as_of_time,
      structure: [],
      dealing_range: null,
      liquidity: [],
    },
    trend_speed: null,
  };
}

/** 回放游标对应的 K 线下标：按时间戳找「不晚于 t 的最后一根」。 */
export function barIndexAtTime(
  bars: readonly { time: number }[],
  time: number,
): number {
  let low = 0;
  let high = bars.length - 1;
  let found = 0;
  while (low <= high) {
    const mid = Math.floor((low + high) / 2);
    const bar = bars[mid];
    if (bar === undefined) {
      break;
    }
    if (bar.time <= time) {
      found = mid;
      low = mid + 1;
    } else {
      high = mid - 1;
    }
  }
  return found;
}
