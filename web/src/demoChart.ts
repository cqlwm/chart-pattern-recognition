/**
 * 示例帧（导出的 alpha_zigzag.json）的纯展示逻辑。
 *
 * 只做参数解析与文案/标记生成；I/O 在 `api.ts`，DOM 在 `demo.ts`。
 */

import type { SeriesMarker, Time, UTCTimestamp } from "lightweight-charts";

import { formatRangeTime } from "./timeframes.ts";
import type {
  DemoCounts,
  DemoMeta,
  Pattern,
  PatternStatus,
  Pivot,
} from "./types.ts";

export interface DemoWindow {
  fromBar: number;
  toBar: number;
}

const DIRECTION_LABELS: Record<Pattern["direction"], string> = {
  bullish: "看涨",
  bearish: "看跌",
  neutral: "中性",
};

const STATUS_LABELS: Record<PatternStatus, string> = {
  confirmed: "已确认",
  forming: "形成中",
};

const FORMING_REASONS: Record<
  NonNullable<Pattern["forming_reason"]>,
  string
> = {
  unconfirmed_vertex: "末个折点尚未确认",
  no_breakout: "等待突破确认",
};

/**
 * 解析 `?from=&to=` 的 K 线下标窗口。
 *
 * 未给出、无法解析或起点不早于终点时返回 null（由调用方退回整窗），
 * 越界下标夹到数据范围内，便于截图脚本固定视野。
 */
export function parseDemoWindow(
  search: string,
  barCount: number,
): DemoWindow | null {
  if (barCount <= 0) {
    return null;
  }
  const params = new URLSearchParams(search);
  const fromRaw = params.get("from");
  const toRaw = params.get("to");
  if (fromRaw === null && toRaw === null) {
    return null;
  }
  const from = fromRaw === null ? 0 : Number.parseInt(fromRaw, 10);
  const to = toRaw === null ? barCount - 1 : Number.parseInt(toRaw, 10);
  if (!Number.isFinite(from) || !Number.isFinite(to)) {
    return null;
  }
  const fromBar = Math.min(Math.max(from, 0), barCount - 1);
  const toBar = Math.min(Math.max(to, 0), barCount - 1);
  return fromBar < toBar ? { fromBar, toBar } : null;
}

/** 头部统计：根数、折点与形态的确认状态。 */
export function demoStatsText(counts: DemoCounts): string {
  return (
    `${counts.bars} 根 · ${counts.pivots} 折点（${counts.pivots_confirmed} 已确认）` +
    `· ${counts.patterns} 形态（${counts.patterns_confirmed} 已确认 / ` +
    `${counts.patterns_forming} 形成中）`
  );
}

/** 导出信息：生成时刻统一按 UTC 展示。 */
export function demoExportText(meta: DemoMeta): string {
  const stamp = meta.generated_at_utc.slice(0, 16).replace("T", " ");
  return `离线导出 · ${stamp} UTC · schema ${meta.schema_version}`;
}

/** 折点 marker：已确认标价格，未确认加问号（结构还可能移动）。 */
export function demoPivotMarkers(
  pivots: readonly Pivot[],
  precision: number,
): SeriesMarker<Time>[] {
  return pivots.map((pivot) => ({
    time: pivot.time as UTCTimestamp,
    position: pivot.kind === "high" ? "aboveBar" : "belowBar",
    shape: "circle",
    color: pivot.confirmed
      ? pivot.kind === "high"
        ? "#ff7b72"
        : "#3fb950"
      : "#8b949e",
    text: `${pivot.value.toFixed(precision)}${pivot.confirmed ? "" : "?"}`,
  }));
}

export interface DemoPatternRow {
  id: string;
  title: string;
  statusText: string;
  meta: string;
}

/** 形态清单行：形成中的原因优先展示，其次是区间与评分。 */
export function demoPatternRows(
  patterns: readonly Pattern[],
): DemoPatternRow[] {
  return patterns.map((pattern) => {
    const parts: string[] = [];
    if (pattern.forming_reason !== null) {
      parts.push(FORMING_REASONS[pattern.forming_reason]);
    }
    parts.push(
      `${formatRangeTime(pattern.start_time)} → ${formatRangeTime(pattern.end_time)}`,
    );
    parts.push(`评分 ${pattern.score.toFixed(2)}`);
    return {
      id: pattern.id,
      title: `${pattern.name} · ${DIRECTION_LABELS[pattern.direction]}`,
      statusText: STATUS_LABELS[pattern.status],
      meta: parts.join(" · "),
    };
  });
}
