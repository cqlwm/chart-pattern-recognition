import type {
  TradingCommand,
  TradingPosition,
  TradingRun,
} from "./tradingApi.ts";
import {
  buildEquitySparkline,
  buildTradingOverlay,
  chartScopePositions,
  formatCommandAction,
  formatCommandStatus,
  formatIsoTime,
  formatSignedAmount,
  mapExitKind,
  parseHiddenChartRuns,
  pendingTransitionLabel,
  runRealizedPnl,
  summarizeRunPositions,
  visibleChartPositions,
} from "./tradingFormat.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(`tradingFormat: ${message}`);
  }
}

function position(overrides: Partial<TradingPosition> = {}): TradingPosition {
  return {
    id: "pos_1",
    account_id: "acct_1",
    run_id: "run_1",
    market: "usdm",
    symbol: "BTCUSDT",
    position_side: "long",
    quantity: 1,
    entry_price: 100,
    entry_time: 1_000,
    status: "open",
    exit_price: null,
    exit_time: null,
    exit_reason: null,
    realized_pnl: 0,
    fees: 0.1,
    unrealized: 2.5,
    created_at: "2026-01-01T00:00:00+00:00",
    updated_at: "2026-01-01T00:00:00+00:00",
    ...overrides,
  };
}

function run(overrides: Partial<TradingRun> = {}): TradingRun {
  return {
    id: "run_1",
    account_id: "acct_1",
    strategy_id: "alpha_breakout_no_overlap",
    strategy_version: "2.1.0",
    market: "usdm",
    symbol: "BTCUSDT",
    interval: "1h",
    params: {},
    per_order_notional: 100,
    qty_step: 0.001,
    min_notional: 5,
    fee: 0.0005,
    slippage: 0.0002,
    max_bars: 50_000,
    status: "running",
    desired_state: "running",
    last_bar_time: 1_000,
    last_error: null,
    online: true,
    created_at: "2026-01-01T00:00:00+00:00",
    updated_at: "2026-01-01T00:00:00+00:00",
    ...overrides,
  };
}

function command(overrides: Partial<TradingCommand> = {}): TradingCommand {
  return {
    id: "cmd_1",
    account_id: "acct_1",
    run_id: "run_1",
    action: "resume",
    status: "pending",
    result: null,
    idempotency_key: null,
    requested_at: "2026-01-01T00:00:00+00:00",
    started_at: null,
    finished_at: null,
    ...overrides,
  };
}

// 1. 出场原因映射
{
  assert(mapExitKind("stop") === "stop", "stop 应映射为 stop");
  assert(mapExitKind("target") === "target", "target 应映射为 target");
  assert(mapExitKind("command") === "signal", "command 应归入 signal");
  assert(mapExitKind(null) === "signal", "null 应归入 signal");
}

// 2. 金额格式化
{
  assert(formatSignedAmount(1.2) === "+1.20", "正数应带 + 号");
  assert(formatSignedAmount(-0.001) === "0.00", "接近 0 不应显示负号");
  assert(formatSignedAmount(0) === "0.00", "零值格式");
}

// 3. 运行已实现盈亏
{
  const positions = [
    position({ status: "closed", realized_pnl: 12.5, exit_time: 2_000, exit_price: 110 }),
    position({ id: "pos_2", realized_pnl: 99, status: "open" }),
  ];
  assert(runRealizedPnl(positions, "run_1") === 12.5, "只统计已平仓");
}

// 4. 空持仓不产生 overlay
{
  assert(buildTradingOverlay([], []) === null, "空持仓应返回 null");
}

// 5. 已平仓与未平仓都进入 overlay
{
  const now = 1_760_000_000;
  const overlay = buildTradingOverlay(
    [
      position({
        status: "closed",
        realized_pnl: 12.5,
        exit_time: 3_600,
        exit_price: 110,
        exit_reason: "target",
      }),
      position({ id: "pos_2", entry_time: 7_200, unrealized: 2.5 }),
    ],
    [run()],
    now,
  );
  assert(overlay !== null, "有持仓应产生 overlay");
  assert(overlay?.trades.length === 1, "已平仓应进入 trades");
  assert(overlay?.trades[0]?.exit_kind === "target", "已平仓 exit_kind");
  assert(overlay?.openPositions.length === 1, "未平仓应进入 openPositions");
  assert(
    overlay?.openPositions[0]?.last_time === Math.floor(now / 3_600) * 3_600,
    "未平仓 last_time 应按小时对齐",
  );
}

// 6. 运行级汇总：只统计已平仓
{
  const metrics = summarizeRunPositions([
    position({ status: "closed", realized_pnl: 10, fees: 0.5 }),
    position({ status: "closed", realized_pnl: -4, fees: 0.3 }),
    position({ status: "open", realized_pnl: 0, fees: 0.2 }),
  ]);
  assert(metrics.realized === 6, "已实现盈亏应只统计已平仓");
  assert(metrics.closedCount === 2, "平仓笔数");
  assert(metrics.winRate === 0.5, "胜率应为 1/2");
  assert(Math.abs(metrics.fees - 1) < 1e-9, "手续费应包含全部持仓");
}

// 7. 权益 sparkline 与命令格式化
{
  const path = buildEquitySparkline(
    [
      { ts: 1, balance: 100, margin_used: 0, unrealized: 0, equity: 100 },
      { ts: 2, balance: 100, margin_used: 0, unrealized: 5, equity: 105 },
    ],
    100,
    40,
  );
  assert(path !== null && path.startsWith("M"), "两点权益应生成 path");
  assert(
    buildEquitySparkline(
      [{ ts: 1, balance: 100, margin_used: 0, unrealized: 0, equity: 100 }],
      100,
      40,
    ) === null,
    "单点不应生成 path",
  );
  assert(formatCommandStatus("pending") === "待执行", "pending 文案");
  assert(formatCommandAction("close_all") === "全平", "close_all 文案");
  assert(formatIsoTime("2026-01-01T00:00:00+00:00").startsWith("2026-01-01"), "ISO 时间");
}

// 8. 待执行命令合并为单一过渡状态
{
  assert(
    pendingTransitionLabel([command({ action: "resume" })], "run_1") === "恢复中",
    "恢复命令应显示恢复中",
  );
  assert(
    pendingTransitionLabel([command({ action: "pause" })], "run_1") === "暂停中",
    "暂停命令应显示暂停中",
  );
  assert(
    pendingTransitionLabel([command({ action: "close_all" })], "run_1") === "全平中",
    "全平命令应显示全平中",
  );
  assert(
    pendingTransitionLabel([command({ status: "succeeded" })], "run_1") === null,
    "已结束命令不应显示过渡状态",
  );
  assert(pendingTransitionLabel([], "run_1") === null, "没有命令返回 null");
}

// 9. 图表订单标记开关：按运行过滤持仓
{
  const positions = [
    position({ id: "pos_1", run_id: "run_1" }),
    position({ id: "pos_2", run_id: "run_2" }),
  ];
  assert(
    visibleChartPositions(positions, new Set()).length === 2,
    "默认全部运行都显示",
  );
  const shown = visibleChartPositions(positions, new Set(["run_1"]));
  assert(
    shown.length === 1 && shown[0]?.run_id === "run_2",
    "只保留未隐藏运行的持仓",
  );
  assert(
    parseHiddenChartRuns('["run_1"]').has("run_1"),
    "应从本地存储恢复隐藏运行",
  );
  assert(parseHiddenChartRuns("not-json").size === 0, "损坏数据回退为全部显示");
  assert(parseHiddenChartRuns('{"run_1":true}').size === 0, "非数组回退为空");
  assert(
    parseHiddenChartRuns('[1,"run_2",null]').size === 1,
    "只接受字符串运行 id",
  );
  assert(
    chartScopePositions(positions, { market: "usdm", symbol: "BTCUSDT" })
      .length === 2,
    "同标的持仓全部保留",
  );
  assert(
    chartScopePositions(positions, { market: "usdm", symbol: "ETHUSDT" })
      .length === 0,
    "不同标的持仓全部过滤",
  );
  assert(
    chartScopePositions(positions, null).length === 2,
    "未指定标的不筛选",
  );
}

console.log("tradingFormat: 9 checks passed");
