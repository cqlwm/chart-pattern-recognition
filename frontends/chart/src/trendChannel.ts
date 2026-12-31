/** 趋势通道的展示纯函数：端点展开成逐根线值，破线事件转 marker。 */

import type { SeriesMarker, Time, UTCTimestamp } from "lightweight-charts";

import type { IndicatorDatum } from "./indicators.ts";
import type {
  Bar,
  ChannelRole,
  StudyChannelLine,
  TrendChannelBreak,
} from "./types.ts";

export const CHANNEL_COLORS: Record<ChannelRole, string> = {
  upper: "#f97316",
  lower: "#2dd4bf",
};

const SHORT_COLOR = "#ef5350";
const LONG_COLOR = "#26a69a";

/** 把 study 通道线展开为逐根价格；历史线止于 draw_end，当前线到窗口末根。 */
export function channelLinePoints(
  line: StudyChannelLine,
  bars: readonly Bar[],
): IndicatorDatum[] {
  const startIndex = bars.findIndex((bar) => bar.time === line.first_time);
  if (startIndex < 0) {
    return [];
  }
  const endIndex = bars.findIndex((bar) => bar.time === line.draw_end_time);
  const lastIndex = endIndex >= 0 ? endIndex : bars.length - 1;
  if (lastIndex < startIndex) {
    return [];
  }

  const span = lastIndex - startIndex;
  const points: IndicatorDatum[] = [];
  for (let index = startIndex; index <= lastIndex; index += 1) {
    const bar = bars[index];
    if (bar === undefined) {
      continue;
    }
    const ratio = span === 0 ? 0 : (index - startIndex) / span;
    points.push({
      time: bar.time,
      value:
        line.first_value +
        (line.draw_end_value - line.first_value) * ratio,
    });
  }
  return points;
}

/** 按角色取最近 N 条线；历史线按 valid_from 排序后截断。 */
export function latestChannelLines(
  lines: readonly StudyChannelLine[],
  role: ChannelRole,
  count: number,
): StudyChannelLine[] {
  const limit = Math.max(0, Math.round(count));
  if (limit === 0) {
    return [];
  }
  return lines
    .filter((line) => line.role === role)
    .sort((left, right) => left.valid_from_time - right.valid_from_time)
    .slice(-limit);
}

/** 顺势破线 marker：空头在根上方、红色下箭头；多头在根下方、绿色上箭头。 */
export function buildChannelMarkers(
  breaks: readonly TrendChannelBreak[],
  barTimes: ReadonlySet<number>,
): SeriesMarker<Time>[] {
  const seen = new Set<string>();
  const markers: SeriesMarker<Time>[] = [];
  for (const event of breaks) {
    if (!barTimes.has(event.time)) {
      continue;
    }
    const key = `${event.time}:${event.side}`;
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    const long = event.side === "long";
    markers.push({
      time: event.time as UTCTimestamp,
      position: long ? "belowBar" : "aboveBar",
      shape: long ? "arrowUp" : "arrowDown",
      color: long ? LONG_COLOR : SHORT_COLOR,
      text: long ? "多" : "空",
    });
  }
  markers.sort((left, right) => Number(left.time) - Number(right.time));
  return markers;
}
