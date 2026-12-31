/**
 * 每个图表面板自己的 study 工作区：窗口身份、数据集缓存与请求序号。
 *
 * 纯数据与纯函数，不依赖 DOM / ChartView，便于多面板各自持有并独立重算。
 */

import type { ChartQuery } from "./api.ts";
import type { ChartResponse, StudyDataset } from "./types.ts";

export interface StudyWorkspace {
  scopeKey: string | null;
  frameKey: string | null;
  datasets: Map<string, StudyDataset>;
  loading: boolean;
  error: string | null;
  seq: number;
}

export function createStudyWorkspace(): StudyWorkspace {
  return {
    scopeKey: null,
    frameKey: null,
    datasets: new Map(),
    loading: false,
    error: null,
    seq: 0,
  };
}

export function chartScopeKey(query: ChartQuery): string {
  return [
    query.market,
    query.symbol,
    query.interval,
    query.limit,
    query.start ?? "",
    query.end ?? "",
  ].join("|");
}

export function chartFrameKey(data: ChartResponse): string {
  const first = data.bars[0];
  const last = data.bars[data.bars.length - 1];
  return [
    data.market,
    data.symbol,
    data.interval,
    data.bars.length,
    first?.time ?? "",
    last?.time ?? "",
    last?.open ?? "",
    last?.high ?? "",
    last?.low ?? "",
    last?.close ?? "",
  ].join("|");
}
