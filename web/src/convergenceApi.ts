/**
 * 收敛监控 API：候选板、扫描状态、人工处置与 SSE 事件流。
 *
 * 服务端只存绝对时间与结构锚点；价格、评分与剩余根数都直接复用后端返回值，
 * 前端不重算几何。
 */

import { postJson, putJson, requestJson } from "./api";

export type ConvergenceLevel = "warning_4pt" | "confirmed_6pt";

export type ConvergenceState =
  | "forming"
  | "approaching"
  | "broken_out"
  | "invalidated"
  | "expired";

export type ConvergenceDisposition = "none" | "handled" | "ignored";

export type ConvergenceAction = "handled" | "ignored" | "none";

export type ConvergenceSort = "volume" | "time";

export interface ConvergenceAnchor {
  time: number;
  price: number;
  kind: "high" | "low";
}

export interface ConvergenceCandidate {
  id: number;
  market: "spot" | "usdm";
  symbol: string;
  interval: string;
  state: ConvergenceState;
  level: ConvergenceLevel;
  score: number;
  /** 24h 报价成交额；成交额排序模式下按它降序排列。 */
  volume: number;
  /** 关注：置顶显示，做出处置时自动解除。 */
  favorite: boolean;
  direction: "up" | "down" | null;
  disposition: ConvergenceDisposition;
  bars_to_apex: number;
  apex_time: number;
  expires_at: number;
  /** 末锚点确认 K 线开盘时间（UTC epoch 秒）；结构身份与时间排序键。 */
  known_at: number;
  /** 累计折点突破等级；0 表示尚未突破。 */
  breakout_stage: number;
  /** 最近一次突破的 bar 开盘时间（UTC epoch 秒）。 */
  breakout_at: number | null;
  upper_price: number | null;
  lower_price: number | null;
  width_start: number;
  width_end: number;
  anchors: ConvergenceAnchor[];
  created_at: number;
  updated_at: number;
}

export interface ConvergenceHeartbeat {
  at: number;
  universe: number;
  due: number;
  scanned: number;
  created: number;
  updated: number;
  broken_out: number;
  breakouts: number;
  expired: number;
  invalidated: number;
  failed: number;
  error: string | null;
  sample_error: string | null;
  /** 自适应限流当前速率（对/秒）。 */
  rate: number;
}

export interface ConvergenceStatus {
  at: number;
  active: number;
  broken_out: number;
  total: number;
  last_event_id: number;
  heartbeat: ConvergenceHeartbeat | null;
}

export interface ConvergenceEvent {
  id: number;
  candidate_id: number;
  event: string;
  at: number;
  stage: number | null;
  candidate: ConvergenceCandidate | null;
}

export interface ConvergenceSettings {
  universe_size: number;
  intervals: string[];
  supported_intervals: string[];
  updated_at: number | null;
}

export interface ConvergenceQuery {
  activeOnly: boolean;
  /** 不传由服务端按默认排序（成交额降序）；面板本地排序不传。 */
  sort?: ConvergenceSort;
  /** 服务端状态过滤（重复的 state 查询参数）。 */
  states?: readonly ConvergenceState[];
  limit?: number;
}

export async function fetchConvergenceCandidates(
  query: ConvergenceQuery,
  signal?: AbortSignal,
): Promise<ConvergenceCandidate[]> {
  const params = new URLSearchParams({
    active_only: String(query.activeOnly),
    limit: String(query.limit ?? 100),
  });
  if (query.sort !== undefined) {
    params.append("sort", query.sort);
  }
  for (const state of query.states ?? []) {
    params.append("state", state);
  }
  const payload = await requestJson<{ candidates: ConvergenceCandidate[] }>(
    `/api/convergence/candidates?${params.toString()}`,
    { signal },
  );
  return payload.candidates;
}

export function fetchConvergenceStatus(
  signal?: AbortSignal,
): Promise<ConvergenceStatus> {
  return requestJson<ConvergenceStatus>("/api/convergence/status", { signal });
}

export async function setConvergenceDisposition(
  candidateId: number,
  action: ConvergenceAction,
): Promise<ConvergenceCandidate> {
  const payload = await postJson<{ candidate: ConvergenceCandidate }>(
    `/api/convergence/candidates/${candidateId}/disposition`,
    { action },
  );
  return payload.candidate;
}

export async function setConvergenceFavorite(
  candidateId: number,
  favorite: boolean,
): Promise<ConvergenceCandidate> {
  const payload = await putJson<{ candidate: ConvergenceCandidate }>(
    `/api/convergence/candidates/${candidateId}/favorite`,
    { favorite },
  );
  return payload.candidate;
}

export function fetchConvergenceSettings(
  signal?: AbortSignal,
): Promise<ConvergenceSettings> {
  return requestJson<ConvergenceSettings>("/api/convergence/settings", {
    signal,
  });
}

export function saveConvergenceSettings(
  universeSize: number,
  intervals: string[],
): Promise<ConvergenceSettings> {
  return putJson<ConvergenceSettings>("/api/convergence/settings", {
    universe_size: universeSize,
    intervals,
  });
}

export async function cleanupConvergenceCandidates(): Promise<number> {
  const payload = await requestJson<{ archived: number }>(
    "/api/convergence/cleanup",
    { method: "POST" },
  );
  return payload.archived;
}

export interface ConvergenceStreamHandlers {
  onEvent: (event: ConvergenceEvent) => void;
  onOpen?: () => void;
  onError?: () => void;
}

const EVENT_NAMES = [
  "created",
  "upgraded",
  "approached",
  "broken_out",
  "invalidated",
  "expired",
  "handled",
  "ignored",
  "favorited",
  "unfavorited",
  "breakout",
] as const;

/**
 * 打开 SSE 事件流；浏览器断线会自动重连并带 `Last-Event-ID`，不会漏事件。
 * 返回的函数用于关闭连接。
 */
export function openConvergenceStream(
  cursor: number,
  handlers: ConvergenceStreamHandlers,
): () => void {
  const source = new EventSource(
    `/api/convergence/stream?since=${encodeURIComponent(String(cursor))}`,
  );
  const listener = (raw: Event): void => {
    const message = raw as MessageEvent<string>;
    try {
      handlers.onEvent(JSON.parse(message.data) as ConvergenceEvent);
    } catch {
      // 坏帧直接跳过，避免一帧解析失败拖垮整条流。
    }
  };
  for (const name of EVENT_NAMES) {
    source.addEventListener(name, listener);
  }
  source.addEventListener("message", listener);
  source.onopen = () => handlers.onOpen?.();
  source.onerror = () => handlers.onError?.();
  return () => {
    source.close();
  };
}
