/**
 * 交易时段窗口：纽约时钟 → UTC 秒。
 *
 * ICT killzone 固定按纽约时间：亚洲 20:00–00:00、伦敦 02:00–05:00、
 * 纽约 07:00–10:00、伦敦收盘 10:00–12:00。crypto 24/7 交易，因此不跳过周末；
 * 夏令时由 `Intl` 的 `America/New_York` 规则处理，调用方只传 UTC 秒。
 */

export type SessionKind = "asia" | "london" | "new_york" | "london_close";

export interface SessionWindow {
  kind: SessionKind;
  label: string;
  /** UTC 秒，闭区间起点。 */
  startTime: number;
  /** UTC 秒，开区间终点。 */
  endTime: number;
}

export interface SessionBar {
  time: number;
  high: number;
  low: number;
}

export interface SessionRange {
  high: number;
  low: number;
}

export const SESSION_LABELS: Readonly<Record<SessionKind, string>> = {
  asia: "亚洲",
  london: "伦敦",
  new_york: "纽约",
  london_close: "收盘",
};

interface EtDate {
  year: number;
  month: number;
  day: number;
}

const ET_ZONE = "America/New_York";
const SECONDS_PER_DAY = 86_400;

const ET_FORMAT = new Intl.DateTimeFormat("en-US", {
  timeZone: ET_ZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});

function etParts(utcSeconds: number): {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  second: number;
} {
  const values: Record<string, number> = {};
  for (const part of ET_FORMAT.formatToParts(new Date(utcSeconds * 1000))) {
    if (part.type !== "literal") {
      values[part.type] = Number(part.value);
    }
  }
  return {
    year: values["year"] ?? 1970,
    month: values["month"] ?? 1,
    day: values["day"] ?? 1,
    hour: values["hour"] ?? 0,
    minute: values["minute"] ?? 0,
    second: values["second"] ?? 0,
  };
}

function etDateOf(utcSeconds: number): EtDate {
  const parts = etParts(utcSeconds);
  return { year: parts.year, month: parts.month, day: parts.day };
}

/** UTC 时刻对应的 ET 偏移（秒）；EST = −18000，EDT = −14400。 */
function etOffsetSeconds(utcSeconds: number): number {
  const parts = etParts(utcSeconds);
  const localAsUtc =
    Date.UTC(
      parts.year,
      parts.month - 1,
      parts.day,
      parts.hour,
      parts.minute,
      parts.second,
    ) / 1000;
  return Math.round(localAsUtc - utcSeconds);
}

/** 纽约墙钟时间 → UTC 秒；两次迭代足以跨过夏令时切换。 */
function etWallTimeToUtc(date: EtDate, hour: number): number {
  const naive =
    Date.UTC(date.year, date.month - 1, date.day, hour, 0, 0) / 1000;
  let guess = naive;
  for (let index = 0; index < 2; index += 1) {
    guess = naive - etOffsetSeconds(guess);
  }
  return Math.round(guess);
}

function shiftDate(date: EtDate, days: number): EtDate {
  const shifted = new Date(
    Date.UTC(date.year, date.month - 1, date.day + days, 12),
  );
  return {
    year: shifted.getUTCFullYear(),
    month: shifted.getUTCMonth() + 1,
    day: shifted.getUTCDate(),
  };
}

function pushWindow(
  windows: SessionWindow[],
  kind: SessionKind,
  startTime: number,
  endTime: number,
): void {
  if (endTime > startTime) {
    windows.push({ kind, label: SESSION_LABELS[kind], startTime, endTime });
  }
}

/**
 * 覆盖 `[firstTime, lastTime]` 的全部时段窗口，按起点升序。
 *
 * 前后各多生成一天，保证窗口跨日（亚洲盘）和边界外推时有数据可用。
 */
export function buildSessionWindows(
  firstTime: number,
  lastTime: number,
): SessionWindow[] {
  if (
    !Number.isFinite(firstTime) ||
    !Number.isFinite(lastTime) ||
    lastTime < firstTime
  ) {
    return [];
  }
  const firstDate = etDateOf(firstTime);
  const lastDate = etDateOf(lastTime);
  const startDay = Date.UTC(firstDate.year, firstDate.month - 1, firstDate.day);
  const endDay = Date.UTC(lastDate.year, lastDate.month - 1, lastDate.day);
  const dayCount = Math.round((endDay - startDay) / (SECONDS_PER_DAY * 1000));

  const windows: SessionWindow[] = [];
  for (let offset = -1; offset <= dayCount + 1; offset += 1) {
    const date = shiftDate(firstDate, offset);
    const previous = shiftDate(date, -1);
    pushWindow(
      windows,
      "asia",
      etWallTimeToUtc(previous, 20),
      etWallTimeToUtc(date, 0),
    );
    pushWindow(
      windows,
      "london",
      etWallTimeToUtc(date, 2),
      etWallTimeToUtc(date, 5),
    );
    pushWindow(
      windows,
      "new_york",
      etWallTimeToUtc(date, 7),
      etWallTimeToUtc(date, 10),
    );
    pushWindow(
      windows,
      "london_close",
      etWallTimeToUtc(date, 10),
      etWallTimeToUtc(date, 12),
    );
  }
  return windows.sort((left, right) => left.startTime - right.startTime);
}

/**
 * 图表周期可用的日内时段窗口。
 *
 * killzone 是日内概念；1d 及以上的每根 K 线覆盖多个时段，绘制只会产生
 * 数万条子像素矩形（9 年数据约 1.35 万个窗口，构建一次近 400ms），
 * 因此日线及以上直接返回空。
 */
export function intradaySessionWindows(
  firstTime: number,
  lastTime: number,
  stepSeconds: number,
): SessionWindow[] {
  if (!Number.isFinite(stepSeconds) || stepSeconds >= SECONDS_PER_DAY) {
    return [];
  }
  return buildSessionWindows(firstTime, lastTime);
}

/**
 * 只保留与 `[from, to]` 相交的窗口；`windows` 必须按 `startTime` 升序，
 * 且 `endTime` 单调不减（`buildSessionWindows` 的输出满足）。
 *
 * 逐帧绘制前调用：视口只显示几天时不再遍历全部历史窗口。
 */
export function clipSessionWindows(
  windows: readonly SessionWindow[],
  from: number,
  to: number,
): SessionWindow[] {
  if (windows.length === 0 || to < from) {
    return [];
  }
  let low = 0;
  let high = windows.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    const window = windows[middle];
    if (window === undefined) {
      break;
    }
    if (window.endTime <= from) {
      low = middle + 1;
    } else {
      high = middle;
    }
  }
  const clipped: SessionWindow[] = [];
  for (let index = low; index < windows.length; index += 1) {
    const window = windows[index];
    if (window === undefined || window.startTime > to) {
      break;
    }
    clipped.push(window);
  }
  return clipped;
}

/** 起点不晚于 `atTime` 的最近一个指定类型窗口。 */
export function latestWindow(
  windows: readonly SessionWindow[],
  kind: SessionKind,
  atTime: number,
): SessionWindow | null {
  let latest: SessionWindow | null = null;
  for (const window of windows) {
    if (window.kind !== kind || window.startTime > atTime) {
      continue;
    }
    if (latest === null || window.startTime > latest.startTime) {
      latest = window;
    }
  }
  return latest;
}

/** 窗口内 K 线的最高/最低；`[startTime, endTime)`，没有 K 线返回 null。 */
export function sessionHighLow(
  bars: readonly SessionBar[],
  window: SessionWindow,
): SessionRange | null {
  let high = -Infinity;
  let low = Infinity;
  for (const bar of bars) {
    if (bar.time < window.startTime || bar.time >= window.endTime) {
      continue;
    }
    high = Math.max(high, bar.high);
    low = Math.min(low, bar.low);
  }
  if (!Number.isFinite(high) || !Number.isFinite(low)) {
    return null;
  }
  return { high, low };
}
