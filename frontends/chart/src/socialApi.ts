/** 发帖队列 API：前端确认后入队，等待 Agent 用浏览器 skill 发送。 */

import { postJson, requestJson } from "./api";
import type { SocialPostPayload } from "./socialPost";

export type SocialPostStatus = "pending" | "sent" | "failed";

export interface SocialPostResult {
  id: string;
  created_at: number;
  symbol: string;
  market: string;
  interval: string;
  base_asset: string;
  title: string;
  content: string;
  template: string;
  image_path: string | null;
  image_url: string | null;
  status: SocialPostStatus;
  post_url: string | null;
  error: string | null;
  updated_at: number | null;
}

export function submitSocialPost(
  payload: SocialPostPayload,
): Promise<SocialPostResult> {
  return postJson<SocialPostResult>("/api/social/outbox", payload);
}

export async function fetchSocialPosts(
  status?: SocialPostStatus,
  signal?: AbortSignal,
): Promise<SocialPostResult[]> {
  const suffix = status === undefined ? "" : `?status=${status}`;
  const payload = await requestJson<{ posts: SocialPostResult[] }>(
    `/api/social/outbox${suffix}`,
    { signal },
  );
  return payload.posts;
}
