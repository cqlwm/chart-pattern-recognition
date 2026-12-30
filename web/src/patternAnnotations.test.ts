/** 形态标注的纯展示规则：盒子文案与配色。 */

import {
  patternBoxColors,
  patternBoxLabel,
} from "./patternAnnotations.ts";
import type { Pattern } from "./types.ts";

function assert(
  condition: boolean,
  message: string,
): asserts condition {
  if (!condition) {
    throw new Error(`patternAnnotations: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

function pattern(
  direction: Pattern["direction"],
  status: Pattern["status"],
): Pattern {
  return {
    id: `${direction}-${status}`,
    kind: "double_bottom",
    name: "双底",
    direction,
    status,
    forming_reason: status === "forming" ? "unconfirmed_vertex" : null,
    score: 0.852,
    start_time: 0,
    end_time: 1,
    confirmed_at_time: null,
    points: [],
    lines: [],
  };
}

assertEqual(
  patternBoxLabel(pattern("bullish", "confirmed")),
  "双底 · 已确认 · 0.85",
  "已确认形态标签带名称、状态与两位评分",
);
assertEqual(
  patternBoxLabel(pattern("bearish", "forming")),
  "双底 · 形成中 · 0.85",
  "形成中形态标签",
);

const bullish = patternBoxColors(pattern("bullish", "confirmed"));
const bearish = patternBoxColors(pattern("bearish", "forming"));
assert(
  bullish.border !== bearish.border,
  "看涨与看跌必须用不同描边色",
);
assert(
  bullish.fill.includes("rgba") && bearish.fill.includes("rgba"),
  "填充必须是半透明，避免遮住 K 线",
);
assert(
  patternBoxColors(pattern("bullish", "forming")).fill !== bullish.fill,
  "未确认形态的填充要比已确认更弱",
);
