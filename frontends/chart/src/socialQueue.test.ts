/** 发帖队列面板的纯逻辑：过滤、排序、状态文案与摘要。 */

import {
  contentPreview,
  countByStatus,
  filterSocialPosts,
  formatSocialTime,
  sortSocialPosts,
  statusLabel,
} from "./socialQueue.ts";
import type { SocialPostResult, SocialPostStatus } from "./socialApi.ts";

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function post(
  id: string,
  status: SocialPostStatus,
  createdAt: number,
): SocialPostResult {
  return {
    id,
    created_at: createdAt,
    symbol: "SOLUSDT",
    market: "usdm",
    interval: "5m",
    base_asset: "SOL",
    title: "$SOL · 5m 结构速览",
    content: "结构：最近确认高点 56.40 / 低点 54.60。",
    template: "structure",
    image_path: "/tmp/card.png",
    image_url: `/api/social/outbox/${id}/image`,
    status,
    post_url: status === "sent" ? "https://example.com/post/1" : null,
    error: status === "failed" ? "登录态失效" : null,
    updated_at: null,
  };
}

const POSTS = [
  post("a", "pending", 1_700_000_000),
  post("b", "sent", 1_700_000_002),
  post("c", "failed", 1_700_000_001),
];

// 1. 过滤
assertEqual(filterSocialPosts(POSTS, "all").length, 3, "全部");
assertEqual(filterSocialPosts(POSTS, "pending")[0]?.id, "a", "待发送");
assertEqual(filterSocialPosts(POSTS, "sent")[0]?.id, "b", "已发送");
assertEqual(filterSocialPosts(POSTS, "failed")[0]?.id, "c", "失败");

// 2. 倒序排序
assertEqual(
  JSON.stringify(sortSocialPosts(POSTS).map((item) => item.id)),
  JSON.stringify(["b", "c", "a"]),
  "最新在前",
);

// 3. 状态文案与时间
assertEqual(statusLabel("pending"), "待发送", "pending 文案");
assertEqual(statusLabel("sent"), "已发送", "sent 文案");
assertEqual(statusLabel("failed"), "失败", "failed 文案");
assertEqual(
  formatSocialTime(Date.UTC(2026, 11, 15, 10, 0) / 1000),
  "2026-12-15 10:00 UTC",
  "UTC 时间",
);

// 4. 文案摘要：去空白、超长省略
assertEqual(contentPreview("  a   b  ", 20), "a b", "压缩空白");
assertEqual(contentPreview("一二三四五", 3), "一二三…", "超长省略");
assertEqual(contentPreview("", 10), "", "空文案");

// 5. 状态计数
{
  const counts = countByStatus(POSTS);
  assertEqual(counts.all, 3, "全部计数");
  assertEqual(counts.pending, 1, "待发送计数");
  assertEqual(counts.sent, 1, "已发送计数");
  assertEqual(counts.failed, 1, "失败计数");
}

console.log("socialQueue.test.ts 通过");
