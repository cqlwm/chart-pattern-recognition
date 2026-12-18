/** 竞技场 API 客户端：只读观赛接口与配置接口。 */

import type {
  AgentConfigInput,
  AgentDetail,
  AgentLLMConfig,
  ArenaConfig,
  ArenaOverview,
  EngineConfig,
  Leaderboard,
  LeaderboardPeriod,
  LLMModel,
  LLMProvider,
  ModelInput,
  ProviderInput,
} from "./types.ts";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

interface RequestOptions {
  method?: "GET" | "PUT" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
}

function isDetailBody(value: unknown): value is { detail: string } {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const record = value as Record<string, unknown>;
  return typeof record["detail"] === "string";
}

async function requestJson<T>(
  input: string,
  options: RequestOptions = {},
): Promise<T> {
  let response: Response;
  const init: RequestInit = {};
  if (options.signal !== undefined) {
    init.signal = options.signal;
  }
  if (options.method !== undefined) {
    init.method = options.method;
  }
  if (options.body !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(options.body);
  }
  try {
    response = await fetch(input, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new ApiError(0, "无法连接后端服务，请确认 API 已启动");
  }
  if (!response.ok) {
    let message = `请求失败（HTTP ${response.status}）`;
    try {
      const body: unknown = await response.json();
      if (isDetailBody(body)) {
        message = body.detail;
      }
    } catch {
      // 响应体不是 JSON 时保留通用错误
    }
    throw new ApiError(response.status, message);
  }
  return (await response.json()) as T;
}

export function fetchOverview(signal?: AbortSignal): Promise<ArenaOverview> {
  return requestJson<ArenaOverview>("/api/arena/overview", { signal });
}

export function fetchLeaderboard(
  period: LeaderboardPeriod,
  signal?: AbortSignal,
): Promise<Leaderboard> {
  const params = new URLSearchParams({ period });
  return requestJson<Leaderboard>(
    `/api/arena/leaderboard?${params.toString()}`,
    { signal },
  );
}

export function fetchAgent(
  agentId: string,
  signal?: AbortSignal,
): Promise<AgentDetail> {
  return requestJson<AgentDetail>(
    `/api/arena/agents/${encodeURIComponent(agentId)}`,
    { signal },
  );
}

export function fetchArenaConfig(signal?: AbortSignal): Promise<ArenaConfig> {
  return requestJson<ArenaConfig>("/api/arena/config", { signal });
}

export function saveProvider(
  providerId: string,
  input: ProviderInput,
): Promise<LLMProvider> {
  return requestJson<LLMProvider>(
    `/api/arena/config/providers/${encodeURIComponent(providerId)}`,
    { method: "PUT", body: input },
  );
}

export function deleteProvider(
  providerId: string,
): Promise<{ deleted: boolean }> {
  return requestJson<{ deleted: boolean }>(
    `/api/arena/config/providers/${encodeURIComponent(providerId)}`,
    { method: "DELETE" },
  );
}

export function saveModel(
  providerId: string,
  modelId: string,
  input: ModelInput,
): Promise<LLMModel> {
  return requestJson<LLMModel>(
    `/api/arena/config/providers/${encodeURIComponent(
      providerId,
    )}/models/${encodeURIComponent(modelId)}`,
    { method: "PUT", body: input },
  );
}

export function deleteModel(
  providerId: string,
  modelId: string,
): Promise<{ deleted: boolean }> {
  return requestJson<{ deleted: boolean }>(
    `/api/arena/config/providers/${encodeURIComponent(
      providerId,
    )}/models/${encodeURIComponent(modelId)}`,
    { method: "DELETE" },
  );
}

export function saveAgentConfig(
  agentId: string,
  input: AgentConfigInput,
): Promise<AgentLLMConfig> {
  return requestJson<AgentLLMConfig>(
    `/api/arena/config/agents/${encodeURIComponent(agentId)}`,
    { method: "PUT", body: input },
  );
}

export function saveEngineConfig(input: EngineConfig): Promise<EngineConfig> {
  return requestJson<EngineConfig>("/api/arena/config/engine", {
    method: "PUT",
    body: input,
  });
}
