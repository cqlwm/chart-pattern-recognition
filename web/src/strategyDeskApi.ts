import { readError } from "./api";
import type { BacktestResponse } from "./types";

export type DeskStatus = "draft" | "pending" | "failed" | "passed" | "retired";

export interface DeskParam {
  name: string;
  label: string;
  kind: "int" | "float" | "bool";
  default: number;
  min: number;
  max: number;
  step: number;
}

export interface DeskStrategy {
  id: string;
  hypothesis_id: string;
  name: string;
  description: string;
  version: string;
  family: string;
  lifecycle: string;
  intervals: string[];
  requires_htf: boolean;
  params: DeskParam[];
  status: DeskStatus;
  status_reason: string;
  tier: string | null;
  tier_reason: string | null;
  n: number | null;
  mean: number | null;
  win_rate: number | null;
  ci_low: number | null;
  ci_high: number | null;
  spec_hash: string | null;
  data_start: string | null;
  data_end: string | null;
  attempts: number;
  last_trial_at: string | null;
}

export interface DeskResponse {
  as_of: string;
  strategies: DeskStrategy[];
}

export interface Overview {
  as_of: string;
  data_end: string;
  counts: Record<string, number>;
  attempts: number;
  budget: number;
  live_eligible: number;
}

export interface TrialRow {
  trial_id: string;
  hypothesis_id: string;
  family: string;
  tier: string;
  n: number;
  mean: number;
  ci_low: number;
  ci_high: number;
  data_start: string;
  data_end: string;
  recorded_at: string;
  note: string | null;
}

export interface TrialsResponse {
  as_of: string;
  m_global: number;
  budget: number;
  records: TrialRow[];
}

export async function fetchDesk(): Promise<DeskResponse> {
  const response = await fetch("/api/research/strategies");
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as DeskResponse;
}

export async function fetchOverview(): Promise<Overview> {
  const response = await fetch("/api/research/overview");
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as Overview;
}

export async function fetchTrials(): Promise<TrialsResponse> {
  const response = await fetch("/api/research/trials");
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as TrialsResponse;
}

export interface DeskRunRequest {
  strategy_id: string;
  symbol: string;
  interval: string;
  bars: number;
  segment: "full" | "train" | "holdout";
  acknowledge_holdout?: boolean;
}

export async function runDeskBacktest(body: DeskRunRequest): Promise<BacktestResponse> {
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
