/** 多来源 marker 合并：形态时间让位、跨实例去重、同根反向保留。 */

import type { SeriesMarker, Time } from "lightweight-charts";

export interface MarkerGroup {
  id: string;
  markers: readonly SeriesMarker<Time>[];
  /** true：该组是折点 marker，在形态时间点让位；破线 marker 设为 false。 */
  yieldToPatterns: boolean;
}

/** 合并并按时间稳定排序；相同 time/position/shape/text/color 只保留一个。 */
export function mergeMarkers(
  groups: readonly MarkerGroup[],
  suppressTimes: ReadonlySet<number>,
): SeriesMarker<Time>[] {
  const seen = new Set<string>();
  const merged: SeriesMarker<Time>[] = [];
  for (const group of groups) {
    for (const marker of group.markers) {
      const time = Number(marker.time);
      if (group.yieldToPatterns && suppressTimes.has(time)) {
        continue;
      }
      const key = [
        time,
        marker.position,
        marker.shape,
        marker.text ?? "",
        marker.color,
      ].join("|");
      if (seen.has(key)) {
        continue;
      }
      seen.add(key);
      merged.push(marker);
    }
  }
  merged.sort((left, right) => Number(left.time) - Number(right.time));
  return merged;
}
