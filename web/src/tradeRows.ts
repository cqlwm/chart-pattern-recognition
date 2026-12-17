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
    entry_time: position.entry_time,
    exit_time: position.last_time,
    direction: position.direction,
    entry: position.entry,
    exit: position.last,
    bars: position.bars,
    net: position.net,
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
 * 交易清单按时间正序编号；帧末未平仓持仓追加在末尾。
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
  const rows: TradeRow[] = run.trades.map((trade, index) => ({
    trade,
    number: index + 1,
  }));

  for (const position of run.open_positions) {
    const key = `${position.entry_time}:${position.direction}`;
    if (represented.has(key)) {
      continue;
    }
    represented.add(key);
    rows.push({
      trade: openPositionAsTrade(position),
      number: rows.length + 1,
    });
  }

  return rows;
}
