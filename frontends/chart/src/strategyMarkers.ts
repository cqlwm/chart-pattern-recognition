/** 策略回测 marker 的纯函数：已平仓交易 + 帧末未平仓持仓。 */

import type { SeriesMarker, Time, UTCTimestamp } from "lightweight-charts";

import type { BacktestOpenPosition, BacktestTrade } from "./types.ts";

export interface StrategyMarkerOverlay {
  color: string;
  trades: readonly BacktestTrade[];
  openPositions: readonly BacktestOpenPosition[];
  visible: boolean;
}

const TRADE_BASE_ALPHA = "99";
const TRADE_DIMMED_ALPHA = "4D";
const HOLDING_COLOR = "#f59e0b";

/** 回测标记始终比交易台圆标淡：未选中 60%，有选中笔时其余 30%。 */
function tradeColor(color: string, selected: boolean, dimmed: boolean): string {
  if (selected) {
    return color;
  }
  return `${color}${dimmed ? TRADE_DIMMED_ALPHA : TRADE_BASE_ALPHA}`;
}

function entryMarker(
  time: number,
  direction: number,
  selected: boolean,
  dimmed: boolean,
  color: string,
): SeriesMarker<Time> {
  const long = direction >= 0;
  return {
    time: time as UTCTimestamp,
    position: long ? "belowBar" : "aboveBar",
    shape: long ? "arrowUp" : "arrowDown",
    color: tradeColor(color, selected, dimmed),
    text: selected ? "入" : long ? "多" : "空",
    ...(selected ? { size: 2 } : {}),
  };
}

function holdingMarker(
  time: number,
  direction: number,
  selected: boolean,
  dimmed: boolean,
): SeriesMarker<Time> {
  const long = direction >= 0;
  return {
    time: time as UTCTimestamp,
    position: long ? "aboveBar" : "belowBar",
    shape: "circle",
    color: tradeColor(HOLDING_COLOR, selected, dimmed),
    text: "持",
    size: 2,
  };
}

function closedTradeMarkers(
  trade: BacktestTrade,
  selected: boolean,
  dimmed: boolean,
  hasExit: boolean,
  color: string,
): SeriesMarker<Time>[] {
  const long = trade.direction >= 0;
  const markers: SeriesMarker<Time>[] = [
    entryMarker(trade.entry_time, trade.direction, selected, dimmed, color),
  ];
  if (hasExit) {
    markers.push({
      time: trade.exit_time as UTCTimestamp,
      position: long ? "aboveBar" : "belowBar",
      shape: "square",
      color: tradeColor(color, selected, dimmed),
      ...(selected ? { size: 2, text: "出" } : {}),
    });
  }
  return markers;
}

/**
 * 已平仓交易画「入/出」，帧末未平仓持仓画「入 + 持」。
 *
 * `exit_kind === "open"` 的成交只是引擎按最后收盘做的估值，不是真实出场，
 * 因此完全交给 `openPositions` 渲染，避免同一个持仓出现伪造的出场方块。
 */
export function buildStrategyMarkers(
  overlays: readonly StrategyMarkerOverlay[],
  barTimes: ReadonlySet<number>,
  selectedTrade: BacktestTrade | null,
): SeriesMarker<Time>[] {
  const selectedPresent =
    selectedTrade !== null && barTimes.has(selectedTrade.entry_time);
  const markers: SeriesMarker<Time>[] = [];

  for (const overlay of overlays) {
    if (!overlay.visible) {
      continue;
    }
    for (const trade of overlay.trades) {
      if (trade.exit_kind === "open" || !barTimes.has(trade.entry_time)) {
        continue;
      }
      const selected = trade === selectedTrade;
      markers.push(
        ...closedTradeMarkers(
          trade,
          selected,
          selectedPresent && !selected,
          barTimes.has(trade.exit_time),
          overlay.color,
        ),
      );
    }
    for (const position of overlay.openPositions) {
      const selected =
        selectedTrade !== null &&
        selectedTrade.exit_kind === "open" &&
        selectedTrade.entry_time === position.entry_time &&
        selectedTrade.direction === position.direction;
      const dimmed = selectedPresent && !selected;
      if (barTimes.has(position.entry_time)) {
        markers.push(
          entryMarker(
            position.entry_time,
            position.direction,
            selected,
            dimmed,
            overlay.color,
          ),
        );
      }
      if (barTimes.has(position.last_time)) {
        markers.push(
          holdingMarker(position.last_time, position.direction, selected, dimmed),
        );
      }
    }
  }

  return markers;
}
