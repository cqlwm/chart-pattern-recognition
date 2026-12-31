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
    tabAnalysis: requireElement<HTMLButtonElement>("#results-tab-analysis"),
    tabPath: requireElement<HTMLButtonElement>("#results-tab-path"),
    tabResearch: requireElement<HTMLButtonElement>("#results-tab-research"),
    overviewPane: requireElement<HTMLElement>("#results-overview"),
    tradesPane: requireElement<HTMLElement>("#results-trades"),
    analysisPane: requireElement<HTMLElement>("#results-analysis"),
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
    viewPerformance: requireElement<HTMLButtonElement>(
      "#backtest-view-performance",
    ),
    viewDrawdown: requireElement<HTMLButtonElement>("#backtest-view-drawdown"),
    unitUsd: requireElement<HTMLButtonElement>("#backtest-unit-usd"),
    unitPct: requireElement<HTMLButtonElement>("#backtest-unit-pct"),
    legendStrategy: requireElement<HTMLInputElement>(
      "#backtest-legend-strategy",
    ),
    legendBenchmark: requireElement<HTMLInputElement>(
      "#backtest-legend-benchmark",
    ),
    legendMargin: requireElement<HTMLInputElement>("#backtest-legend-margin"),
    summaryHost: requireElement<HTMLElement>("#backtest-summary"),
    mainChartTitle: requireElement<HTMLElement>("#backtest-main-chart-title"),
    mainChartNote: requireElement<HTMLElement>("#backtest-main-chart-note"),
    mainChartHost: requireElement<HTMLElement>("#backtest-main-chart"),
    metricTabDetail: requireElement<HTMLButtonElement>("#backtest-metric-detail"),
    metricTabPeriodical: requireElement<HTMLButtonElement>(
      "#backtest-metric-periodical",
    ),
    metricTabBenchmark: requireElement<HTMLButtonElement>(
      "#backtest-metric-benchmark",
    ),
    metricTabMargin: requireElement<HTMLButtonElement>("#backtest-metric-margin"),
    metricTabGrowth: requireElement<HTMLButtonElement>("#backtest-metric-growth"),
    metricPanelHost: requireElement<HTMLElement>("#backtest-metric-panel"),
    tradesHost: requireElement<HTMLTableSectionElement>("#backtest-trades"),
    tradesEmpty: requireElement<HTMLElement>("#backtest-trades-empty"),
    exportCsv: requireElement<HTMLButtonElement>("#backtest-export-csv"),
    exportJson: requireElement<HTMLButtonElement>("#backtest-export-json"),
    note: requireElement<HTMLElement>("#backtest-note"),
    closeButton: requireElement<HTMLButtonElement>("#results-close"),
    onSelectStrategy: hooks.onSelectStrategy,
    onSelectTrade: hooks.onSelectTrade,
    onClose: hooks.onClose,
  });
}
