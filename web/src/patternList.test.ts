/** 形态清单纯逻辑：搜索过滤与严格度显示。 */

import { filterPatterns, strictnessLabel } from "./patternList.ts";
import type { Pattern } from "./types.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`patternList: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

function pattern(id: string, name: string, kind: string): Pattern {
  return {
    id,
    kind,
    name,
    direction: "bullish",
    status: "confirmed",
    forming_reason: null,
    score: 0.8,
    start_time: 0,
    end_time: 3600,
    points: [],
    lines: [],
  } as unknown as Pattern;
}

const patterns = [
  pattern("p1", "头肩顶", "head_shoulders_top"),
  pattern("p2", "上升三角形", "ascending_triangle"),
  pattern("p3", "Double Top", "double_top"),
];

assertEqual(filterPatterns(patterns, "").length, 3, "空查询返回全部");
assertEqual(filterPatterns(patterns, "   ").length, 3, "空白查询返回全部");
assertEqual(filterPatterns(patterns, "三角")[0]?.id, "p2", "按中文名称匹配");
assertEqual(filterPatterns(patterns, "DOUBLE")[0]?.id, "p3", "名称匹配不区分大小写");
assertEqual(filterPatterns(patterns, "head_shoulders")[0]?.id, "p1", "按 kind 匹配");
assertEqual(filterPatterns(patterns, "不存在").length, 0, "无匹配返回空数组");
assertEqual(strictnessLabel(0.555), "56", "严格度百分比四舍五入");
assertEqual(strictnessLabel(0.5), "50", "严格度整数");
