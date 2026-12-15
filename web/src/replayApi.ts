import { postJson, readError } from "./api";
import type {
  ReplayFrameResponse,
  ReplaySessionRequest,
  ReplaySessionResponse,
  ReplayStepRequest,
} from "./types";

/** 创建逐根回放会话；行情窗口与图表同一份缓存。 */
export function createReplaySession(
  body: ReplaySessionRequest,
): Promise<ReplaySessionResponse> {
  return postJson<ReplaySessionResponse>("/api/replay/session", body);
}

/** 推进一帧：给 index 则前进到该根，否则前进一根并应用手动动作。 */
export function stepReplay(
  body: ReplayStepRequest,
): Promise<ReplayFrameResponse> {
  return postJson<ReplayFrameResponse>("/api/replay/step", body);
}

/** 结束回放会话。 */
export async function deleteReplaySession(sessionId: string): Promise<void> {
  const response = await fetch(
    `/api/replay/session/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
  );
  if (!response.ok && response.status !== 404) {
    throw new Error(await readError(response));
  }
}
