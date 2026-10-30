/** 研究面只读 API：证据看板、台账与预算。 */

export type Tier =
  | "REGISTERED"
  | "A"
  | "B"
  | "C"
  | "REJECTED"
  | "INSUFFICIENT";

export interface HypothesisDoc {
  title: string;
  summary: string;
  entry: string[];
  exit: string[];
  invalidation: string[];
  params: Record<string, number | string>;
  source: string;
}

export interface EvidenceRow {
  hypothesis_id: string;
  version: string;
  family: string;
  tier: Tier;
  reason: string;
  spec_hash: string;
  data_start: string;
  data_end: string;
  n: number;
  mean: number;
  median: number;
  win_rate: number;
  ci_low: number;
  ci_high: number;
  baseline_n: number | null;
  baseline_mean: number | null;
  lift: number | null;
  p_value: number | null;
  p_adjusted: number | null;
  direction_hit: number | null;
  train_mean: number | null;
  holdout_mean: number | null;
  positive_symbols: number | null;
  total_symbols: number | null;
  timeframe_consistent: boolean | null;
  extras: Record<string, unknown>;
  doc: HypothesisDoc;
  family_attempts: number;
  holdout_consumed: boolean;
  live_eligible: boolean;
}

export interface HypothesesResponse {
  as_of: string;
  data_end: string;
  records: EvidenceRow[];
}

export interface FamilyBudget {
  family: string;
  attempts: number;
  budget: number;
}

export interface Overview {
  as_of: string;
  data_end: string;
  counts: Record<string, number>;
  attempts: number;
  budget: number;
  families: FamilyBudget[];
  live_eligible: number;
}

export interface TrialRow {
  trial_id: string;
  spec_hash: string;
  hypothesis_id: string;
  family: string;
  version: string;
  tier: Tier;
  n: number;
  mean: number;
  ci_low: number;
  ci_high: number;
  p_adjusted: number | null;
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

export async function fetchOverview(): Promise<Overview> {
  return (await getJson("/api/research/overview")) as Overview;
}

export async function fetchHypotheses(): Promise<HypothesesResponse> {
  return (await getJson("/api/research/hypotheses")) as HypothesesResponse;
}

export async function fetchTrials(): Promise<TrialsResponse> {
  return (await getJson("/api/research/trials")) as TrialsResponse;
}

async function getJson(path: string): Promise<unknown> {
  const response = await fetch(path);
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

async function readError(response: Response): Promise<string> {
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
  return `请求失败：HTTP ${response.status}`;
}

export type SampleOutcome = "target" | "stop" | "timeout" | "open" | "unresolved";

export interface SampleRow {
  sample_id: string;
  hypothesis_id: string;
  version: string;
  symbol: string;
  interval: string;
  direction: number;
  trigger_time: number;
  entry: number;
  stop: number | null;
  target: number | null;
  outcome: SampleOutcome;
  exit_time: number | null;
  exit_price: number | null;
  r_net: number | null;
  r_gross: number | null;
  mfe_atr: number | null;
  mae_atr: number | null;
  label_sign: number | null;
  label_atr: number | null;
  bars_held: number | null;
  regime: string;
  state: string | null;
  range_shape: string | null;
  range_location: string | null;
  distance_to_boundary_atr: number | null;
  pivot_kind: string | null;
  extras: Record<string, unknown>;
}

export interface SampleListResponse {
  hypothesis_id: string;
  total: number;
  views: Record<string, number>;
  samples: SampleRow[];
}

export interface SampleBar {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface SampleChartData {
  bars: SampleBar[];
  alpha: { time: number; value: number }[];
  pivots: { time: number; value: number; kind: "high" | "low"; confirmed: boolean }[];
  start_time: number;
  end_time: number;
  range_high: number | null;
  range_low: number | null;
}

export interface SampleDetail {
  sample: SampleRow;
  chart: SampleChartData;
}

export async function fetchSamples(hypothesisId: string): Promise<SampleListResponse> {
  return (await getJson(
    `/api/research/hypotheses/${encodeURIComponent(hypothesisId)}/samples`,
  )) as SampleListResponse;
}

export async function fetchSampleChart(
  sampleId: string,
  before = 150,
  after = 60,
): Promise<SampleDetail> {
  const params = new URLSearchParams({
    sample_id: sampleId,
    before: String(before),
    after: String(after),
  });
  return (await getJson(`/api/research/sample-chart?${params.toString()}`)) as SampleDetail;
}
