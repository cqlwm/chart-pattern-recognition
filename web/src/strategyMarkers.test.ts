/**
 * buildStrategyMarkers 的零依赖断言脚本：锁住已平仓与帧末未平仓的 marker 语义。
 *
 * 回归背景：引擎曾把 DROP 的帧末持仓直接丢掉，MARK_OPEN 又按最后收盘伪造成
 * 一笔「已出场」，前端因此看不到「还在持有」的信号。
 */

import { buildStrategyMarkers } from "./strategyMarkers.ts";
import type { BacktestOpenPosition, BacktestTrade } from "./types.ts";

const BAR_TIMES = new Set([100, 200, 300, 400]);

function closedTrade(overrides: Partial<BacktestTrade> = {}): BacktestTrade {
  return {
    number: 1,
    entry_time: 100,
    exit_time: 300,
    direction: 1,
    entry: 100,
    exit: 120,
    bars: 2,
    net: 0.2,
    pnl_u: 200,
    cumulative_net: 0.2,
    duration_seconds: 200,
    mfe: 0.25,
    mae: -0.05,
    mfe_pct: 0.24,
    mae_pct: -0.04,
    mfe_r: 2.5,
    mae_r: -0.5,
    r_net: 2.0,
    capture: 0.8,
    giveback_r: 0.5,
    bars_to_mfe: 2,
    bars_to_mae: 1,
    path_shape: "favorable_first",
    exit_kind: "target",
    ...overrides,
  };
}

function openTrade(overrides: Partial<BacktestTrade> = {}): BacktestTrade {
  return closedTrade({
    entry_time: 200,
    exit_time: 400,
    direction: 1,
    entry: 110,
    exit: 120,
    bars: 2,
    net: 0.09,
    mfe: 0.1,
    mae: -0.02,
    exit_kind: "open",
    ...overrides,
  });
}

function openPosition(
  overrides: Partial<BacktestOpenPosition> = {},
): BacktestOpenPosition {
  return {
    entry_time: 200,
    last_time: 400,
    direction: 1,
    entry: 110,
    last: 120,
    bars: 2,
    mfe: 0.1,
    mae: -0.02,
    net: 0.09,
    pnl_u: 9_000,
    ...overrides,
  };
}

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function assertCount(
  markers: ReturnType<typeof buildStrategyMarkers>,
  expected: number,
  label: string,
): void {
  if (markers.length !== expected) {
    throw new Error(`${label}: 期望 ${expected} 个 marker，实际 ${markers.length}`);
  }
}

function findMarker(
  markers: ReturnType<typeof buildStrategyMarkers>,
  time: number,
  shape: string,
): (typeof markers)[number] | undefined {
  return markers.find(
    (marker) => Number(marker.time) === time && marker.shape === shape,
  );
}

// 1. 已平仓交易：入场箭头 + 出场方块；未选中时整体弱化
{
  const trade = closedTrade();
  const overlay = {
    color: "#38bdf8",
    trades: [trade],
    openPositions: [],
    visible: true,
  };
  const markers = buildStrategyMarkers([overlay], BAR_TIMES, null);
  assertCount(markers, 2, "已平仓交易");
  const entry = findMarker(markers, 100, "arrowUp");
  const exit = findMarker(markers, 300, "square");
  if (entry === undefined || exit === undefined) {
    throw new Error("已平仓交易应同时有入场箭头与出场方块");
  }
  assertEqual(entry.position, "belowBar", "多头入场位置");
  assertEqual(exit.position, "aboveBar", "多头出场位置");
  assertEqual(entry.color, "#38bdf899", "未选中交易应弱化颜色");

  const selected = buildStrategyMarkers([overlay], BAR_TIMES, trade);
  const selectedEntry = findMarker(selected, 100, "arrowUp");
  if (selectedEntry === undefined) {
    throw new Error("选中交易应保留入场箭头");
  }
  assertEqual(selectedEntry.color, "#38bdf8", "选中交易保留原色");
  assertEqual(selectedEntry.size, 2, "选中交易放大");
}

// 2. 帧末未平仓：入场箭头 + 最后一根的「持」，不再画伪造的出场方块
{
  const markers = buildStrategyMarkers(
    [
      {
        color: "#38bdf8",
        trades: [openTrade()],
        openPositions: [openPosition()],
        visible: true,
      },
    ],
    BAR_TIMES,
    null,
  );
  assertCount(markers, 2, "未平仓持仓");
  if (findMarker(markers, 400, "square") !== undefined) {
    throw new Error("未平仓持仓不得画出场方块");
  }
  const entry = findMarker(markers, 200, "arrowUp");
  const holding = findMarker(markers, 400, "circle");
  if (entry === undefined || holding === undefined) {
    throw new Error("未平仓持仓应有入场箭头与「持」标记");
  }
  assertEqual(holding.text, "持", "未平仓标记文字");
  assertEqual(holding.position, "aboveBar", "多头未平仓标记位置");
}

// 3. DROP 策略没有伪造成交，未平仓持仓仍必须显示
{
  const markers = buildStrategyMarkers(
    [
      {
        color: "#f97316",
        trades: [],
        openPositions: [openPosition()],
        visible: true,
      },
    ],
    BAR_TIMES,
    null,
  );
  assertCount(markers, 2, "DROP 未平仓");
  if (findMarker(markers, 200, "arrowUp") === undefined) {
    throw new Error("DROP 未平仓也应有入场箭头");
  }
  if (findMarker(markers, 400, "circle") === undefined) {
    throw new Error("DROP 未平仓也应有「持」标记");
  }
}

// 4. 入场早于已加载窗口：至少保留最后一根的「持」
{
  const markers = buildStrategyMarkers(
    [
      {
        color: "#38bdf8",
        trades: [],
        openPositions: [openPosition({ entry_time: 50 })],
        visible: true,
      },
    ],
    BAR_TIMES,
    null,
  );
  assertCount(markers, 1, "入场不在窗口内");
  if (findMarker(markers, 400, "circle") === undefined) {
    throw new Error("入场不在窗口内时仍应显示「持」");
  }
}

// 5. 空头镜像：入场在上方、未平仓标记在下方
{
  const markers = buildStrategyMarkers(
    [
      {
        color: "#38bdf8",
        trades: [],
        openPositions: [
          openPosition({ direction: -1, entry: 120, last: 110 }),
        ],
        visible: true,
      },
    ],
    BAR_TIMES,
    null,
  );
  assertCount(markers, 2, "空头未平仓");
  const entry = findMarker(markers, 200, "arrowDown");
  const holding = findMarker(markers, 400, "circle");
  if (entry === undefined || holding === undefined) {
    throw new Error("空头未平仓应有入场箭头与「持」标记");
  }
  assertEqual(entry.position, "aboveBar", "空头入场位置");
  assertEqual(holding.position, "belowBar", "空头未平仓标记位置");
}

// 6. 隐藏的 overlay 不产生 marker
{
  const markers = buildStrategyMarkers(
    [
      {
        color: "#38bdf8",
        trades: [closedTrade()],
        openPositions: [openPosition()],
        visible: false,
      },
    ],
    BAR_TIMES,
    null,
  );
  assertCount(markers, 0, "隐藏 overlay");
}

console.log("strategyMarkers: 6 checks passed");
