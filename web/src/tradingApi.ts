/** 交易 API：模拟账户、策略运行、持仓/订单与命令。 */

import { readError } from "./api.ts";
import type { Market } from "./types.ts";

export type TradingAccountKind = "paper" | "testnet" | "live";
export type TradingAccountStatus = "active" | "archived";
export type TradingRunStatus = "running" | "paused" | "stopped" | "error";
export type TradingDesiredState = "running" | "paused";
export type TradingPositionSide = "long" | "short";
export type TradingPositionStatus = "open" | "closed";
export type TradingExitReason =
  | "signal"
  | "stop"
  | "target"
  | "timeout"
  | "reverse"
  | "command"
  | "reconcile";
export type TradingOrderSide = "buy" | "sell";
export type TradingOrderStatus = "filled" | "rejected" | "canceled";
export type TradingCommandAction = "pause" | "resume" | "close_all" | "kill_switch";
export type TradingCommandStatus = "pending" | "running" | "succeeded" | "failed";

export interface TradingAccount {
  id: string;
  kind: TradingAccountKind;
  venue: string;
  market: Market;
  label: string;
  status: TradingAccountStatus;
  initial_balance: number;
  balance: number;
  available: number;
  margin_used: number;
  equity: number;
  created_at: string;
  updated_at: string;
}

export interface TradingRun {
  id: string;
  account_id: string;
  strategy_id: string;
  strategy_version: string;
  market: Market;
  symbol: string;
  interval: string;
  params: Record<string, number>;
  per_order_notional: number;
  qty_step: number;
  min_notional: number;
  fee: number;
  slippage: number;
  max_bars: number;
  status: TradingRunStatus;
  desired_state: TradingDesiredState;
  last_bar_time: number | null;
  last_error: string | null;
  online: boolean;
  created_at: string;
  updated_at: string;
}

export interface TradingPosition {
  id: string;
  account_id: string;
  run_id: string;
  market: Market;
  symbol: string;
  position_side: TradingPositionSide;
  quantity: number;
  entry_price: number;
  entry_time: number;
  status: TradingPositionStatus;
  exit_price: number | null;
  exit_time: number | null;
  exit_reason: TradingExitReason | null;
  realized_pnl: number;
  fees: number;
  unrealized: number | null;
  created_at: string;
  updated_at: string;
}

export interface TradingOrder {
  id: string;
  account_id: string;
  run_id: string;
  market: Market;
  symbol: string;
  side: TradingOrderSide;
  position_side: TradingPositionSide;
  type: "market" | "limit";
  quantity: number;
  reference_price: number;
  status: TradingOrderStatus;
  reason: string;
  signal_bar_time: number;
  created_at: string;
}

export interface TradingCommand {
  id: string;
  account_id: string | null;
  run_id: string | null;
  action: TradingCommandAction;
  status: TradingCommandStatus;
  result: string | null;
  idempotency_key: string | null;
  requested_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface TradingOverview {
  accounts: TradingAccount[];
  runs: TradingRun[];
  positions: TradingPosition[];
  recent_orders: TradingOrder[];
  recent_commands: TradingCommand[];
  online_runs: number;
  server_time: string;
}

export interface TradingEquityPoint {
  ts: number;
  balance: number;
  margin_used: number;
  unrealized: number;
  equity: number;
}

export interface CreateTradingRunRequest {
  account_id: string;
  strategy_id: string;
  symbol: string;
  interval: string;
  market: "usdm";
  per_order_notional: number;
  params?: Record<string, number>;
}

async function requestJson<T>(input: string, init?: RequestInit): Promise<T> {
  const response = await fetch(input, init);
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as T;
}

function postJson<T>(input: string, body: unknown): Promise<T> {
  return requestJson<T>(input, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

export async function fetchTradingOverview(): Promise<TradingOverview> {
  return requestJson<TradingOverview>("/api/trading/overview");
}

export async function createTradingAccount(
  label: string,
  initialBalance: number,
): Promise<TradingAccount> {
  return postJson<TradingAccount>("/api/trading/accounts", {
    label,
    initial_balance: initialBalance,
  });
}

export async function createTradingRun(
  request: CreateTradingRunRequest,
): Promise<TradingRun> {
  return postJson<TradingRun>("/api/trading/runs", request);
}

export async function submitTradingCommand(
  runId: string,
  action: Exclude<TradingCommandAction, "kill_switch">,
  idempotencyKey?: string,
): Promise<TradingCommand> {
  return postJson<TradingCommand>(`/api/trading/runs/${runId}/commands`, {
    action,
    idempotency_key: idempotencyKey ?? globalThis.crypto.randomUUID(),
  });
}

export async function killSwitchTradingAccount(
  accountId: string,
): Promise<TradingCommand> {
  return postJson<TradingCommand>(
    `/api/trading/accounts/${accountId}/kill-switch`,
    { idempotency_key: globalThis.crypto.randomUUID() },
  );
}

export async function fetchTradingPositions(
  accountId: string,
  active = false,
  limit = 200,
  runId?: string,
): Promise<TradingPosition[]> {
  const params = new URLSearchParams({
    account_id: accountId,
    active: String(active),
    limit: String(limit),
  });
  if (runId !== undefined) {
    params.set("run_id", runId);
  }
  const body = await requestJson<{ positions: TradingPosition[] }>(
    `/api/trading/positions?${params.toString()}`,
  );
  return body.positions;
}

export async function fetchTradingOrders(
  accountId: string,
  limit = 100,
  runId?: string,
): Promise<TradingOrder[]> {
  const params = new URLSearchParams({
    account_id: accountId,
    limit: String(limit),
  });
  if (runId !== undefined) {
    params.set("run_id", runId);
  }
  const body = await requestJson<{ orders: TradingOrder[] }>(
    `/api/trading/orders?${params.toString()}`,
  );
  return body.orders;
}

export async function fetchTradingCommands(
  accountId?: string,
  runId?: string,
  limit = 100,
): Promise<TradingCommand[]> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (accountId !== undefined) {
    params.set("account_id", accountId);
  }
  if (runId !== undefined) {
    params.set("run_id", runId);
  }
  const body = await requestJson<{ commands: TradingCommand[] }>(
    `/api/trading/commands?${params.toString()}`,
  );
  return body.commands;
}

export async function fetchTradingEquity(
  accountId: string,
  runId?: string,
  limit = 500,
): Promise<TradingEquityPoint[]> {
  const params = new URLSearchParams({
    account_id: accountId,
    limit: String(limit),
  });
  if (runId !== undefined) {
    params.set("run_id", runId);
  }
  const body = await requestJson<{
    account_id: string;
    run_id: string | null;
    points: TradingEquityPoint[];
  }>(`/api/trading/equity?${params.toString()}`);
  return body.points;
}
