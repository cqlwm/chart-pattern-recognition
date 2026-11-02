import type { AnalysisResponse, ChartResponse } from "./types";

export interface ChartQuery {
  symbol: string;
  interval: string;
  limit: number;
}

/** 请求后端图表数据，失败时抛出可直接展示的中文错误。 */
export async function fetchChart(query: ChartQuery): Promise<ChartResponse> {
  const response = await fetch(`/api/chart?${queryString(query)}`);
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as ChartResponse;
}

/** 请求 as-of 快照与 P1 指导；与图表请求相互独立。 */
export async function fetchAnalysis(
  query: ChartQuery,
): Promise<AnalysisResponse> {
  const response = await fetch(`/api/analysis?${queryString(query)}`);
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as AnalysisResponse;
}

function queryString(query: ChartQuery): string {
  return new URLSearchParams({
    symbol: query.symbol,
    interval: query.interval,
    limit: String(query.limit),
  }).toString();
}

export async function readError(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (
      typeof body === "object" &&
      body !== null &&
      "detail" in body &&
      typeof body.detail === "string"
    ) {
      return body.detail;
    }
  } catch {
    // 响应不是 JSON，走通用错误
  }
  return `请求失败（HTTP ${response.status}）`;
}
