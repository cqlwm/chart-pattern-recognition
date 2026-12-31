import { postJson, requestJson } from "./api";
import type {
  BacktestRequest,
  BacktestResponse,
  StrategyListResponse,
} from "./types";

/** 读取策略注册表。 */
export function fetchStrategies(): Promise<StrategyListResponse> {
  return requestJson<StrategyListResponse>("/api/strategies");
}

/** 跑一次回测；只有 holdout 会写台账。 */
export function runBacktest(body: BacktestRequest): Promise<BacktestResponse> {
  return postJson<BacktestResponse>("/api/backtest", body);
}
