/**
 * convergenceModel 的零依赖断言脚本：Node 原生擦除 TypeScript 类型后直接运行。
 */

import type {
  ConvergenceCandidate,
  ConvergenceState,
} from "./convergenceApi.ts";
import {
  compareCandidates,
  distanceLabel,
  distanceTone,
  formatPriceValue,
  formatQuoteVolume,
  formatScore,
  formatWidthRatio,
  isActiveState,
  levelLabel,
  selectCandidates,
  stateLabel,
  widthRatio,
} from "./convergenceModel.ts";

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function candidate(
  overrides: Partial<ConvergenceCandidate> = {},
): ConvergenceCandidate {
  return {
    id: 1,
    market: "usdm",
    symbol: "ETHUSDT",
    interval: "1h",
    state: "forming",
    level: "confirmed_6pt",
    score: 0.8,
    volume: 1e8,
    favorite: false,
    direction: null,
    disposition: "none",
    bars_to_apex: 12,
    apex_time: 1_700_000_000,
    expires_at: 1_700_003_600,
    upper_price: 103,
    lower_price: 96,
    width_start: 20,
    width_end: 12,
    anchors: [],
    created_at: 1_699_000_000,
    updated_at: 1_699_000_000,
    ...overrides,
  };
}

{
  assertEqual(levelLabel("confirmed_6pt"), "6 点确认", "6 点标签");
  assertEqual(levelLabel("warning_4pt"), "4 点预警", "4 点标签");
  assertEqual(stateLabel("forming"), "形成中", "forming 标签");
  assertEqual(stateLabel("broken_out"), "已突破", "broken_out 标签");
}

{
  assertEqual(distanceLabel(12), "剩 12 根", "正距离");
  assertEqual(distanceLabel(0), "顶点当根", "顶点当根");
  assertEqual(distanceLabel(-3), "顶点已过", "越过顶点");
  assertEqual(distanceTone(3), "urgent", "紧急档");
  assertEqual(distanceTone(8), "soon", "临近档");
  assertEqual(distanceTone(40), "far", "远期档");
}

{
  assertEqual(formatScore(0.826), "83%", "评分百分比");
  assertEqual(formatPriceValue(65432.12), "65432.1", "大价格");
  assertEqual(formatPriceValue(12.3456), "12.35", "中价格");
  assertEqual(formatPriceValue(1.23456), "1.235", "单位价格");
  assertEqual(formatPriceValue(0.1234567), "0.12346", "小数价格");
  assertEqual(formatPriceValue(0.000012345), "0.0000123", "微型价格");
  assertEqual(formatPriceValue(null), "—", "空价格");
  assertEqual(formatQuoteVolume(2.5e8), "2.5亿", "亿级成交额");
  assertEqual(formatQuoteVolume(3.4e7), "3400万", "万级成交额");
  assertEqual(formatQuoteVolume(0), "—", "零成交额");
  assertEqual(formatWidthRatio(candidate()), "60%", "宽度收缩比");
  assertEqual(
    widthRatio(candidate({ width_start: 0 })),
    null,
    "首宽为零返回 null",
  );
}

{
  assertEqual(isActiveState("forming"), true, "forming 活跃");
  assertEqual(isActiveState("approaching"), true, "approaching 活跃");
  assertEqual(isActiveState("broken_out"), false, "broken_out 终结");
  assertEqual(isActiveState("expired"), false, "expired 终结");
}

{
  const list = [
    candidate({ id: 1, level: "warning_4pt" }),
    candidate({ id: 2, level: "confirmed_6pt" }),
  ];
  const confirmed = selectCandidates(list, "confirmed_6pt");
  assertEqual(confirmed.length, 1, "按级别过滤");
  assertEqual(confirmed[0]?.id, 2, "保留 6 点");
  assertEqual(selectCandidates(list, "all").length, 2, "全部不过滤");
}

{
  const low = candidate({ id: 1, volume: 1e7, bars_to_apex: 2 });
  const high = candidate({ id: 2, volume: 9e8, bars_to_apex: 30 });
  const mid = candidate({ id: 3, volume: 5e7, bars_to_apex: 1 });
  const sorted = selectCandidates([low, high, mid], "all");

  assertEqual(sorted[0]?.id, 2, "成交额最高的排最前");
  assertEqual(sorted[1]?.id, 3, "成交额其次");
  assertEqual(sorted[2]?.id, 1, "成交额最低排最后");
}

{
  const starred = candidate({ id: 1, volume: 1e7, favorite: true });
  const bigger = candidate({ id: 2, volume: 9e8 });
  const sorted = selectCandidates([bigger, starred], "all");

  assertEqual(sorted[0]?.id, 1, "关注置顶，优先于成交额");
}

{
  const near = candidate({ id: 1, volume: 1e8, bars_to_apex: 2 });
  const far = candidate({ id: 2, volume: 1e8, bars_to_apex: 30 });
  const sorted = selectCandidates([far, near], "all");

  assertEqual(sorted[0]?.id, 1, "同成交额按距顶点升序");
}

{
  const active = candidate({ id: 1, state: "forming" });
  const terminal = candidate({
    id: 2,
    state: "expired" as ConvergenceState,
    updated_at: 1_699_999_999,
  });

  assertEqual(compareCandidates(active, terminal) < 0, true, "活跃排在终结前");
  assertEqual(
    compareCandidates(
      candidate({ id: 3, bars_to_apex: 5 }),
      candidate({ id: 4, bars_to_apex: 9 }),
    ) < 0,
    true,
    "同级别按距离升序",
  );
}

{
  const input = [candidate({ id: 1 }), candidate({ id: 2, bars_to_apex: 3 })];
  const first = selectCandidates(input, "all").map((item) => item.id);
  const second = selectCandidates(input, "all").map((item) => item.id);
  assertEqual(JSON.stringify(first), JSON.stringify(second), "两次排序一致");
  assertEqual(input[0]?.id, 1, "不修改入参顺序");
}

console.log("convergenceModel: checks passed");
