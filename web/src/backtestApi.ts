import { readError } from "./api";
import type {
  BacktestRequest,
  BacktestResponse,
  StrategyListResponse,
} from "./types";

/** 读取策略注册表。 */
export async function fetchStrategies(): Promise<StrategyListResponse> {
  const response = await fetch("/api/strategies");
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as StrategyListResponse;
}

/** 跑一次回测；只有 holdout 会写台账。 */
export async function runBacktest(
  body: BacktestRequest,
): Promise<BacktestResponse> {
  const response = await fetch("/api/backtest", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as BacktestResponse;
}
