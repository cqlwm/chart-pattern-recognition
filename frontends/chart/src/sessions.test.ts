/** 交易时段窗口：纽约时间 → UTC 边界、最新区间与高低点。 */

import {
  buildSessionWindows,
  clipSessionWindows,
  intradaySessionWindows,
  latestWindow,
  sessionHighLow,
  type SessionWindow,
} from "./sessions.ts";

function assert(condition: boolean, label: string): void {
  if (!condition) {
    throw new Error(label);
  }
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function utc(
  year: number,
  month: number,
  day: number,
  hour = 0,
  minute = 0,
): number {
  return Date.UTC(year, month - 1, day, hour, minute) / 1000;
}

function find(
  windows: readonly SessionWindow[],
  kind: SessionWindow["kind"],
  startTime: number,
): SessionWindow {
  const window = windows.find(
    (item) => item.kind === kind && item.startTime === startTime,
  );
  if (window === undefined) {
    throw new Error(`缺少 ${kind} 窗口，起点 ${startTime}`);
  }
  return window;
}

// 1. 冬令时（EST，UTC-5）：纽约日内四个窗口的 UTC 边界
{
  const windows = buildSessionWindows(
    utc(2026, 11, 20, 5),
    utc(2026, 11, 20, 23),
  );
  const asia = find(windows, "asia", utc(2026, 11, 20, 1));
  assertEqual(asia.endTime, utc(2026, 11, 20, 5), "EST 亚洲收盘");
  const london = find(windows, "london", utc(2026, 11, 20, 7));
  assertEqual(london.endTime, utc(2026, 11, 20, 10), "EST 伦敦收盘");
  const newYork = find(windows, "new_york", utc(2026, 11, 20, 12));
  assertEqual(newYork.endTime, utc(2026, 11, 20, 15), "EST 纽约收盘");
  const close = find(windows, "london_close", utc(2026, 11, 20, 15));
  assertEqual(close.endTime, utc(2026, 11, 20, 17), "EST 伦敦收盘窗口");
}

// 2. 夏令时（EDT，UTC-4）：同样的纽约时钟时刻，UTC 边界整体前移一小时
{
  const windows = buildSessionWindows(
    utc(2026, 7, 1, 4),
    utc(2026, 7, 1, 22),
  );
  const asia = find(windows, "asia", utc(2026, 7, 1, 0));
  assertEqual(asia.endTime, utc(2026, 7, 1, 4), "EDT 亚洲收盘");
  const london = find(windows, "london", utc(2026, 7, 1, 6));
  assertEqual(london.endTime, utc(2026, 7, 1, 9), "EDT 伦敦收盘");
  const newYork = find(windows, "new_york", utc(2026, 7, 1, 11));
  assertEqual(newYork.endTime, utc(2026, 7, 1, 14), "EDT 纽约收盘");
  const close = find(windows, "london_close", utc(2026, 7, 1, 14));
  assertEqual(close.endTime, utc(2026, 7, 1, 16), "EDT 伦敦收盘窗口");
}

// 3. 窗口按起点升序，且纽约收盘与伦敦收盘首尾相接
{
  const windows = buildSessionWindows(
    utc(2026, 11, 20, 5),
    utc(2026, 11, 20, 23),
  );
  for (let index = 1; index < windows.length; index += 1) {
    const previous = windows[index - 1];
    const current = windows[index];
    assert(
      previous !== undefined &&
        current !== undefined &&
        previous.startTime <= current.startTime,
      "窗口必须按起点升序",
    );
  }
  const newYork = find(windows, "new_york", utc(2026, 11, 20, 12));
  const close = find(windows, "london_close", utc(2026, 11, 20, 15));
  assertEqual(newYork.endTime, close.startTime, "纽约收盘 = 伦敦收盘起点");
}

// 4. latestWindow：只取起点不晚于给定时点的最近窗口
{
  const windows = buildSessionWindows(
    utc(2026, 11, 20, 5),
    utc(2026, 11, 21, 5),
  );
  const before = latestWindow(windows, "asia", utc(2026, 11, 20, 23));
  assertEqual(
    before?.startTime,
    utc(2026, 11, 20, 1),
    "23:00Z 尚未进入下一段亚洲盘",
  );
  const after = latestWindow(windows, "asia", utc(2026, 11, 21, 2));
  assertEqual(
    after?.startTime,
    utc(2026, 11, 21, 1),
    "次日亚洲盘开始后应切到新窗口",
  );
  assertEqual(
    latestWindow(windows, "new_york", utc(2026, 11, 20, 6))?.startTime,
    utc(2026, 11, 19, 12),
    "纽约盘开始前取上一交易日窗口",
  );
}

// 5. sessionHighLow：只统计窗口内 K 线
{
  const window: SessionWindow = {
    kind: "asia",
    label: "亚洲",
    startTime: utc(2026, 11, 20, 1),
    endTime: utc(2026, 11, 20, 5),
  };
  const bars = [
    { time: utc(2026, 11, 20, 0, 55), high: 999, low: 1 },
    { time: utc(2026, 11, 20, 1), high: 110, low: 100 },
    { time: utc(2026, 11, 20, 3), high: 120, low: 90 },
    { time: utc(2026, 11, 20, 5), high: 888, low: 2 },
  ];
  const range = sessionHighLow(bars, window);
  assertEqual(range?.high, 120, "亚洲区间高点");
  assertEqual(range?.low, 90, "亚洲区间低点");
  assertEqual(
    sessionHighLow(
      [{ time: utc(2026, 11, 20, 6), high: 10, low: 1 }],
      window,
    ),
    null,
    "窗口内没有 K 线返回 null",
  );
}

// 6. 周期门槛：1d 及以上不生成日内 killzone
{
  const first = utc(2017, 8, 1);
  const last = utc(2026, 11, 1);
  assert(
    intradaySessionWindows(first, last, 3_600).length > 0,
    "1h 仍生成日内窗口",
  );
  for (const step of [86_400, 259_200, 604_800, 2_678_400]) {
    assertEqual(
      intradaySessionWindows(first, last, step).length,
      0,
      `${step}s 周期不生成时段窗口`,
    );
  }
}

// 7. clipSessionWindows：逐帧只遍历与视口相交的窗口
{
  const windows = buildSessionWindows(
    utc(2026, 11, 20, 5),
    utc(2026, 11, 22, 5),
  );
  const from = utc(2026, 11, 21, 7);
  const to = utc(2026, 11, 21, 15);
  const clipped = clipSessionWindows(windows, from, to);
  assert(clipped.length > 0, "视口内应保留窗口");
  assert(
    clipped.every((window) => window.startTime <= to),
    "不得保留起点晚于视口右界的窗口",
  );
  assert(
    clipped.every((window) => window.endTime > from),
    "不得保留终点早于视口左界的窗口",
  );
  assert(clipped.length < windows.length, "裁剪后应少于全量窗口");
  assertEqual(
    clipSessionWindows(windows, to, from).length,
    0,
    "反向视口返回空",
  );
  assertEqual(
    clipSessionWindows(windows, utc(2027, 1, 1), utc(2027, 1, 2)).length,
    0,
    "视口在数据之外返回空",
  );
}

console.log("sessions: 28 checks passed");
