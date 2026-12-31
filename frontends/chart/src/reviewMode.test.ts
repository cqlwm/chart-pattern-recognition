/** 复盘模式状态机：进入记住上下文，退出恢复；重复进入不覆盖首次快照。 */

import type { Instrument } from "./instrument.ts";
import { ReviewMode } from "./reviewMode.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`reviewMode: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

const spot: Instrument = { market: "spot", symbol: "ETHUSDT" };
const mode = new ReviewMode();

assertEqual(mode.isActive, false, "初始应为普通模式");
const first = { instrument: spot, interval: "4h" };
mode.enter(first);
assertEqual(mode.isActive, true, "进入后应处于复盘模式");

// 进入后原对象被外部修改，不能影响已记住的快照。
spot.symbol = "MUTATED";
const restored = mode.exit();
assertEqual(mode.isActive, false, "退出后回到普通模式");
assert(restored.instrument !== null, "应恢复进入前的标的");
assertEqual(restored.instrument?.symbol, "ETHUSDT", "快照应按值复制");
assertEqual(restored.interval, "4h", "应恢复进入前的周期");

{
  mode.enter({ instrument: { market: "usdm", symbol: "BTCUSDT" }, interval: "1h" });
  mode.enter({ instrument: { market: "spot", symbol: "SOLUSDT" }, interval: "15m" });
  const target = mode.exit();
  assertEqual(target.instrument?.symbol, "BTCUSDT", "重复进入不得覆盖首次快照");
  assertEqual(target.interval, "1h", "重复进入不得覆盖首次周期");
}

{
  const empty = new ReviewMode();
  empty.enter(null);
  const target = empty.exit();
  assertEqual(target.instrument, null, "无前置上下文时不恢复标的");
  assertEqual(target.interval, "1h", "无前置上下文时周期退回 1h");
}
