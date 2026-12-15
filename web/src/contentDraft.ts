/** 内容草稿：从当前图表结构、形态与收敛候选生成可编辑的帖子文案。 */

import { formatPrice } from "./priceFormat.ts";
import { SHARE_CARD_DISCLAIMER, baseAssetOf } from "./shareCard.ts";
import type { TrendShape } from "./types.ts";

export type ContentDraftTemplate = "structure" | "convergence" | "review";

export interface ContentDraftPivot {
  readonly value: number;
  readonly kind: "high" | "low";
  readonly label: string;
  readonly confirmed: boolean;
}

export interface ContentDraftPattern {
  readonly name: string;
  readonly direction: "bullish" | "bearish" | "neutral";
  readonly status: "confirmed" | "forming";
  readonly score: number;
}

export interface ContentDraftConvergence {
  readonly upper: number | null;
  readonly lower: number | null;
  readonly barsToApex: number;
  readonly level: "warning_4pt" | "confirmed_6pt";
  readonly breakoutStage: number;
  readonly direction: "up" | "down" | null;
}

export interface ContentDraftContext {
  readonly symbol: string;
  readonly market: string;
  readonly interval: string;
  readonly lastPrice: number;
  readonly pricePrecision: number;
  readonly pivots: readonly ContentDraftPivot[];
  readonly patterns: readonly ContentDraftPattern[];
  readonly trendShape: TrendShape | null;
  readonly convergence: ContentDraftConvergence | null;
}

export interface ContentDraft {
  readonly title: string;
  readonly note: string;
}

export function parseContentDraftTemplate(value: string): ContentDraftTemplate {
  if (value === "convergence" || value === "review") {
    return value;
  }
  return "structure";
}

export function buildContentDraft(
  template: ContentDraftTemplate,
  context: ContentDraftContext,
): ContentDraft {
  if (template === "convergence") {
    return buildConvergenceDraft(context);
  }
  if (template === "review") {
    return buildReviewDraft(context);
  }
  return buildStructureDraft(context);
}

function buildStructureDraft(context: ContentDraftContext): ContentDraft {
  const high = lastConfirmedPivot(context, "high");
  const low = lastConfirmedPivot(context, "low");
  const lines: string[] = [];

  if (high !== null && low !== null) {
    lines.push(
      `结构：最近确认高点 ${fmt(context, high.value)}（${high.label}），确认低点 ${fmt(context, low.value)}（${low.label}），现价 ${priceText(context)}。`,
    );
    lines.push(
      `关键位：上方 ${fmt(context, high.value)} / 下方 ${fmt(context, low.value)}；收盘突破才算确认。`,
    );
    lines.push(`观察：${trendSentence(context)}`);
    lines.push(
      `剧本：站上 ${fmt(context, high.value)} 后看延续；跌破 ${fmt(context, low.value)} 则当前结构失效。`,
    );
  } else {
    lines.push(
      `结构：当前确认折点不足，现价 ${priceText(context)}；先观察最近高低点，等待新的确认折点。`,
    );
  }

  lines.push(patternSentence(context.patterns));
  lines.push("你更倾向等收盘确认，还是突破直接进？评论区聊聊。");
  lines.push(SHARE_CARD_DISCLAIMER);

  return {
    title: draftTitle(context, "结构速览"),
    note: lines.join("\n"),
  };
}

function buildConvergenceDraft(context: ContentDraftContext): ContentDraft {
  const convergence = context.convergence;
  if (convergence === null) {
    const fallback = buildStructureDraft(context);
    return {
      title: draftTitle(context, "结构观察"),
      note: `当前未命中收敛候选，先按结构观察。\n\n${fallback.note}`,
    };
  }

  const high = lastConfirmedPivot(context, "high");
  const low = lastConfirmedPivot(context, "low");
  const upper = convergence.upper ?? high?.value ?? null;
  const lower = convergence.lower ?? low?.value ?? null;
  const maxStage = convergence.level === "warning_4pt" ? 4 : 6;
  const levelLabel = convergence.level === "warning_4pt" ? "4 点预警" : "6 点确认";
  const lines: string[] = [];

  if (upper !== null && lower !== null) {
    lines.push(
      `收敛结构：上沿 ${fmt(context, upper)} / 下沿 ${fmt(context, lower)}，距顶点约 ${convergence.barsToApex} 根。`,
    );
  } else {
    lines.push(
      `收敛结构：候选缺少边界价，距顶点约 ${convergence.barsToApex} 根；暂以最近确认高低点观察。`,
    );
  }

  lines.push(`状态：${levelLabel}，突破等级 ${convergence.breakoutStage}/${maxStage}。`);
  if (convergence.breakoutStage > 0 && convergence.direction !== null) {
    const directionLabel = convergence.direction === "up" ? "向上" : "向下";
    lines.push(
      `最近突破：${directionLabel}，等级 ${convergence.breakoutStage}/${maxStage}。`,
    );
  }

  if (upper !== null && lower !== null) {
    if (context.lastPrice > upper) {
      lines.push(
        `观察：价格已在上沿 ${fmt(context, upper)} 之上，等待收盘确认或回踩不破上沿；跌回 ${fmt(context, lower)} 则结构失效。`,
      );
    } else if (context.lastPrice < lower) {
      lines.push(
        `观察：价格已在下沿 ${fmt(context, lower)} 之下，等待收盘确认或反抽不破下沿；站回 ${fmt(context, upper)} 则结构失效。`,
      );
    } else {
      lines.push(
        `观察：收盘站上 ${fmt(context, upper)} 且不跌回 → 向上选择方向；收盘跌破 ${fmt(context, lower)} → 结构失效。`,
      );
    }
  } else {
    lines.push("观察：等待收盘确认方向，未确认前不提前站边。");
  }

  lines.push("你站上破还是下破？评论区聊聊。");
  lines.push(SHARE_CARD_DISCLAIMER);

  return {
    title: draftTitle(context, "收敛雷达"),
    note: lines.join("\n"),
  };
}

function buildReviewDraft(context: ContentDraftContext): ContentDraft {
  const high = lastConfirmedPivot(context, "high");
  const low = lastConfirmedPivot(context, "low");
  const lines = [`复盘 ${context.symbol} ${context.interval}：`];

  if (high !== null && low !== null) {
    lines.push(
      `结构：最近确认高点 ${fmt(context, high.value)} / 低点 ${fmt(context, low.value)}，现价 ${priceText(context)}。`,
    );
    lines.push(
      `下一次触发条件：收盘突破 ${fmt(context, high.value)} 或跌破 ${fmt(context, low.value)}。`,
    );
  } else {
    lines.push(
      `结构：当前确认折点不足，现价 ${priceText(context)}；等待新的确认高低点再复盘。`,
    );
  }

  lines.push("做对的地方：");
  lines.push("做错/可改进的地方：");
  lines.push("这周你最大的执行问题是什么？");
  lines.push(SHARE_CARD_DISCLAIMER);

  return {
    title: draftTitle(context, "复盘"),
    note: lines.join("\n"),
  };
}

function lastConfirmedPivot(
  context: ContentDraftContext,
  kind: "high" | "low",
): ContentDraftPivot | null {
  let result: ContentDraftPivot | null = null;
  for (const pivot of context.pivots) {
    if (pivot.confirmed && pivot.kind === kind) {
      result = pivot;
    }
  }
  return result;
}

function confirmedPivots(
  context: ContentDraftContext,
  kind: "high" | "low",
): ContentDraftPivot[] {
  return context.pivots.filter((pivot) => pivot.confirmed && pivot.kind === kind);
}

function trendSentence(context: ContentDraftContext): string {
  const mapped = mappedTrendSentence(context.trendShape);
  if (mapped !== null) {
    return mapped;
  }

  const highs = confirmedPivots(context, "high");
  const lows = confirmedPivots(context, "low");
  const lastHigh = highs[highs.length - 1];
  const prevHigh = highs[highs.length - 2];
  const lastLow = lows[lows.length - 1];
  const prevLow = lows[lows.length - 2];
  const highBias = compareLevels(lastHigh, prevHigh);
  const lowBias = compareLevels(lastLow, prevLow);

  if (highBias === "higher" && lowBias === "higher") {
    return "高点抬高、低点抬高，结构偏多。";
  }
  if (highBias === "lower" && lowBias === "lower") {
    return "高点下移、低点下移，结构偏空。";
  }
  if (highBias === "lower" && lowBias === "higher") {
    return "高点下移、低点上移，空间收敛。";
  }
  if (highBias === "higher" && lowBias === "lower") {
    return "高点抬高、低点下移，空间扩散。";
  }
  return "高低点交错，结构中性。";
}

function mappedTrendSentence(shape: TrendShape | null): string | null {
  if (shape === "uptrend") {
    return "高点抬高、低点抬高，维持上行结构。";
  }
  if (shape === "downtrend") {
    return "高点下移、低点下移，维持下行结构。";
  }
  if (shape === "converging") {
    return "高点下移、低点上移，空间收敛。";
  }
  if (shape === "expanding") {
    return "高点抬高、低点下移，空间扩散。";
  }
  return null;
}

function compareLevels(
  last: ContentDraftPivot | undefined,
  previous: ContentDraftPivot | undefined,
): "higher" | "lower" | "flat" | "unknown" {
  if (last === undefined || previous === undefined) {
    return "unknown";
  }
  if (last.value > previous.value) {
    return "higher";
  }
  if (last.value < previous.value) {
    return "lower";
  }
  return "flat";
}

function patternSentence(patterns: readonly ContentDraftPattern[]): string {
  if (patterns.length === 0) {
    return "形态：当前未命中高评分形态。";
  }
  const sorted = [...patterns].sort((left, right) => {
    if (left.status !== right.status) {
      return left.status === "confirmed" ? -1 : 1;
    }
    return right.score - left.score;
  });
  const best = sorted[0];
  if (best === undefined) {
    return "形态：当前未命中高评分形态。";
  }
  const status = best.status === "confirmed" ? "已确认" : "形成中";
  return `形态：${best.name}（${status}，评分 ${best.score.toFixed(2)}）。`;
}

function priceText(context: ContentDraftContext): string {
  return context.lastPrice > 0 ? fmt(context, context.lastPrice) : "加载中";
}

function fmt(context: ContentDraftContext, value: number): string {
  return formatPrice(value, context.pricePrecision);
}

function draftTitle(context: ContentDraftContext, suffix: string): string {
  return `$${baseAssetOf(context.symbol)} · ${context.interval} ${suffix}`;
}
