/** 策略结果抽屉装配：集中查询结果面板元素并构造视图。 */

import { requireElement } from "./dom.ts";
import { StrategyResultsView } from "./strategyResults.ts";
import type { BacktestTrade } from "./types.ts";

export interface ResultsPanelHooks {
  onSelectStrategy: (id: string) => void;
  onSelectTrade: (trade: BacktestTrade) => void;
  onClose: () => void;
}

export function createResultsPanel(
  hooks: ResultsPanelHooks,
): StrategyResultsView {
  return new StrategyResultsView({
    root: requireElement<HTMLElement>("#strategy-results"),
    name: requireElement<HTMLElement>("#results-name"),
    windowLabel: requireElement<HTMLElement>("#results-window"),
    statusBadge: requireElement<HTMLElement>("#results-status-badge"),
    tabsHost: requireElement<HTMLElement>("#results-strategy-tabs"),
    status: requireElement<HTMLElement>("#results-status"),
    tabOverview: requireElement<HTMLButtonElement>("#results-tab-overview"),
    tabTrades: requireElement<HTMLButtonElement>("#results-tab-trades"),
    tabPath: requireElement<HTMLButtonElement>("#results-tab-path"),
    tabResearch: requireElement<HTMLButtonElement>("#results-tab-research"),
    overviewPane: requireElement<HTMLElement>("#results-overview"),
    tradesPane: requireElement<HTMLElement>("#results-trades"),
    pathPane: requireElement<HTMLElement>("#results-path"),
    researchPane: requireElement<HTMLElement>("#results-research"),
    researchWarning: requireElement<HTMLElement>("#research-warning"),
    researchRunFacts: requireElement<HTMLElement>("#research-run-facts"),
    researchLedgerFacts: requireElement<HTMLElement>("#research-ledger-facts"),
    researchProgress: requireElement<HTMLElement>("#research-progress"),
    researchProgressFill: requireElement<HTMLElement>(
      "#research-progress-fill",
    ),
    researchProgressLabel: requireElement<HTMLElement>(
      "#research-progress-label",
    ),
    researchSpec: requireElement<HTMLElement>("#research-spec"),
    researchCopy: requireElement<HTMLButtonElement>("#research-copy"),
    researchHistoryBody: requireElement<HTMLTableSectionElement>(
      "#research-history-body",
    ),
    researchHistoryEmpty: requireElement<HTMLElement>("#research-history-empty"),
    researchHistoryCount: requireElement<HTMLElement>("#research-history-count"),
    expandButton: requireElement<HTMLButtonElement>("#results-expand"),
    metricsHost: requireElement<HTMLElement>("#backtest-metrics"),
    waterfallHost: requireElement<HTMLElement>("#backtest-waterfall"),
    costNote: requireElement<HTMLElement>("#backtest-cost-note"),
    outcomeHost: requireElement<HTMLElement>("#backtest-outcome"),
    outcomeNote: requireElement<HTMLElement>("#backtest-outcome-note"),
    directionsHost: requireElement<HTMLElement>("#backtest-directions"),
    directionsNote: requireElement<HTMLElement>("#backtest-directions-note"),
    equityHost: requireElement<HTMLElement>("#backtest-equity"),
    equityNote: requireElement<HTMLElement>("#backtest-equity-note"),
    tradesHost: requireElement<HTMLTableSectionElement>("#backtest-trades"),
    tradesEmpty: requireElement<HTMLElement>("#backtest-trades-empty"),
    note: requireElement<HTMLElement>("#backtest-note"),
    closeButton: requireElement<HTMLButtonElement>("#results-close"),
    onSelectStrategy: hooks.onSelectStrategy,
    onSelectTrade: hooks.onSelectTrade,
    onClose: hooks.onClose,
  });
}
