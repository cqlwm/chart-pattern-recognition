/** 示例帧的纯展示逻辑：窗口参数、统计文案、折点 marker 与形态列表行。 */

import type { SeriesMarker, Time } from "lightweight-charts";

import {
  demoExportText,
  demoPatternRows,
  demoPivotMarkers,
  demoStatsText,
  parseDemoWindow,
} from "./demoChart.ts";
import type { DemoCounts, DemoMeta, Pattern, Pivot } from "./types.ts";

function assert(
  condition: boolean,
  message: string,
): asserts condition {
  if (!condition) {
    throw new Error(`demoChart: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

function markerText(marker: SeriesMarker<Time>): string {
  return marker.text ?? "";
}

const pivots: Pivot[] = [
  { time: 1_798_515_600, value: 1587.85, kind: "high", confirmed: true, label: "NA" },
  { time: 1_798_622_800, value: 1584.46, kind: "low", confirmed: false, label: "NA" },
];

assertEqual(parseDemoWindow("", 500), null, "无参数时不限制窗口");
assertEqual(parseDemoWindow("?foo=1", 500), null, "无关参数不生效");
assertEqual(
  JSON.stringify(parseDemoWindow("?from=100&to=199", 500)),
  JSON.stringify({ fromBar: 100, toBar: 199 }),
  "解析起止下标",
);
assertEqual(
  JSON.stringify(parseDemoWindow("?from=400", 500)),
  JSON.stringify({ fromBar: 400, toBar: 499 }),
  "只给起点时铺到最后一根",
);
assertEqual(
  JSON.stringify(parseDemoWindow("?from=-20&to=999", 500)),
  JSON.stringify({ fromBar: 0, toBar: 499 }),
  "越界下标夹到数据范围内",
);
assertEqual(parseDemoWindow("?from=abc&to=20", 500), null, "非法下标视为无窗口");
assertEqual(
  parseDemoWindow("?from=300&to=200", 500),
  null,
  "起点晚于终点视为无窗口",
);

const counts: DemoCounts = {
  bars: 500,
  pivots: 11,
  pivots_confirmed: 10,
  patterns: 2,
  patterns_confirmed: 1,
  patterns_forming: 1,
};
assertEqual(
  demoStatsText(counts),
  "500 根 · 11 折点（10 已确认）· 2 形态（1 已确认 / 1 形成中）",
  "统计文案同时给出折点与形态的确认状态",
);

const meta: DemoMeta = {
  schema_version: "1.0",
  generated_at: 1_798_623_523,
  generated_at_utc: "2026-12-30T09:38:43+00:00",
  pipeline: "loader -> zigzag -> atr -> patterns",
};
assertEqual(
  demoExportText(meta),
  "离线导出 · 2026-12-30 09:38 UTC · schema 1.0",
  "导出信息用 UTC 展示",
);

const markers = demoPivotMarkers(pivots, 2);
assertEqual(markers.length, 2, "每个折点一个 marker");
const highMarker = markers[0];
const lowMarker = markers[1];
assert(highMarker !== undefined && lowMarker !== undefined, "两个 marker 都要生成");
assertEqual(highMarker.position, "aboveBar", "高点标在 K 线上方");
assertEqual(lowMarker.position, "belowBar", "低点标在 K 线下方");
assertEqual(markerText(highMarker), "1587.85", "已确认折点标价格");
assertEqual(markerText(lowMarker), "1584.46?", "未确认折点带问号");

const patterns: Pattern[] = [
  {
    id: "double_bottom-398-433",
    kind: "double_bottom",
    name: "双底",
    direction: "bullish",
    status: "confirmed",
    forming_reason: null,
    score: 0.852,
    start_time: 1_798_592_700,
    end_time: 1_798_603_200,
    confirmed_at_time: 1_798_607_100,
    points: [],
    lines: [],
  },
  {
    id: "double_top-463-493",
    kind: "double_top",
    name: "双顶",
    direction: "bearish",
    status: "forming",
    forming_reason: "unconfirmed_vertex",
    score: 0.667,
    start_time: 1_798_612_200,
    end_time: 1_798_621_200,
    confirmed_at_time: null,
    points: [],
    lines: [],
  },
];

const rows = demoPatternRows(patterns);
assertEqual(rows.length, 2, "每个形态一行");
assertEqual(rows[0]?.title, "双底 · 看涨", "标题带方向");
assertEqual(rows[0]?.statusText, "已确认", "已确认文案");
assertEqual(rows[1]?.statusText, "形成中", "形成中文案");
assert(
  rows[1]?.meta.includes("末个折点尚未确认") === true,
  `形成中要说明原因，实际 ${rows[1]?.meta ?? ""}`,
);
assert(
  rows[0]?.meta.includes("0.85") === true,
  `元信息要给出评分，实际 ${rows[0]?.meta ?? ""}`,
);
