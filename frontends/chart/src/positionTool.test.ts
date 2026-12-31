/** 做多/做空仓位的纯计算：盈亏点数、百分比、盈亏比与标签文案。 */

import type { DrawingPoint } from "./drawings.ts";
import {
  positionLabels,
  positionLabelsFit,
  positionStats,
} from "./positionTool.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`positionTool: ${message}`);
  }
}

function assertClose(
  actual: number | null,
  expected: number,
  label: string,
): void {
  if (actual === null || Math.abs(actual - expected) > 1e-9) {
    throw new Error(
      `positionTool: ${label} 期望 ${expected}，实际 ${String(actual)}`,
    );
  }
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(
      `positionTool: ${label} 期望 ${String(expected)}，实际 ${String(actual)}`,
    );
  }
}

function points(entry: number, target: number, stop: number): DrawingPoint[] {
  return [
    { time: 1_000, price: entry },
    { time: 1_600, price: target },
    { time: 1_600, price: stop },
  ];
}

// 1. 多头：止盈在上、止损在下
{
  const stats = positionStats(points(100, 110, 95));
  assert(stats !== null, "三个锚点应算出统计");
  if (stats !== null) {
    assertClose(stats.reward, 10, "止盈点数");
    assertClose(stats.risk, 5, "止损点数");
    assertClose(stats.ratio, 2, "盈亏比");
    assertClose(stats.targetPercent, 10, "止盈百分比");
    assertClose(stats.stopPercent, -5, "止损百分比");
  }
}

// 2. 空头：止盈在下、止损在上，百分比符号必须跟随价位而不是工具方向
{
  const stats = positionStats(points(100, 90, 105));
  assert(stats !== null, "空头应算出统计");
  if (stats !== null) {
    assertClose(stats.reward, 10, "空头止盈点数取绝对值");
    assertClose(stats.risk, 5, "空头止损点数取绝对值");
    assertClose(stats.ratio, 2, "空头盈亏比");
    assertClose(stats.targetPercent, -10, "空头止盈百分比");
    assertClose(stats.stopPercent, 5, "空头止损百分比");
  }
}

// 3. 止损与入场重合：不得除以零，盈亏比标签退化为破折号
{
  const stats = positionStats(points(100, 110, 100));
  assert(stats !== null, "零风险仍应有统计");
  if (stats !== null) {
    assertEqual(stats.ratio, null, "风险为 0 时盈亏比为 null");
    const labels = positionLabels(points(100, 110, 100), 2);
    assert(labels !== null, "零风险仍应有标签");
    assertEqual(labels?.ratio, "盈亏比 —", "零风险盈亏比文案");
  }
}

// 4. 锚点不足：不产出误导性的半成品统计
{
  assertEqual(positionStats([]), null, "空锚点");
  assertEqual(
    positionStats([{ time: 0, price: 1 }, { time: 1, price: 2 }]),
    null,
    "两个锚点",
  );
  assertEqual(
    positionLabels([{ time: 0, price: 1 }], 2),
    null,
    "单个锚点标签",
  );
}

// 5. 入场价为 0：百分比无法定义，标签只显示价格
{
  const stats = positionStats(points(0, 10, -5));
  assert(stats !== null, "零入场价仍可算点数");
  if (stats !== null) {
    assertEqual(stats.targetPercent, null, "零入场价百分比为 null");
    assertEqual(stats.stopPercent, null, "零入场价止损百分比为 null");
    const labels = positionLabels(points(0, 10, -5), 2);
    assertEqual(labels?.target, "止盈 10.00", "无百分比止盈文案");
    assertEqual(labels?.stop, "止损 -5.00", "负价止损文案");
  }
}

// 6. 标签文案：价格按精度格式化并带千分位，百分比保留两位
{
  const labels = positionLabels(points(1234.5, 1300, 1200), 2);
  assert(labels !== null, "标签应生成");
  if (labels !== null) {
    assertEqual(labels.entry, "入场 1,234.50", "入场标签");
    assertEqual(labels.target, "止盈 1,300.00 (+5.31%)", "止盈标签");
    assertEqual(labels.stop, "止损 1,200.00 (-2.79%)", "止损标签");
    assertEqual(labels.ratio, "盈亏比 1.90", "盈亏比标签");
  }
}

// 7. 精度跟随价格轴：小数位变化时文案同步
{
  const labels = positionLabels(points(0.01234, 0.013, 0.0115), 5);
  assertEqual(labels?.target, "止盈 0.01300 (+5.35%)", "五位精度止盈");
}

// 8. 标签容纳判定：宽度不足或纵向重叠即视为放不下
{
  const bands = [
    { width: 120, top: 0, bottom: 20 },
    { width: 90, top: 40, bottom: 60 },
    { width: 100, top: 80, bottom: 100 },
  ];
  assert(positionLabelsFit(bands, 200, 6), "宽盒且纵向分离应容纳");
  assert(!positionLabelsFit(bands, 125, 6), "最宽标签加边距超出盒宽应拒绝");
  assert(positionLabelsFit(bands, 126, 6), "最宽标签恰好贴左边界应容纳");

  const overlap = [
    { width: 100, top: 0, bottom: 20 },
    { width: 100, top: 15, bottom: 35 },
  ];
  assert(!positionLabelsFit(overlap, 300, 6), "纵向重叠应拒绝");

  const touching = [
    { width: 100, top: 0, bottom: 20 },
    { width: 100, top: 20, bottom: 40 },
  ];
  assert(positionLabelsFit(touching, 300, 6), "贴边不算重叠");
  assert(positionLabelsFit([], 10, 6), "没有标签时视为容纳");
}
