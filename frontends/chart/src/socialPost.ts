/** 发帖队列载荷：把分享卡片内容转换为后端 `/api/social/outbox` DTO。 */

import type { ContentDraftTemplate } from "./contentDraft.ts";
import { baseAssetOf } from "./shareCard.ts";
import type { Market } from "./types.ts";

export interface SocialPostBuildInput {
  readonly symbol: string;
  readonly market: Market;
  readonly interval: string;
  readonly title: string;
  readonly content: string;
  readonly template: ContentDraftTemplate;
  readonly imageDataUrl: string | null;
}

export interface SocialPostPayload {
  readonly symbol: string;
  readonly market: "spot" | "usdm";
  readonly interval: string;
  readonly base_asset: string;
  readonly title: string;
  readonly content: string;
  readonly template: ContentDraftTemplate;
  readonly image_base64: string | null;
}

const PNG_DATA_URL_PREFIX = "data:image/png;base64,";
const MAX_TITLE_LENGTH = 120;
const MAX_CONTENT_LENGTH = 5000;

export function buildSocialPostPayload(
  input: SocialPostBuildInput,
): SocialPostPayload {
  if (input.market === "coinm") {
    throw new Error("币本位合约暂不支持发帖");
  }
  const title = input.title.trim();
  if (title.length === 0) {
    throw new Error("发帖标题不能为空");
  }
  if (title.length > MAX_TITLE_LENGTH) {
    throw new Error(`发帖标题不能超过 ${MAX_TITLE_LENGTH} 字符`);
  }
  const content = input.content.trim();
  if (content.length === 0) {
    throw new Error("发帖文案不能为空");
  }
  if (content.length > MAX_CONTENT_LENGTH) {
    throw new Error(`发帖文案不能超过 ${MAX_CONTENT_LENGTH} 字符`);
  }
  const symbol = input.symbol.trim().toUpperCase().replace(/\.P$/, "");
  const baseAsset = baseAssetOf(symbol);
  if (baseAsset.length === 0) {
    throw new Error("无法从交易对推断基础资产");
  }
  const interval = input.interval.trim();
  if (interval.length === 0) {
    throw new Error("发帖周期不能为空");
  }

  let imageBase64: string | null = null;
  if (input.imageDataUrl !== null) {
    if (!input.imageDataUrl.startsWith(PNG_DATA_URL_PREFIX)) {
      throw new Error("分享卡片必须是 PNG 图片");
    }
    imageBase64 = input.imageDataUrl.slice(PNG_DATA_URL_PREFIX.length);
    if (imageBase64.length === 0) {
      throw new Error("分享卡片图片为空");
    }
  }

  return {
    symbol,
    market: input.market,
    interval,
    base_asset: baseAsset,
    title,
    content,
    template: input.template,
    image_base64: imageBase64,
  };
}
