/** 图表状态文案：每个面板按自己的数据计算根数、折点、形态与缓存提示。 */

import type { ChartResponse, TrendBarsResponse } from "./types.ts";

/** ok：普通信息；busy：加载中；error：失败或缓存数据。 */
export type ChartStatusTone = "ok" | "busy" | "error";

export interface ChartStatusSnapshot {
  text: string;
  tone: ChartStatusTone;
}

const STALE_TEXT = "缓存数据";

export function timeChartStatus(data: ChartResponse): ChartStatusSnapshot {
  if (data.stale) {
    return { text: STALE_TEXT, tone: "error" };
  }
  return {
    text: `${data.bars.length} 根 · ${data.pivots.length} 折点 · ${data.patterns.length} 形态`,
    tone: "ok",
  };
}

export function trendChartStatus(
  data: TrendBarsResponse,
): ChartStatusSnapshot {
  if (data.stale) {
    return { text: STALE_TEXT, tone: "error" };
  }
  if (data.bars.length === 0) {
    return { text: `预热中 · 前 ${data.warmup_bars} 根`, tone: "ok" };
  }
  const completed = data.bars.filter((bar) => bar.is_complete).length;
  return { text: `${data.bars.length} 段 · ${completed} 完成`, tone: "ok" };
}