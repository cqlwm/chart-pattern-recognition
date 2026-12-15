/** 发帖队列载荷：把分享卡片内容转换为后端 DTO。 */

import {
  buildSocialPostPayload,
  type SocialPostBuildInput,
} from "./socialPost.ts";

function assert(condition: boolean, message: string): asserts condition {
  if (!condition) {
    throw new Error(message);
  }
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

const BASE_INPUT: SocialPostBuildInput = {
  symbol: "SOLUSDT",
  market: "usdm",
  interval: "5m",
  title: "$SOL · 5m 结构速览",
  content: "结构：最近确认高点 56.40 / 低点 54.60。",
  template: "structure",
  imageDataUrl: "data:image/png;base64,AAAA",
};

// 1. 正常载荷：补齐 base_asset，去掉 data URL 前缀
{
  const payload = buildSocialPostPayload(BASE_INPUT);
  assertEqual(payload.symbol, "SOLUSDT", "symbol");
  assertEqual(payload.market, "usdm", "market");
  assertEqual(payload.interval, "5m", "interval");
  assertEqual(payload.base_asset, "SOL", "base_asset");
  assertEqual(payload.template, "structure", "template");
  assertEqual(payload.image_base64, "AAAA", "图片 base64 前缀应被去掉");
}

// 2. 纯文字帖：图片为 null
{
  const payload = buildSocialPostPayload({ ...BASE_INPUT, imageDataUrl: null });
  assertEqual(payload.image_base64, null, "无图片时应为 null");
}

// 3. 币本位合约拒绝
{
  let rejected = false;
  try {
    buildSocialPostPayload({ ...BASE_INPUT, market: "coinm" });
  } catch (error) {
    rejected = error instanceof Error && error.message.includes("币本位");
  }
  assert(rejected, "币本位合约应被拒绝");
}

// 4. 空文案拒绝
{
  let rejected = false;
  try {
    buildSocialPostPayload({ ...BASE_INPUT, content: "   " });
  } catch (error) {
    rejected = error instanceof Error && error.message.includes("文案");
  }
  assert(rejected, "空文案应被拒绝");
}

// 5. 非 PNG data URL 拒绝
{
  let rejected = false;
  try {
    buildSocialPostPayload({
      ...BASE_INPUT,
      imageDataUrl: "data:image/jpeg;base64,AAAA",
    });
  } catch (error) {
    rejected = error instanceof Error && error.message.includes("PNG");
  }
  assert(rejected, "非 PNG 图片应被拒绝");
}

// 6. 超长文案拒绝
{
  let rejected = false;
  try {
    buildSocialPostPayload({ ...BASE_INPUT, content: "x".repeat(5001) });
  } catch (error) {
    rejected = error instanceof Error && error.message.includes("5000");
  }
  assert(rejected, "超长文案应被拒绝");
}

console.log("socialPost.test.ts 通过");
