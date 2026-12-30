import type {
  ChartResponse,
  DemoAlphaZigzagResponse,
  Market,
  MarketOverviewResponse,
  TrendBarsResponse,
} from "./types";

export interface ChartQuery {
  market: Market;
  symbol: string;
  interval: string;
  limit: number;
  /** 历史起点（epoch 秒）；给出时后端忽略 limit，自动覆盖 [start, 最新]。 */
  start?: number;
  /** 历史终点（epoch 秒）；与 start 一起给出时按闭区间读取，供跨周期浮窗使用。 */
  end?: number;
  /** 形态最低评分（0..1）；越大越严格。 */
  patternMinScore?: number;
}

export interface TrendBarsQuery {
  market: Market;
  symbol: string;
  interval: string;
  limit: number;
  atrPeriod: number;
  atrMultiple: number;
}

/** 请求后端图表数据，失败时抛出可直接展示的中文错误。 */
export function fetchChart(query: ChartQuery): Promise<ChartResponse> {
  return requestJson<ChartResponse>(`/api/chart?${queryString(query)}`);
}

/** 请求只读示例帧：离线导出的 ETHUSDT 5m K 线、折点与形态。 */
export function fetchDemoAlphaZigzag(
  signal?: AbortSignal,
): Promise<DemoAlphaZigzagResponse> {
  return requestJson<DemoAlphaZigzagResponse>("/api/demo/alpha-zigzag", {
    signal,
  });
}

export interface TickerQuote {
  symbol: string;
  /** 最新成交价。 */
  price: number;
  /** 24h 涨跌幅，小数；0.01 = 1%。 */
  change: number;
}

export interface TickerResponse {
  market: Market;
  at: number;
  tickers: TickerQuote[];
}

/** 按市场批量读取自选行情；一次请求覆盖同市场全部品种。 */
export async function fetchTickers(
  market: Market,
  symbols: readonly string[],
  signal?: AbortSignal,
): Promise<TickerQuote[]> {
  const params = new URLSearchParams({
    market,
    symbols: symbols.join(","),
  });
  const payload = await requestJson<TickerResponse>(
    `/api/ticker?${params.toString()}`,
    { signal },
  );
  return payload.tickers;
}

/** 请求趋势 K 线；横轴是段序号，时间只作为元数据。 */
export async function fetchTrendBars(
  query: TrendBarsQuery,
): Promise<TrendBarsResponse> {
  const params = new URLSearchParams({
    market: query.market,
    symbol: query.symbol,
    interval: query.interval,
    limit: String(query.limit),
    atr_period: String(query.atrPeriod),
    atr_multiple: String(query.atrMultiple),
  });
  return requestJson<TrendBarsResponse>(`/api/trend-bars?${params.toString()}`);
}

export interface OverviewQuery {
  market: Market;
  symbol: string;
}

/** 请求 symbol 级固定五周期行情概览；与图表当前周期无关。 */
export async function fetchOverview(
  query: OverviewQuery,
  signal?: AbortSignal,
): Promise<MarketOverviewResponse> {
  const params = new URLSearchParams({
    market: query.market,
    symbol: query.symbol,
  });
  return requestJson<MarketOverviewResponse>(
    `/api/overview?${params.toString()}`,
    { signal },
  );
}

function queryString(query: ChartQuery): string {
  const params = new URLSearchParams({
    market: query.market,
    symbol: query.symbol,
    interval: query.interval,
    limit: String(query.limit),
  });
  if (query.start !== undefined) {
    params.set("start", String(query.start));
  }
  if (query.end !== undefined) {
    params.set("end", String(query.end));
  }
  if (query.patternMinScore !== undefined) {
    params.set("pattern_min_score", String(query.patternMinScore));
  }
  return params.toString();
}

/** 发送请求并解析 JSON；失败时抛出后端 detail 或通用 HTTP 错误。 */
export async function requestJson<T>(
  input: string,
  init?: RequestInit,
): Promise<T> {
  const response = await fetch(input, init);
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as T;
}

/** 发送 JSON POST 请求并解析 JSON 响应。 */
export function postJson<T>(
  input: string,
  body: unknown,
  init?: RequestInit,
): Promise<T> {
  return requestJson<T>(input, {
    ...init,
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

/** 发送 JSON PUT 请求并解析 JSON 响应。 */
export function putJson<T>(
  input: string,
  body: unknown,
  init?: RequestInit,
): Promise<T> {
  return requestJson<T>(input, {
    ...init,
    method: "PUT",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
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
