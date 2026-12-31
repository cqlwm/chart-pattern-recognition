/**
 * 多图工作区缓存模型（UI-only）。
 *
 * `prefs.ts` 只负责 localStorage 读写；这里的纯解析负责校验布局、slot 顺序、
 * 活动面板与行情身份，损坏数据整份丢弃，由调用方回退单图配置。
 */

import {
  isSupportedMarket,
  isValidSymbol,
  type Instrument,
} from "./instrument.ts";
import { isLayoutId, layoutCellCount, defaultPaneIntervals, type LayoutId } from "./layout.ts";
import { INTERVALS, type Interval } from "./timeframes.ts";
import type { Market } from "./types.ts";

export interface StoredPaneState {
  id: string;
  market: Market;
  symbol: string;
  interval: string;
}

export interface WorkspaceSyncState {
  crosshair: boolean;
  timeRange: boolean;
}

export interface StoredWorkspaceState {
  layout: LayoutId;
  activePaneId: string;
  panes: StoredPaneState[];
  sync: WorkspaceSyncState;
}

export const PANE_IDS = ["pane-1", "pane-2", "pane-3", "pane-4"] as const;
export const MAX_PANES = PANE_IDS.length;
export const DEFAULT_WORKSPACE_SYNC: WorkspaceSyncState = {
  crosshair: true,
  timeRange: false,
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function parsePane(value: unknown, index: number): StoredPaneState | null {
  if (!isRecord(value)) {
    return null;
  }
  const { id, market, symbol, interval } = value;
  if (
    typeof id !== "string" ||
    id !== PANE_IDS[index] ||
    typeof market !== "string" ||
    typeof symbol !== "string" ||
    typeof interval !== "string" ||
    !isSupportedMarket(market as Market) ||
    !isValidSymbol(symbol) ||
    !INTERVALS.includes(interval as (typeof INTERVALS)[number])
  ) {
    return null;
  }
  return { id, market: market as Market, symbol, interval };
}

function parseSync(value: unknown): WorkspaceSyncState {
  if (!isRecord(value)) {
    return { ...DEFAULT_WORKSPACE_SYNC };
  }
  return {
    crosshair:
      typeof value["crosshair"] === "boolean"
        ? value["crosshair"]
        : DEFAULT_WORKSPACE_SYNC.crosshair,
    timeRange:
      typeof value["timeRange"] === "boolean"
        ? value["timeRange"]
        : DEFAULT_WORKSPACE_SYNC.timeRange,
  };
}

export function parseWorkspaceState(value: unknown): StoredWorkspaceState | null {
  if (!isRecord(value)) {
    return null;
  }
  const { layout, activePaneId, panes } = value;
  if (
    !isLayoutId(layout) ||
    typeof activePaneId !== "string" ||
    !Array.isArray(panes) ||
    panes.length < layoutCellCount(layout) ||
    panes.length > MAX_PANES
  ) {
    return null;
  }

  const parsed: StoredPaneState[] = [];
  for (const [index, item] of panes.entries()) {
    const pane = parsePane(item, index);
    if (pane === null) {
      return null;
    }
    parsed.push(pane);
  }

  const visibleIds = parsed
    .slice(0, layoutCellCount(layout))
    .map((pane) => pane.id);
  if (!visibleIds.includes(activePaneId)) {
    return null;
  }

  return {
    layout,
    activePaneId,
    panes: parsed,
    sync: parseSync(value["sync"]),
  };
}

/** 由当前面板配置生成可持久化状态；调用方保证数量覆盖布局。 */
export function createWorkspaceState(
  layout: LayoutId,
  activePaneId: string,
  panes: readonly (Instrument & { id: string; interval: string })[],
  sync: WorkspaceSyncState,
): StoredWorkspaceState {
  return {
    layout,
    activePaneId,
    panes: panes.map((pane) => ({
      id: pane.id,
      market: pane.market,
      symbol: pane.symbol,
      interval: pane.interval,
    })),
    sync: { ...sync },
  };
}

/** 首次使用或缓存损坏时的默认工作区：单图 + 四个 slot 的周期阶梯。 */
export function defaultWorkspaceState(
  instrument: Instrument,
  interval: Interval,
): StoredWorkspaceState {
  const intervals = defaultPaneIntervals(interval, 4).filter(
    (item) => item !== interval,
  );
  return {
    layout: "1x1",
    activePaneId: PANE_IDS[0],
    panes: PANE_IDS.map((id, index) => ({
      id,
      market: instrument.market,
      symbol: instrument.symbol,
      interval: index === 0 ? interval : (intervals[index - 1] ?? interval),
    })),
    sync: { ...DEFAULT_WORKSPACE_SYNC },
  };
}
