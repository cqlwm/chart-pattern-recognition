/** 发帖队列面板的纯逻辑：过滤、排序、状态文案与摘要。 */

import { formatUtcStamp } from "./shareCard.ts";
import type { SocialPostResult, SocialPostStatus } from "./socialApi.ts";

export type SocialPostFilter = "all" | SocialPostStatus;

export function filterSocialPosts(
  posts: readonly SocialPostResult[],
  filter: SocialPostFilter,
): SocialPostResult[] {
  if (filter === "all") {
    return [...posts];
  }
  return posts.filter((post) => post.status === filter);
}

export function sortSocialPosts(
  posts: readonly SocialPostResult[],
): SocialPostResult[] {
  return [...posts].sort((left, right) => {
    if (left.created_at !== right.created_at) {
      return right.created_at - left.created_at;
    }
    return left.id.localeCompare(right.id);
  });
}

export function statusLabel(status: SocialPostStatus): string {
  if (status === "pending") {
    return "待发送";
  }
  if (status === "sent") {
    return "已发送";
  }
  return "失败";
}

export function statusClass(status: SocialPostStatus): string {
  return `social-status-${status}`;
}

export function formatSocialTime(timestamp: number): string {
  return formatUtcStamp(timestamp);
}

export function contentPreview(content: string, maxLength = 120): string {
  const normalized = content.replace(/\s+/g, " ").trim();
  const chars = Array.from(normalized);
  if (chars.length <= maxLength) {
    return normalized;
  }
  return `${chars.slice(0, maxLength).join("")}…`;
}

export interface SocialPostCounts {
  readonly all: number;
  readonly pending: number;
  readonly sent: number;
  readonly failed: number;
}

export function countByStatus(
  posts: readonly SocialPostResult[],
): SocialPostCounts {
  let pending = 0;
  let sent = 0;
  let failed = 0;
  for (const post of posts) {
    if (post.status === "pending") {
      pending += 1;
    } else if (post.status === "sent") {
      sent += 1;
    } else {
      failed += 1;
    }
  }
  return { all: posts.length, pending, sent, failed };
}
