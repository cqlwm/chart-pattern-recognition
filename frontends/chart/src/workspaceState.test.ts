/** 多图工作区缓存的纯解析：损坏、越界与旧字段都不得污染运行时状态。 */

import {
  DEFAULT_WORKSPACE_SYNC,
  defaultWorkspaceState,
  parseWorkspaceState,
  type StoredWorkspaceState,
} from "./workspaceState.ts";

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function validState(): StoredWorkspaceState {
  return {
    layout: "2x2",
    activePaneId: "pane-2",
    panes: [
      { id: "pane-1", market: "spot", symbol: "BTCUSDT", interval: "4h" },
      { id: "pane-2", market: "spot", symbol: "BTCUSDT", interval: "1h" },
      { id: "pane-3", market: "spot", symbol: "BTCUSDT", interval: "15m" },
      { id: "pane-4", market: "spot", symbol: "BTCUSDT", interval: "5m" },
    ],
    sync: { crosshair: true, timeRange: false },
  };
}

// 1. 合法状态原样恢复
{
  const parsed = parseWorkspaceState(validState());
  if (parsed === null) {
    throw new Error("合法工作区状态不应被丢弃");
  }
  assertEqual(parsed.layout, "2x2", "布局");
  assertEqual(parsed.activePaneId, "pane-2", "活动面板");
  assertEqual(parsed.panes.length, 4, "面板数量");
  assertEqual(parsed.panes[2]?.interval, "15m", "面板周期");
  assertEqual(parsed.sync.crosshair, true, "十字光标联动");
  assertEqual(parsed.sync.timeRange, false, "时间轴联动");
}

// 2. 非法布局整份丢弃
{
  assertEqual(parseWorkspaceState({ ...validState(), layout: "3x3" }), null, "非法布局");
  assertEqual(parseWorkspaceState(null), null, "null 状态");
  assertEqual(parseWorkspaceState("oops"), null, "字符串状态");
}

// 3. 活动面板必须落在可见单元格内
{
  const state = { ...validState(), layout: "2x1" as const, activePaneId: "pane-3" };
  assertEqual(parseWorkspaceState(state), null, "活动面板越界");
}

// 4. 面板数量必须覆盖当前布局
{
  const state = validState();
  state.panes = state.panes.slice(0, 2);
  assertEqual(parseWorkspaceState(state), null, "2x2 但只有两个面板");
}

// 5. slot 顺序与 id 必须稳定
{
  const state = validState();
  state.panes[1] = { ...state.panes[1]!, id: "pane-9" };
  assertEqual(parseWorkspaceState(state), null, "slot id 不连续");
}

// 6. 市场、交易对与周期都要合法
{
  const market = validState();
  market.panes[0] = { ...market.panes[0]!, market: "coinm" as never };
  assertEqual(parseWorkspaceState(market), null, "不支持的市场");

  const symbol = validState();
  symbol.panes[0] = { ...symbol.panes[0]!, symbol: "btc/usdt" };
  assertEqual(parseWorkspaceState(symbol), null, "非法交易对");

  const interval = validState();
  interval.panes[0] = { ...interval.panes[0]!, interval: "7m" };
  assertEqual(parseWorkspaceState(interval), null, "非法周期");
}

// 7. 缺少同步字段时回到默认值
{
  const state = { ...validState(), sync: undefined };
  const parsed = parseWorkspaceState(state);
  if (parsed === null) {
    throw new Error("缺少 sync 不应丢弃工作区");
  }
  assertEqual(parsed.sync.crosshair, DEFAULT_WORKSPACE_SYNC.crosshair, "默认十字光标");
  assertEqual(parsed.sync.timeRange, DEFAULT_WORKSPACE_SYNC.timeRange, "默认时间轴");
}

// 8. 1x1 允许携带休眠面板配置，但活动面板只能是 pane-1
{
  const state = { ...validState(), layout: "1x1" as const, activePaneId: "pane-1" };
  const parsed = parseWorkspaceState(state);
  if (parsed === null) {
    throw new Error("1x1 携带休眠配置不应被丢弃");
  }
  assertEqual(parsed.panes.length, 4, "休眠配置保留");
}

// 9. 首次默认工作区：活动周期必须是 pane-1，其余 slot 自动补齐相邻周期
{
  const state = defaultWorkspaceState(
    { market: "spot", symbol: "BTCUSDT" },
    "1h",
  );
  assertEqual(state.layout, "1x1", "默认布局");
  assertEqual(state.activePaneId, "pane-1", "默认活动面板");
  assertEqual(state.panes[0]?.interval, "1h", "首屏保留上次周期");
  assertEqual(state.panes.length, 4, "默认补齐四个 slot");
  assertEqual(
    new Set(state.panes.map((pane) => pane.interval)).size,
    4,
    "默认周期不重复",
  );
}
