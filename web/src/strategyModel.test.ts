/** 策略工作区模型：参数校正、成本夹取与恢复对象构造。 */

import {
  clampPercentValue,
  createRestoredStrategy,
  mergeParamValues,
  type ParamDefinition,
} from "./strategyModel.ts";
import type { StoredStrategyState } from "./prefs.ts";
import type { StrategyRow } from "./types.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`strategyModel: ${message}`);
  }
}

function assertEqual<T>(actual: T, expected: T, message: string): void {
  assert(
    actual === expected,
    `${message}；期望 ${String(expected)}，实际 ${String(actual)}`,
  );
}

const defs: ParamDefinition[] = [
  { name: "period", kind: "int", default: 20, min: 5, max: 100 },
  { name: "mult", kind: "float", default: 2.0, min: 0.5, max: 5 },
];

const merged = mergeParamValues(defs, { period: 33.6, mult: 9, stale: 123 });
assertEqual(merged["period"], 34, "int 参数四舍五入");
assertEqual(merged["mult"], 5, "float 参数夹到上限");
assertEqual("stale" in merged, false, "丢弃目录外的参数");

const fallback = mergeParamValues(defs, { period: Number.NaN, mult: 0.1 });
assertEqual(fallback["period"], 20, "NaN 回退默认值");
assertEqual(fallback["mult"], 0.5, "低于下限夹到 min");

assertEqual(clampPercentValue(0.05, 1), 0.05, "有限值保持");
assertEqual(clampPercentValue(Number.NaN, 0.05), 0.05, "NaN 回退默认值");
assertEqual(clampPercentValue(99, 0.05), 10, "超过上限夹到 MAX_COST_PERCENT");
assertEqual(clampPercentValue(-1, 0.05), 0, "低于 0 夹到 0");

const row: StrategyRow = {
  id: "st-1",
  name: "测试策略",
  description: "",
  version: "1",
  family: "test",
  intervals: ["1h"],
  requires_htf: false,
  exit_mode: "hybrid",
  params: [
    { ...defs[0]!, label: "周期", step: 1 },
    { ...defs[1]!, label: "倍数", step: 0.1 },
  ],
};

const stored: StoredStrategyState = {
  id: "st-1",
  color: "#fff",
  params: { period: 50, mult: 3 },
  bars: 20000,
  segment: "train",
  feePercent: 0.1,
  slippagePercent: Number.NaN,
  visible: false,
};

const restored = createRestoredStrategy(row, stored, 5000);
assertEqual(restored.row, row, "保留策略目录行");
assertEqual(restored.color, "#fff", "保留颜色");
assertEqual(restored.params["period"], 50, "恢复合法参数");
assertEqual(restored.bars, 20000, "合法 bar 数保持");
assertEqual(restored.segment, "train", "保留回测段");
assertEqual(restored.feePercent, 0.1, "保留合法手续费");
assertEqual(restored.slippagePercent, 0.02, "非法滑点回退默认");
assertEqual(restored.visible, false, "保留可见性");
assertEqual(restored.running, false, "运行态初始为 false");
assertEqual(restored.error, null, "错误初始为 null");
assertEqual(restored.run, null, "回测结果初始为 null");
assertEqual(restored.seq, 0, "序列号初始为 0");

const invalidBars = createRestoredStrategy(
  row,
  { ...stored, bars: 123, feePercent: 999, slippagePercent: 0.03 },
  5000,
);
assertEqual(invalidBars.bars, 5000, "不在选项中的 bar 数回退默认");
assertEqual(invalidBars.feePercent, 10, "超限手续费夹到上限");
assertEqual(invalidBars.slippagePercent, 0.03, "合法滑点保持");
