/** 趋势速度面板：纯数据行转换与符号百分比格式。 */

import {
  formatSignedPct,
  trendSpeedViewData,
} from "./trendSpeed.ts";
import type { TrendSpeed } from "./types.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`trendSpeed: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

assertEqual(formatSignedPct(1.234, 3), "+1.234%", "正数带 + 并保留指定小数位");
assertEqual(formatSignedPct(-1.2), "-1.20%", "负数保留符号和两位小数");
assertEqual(formatSignedPct(0), "0.00%", "零不加符号");

assertEqual(trendSpeedViewData(null), null, "无数据返回 null");

function sample(overrides: Partial<TrendSpeed> = {}): TrendSpeed {
  return {
    version: "v1",
    shape: "converging",
    high_speed_pct: 1.234,
    low_speed_pct: -0.5,
    high_change_pct: 5,
    low_change_pct: -2,
    width_speed_pct: -0.25,
    width_change_pct: -0.5,
    high_r2: 0.91,
    low_r2: 0.82,
    high_count: 5,
    low_count: 4,
    span_bars: 30,
    start_time: 0,
    end_time: 3600,
    lines: [],
    ...overrides,
  };
}

const converging = trendSpeedViewData(sample());
assert(converging !== null, "有效速度数据应返回视图数据");
if (converging !== null) {
  assertEqual(converging.shapeLabel, "收敛", "收敛形态文案");
  assertEqual(converging.shapeClass, "speed-shape converging", "形态类名");
  assertEqual(
    converging.rangeText,
    "1970-01-01 00:00 → 1970-01-01 01:00 · 30 根",
    "区间文案",
  );
  assertEqual(
    converging.rows[0]?.value,
    "+1.234%/根 · 累计 +5.00%",
    "高点速度行",
  );
  assertEqual(
    converging.rows[1]?.value,
    "-0.500%/根 · 累计 -2.00%",
    "低点速度行",
  );
  assertEqual(
    converging.rows[2]?.value,
    "收窄 0.50%（首末） · -0.250%/根",
    "宽度收窄行",
  );
  assertEqual(converging.rows[3]?.value, "5 高 · 4 低", "样本行");
  assertEqual(
    converging.rows[4]?.value,
    "高 0.91 · 低 0.82",
    "拟合 R² 行",
  );
}

const expanding = trendSpeedViewData(
  sample({
    shape: "expanding",
    width_change_pct: 0.75,
    width_speed_pct: 0.5,
    high_r2: null,
    low_r2: null,
  }),
);
assert(expanding !== null, "扩张形态也应返回数据");
if (expanding !== null) {
  assertEqual(expanding.shapeLabel, "扩散", "扩散形态文案");
  assertEqual(
    expanding.rows[2]?.value,
    "扩张 0.75%（首末） · +0.500%/根",
    "宽度扩张行",
  );
  assertEqual(expanding.rows[4]?.value, "高 — · 低 —", "R² 缺失显示破折号");
}

const flat = trendSpeedViewData(sample({ width_change_pct: 0, width_speed_pct: 0 }));
assert(flat !== null, "持平宽度也应返回数据");
if (flat !== null) {
  assertEqual(
    flat.rows[2]?.value,
    "持平 0.00%（首末） · 0.000%/根",
    "宽度持平行",
  );
}

const missingWidth = trendSpeedViewData(
  sample({ width_speed_pct: null, width_change_pct: null }),
);
assert(missingWidth !== null, "宽度缺失仍应返回数据");
if (missingWidth !== null) {
  assertEqual(missingWidth.rows[2]?.value, "—", "宽度缺失显示破折号");
}
