/** 交易台纯逻辑：格式化与图表 overlay 构建，便于零依赖 Node 断言。 */

import type { StrategyOverlay } from "./chart.ts";
import type {
  TradingCommand,
  TradingCommandAction,
  TradingCommandStatus,
  TradingEquityPoint,
  TradingExitReason,
  TradingOrderSide,
  TradingPosition,
  TradingPositionSide,
  TradingRun,
  TradingRunStatus,
} from "./tradingApi.ts";
import type {
  BacktestExitKind,
  BacktestOpenPosition,
  BacktestTrade,
} from "./types.ts";

export function formatPrice(value: number): string {
  if (!Number.isFinite(value)) {
    return "—";
  }
  const absolute = Math.abs(value);
  const digits = absolute >= 1000 ? 2 : absolute >= 1 ? 4 : absolute >= 0.01 ? 6 : 8;
  return value.toFixed(digits);
}

export function formatAmount(value: number): string {
  if (!Number.isFinite(value)) {
    return "—";
  }
  return value.toFixed(2);
}

export function formatQuantity(value: number): string {
  if (!Number.isFinite(value)) {
    return "—";
  }
  const absolute = Math.abs(value);
  const digits = absolute >= 1000 ? 0 : absolute >= 1 ? 4 : 6;
  return value.toFixed(digits);
}

export function formatSignedAmount(value: number): string {
  if (!Number.isFinite(value)) {
    return "—";
  }
  const rounded = Math.abs(value) < 0.005 ? 0 : value;
  return `${rounded > 0 ? "+" : ""}${rounded.toFixed(2)}`;
}

export function formatTradingTime(seconds: number | null): string {
  if (seconds === null || !Number.isFinite(seconds)) {
    return "—";
  }
  return `${new Date(seconds * 1000).toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

export function formatIsoTime(value: string | null): string {
  if (value === null || value === "") {
    return "—";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return `${date.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

export function formatRunStatus(status: TradingRunStatus): string {
  switch (status) {
    case "running":
      return "运行中";
    case "paused":
      return "已暂停";
    case "stopped":
      return "已停止";
    case "error":
      return "错误";
  }
}

export function formatPositionSide(side: TradingPositionSide): string {
  return side === "long" ? "多" : "空";
}

export function formatOrderSide(side: TradingOrderSide): string {
  return side === "buy" ? "买" : "卖";
}

export function formatCommandStatus(status: TradingCommandStatus): string {
  switch (status) {
    case "pending":
      return "待执行";
    case "running":
      return "执行中";
    case "succeeded":
      return "已完成";
    case "failed":
      return "失败";
  }
}

export function formatCommandAction(action: TradingCommandAction): string {
  switch (action) {
    case "pause":
      return "暂停";
    case "resume":
      return "恢复";
    case "close_all":
      return "全平";
    case "kill_switch":
      return "账户全平";
  }
}

/** 待执行/执行中的状态过渡文案；没有过渡命令时返回 null。 */
export function pendingTransitionLabel(
  commands: readonly TradingCommand[],
  runId: string,
): string | null {
  const command = commands.find(
    (item) =>
      item.run_id === runId &&
      (item.status === "pending" || item.status === "running"),
  );
  if (command === undefined) {
    return null;
  }
  switch (command.action) {
    case "pause":
      return "暂停中";
    case "resume":
      return "恢复中";
    case "close_all":
    case "kill_switch":
      return "全平中";
  }
}

export interface RunMetrics {
  realized: number;
  fees: number;
  closedCount: number;
  winRate: number | null;
}

/** 运行级汇总：只统计已平仓的已实现盈亏与胜率。 */
export function summarizeRunPositions(
  positions: readonly TradingPosition[],
): RunMetrics {
  const closed = positions.filter((position) => position.status === "closed");
  const realized = closed.reduce(
    (total, position) => total + position.realized_pnl,
    0,
  );
  const fees = positions.reduce(
    (total, position) => total + position.fees,
    0,
  );
  const wins = closed.filter((position) => position.realized_pnl > 0).length;
  return {
    realized,
    fees,
    closedCount: closed.length,
    winRate: closed.length === 0 ? null : wins / closed.length,
  };
}

/** 权益曲线的 SVG path；少于两个点返回 null。 */
export function buildEquitySparkline(
  points: readonly TradingEquityPoint[],
  width = 280,
  height = 64,
): string | null {
  if (points.length < 2) {
    return null;
  }
  const values = points.map((point) => point.equity);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min;
  const padding = 4;
  const innerWidth = width - padding * 2;
  const innerHeight = height - padding * 2;
  const coordinates = points.map((point, index) => {
    const x = padding + (index / (points.length - 1)) * innerWidth;
    const y =
      span <= 1e-9
        ? padding + innerHeight / 2
        : padding + (1 - (point.equity - min) / span) * innerHeight;
    return `${x.toFixed(2)},${y.toFixed(2)}`;
  });
  return `M${coordinates.join(" L")}`;
}

/** 交易出场原因 → 图表 marker 的 exit_kind；command/reconcile 归入 signal。 */
export function mapExitKind(reason: TradingExitReason | null): BacktestExitKind {
  switch (reason) {
    case "stop":
      return "stop";
    case "target":
      return "target";
    case "timeout":
      return "timeout";
    case "reverse":
      return "reverse";
    case "signal":
    case "command":
    case "reconcile":
    case null:
      return "signal";
  }
}

export function runRealizedPnl(
  positions: readonly TradingPosition[],
  runId: string,
): number {
  return positions
    .filter((position) => position.run_id === runId && position.status === "closed")
    .reduce((total, position) => total + position.realized_pnl, 0);
}

/**
 * 只保留当前图表标的的持仓：订单标记不能画到别的 symbol 上。
 */
export function chartScopePositions(
  positions: readonly TradingPosition[],
  instrument: { market: string; symbol: string } | null,
): TradingPosition[] {
  if (instrument === null) {
    return [...positions];
  }
  return positions.filter(
    (position) =>
      position.market === instrument.market &&
      position.symbol === instrument.symbol,
  );
}

/**
 * 图表可见的运行过滤：默认全部显示，只有显式关闭的 run 被排除。
 */
export function visibleChartPositions(
  positions: readonly TradingPosition[],
  hiddenRunIds: ReadonlySet<string>,
): TradingPosition[] {
  if (hiddenRunIds.size === 0) {
    return [...positions];
  }
  return positions.filter((position) => !hiddenRunIds.has(position.run_id));
}

/** 解析「图表标记」开关的本地存储；损坏数据按全部可见处理。 */
export function parseHiddenChartRuns(raw: string | null): Set<string> {
  if (raw === null) {
    return new Set();
  }
  try {
    const value: unknown = JSON.parse(raw);
    if (!Array.isArray(value)) {
      return new Set();
    }
    return new Set(
      value.filter((item): item is string => typeof item === "string"),
    );
  } catch {
    return new Set();
  }
}

/**
 * 把交易持仓转成图表 overlay：已平仓画入/出场 marker，未平仓画持仓 marker。
 * `nowSeconds` 可注入，便于测试。
 */
export function buildTradingOverlay(
  positions: readonly TradingPosition[],
  runs: readonly TradingRun[],
  nowSeconds: number = Math.floor(Date.now() / 1000),
): StrategyOverlay | null {
  if (positions.length === 0) {
    return null;
  }
  const runInterval = new Map(runs.map((run) => [run.id, run.interval]));
  const trades: BacktestTrade[] = [];
  const openPositions: BacktestOpenPosition[] = [];

  for (const position of positions) {
    if (position.status === "closed") {
      if (position.exit_time === null || position.exit_price === null) {
        continue;
      }
      trades.push({
        number: trades.length + 1,
        entry_time: position.entry_time,
        exit_time: position.exit_time,
        direction: position.position_side === "long" ? 1 : -1,
        entry: position.entry_price,
        exit: position.exit_price,
        bars: 0,
        net: position.realized_pnl,
        pnl_u: 0,
        cumulative_net: 0,
        duration_seconds: Math.max(0, position.exit_time - position.entry_time),
        mfe: 0,
        mae: 0,
        mfe_pct: 0,
        mae_pct: 0,
        mfe_r: null,
        mae_r: null,
        r_net: null,
        capture: null,
        giveback_r: null,
        bars_to_mfe: null,
        bars_to_mae: null,
        path_shape: "flat",
        exit_kind: mapExitKind(position.exit_reason),
      });
      continue;
    }
    const interval = runInterval.get(position.run_id);
    const step = interval === "4h" ? 14_400 : 3_600;
    const latest = Math.floor(nowSeconds / step) * step;
    openPositions.push({
      entry_time: position.entry_time,
      last_time: Math.max(latest, position.entry_time),
      direction: position.position_side === "long" ? 1 : -1,
      entry: position.entry_price,
      last: position.entry_price,
      bars: 0,
      mfe: 0,
      mae: 0,
      net: position.unrealized ?? 0,
      pnl_u: 0,
    });
  }

  return {
    key: "trading",
    color: "#4c9aff",
    trades,
    openPositions,
    visible: true,
  };
}
