/** 回测交易清单的行模型：已平仓成交 + 帧末未平仓持仓。 */

import type {
  BacktestOpenPosition,
  BacktestResponse,
  BacktestTrade,
} from "./types.ts";

export interface TradeRow {
  trade: BacktestTrade;
  number: number;
}

/** 把帧末持仓映射成 `exit_kind=open` 的展示用成交；不进入统计。 */
export function openPositionAsTrade(
  position: BacktestOpenPosition,
): BacktestTrade {
  return {
    number: 0,
    entry_time: position.entry_time,
    exit_time: position.last_time,
    direction: position.direction,
    entry: position.entry,
    exit: position.last,
    bars: position.bars,
    net: position.net,
    pnl_u: position.pnl_u,
    cumulative_net: 0,
    duration_seconds: Math.max(0, position.last_time - position.entry_time),
    mfe: position.mfe,
    mae: position.mae,
    mfe_pct: position.mfe,
    mae_pct: position.mae,
    mfe_r: null,
    mae_r: null,
    r_net: null,
    capture: null,
    giveback_r: null,
    bars_to_mfe: null,
    bars_to_mae: null,
    path_shape: "flat",
    exit_kind: "open",
  };
}

/**
 * 交易清单按时间正序编号（使用后端返回的全量序号，兼容 2000 笔截断）；
 * 帧末未平仓持仓追加在末尾，序号接在最后一条之后。
 *
 * `MARK_OPEN` 策略会把帧末持仓按最后收盘估值后放进 `trades`，此时
 * `open_positions` 只用于图表 marker，不能再追加一行，否则同一持仓出现两次。
 */
export function buildTradeRows(
  run: Pick<BacktestResponse, "trades" | "open_positions">,
): TradeRow[] {
  const represented = new Set(
    run.trades
      .filter((trade) => trade.exit_kind === "open")
      .map((trade) => `${trade.entry_time}:${trade.direction}`),
  );
  const rows: TradeRow[] = run.trades.map((trade) => ({
    trade,
    number: trade.number,
  }));

  for (const position of run.open_positions) {
    const key = `${position.entry_time}:${position.direction}`;
    if (represented.has(key)) {
      continue;
    }
    represented.add(key);
    const lastNumber = rows[rows.length - 1]?.number ?? 0;
    const trade = openPositionAsTrade(position);
    trade.number = lastNumber + 1;
    rows.push({ trade, number: trade.number });
  }

  return rows;
}
