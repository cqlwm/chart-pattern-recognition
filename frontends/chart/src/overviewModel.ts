/**
 * 行情概览的纯展示模型：把后端五行事实整理成可渲染的分区。
 *
 * 不碰 DOM、不发请求；只做格式化和中性标签映射，供 overviewPanel 与
 * Node 原生断言脚本共用。
 */

import type {
  AlphaTrendState,
  AnalysisPattern,
  AnalysisPivot,
  BarDirection,
  EmaZigzagIntersection,
  FormingLabelStatus,
  KeyLevelKind,
  KeyLevelRow,
  KeyLevelSource,
  LevelKind,
  MarketOverviewResponse,
  OverviewLevel,
  OverviewLevelSource,
  OverviewStatus,
  PatternDirection,
  PatternKind,
  RangeFact,
  RangeLocation,
  RangeShape,
  StructureState,
  TimeframeOverview,
  TouchFact,
  TrendSide,
  ZigzagFact,
} from "./types.ts";

export const OVERVIEW_INTERVALS = ["1d", "4h", "1h", "15m", "5m"] as const;

export type FactTone = "up" | "down" | "neutral" | "muted";

export interface OverviewFact {
  label: string;
  value: string;
  tone: FactTone;
}

export interface OverviewSection {
  title: string;
  facts: OverviewFact[];
}

export interface OverviewItem {
  text: string;
  meta: string;
}

export interface KeyLevelRowView {
  price: string;
  interval: string;
  kind: string;
  kindTone: FactTone;
  source: string;
  distance: string;
  formedAt: string;
  breakAt: string;
}

export interface KeyLevelTableView {
  referencePrice: string;
  rows: KeyLevelRowView[];
}

export type KeyLevelSortKey =
  | "price"
  | "interval"
  | "kind"
  | "source"
  | "distance"
  | "formed"
  | "break";

export type SortDirection = "asc" | "desc";

export interface KeyLevelSortState {
  key: KeyLevelSortKey;
  direction: SortDirection;
}

export interface OverviewRowView {
  interval: string;
  status: OverviewStatus;
  asOf: string;
  lastPrice: string;
  changeText: string;
  changeTone: FactTone;
  stale: boolean;
  warning: string | null;
  error: string | null;
  sections: OverviewSection[];
  patterns: OverviewItem[];
  levels: OverviewItem[];
  quality: string[];
}

const ALPHA_STATE_LABELS: Record<AlphaTrendState, string> = {
  bullish: "多头段",
  bearish: "空头段",
  unknown: "不可判",
};

const TOUCH_LABELS: Record<TouchFact, string> = {
  close_breach: "收盘穿越",
  wick: "影线触及",
  none: "无",
};

const SIDE_LABELS: Record<TrendSide, string> = {
  above: "价上方",
  below: "价下方",
  na: "—",
};

const STRUCTURE_LABELS: Record<StructureState, string> = {
  uptrend: "上升结构",
  downtrend: "下降结构",
  range: "区间",
  unknown: "不可判",
};

const LEVEL_SOURCE_LABELS: Record<OverviewLevelSource, string> = {
  pivot: "折点",
  alpha: "AlphaValue",
  ema: "EMA200",
};

const LEVEL_KIND_LABELS: Record<LevelKind, string> = {
  support: "支撑",
  resistance: "阻力",
};

const KEY_LEVEL_KIND_LABELS: Record<KeyLevelKind, string> = {
  support: "支撑",
  resistance: "阻力",
  potential_support: "潜在支撑",
  potential_resistance: "潜在阻力",
};

const KEY_LEVEL_SOURCE_LABELS: Record<KeyLevelSource, string> = {
  pivot: "Zigzag折点",
  alpha: "AlphaValue",
  ema: "EMA200",
};

const KEY_LEVEL_KIND_ORDER: Record<KeyLevelKind, number> = {
  support: 0,
  potential_support: 1,
  resistance: 2,
  potential_resistance: 3,
};

const KEY_LEVEL_SOURCE_ORDER: Record<KeyLevelSource, number> = {
  pivot: 0,
  alpha: 1,
  ema: 2,
};

const KEY_LEVEL_INTERVAL_ORDER: Record<string, number> = {
  "5m": 0,
  "15m": 1,
  "1h": 2,
  "4h": 3,
  "1d": 4,
};

const FORMING_LABEL_STATUS_LABELS: Record<FormingLabelStatus, string> = {
  guaranteed: "已确定",
  borderline: "容差内待确认",
  unknown: "未确定",
};

const RANGE_SHAPE_LABELS: Record<RangeShape, string> = {
  expanding: "扩散",
  contracting: "收敛",
  box: "箱体",
  mixed: "混合",
  none: "—",
};

const RANGE_LOCATION_LABELS: Record<RangeLocation, string> = {
  na: "—",
  inside: "区间内",
  upper_edge: "上沿",
  lower_edge: "下沿",
  breakout_up: "上破",
  breakout_down: "下破",
};

const PATTERN_LABELS: Record<PatternKind, string> = {
  head_shoulders_top: "头肩顶",
  head_shoulders_bottom: "头肩底",
  double_top: "双顶",
  double_bottom: "双底",
  symmetric_triangle: "对称三角",
  rising_wedge: "上升楔形",
  falling_wedge: "下降楔形",
};

const PATTERN_DIRECTION_LABELS: Record<PatternDirection, string> = {
  bullish: "多头形态",
  bearish: "空头形态",
  neutral: "中性形态",
};

const BAR_DIRECTION_LABELS: Record<BarDirection, string> = {
  up: "涨",
  down: "跌",
  flat: "平",
  unknown: "—",
};

export function toggleKeyLevelSort(
  current: KeyLevelSortState | null,
  key: KeyLevelSortKey,
): KeyLevelSortState {
  if (current !== null && current.key === key) {
    return {
      key,
      direction: current.direction === "asc" ? "desc" : "asc",
    };
  }
  return { key, direction: "asc" };
}

export function sortKeyLevelRows(
  rows: readonly KeyLevelRow[],
  sort: KeyLevelSortState | null,
): KeyLevelRow[] {
  if (sort === null) {
    return [...rows];
  }
  return rows
    .map((row, index) => ({ row, index }))
    .sort((left, right) => {
      const primary = compareKeyLevelRows(left.row, right.row, sort);
      return primary !== 0 ? primary : left.index - right.index;
    })
    .map((entry) => entry.row);
}

export function buildKeyLevelTable(
  response: MarketOverviewResponse,
  sort: KeyLevelSortState | null = null,
): KeyLevelTableView {
  return {
    referencePrice: formatOverviewPrice(response.reference_price),
    rows: sortKeyLevelRows(response.key_levels, sort).map(keyLevelRow),
  };
}

export function buildOverviewRows(
  response: MarketOverviewResponse,
): OverviewRowView[] {
  const byInterval = new Map<string, TimeframeOverview>();
  for (const row of response.timeframes) {
    byInterval.set(row.interval, row);
  }
  return OVERVIEW_INTERVALS.map((interval) => {
    const row = byInterval.get(interval);
    if (row === undefined) {
      return errorRow(interval, "后端未返回该周期");
    }
    return buildRow(row);
  });
}

export function formatSignedPct(fraction: number | null): string {
  if (fraction === null || !Number.isFinite(fraction)) {
    return "—";
  }
  return `${fraction > 0 ? "+" : ""}${(fraction * 100).toFixed(2)}%`;
}

export function formatPct(fraction: number | null): string {
  if (fraction === null || !Number.isFinite(fraction)) {
    return "—";
  }
  return `${(fraction * 100).toFixed(2)}%`;
}

export function formatChange(
  change: number | null,
  pct: number | null,
): string {
  if (change === null || !Number.isFinite(change)) {
    return "—";
  }
  return `${change > 0 ? "+" : ""}${change.toFixed(2)} (${formatSignedPct(pct)})`;
}

export function formatAtr(atr: number | null, pct: number | null): string {
  if (atr === null || !Number.isFinite(atr)) {
    return "—";
  }
  return `${atr.toFixed(2)} (${formatPct(pct)})`;
}

export function formatDistance(
  atr: number | null,
  pct: number | null,
): string {
  if (atr === null && pct === null) {
    return "—";
  }
  const atrText =
    atr === null ? "—" : `${atr > 0 ? "+" : ""}${atr.toFixed(2)} ATR`;
  const pctText = formatSignedPct(pct);
  return `${atrText} (${pctText})`;
}

export function formatOverviewPrice(value: number | null): string {
  if (value === null || !Number.isFinite(value)) {
    return "—";
  }
  const abs = Math.abs(value);
  const maximumFractionDigits = abs >= 1000 ? 2 : abs >= 1 ? 4 : 8;
  return new Intl.NumberFormat("en-US", { maximumFractionDigits }).format(value);
}

export function formatOverviewAsOf(seconds: number | null): string {
  if (seconds === null) {
    return "as-of —";
  }
  const iso = new Date(seconds * 1000).toISOString();
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)} UTC`;
}

function buildRow(row: TimeframeOverview): OverviewRowView {
  if (
    row.status !== "ok" ||
    row.bar === null ||
    row.alpha_trend === null ||
    row.ema200 === null ||
    row.zigzag === null
  ) {
    return errorRow(row.interval, row.error ?? "数据不完整");
  }

  const bar = row.bar;
  const alpha = row.alpha_trend;
  const ema = row.ema200;
  const zigzag = row.zigzag;
  const changeTone = directionTone(bar.direction);

  return {
    interval: row.interval,
    status: "ok",
    asOf: formatOverviewAsOf(row.as_of_time),
    lastPrice: formatOverviewPrice(row.last_price),
    changeText: formatChange(bar.change, bar.change_pct),
    changeTone,
    stale: row.stale,
    warning: row.warning,
    error: null,
    sections: [
      {
        title: "行情",
        facts: [
          {
            label: "涨跌",
            value: BAR_DIRECTION_LABELS[bar.direction],
            tone: changeTone,
          },
          {
            label: "涨跌幅",
            value: formatChange(bar.change, bar.change_pct),
            tone: changeTone,
          },
          {
            label: "振幅",
            value: formatPct(bar.amplitude_pct),
            tone: "neutral",
          },
          {
            label: "ATR(8)",
            value: formatAtr(bar.atr, bar.atr_pct),
            tone: "neutral",
          },
        ],
      },
      {
        title: "AlphaTrend",
        facts: [
          {
            label: "状态",
            value: ALPHA_STATE_LABELS[alpha.state],
            tone: alphaTone(alpha.state),
          },
          {
            label: "段长",
            value: formatBars(alpha.segment_bars),
            tone: "neutral",
          },
          {
            label: "AlphaValue",
            value: formatOverviewPrice(alpha.alpha_value),
            tone: "neutral",
          },
          {
            label: "距离",
            value: formatDistance(alpha.distance_atr, alpha.distance_pct),
            tone: "neutral",
          },
          {
            label: "位置",
            value: SIDE_LABELS[alpha.side],
            tone: "neutral",
          },
          {
            label: "触及",
            value: alpha.touch === null ? "—" : TOUCH_LABELS[alpha.touch],
            tone: "neutral",
          },
        ],
      },
      {
        title: "EMA200",
        facts: [
          {
            label: "数值",
            value: formatOverviewPrice(ema.value),
            tone: "neutral",
          },
          {
            label: "位置",
            value: SIDE_LABELS[ema.side],
            tone: "neutral",
          },
          {
            label: "距离",
            value: formatDistance(ema.distance_atr, ema.distance_pct),
            tone: "neutral",
          },
          {
            label: "与 zigzag",
            value: formatIntersection(ema.zigzag_intersection),
            tone: "neutral",
          },
        ],
      },
      {
        title: "结构",
        facts: [
          {
            label: "Zigzag",
            value: STRUCTURE_LABELS[zigzag.state],
            tone: structureTone(zigzag.state),
          },
          {
            label: "最近高点",
            value: zigzag.last_high_label ?? "—",
            tone: "neutral",
          },
          {
            label: "最近低点",
            value: zigzag.last_low_label ?? "—",
            tone: "neutral",
          },
          {
            label: "最近确认折点",
            value: formatPivot(zigzag.last_confirmed),
            tone: "neutral",
          },
          {
            label: "未确认折点",
            value: formatForming(zigzag.forming),
            tone: "muted",
          },
          {
            label: "未确认标签",
            value: formingLabelText(zigzag),
            tone: "neutral",
          },
          {
            label: "标签依据",
            value: formingLabelBasis(zigzag),
            tone: "muted",
          },
        ],
      },
      {
        title: "区间",
        facts: [
          {
            label: "形态",
            value: rangeShapeText(zigzag.range),
            tone: "neutral",
          },
          {
            label: "位置",
            value: RANGE_LOCATION_LABELS[zigzag.range.location],
            tone: "neutral",
          },
          {
            label: "宽度",
            value: formatRangeWidth(zigzag.range.width_atr),
            tone: "neutral",
          },
          {
            label: "边界",
            value: formatRangeBounds(zigzag.range),
            tone: "neutral",
          },
        ],
      },
    ],
    patterns: row.patterns.map((pattern) => patternItem(row, pattern)),
    levels: row.levels.map(levelItem),
    quality: qualityNotes(row),
  };
}

function errorRow(interval: string, message: string): OverviewRowView {
  return {
    interval,
    status: "error",
    asOf: "—",
    lastPrice: "—",
    changeText: "—",
    changeTone: "muted",
    stale: false,
    warning: null,
    error: message,
    sections: [],
    patterns: [],
    levels: [],
    quality: [],
  };
}

function patternItem(
  row: TimeframeOverview,
  pattern: AnalysisPattern,
): OverviewItem {
  const age =
    row.as_of_index === null || pattern.confirmed_at_index === null
      ? null
      : Math.max(0, row.as_of_index - pattern.confirmed_at_index);
  const meta = [
    PATTERN_DIRECTION_LABELS[pattern.direction],
    age === null ? null : `${age} 根前确认`,
  ]
    .filter((value): value is string => value !== null)
    .join(" · ");
  return {
    text: PATTERN_LABELS[pattern.kind] ?? pattern.kind,
    meta,
  };
}

function levelItem(level: OverviewLevel): OverviewItem {
  return {
    text: `${LEVEL_SOURCE_LABELS[level.source]} ${LEVEL_KIND_LABELS[level.kind]} ${formatOverviewPrice(level.price)}`,
    meta: `距现价 ${formatDistance(level.distance_atr, level.distance_pct)}`,
  };
}

function keyLevelRow(level: KeyLevelRow): KeyLevelRowView {
  return {
    price: formatOverviewPrice(level.price),
    interval: level.interval,
    kind: KEY_LEVEL_KIND_LABELS[level.kind],
    kindTone: keyLevelTone(level.kind),
    source: KEY_LEVEL_SOURCE_LABELS[level.source],
    distance: formatDistance(level.distance_atr, level.distance_pct),
    formedAt: formatKeyLevelTime(level.formed_time),
    breakAt: formatKeyLevelTime(level.break_time),
  };
}

function keyLevelTone(kind: KeyLevelKind): FactTone {
  return kind === "support" || kind === "potential_support" ? "up" : "down";
}

function compareKeyLevelRows(
  left: KeyLevelRow,
  right: KeyLevelRow,
  sort: KeyLevelSortState,
): number {
  const leftValue = keyLevelSortValue(left, sort.key);
  const rightValue = keyLevelSortValue(right, sort.key);
  if (leftValue === null && rightValue === null) {
    return 0;
  }
  if (leftValue === null) {
    return 1;
  }
  if (rightValue === null) {
    return -1;
  }
  if (leftValue === rightValue) {
    return 0;
  }
  const order = leftValue < rightValue ? -1 : 1;
  return sort.direction === "asc" ? order : -order;
}

function keyLevelSortValue(
  row: KeyLevelRow,
  key: KeyLevelSortKey,
): number | null {
  switch (key) {
    case "price":
      return finiteOrNull(row.price);
    case "interval":
      return KEY_LEVEL_INTERVAL_ORDER[row.interval] ?? Number.MAX_SAFE_INTEGER;
    case "kind":
      return KEY_LEVEL_KIND_ORDER[row.kind];
    case "source":
      return KEY_LEVEL_SOURCE_ORDER[row.source];
    case "distance":
      if (row.distance_pct !== null) {
        return finiteOrNull(row.distance_pct);
      }
      return row.distance_atr === null ? null : finiteOrNull(row.distance_atr);
    case "formed":
      return row.formed_time === null ? null : finiteOrNull(row.formed_time);
    case "break":
      return row.break_time === null ? null : finiteOrNull(row.break_time);
  }
}

function finiteOrNull(value: number): number | null {
  return Number.isFinite(value) ? value : null;
}

function formatKeyLevelTime(seconds: number | null): string {
  return seconds === null ? "—" : formatTime(seconds);
}

function qualityNotes(row: TimeframeOverview): string[] {
  const notes: string[] = [];
  if (row.quality === null) {
    notes.push("数据质量未知");
    return notes;
  }
  if (!row.quality.warmup_ok) {
    notes.push(`历史不足（${row.quality.bars} 根）`);
  }
  if (!row.quality.atr_ready) {
    notes.push("ATR 未就绪");
  }
  if (!row.quality.ema_ready) {
    notes.push("EMA200 未就绪");
  }
  if (row.stale) {
    notes.push(
      row.data_age_seconds === null
        ? "行情滞后"
        : `行情滞后 ${row.data_age_seconds}s`,
    );
  }
  if (
    row.warning !== null &&
    row.warning.trim() !== "" &&
    !notes.includes(row.warning)
  ) {
    notes.push(row.warning);
  }
  return notes;
}

function formatBars(value: number | null): string {
  return value === null ? "—" : `${value} 根`;
}

function formatPivot(pivot: AnalysisPivot | null): string {
  if (pivot === null) {
    return "—";
  }
  const kind = pivot.kind === "high" ? "高点" : "低点";
  const label = pivot.label === "NA" ? "" : ` ${pivot.label}`;
  return `${formatOverviewPrice(pivot.price)}（${kind}${label}）@ ${formatTime(pivot.time)}`;
}

function formatForming(pivot: AnalysisPivot | null): string {
  if (pivot === null) {
    return "—";
  }
  const kind = pivot.kind === "high" ? "高点" : "低点";
  return `${formatOverviewPrice(pivot.price)}（${kind}，未确认）@ ${formatTime(pivot.time)}`;
}

function formingLabelText(zigzag: ZigzagFact): string {
  const fact = zigzag.forming_label;
  if (fact.label !== null) {
    return `${fact.label}（${FORMING_LABEL_STATUS_LABELS[fact.status]}）`;
  }
  if (fact.status === "borderline") {
    const candidate = zigzag.forming?.kind === "high" ? "HH" : "LL";
    return `可能 ${candidate}（容差内）`;
  }
  return FORMING_LABEL_STATUS_LABELS[fact.status];
}

function formingLabelBasis(zigzag: ZigzagFact): string {
  const fact = zigzag.forming_label;
  if (fact.delta_atr === null || fact.previous_price === null) {
    return "—";
  }
  const relation = fact.delta_atr < 0 ? "低于" : "高于";
  const reference = zigzag.forming?.kind === "high" ? "前高" : "前低";
  return `${relation}${reference} ${Math.abs(fact.delta_atr).toFixed(2)} ATR（前值 ${formatOverviewPrice(fact.previous_price)}）`;
}

function rangeShapeText(range: RangeFact): string {
  const base = RANGE_SHAPE_LABELS[range.shape];
  if (
    range.provisional &&
    range.provisional_label !== null &&
    range.shape !== "none"
  ) {
    return `${base}（含未确认 ${range.provisional_label}）`;
  }
  return base;
}

function formatRangeWidth(width: number | null): string {
  return width === null ? "—" : `${width.toFixed(2)} ATR`;
}

function formatRangeBounds(range: RangeFact): string {
  if (range.high === null || range.low === null) {
    return "—";
  }
  return `低 ${formatOverviewPrice(range.low)} / 高 ${formatOverviewPrice(range.high)}`;
}

function formatIntersection(cross: EmaZigzagIntersection): string {
  if (cross.segments_checked === 0) {
    return "无已确认折线段";
  }
  if (cross.crossings === 0) {
    return `近 ${cross.segments_checked} 段无交叉`;
  }
  const last =
    cross.last_time === null
      ? ""
      : `，最近 ${formatTime(cross.last_time)} @ ${formatOverviewPrice(cross.last_price)}`;
  return `相交 ${cross.crossings} 次${last}`;
}

function formatTime(seconds: number | null): string {
  if (seconds === null) {
    return "—";
  }
  const iso = new Date(seconds * 1000).toISOString();
  return `${iso.slice(5, 10)} ${iso.slice(11, 16)} UTC`;
}

function directionTone(direction: BarDirection): FactTone {
  if (direction === "up") {
    return "up";
  }
  if (direction === "down") {
    return "down";
  }
  if (direction === "flat") {
    return "neutral";
  }
  return "muted";
}

function alphaTone(state: AlphaTrendState): FactTone {
  if (state === "bullish") {
    return "up";
  }
  if (state === "bearish") {
    return "down";
  }
  return "muted";
}

function structureTone(state: StructureState): FactTone {
  if (state === "uptrend") {
    return "up";
  }
  if (state === "downtrend") {
    return "down";
  }
  return "neutral";
}
