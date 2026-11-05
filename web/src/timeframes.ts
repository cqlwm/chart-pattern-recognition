/** 周期常量与跨周期估算：主图、周期菜单和浮窗共用。 */

export const INTERVALS = ["1m", "5m", "15m", "1h", "4h", "1d"] as const;

export type Interval = (typeof INTERVALS)[number];

const INTERVAL_SECONDS: Record<string, number> = {
  "1m": 60,
  "5m": 300,
  "15m": 900,
  "1h": 3600,
  "4h": 14400,
  "1d": 86400,
};

export const RANGE_WARMUP_BARS = 120;
export const MAX_RANGE_BARS = 4500;

export function intervalSeconds(interval: string): number {
  return INTERVAL_SECONDS[interval] ?? 3600;
}

/** 选区覆盖的目标周期 K 线根数；向上取整，至少 1 根。 */
export function estimateBars(
  start: number,
  endExclusive: number,
  interval: string,
): number {
  const step = intervalSeconds(interval);
  return Math.max(1, Math.ceil((endExclusive - start) / step));
}

export function formatRangeTime(seconds: number): string {
  const iso = new Date(seconds * 1000).toISOString();
  return `${iso.slice(0, 10)} ${iso.slice(11, 16)}`;
}
