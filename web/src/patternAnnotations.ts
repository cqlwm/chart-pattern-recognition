/**
 * 形态标注的纯展示规则：区间盒子的文案与配色。
 *
 * 不 import `chart.ts`，可在 Node 测试中直接运行；配色按方向区分看涨/看跌，
 * 未确认形态整体更淡，避免把「形成中」看成已成立的结构。
 */

import type { Pattern } from "./types.ts";

export interface PatternBoxColors {
  fill: string;
  border: string;
}

const STATUS_LABELS: Record<Pattern["status"], string> = {
  confirmed: "已确认",
  forming: "形成中",
};

const DIRECTION_COLORS: Record<
  Pattern["direction"],
  { rgb: string; confirmedFill: number; formingFill: number }
> = {
  bullish: { rgb: "38, 166, 154", confirmedFill: 0.1, formingFill: 0.05 },
  bearish: { rgb: "239, 83, 80", confirmedFill: 0.09, formingFill: 0.045 },
  neutral: { rgb: "125, 211, 252", confirmedFill: 0.08, formingFill: 0.04 },
};

/** 盒子左上角文案：名称 + 状态 + 两位评分。 */
export function patternBoxLabel(pattern: Pattern): string {
  return `${pattern.name} · ${STATUS_LABELS[pattern.status]} · ${pattern.score.toFixed(2)}`;
}

/** 区间填充与描边；未确认形态透明度减半。 */
export function patternBoxColors(pattern: Pattern): PatternBoxColors {
  const base = DIRECTION_COLORS[pattern.direction];
  const fill =
    pattern.status === "confirmed" ? base.confirmedFill : base.formingFill;
  const border = pattern.status === "confirmed" ? 0.5 : 0.26;
  return {
    fill: `rgba(${base.rgb}, ${fill})`,
    border: `rgba(${base.rgb}, ${border})`,
  };
}
