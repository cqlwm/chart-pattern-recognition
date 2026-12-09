/**
 * overviewModel 的零依赖断言脚本：Node 24 原生擦除 TypeScript 类型后直接运行。
 */

import {
  buildOverviewRows,
  formatOverviewAsOf,
  formatOverviewPrice,
  formatPct,
  formatSignedPct,
  type OverviewRowView,
} from "./overviewModel.ts";
import type {
  AnalysisPivot,
  MarketOverviewResponse,
  TimeframeOverview,
  ZigzagFact,
} from "./types.ts";

const PIVOT_HIGH: AnalysisPivot = {
  index: 90,
  time: 1_700_000_000,
  price: 101,
  kind: "high",
  confirmed: true,
  confirm_index: 92,
  label: "HH",
  amplitude_atr: 2,
};

const FORMING_LOW: AnalysisPivot = {
  index: 99,
  time: 1_700_009_000,
  price: 99.5,
  kind: "low",
  confirmed: false,
  confirm_index: null,
  label: "NA",
  amplitude_atr: null,
};

const BASE_ZIGZAG: ZigzagFact = {
  state: "uptrend",
  last_high_label: "HH",
  last_low_label: "HL",
  last_confirmed: PIVOT_HIGH,
  forming: FORMING_LOW,
  forming_label: {
    label: "LL",
    status: "guaranteed",
    delta_atr: -1.05,
    previous_price: 1505.68,
    running_price: 1400,
  },
  range: {
    shape: "expanding",
    location: "breakout_down",
    high: 2807.34,
    low: 1505.68,
    width_atr: 13.02,
    upper_touches: 2,
    lower_touches: 2,
    label_sequence: ["LH", "HL", "HH", "LL", "HH", "LL"],
    provisional: true,
    provisional_label: "LL",
  },
};

const BASE_ROW: TimeframeOverview = {
  interval: "1h",
  status: "ok",
  error: null,
  as_of_index: 100,
  as_of_time: 1_700_010_000,
  last_price: 100.5,
  bar: {
    direction: "up",
    change: 1,
    change_pct: 0.01,
    amplitude_pct: 0.02,
    atr: 2,
    atr_pct: 0.02,
  },
  alpha_trend: {
    state: "bullish",
    alpha_value: 99,
    side: "above",
    distance_atr: 0.75,
    distance_pct: 0.0149,
    touch: "wick",
    segment_bars: 7,
  },
  ema200: {
    value: 98,
    side: "above",
    distance_atr: 1.25,
    distance_pct: 0.0249,
    zigzag_intersection: {
      segments_checked: 4,
      crossings: 2,
      last_time: 1_699_990_000,
      last_price: 98.5,
    },
  },
  zigzag: BASE_ZIGZAG,
  patterns: [
    {
      id: "p1",
      kind: "double_top",
      direction: "bearish",
      status: "confirmed",
      forming_reason: null,
      score: 0.8,
      start_index: 80,
      end_index: 90,
      confirmed_at_index: 90,
    },
  ],
  levels: [
    {
      price: 99,
      kind: "support",
      source: "alpha",
      distance_atr: -0.75,
      distance_pct: -0.0149,
    },
    {
      price: 98,
      kind: "support",
      source: "ema",
      distance_atr: -1.25,
      distance_pct: -0.0249,
    },
  ],
  quality: {
    bars: 101,
    first_time: 1_699_000_000,
    last_time: 1_700_010_000,
    warmup_ok: true,
    atr_ready: true,
    ema_ready: true,
  },
  stale: false,
  data_age_seconds: null,
  warning: null,
};

function row(overrides: Partial<TimeframeOverview>): TimeframeOverview {
  return { ...BASE_ROW, ...overrides };
}

function response(rows: TimeframeOverview[]): MarketOverviewResponse {
  return {
    version: "overview-v1",
    symbol: "BTCUSDT",
    market: "spot",
    generated_at: 1_700_010_000,
    timeframes: rows,
  };
}

function section(rowView: OverviewRowView, title: string) {
  const found = rowView.sections.find((item) => item.title === title);
  if (found === undefined) {
    throw new Error(`缺少分区 ${title}`);
  }
  return found;
}

function fact(rowView: OverviewRowView, sectionTitle: string, label: string) {
  const found = section(rowView, sectionTitle).facts.find(
    (item) => item.label === label,
  );
  if (found === undefined) {
    throw new Error(`缺少字段 ${sectionTitle}/${label}`);
  }
  return found;
}

function assertEqual(
  actual: string | number,
  expected: string | number,
  label: string,
): void {
  if (actual !== expected) {
    throw new Error(`${label}\n--- expected ---\n${expected}\n--- actual ---\n${actual}`);
  }
}

function assertIncludes(actual: string, needle: string, label: string): void {
  if (!actual.includes(needle)) {
    throw new Error(`${label}: 期望包含 ${needle}\n--- actual ---\n${actual}`);
  }
}

function at(rows: OverviewRowView[], index: number): OverviewRowView {
  const row = rows[index];
  if (row === undefined) {
    throw new Error(`缺少第 ${index} 行`);
  }
  return row;
}

// 行顺序与缺行占位
{
  const rows = buildOverviewRows(response([row({ interval: "1h" })]));
  assertEqual(
    rows.map((item) => item.interval).join(","),
    "1d,4h,1h,15m,5m",
    "固定五行顺序",
  );
  assertEqual(at(rows, 0).status, "error", "缺 1d 行");
  assertIncludes(at(rows, 0).error ?? "", "未返回", "缺行错误");
  assertEqual(at(rows, 2).status, "ok", "1h 正常");
}

// 行情与 AlphaTrend 事实
{
  const view = at(buildOverviewRows(response([row({ interval: "1h" })])), 2);
  assertEqual(view.changeText, "+1.00 (+1.00%)", "涨跌文本");
  assertEqual(view.changeTone, "up", "涨跌色调");
  assertEqual(fact(view, "行情", "涨跌").value, "涨", "涨跌方向");
  assertEqual(fact(view, "行情", "振幅").value, "2.00%", "振幅");
  assertEqual(fact(view, "行情", "ATR(8)").value, "2.00 (2.00%)", "ATR");
  assertEqual(fact(view, "AlphaTrend", "状态").value, "多头段", "AlphaTrend 状态");
  assertEqual(fact(view, "AlphaTrend", "段长").value, "7 根", "段长");
  assertEqual(fact(view, "AlphaTrend", "触及").value, "影线触及", "触及");
  assertEqual(fact(view, "AlphaTrend", "距离").value, "+0.75 ATR (+1.49%)", "Alpha 距离");
  assertEqual(fact(view, "EMA200", "位置").value, "价上方", "EMA 位置");
  assertIncludes(fact(view, "EMA200", "与 zigzag").value, "相交 2 次", "EMA 交叉");
}

// 结构与未确认折点
{
  const view = at(buildOverviewRows(response([row({ interval: "1h" })])), 2);
  assertEqual(fact(view, "结构", "Zigzag").value, "上升结构", "结构");
  assertEqual(fact(view, "结构", "最近高点").value, "HH", "最近高点");
  assertIncludes(fact(view, "结构", "最近确认折点").value, "高点 HH", "最近确认折点");
  assertIncludes(fact(view, "结构", "未确认折点").value, "未确认", "forming 标记");
  assertEqual(fact(view, "结构", "未确认标签").value, "LL（已确定）", "未确认标签");
  assertIncludes(fact(view, "结构", "标签依据").value, "低于前低 1.05 ATR", "标签依据");
}

// 区间形态：confirmed 只有 HL/LL 时是混合；加上 provisional LL 后扩散
{
  const view = at(buildOverviewRows(response([row({ interval: "1h" })])), 2);
  assertEqual(
    fact(view, "区间", "形态").value,
    "扩散（含未确认 LL）",
    "区间形态",
  );
  assertEqual(fact(view, "区间", "位置").value, "下破", "区间位置");
  assertEqual(fact(view, "区间", "宽度").value, "13.02 ATR", "区间宽度");
  assertEqual(
    fact(view, "区间", "边界").value,
    "低 1,505.68 / 高 2,807.34",
    "区间边界",
  );
}

// 容差内：标签不保证，区间不注入 provisional
{
  const view = at(
    buildOverviewRows(
      response([
        row({
          interval: "1h",
          zigzag: {
            ...BASE_ZIGZAG,
            forming_label: {
              label: null,
              status: "borderline",
              delta_atr: -0.05,
              previous_price: 1505.68,
              running_price: 1500,
            },
            range: {
              ...BASE_ZIGZAG.range,
              shape: "mixed",
              provisional: false,
              provisional_label: null,
            },
          },
        }),
      ]),
    ),
    2,
  );
  assertEqual(
    fact(view, "结构", "未确认标签").value,
    "可能 LL（容差内）",
    "容差内标签",
  );
  assertEqual(fact(view, "区间", "形态").value, "混合", "无 provisional 区间");
}

// 形态与关键位
{
  const view = at(buildOverviewRows(response([row({ interval: "1h" })])), 2);
  assertEqual(view.patterns.length, 1, "形态数量");
  assertEqual(view.patterns[0]?.text ?? "", "双顶", "形态名称");
  assertEqual(view.patterns[0]?.meta ?? "", "空头形态 · 10 根前确认", "形态元信息");
  assertEqual(view.levels.length, 2, "关键位数量");
  assertEqual(view.levels[0]?.text ?? "", "AlphaValue 支撑 99", "Alpha 关键位");
  assertIncludes(view.levels[1]?.text ?? "", "EMA200 支撑", "EMA 关键位");
}

// error 行、缺事实与数据质量
{
  const rows = buildOverviewRows(
    response([
      row({ interval: "1h" }),
      row({ interval: "5m", status: "error", error: "5m 行情不可用" }),
      row({ interval: "4h", bar: null }),
    ]),
  );
  assertEqual(at(rows, 4).status, "error", "5m error");
  assertEqual(at(rows, 4).error ?? "", "5m 行情不可用", "5m 错误文本");
  assertEqual(at(rows, 4).sections.length, 0, "error 行无分区");
  const broken = rows.find((item) => item.interval === "4h");
  assertEqual(broken?.status ?? "", "error", "缺 bar 行");
  assertEqual(broken?.error ?? "", "数据不完整", "缺 bar 错误");
}

{
  const view = at(
    buildOverviewRows(
      response([
        row({
          interval: "1h",
          quality: {
            bars: 12,
            first_time: 1_699_000_000,
            last_time: 1_700_010_000,
            warmup_ok: false,
            atr_ready: false,
            ema_ready: false,
          },
          stale: true,
          data_age_seconds: 123,
          warning: "行情滞后",
        }),
      ]),
    ),
    2,
  );
  assertIncludes(view.quality.join(" | "), "历史不足", "warmup 警告");
  assertIncludes(view.quality.join(" | "), "ATR 未就绪", "ATR 警告");
  assertIncludes(view.quality.join(" | "), "EMA200 未就绪", "EMA 警告");
  assertIncludes(view.quality.join(" | "), "123s", "stale 警告");
}

// 空形态/关键位
{
  const view = at(
    buildOverviewRows(
      response([row({ interval: "1h", patterns: [], levels: [] })]),
    ),
    2,
  );
  assertEqual(view.patterns.length, 0, "无形态");
  assertEqual(view.levels.length, 0, "无关键位");
}

// 格式化与中性词
{
  assertEqual(formatSignedPct(0.0123), "+1.23%", "正百分比");
  assertEqual(formatSignedPct(-0.0123), "-1.23%", "负百分比");
  assertEqual(formatPct(0.0123), "1.23%", "普通百分比");
  assertEqual(formatOverviewAsOf(0), "1970-01-01 00:00 UTC", "UTC as-of");
  assertEqual(formatOverviewPrice(0.00001234), "0.00001234", "小价格精度");
  const text = JSON.stringify(buildOverviewRows(response([row({ interval: "1h" })])));
  for (const word of ["看涨", "看跌", "建议", "入场", "止损", "目标"]) {
    if (text.includes(word)) {
      throw new Error(`概览出现了决策词：${word}`);
    }
  }
}

// 幂等
{
  const input = response([row({ interval: "1h" }), row({ interval: "5m" })]);
  assertEqual(
    JSON.stringify(buildOverviewRows(input)),
    JSON.stringify(buildOverviewRows(input)),
    "两次构建一致",
  );
}

console.log("overviewModel: checks passed");
