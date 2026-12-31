/**
 * pathModel 的零依赖断言脚本：R / 百分比两种单位、线性分位数、
 * 按交易序号的滚动中位数与 IQR、形态计数与散点上界。
 */

import {
  buildPathPoints,
  pathBounds,
  pathShapeCounts,
  quantile,
  rollingMedian,
} from "./pathModel.ts";
import type { BacktestTrade } from "./types.ts";

function trade(overrides: Partial<BacktestTrade> = {}): BacktestTrade {
  return {
    number: 1,
    entry_time: 0,
    exit_time: 300,
    direction: 1,
    entry: 100,
    exit: 102,
    bars: 1,
    net: 0.02,
    pnl_u: 2,
    cumulative_net: 0.02,
    duration_seconds: 300,
    mfe: 0.03,
    mae: -0.01,
    mfe_pct: 0.03,
    mae_pct: -0.01,
    mfe_r: 2,
    mae_r: -1,
    r_net: 1.5,
    capture: 0.75,
    giveback_r: 0.5,
    bars_to_mfe: 2,
    bars_to_mae: 1,
    path_shape: "adverse_first",
    exit_kind: "signal",
    ...overrides,
  };
}

function noRiskTrade(overrides: Partial<BacktestTrade> = {}): BacktestTrade {
  return trade({
    mfe: 0.9,
    mae: -0.8,
    mfe_pct: 0.1,
    mae_pct: -0.04,
    net: 0.05,
    mfe_r: null,
    mae_r: null,
    r_net: null,
    capture: null,
    giveback_r: null,
    ...overrides,
  });
}

function assertClose(actual: number, expected: number, label: string): void {
  if (Math.abs(actual - expected) > 1e-9) {
    throw new Error(`${label}: 期望 ${expected}，实际 ${actual}`);
  }
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

// 1. 全部有止损时使用 R 口径，并保留原始交易序号
{
  const series = buildPathPoints([trade(), trade()]);
  assertEqual(series.unit, "r", "全部有止损用 R");
  assertEqual(series.mixed, false, "不是混合样本");
  assertEqual(series.points.length, 2, "两笔都进入统计");
  const second = series.points[1];
  if (second === undefined) {
    throw new Error("缺少第二个路径点");
  }
  assertEqual(second.index, 2, "序号按原始交易清单");
  assertClose(second.heat, 1, "热度取 |mae_r|");
  assertClose(second.mfe, 2, "MFE");
  assertClose(second.capture ?? Number.NaN, 0.75, "capture");
  assertClose(second.giveback, 0.5, "giveback");
  assertClose(second.result, 1.5, "最终 R");
}

// 2. 没有止损时退回入场价百分比
{
  const series = buildPathPoints([noRiskTrade()]);
  assertEqual(series.unit, "pct", "无止损用百分比");
  assertEqual(series.points.length, 1, "没有止损也必须统计");
  const point = series.points[0];
  if (point === undefined) {
    throw new Error("缺少路径点");
  }
  assertClose(point.heat, 0.04, "热度取持仓偏移 |mae_pct|，不是行情偏移");
  assertClose(point.mfe, 0.1, "MFE 取持仓偏移 mfe_pct");
  assertClose(point.capture ?? Number.NaN, 0.5, "net / mfe");
  assertClose(point.giveback, 0.05, "mfe - net");
  assertClose(point.result, 0.05, "最终净收益");
}

// 3. 混合样本统一退回百分比，避免两种单位混画
{
  const series = buildPathPoints([
    trade({ mfe: 0.9, mae: -0.8, mfe_pct: 0.1, mae_pct: -0.03, net: 0.05 }),
    noRiskTrade(),
  ]);
  assertEqual(series.unit, "pct", "混合样本用百分比");
  assertEqual(series.mixed, true, "标记混合样本");
  assertEqual(series.points.length, 2, "两笔都进入统计");
  const first = series.points[0];
  if (first === undefined) {
    throw new Error("缺少路径点");
  }
  assertClose(first.heat, 0.03, "有止损的那笔也改用百分比");
  assertClose(first.mfe, 0.1, "不混用 R 与百分比");
}

// 4. 线性插值分位数
{
  assertClose(quantile([0.5, 1, 2], 0.9) ?? Number.NaN, 1.8, "p90");
  assertClose(quantile([1, 2, 3, 4], 0.5) ?? Number.NaN, 2.5, "中位数");
  assertEqual(quantile([], 0.5), null, "空样本返回 null");
  assertEqual(quantile([5], 0.9), 5, "单样本返回自身");
}

// 5. 滚动中位数：capture 为 null 的样本跳过，横轴保留原始序号
{
  const series = buildPathPoints([
    trade({ capture: 0.5 }),
    trade({ capture: null }),
    trade({ capture: 1 }),
    trade({ capture: -0.5 }),
  ]);
  const rolling = rollingMedian(series.points, "capture", 2);
  assertEqual(rolling.length, 3, "4 个样本中 1 个被跳过");
  const [first, second, third] = rolling;
  if (first === undefined || second === undefined || third === undefined) {
    throw new Error("滚动序列不足");
  }
  assertEqual(first.index, 1, "首个窗口序号");
  assertClose(first.median, 0.5, "单样本中位数");
  assertClose(second.median, 0.75, "两点中位数");
  assertClose(second.low, 0.625, "Q1");
  assertClose(second.high, 0.875, "Q3");
  assertClose(third.median, 0.25, "负值参与中位数");
  assertClose(third.low, -0.125, "负值 Q1");
}

// 6. 窗口至少为 2
{
  let thrown = false;
  try {
    rollingMedian([], "heat", 1);
  } catch {
    thrown = true;
  }
  assertEqual(thrown, true, "window=1 必须抛错");
}

// 7. 形态计数覆盖全部六类
{
  const series = buildPathPoints([
    trade({ path_shape: "adverse_first" }),
    trade({ path_shape: "adverse_first" }),
    trade({ path_shape: "favorable_first" }),
    trade({ path_shape: "flat", mfe_r: 0, mae_r: 0, r_net: 0 }),
  ]);
  const counts = pathShapeCounts(series.points);
  assertEqual(counts.length, 6, "六类形态都要列出");
  assertEqual(counts[0]?.count, 2, "先逆后顺 2 笔");
  assertEqual(counts[1]?.count, 1, "先顺后逆 1 笔");
  assertEqual(counts[5]?.count, 1, "无明显偏移 1 笔");
}

// 8. 散点上界取 95 分位，且不低 1
{
  const empty = pathBounds([]);
  assertClose(empty.maxHeat, 1, "空样本下界");
  assertClose(empty.maxMfe, 1, "空样本下界");

  const series = buildPathPoints(
    Array.from({ length: 20 }, (_, index) =>
      trade({ mfe_r: index + 1, mae_r: -(index + 1), r_net: 0 }),
    ),
  );
  const bounds = pathBounds(series.points);
  assertClose(bounds.maxHeat, 19.05, "20 个样本的 p95");
  assertClose(bounds.maxMfe, 19.05, "20 个样本的 p95");
}

console.log("pathModel: 25 checks passed");
