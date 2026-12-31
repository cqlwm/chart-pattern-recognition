/** 主文件所需的页面元素查询表：选择器集中声明，缺失时立即抛出可读错误。 */

import { requireElementIn } from "./dom.ts";

export interface AppElements {
  form: HTMLFormElement;
  symbolInput: HTMLInputElement;
  intervalSelect: HTMLSelectElement;
  chartGrid: HTMLDivElement;
  chartHeader: HTMLDivElement;
  trendContainer: HTMLDivElement;
  trendReadout: HTMLDivElement;
  chartSymbol: HTMLSpanElement;
  chartInterval: HTMLSpanElement;
  chartMarket: HTMLSpanElement;
  chartModeBadge: HTMLElement;
  chartStatus: HTMLElement;
  chartStatusText: HTMLElement;
  viewSwitch: HTMLElement;
  trendControls: HTMLElement;
  trendPeriodInput: HTMLInputElement;
  trendMultipleInput: HTMLInputElement;
  trendIncompleteToggle: HTMLInputElement;
  trendJumpLatest: HTMLButtonElement;
  side: HTMLElement;
  appRoot: HTMLElement;
  panelWatchlist: HTMLElement;
  panelOverview: HTMLElement;
  panelConvergence: HTMLElement;
  panelSocial: HTMLElement;
  panelSpeed: HTMLElement;
  panelPatterns: HTMLElement;
  panelTrading: HTMLElement;
  panelReplay: HTMLElement;
  shareCardButton: HTMLButtonElement;
  shareCard: {
    root: HTMLElement;
    close: HTMLButtonElement;
    size: HTMLSelectElement;
    scope: HTMLSelectElement;
    template: HTMLSelectElement;
    title: HTMLInputElement;
    note: HTMLTextAreaElement;
    preview: HTMLCanvasElement;
    status: HTMLElement;
    download: HTMLButtonElement;
    copy: HTMLButtonElement;
    regenerate: HTMLButtonElement;
    submit: HTMLButtonElement;
  };
  addIndicatorButton: HTMLButtonElement;
  addStrategyButton: HTMLButtonElement;
  autoRefreshToggle: HTMLButtonElement;
  autoRefreshMenu: HTMLElement;
  autoRefreshOptions: HTMLButtonElement[];
  autoRefreshCountdown: HTMLElement;
  rangeToolButton: HTMLButtonElement;
  rangeHint: HTMLElement;
  rangeCapture: HTMLElement;
  rangeSelectionEl: HTMLElement;
  drawingToolbar: HTMLElement;
  drawingCapture: HTMLElement;
  drawingHint: HTMLElement;
  drawingVisibility: HTMLElement;
  confirmRoot: HTMLElement;
  confirmTitle: HTMLElement;
  confirmDesc: HTMLElement;
  confirmOk: HTMLButtonElement;
  confirmCancel: HTMLButtonElement;
  confirmBackdrop: HTMLElement;
  picker: {
    root: HTMLElement;
    tabIndicator: HTMLButtonElement;
    tabStrategy: HTMLButtonElement;
    search: HTMLInputElement;
    list: HTMLUListElement;
    empty: HTMLParagraphElement;
    close: HTMLButtonElement;
  };
  timeframeMenuRoot: HTMLElement;
  timeframeSummary: HTMLElement;
  timeframeList: HTMLElement;
  timeframeHint: HTMLElement;
  timeframeClose: HTMLButtonElement;
  timeframeCopy: HTMLButtonElement;
  floatingRoot: HTMLElement;
  floatingHead: HTMLElement;
  floatingSymbol: HTMLElement;
  floatingIntervalEl: HTMLElement;
  floatingRange: HTMLElement;
  floatingChartHost: HTMLElement;
  floatingStatus: HTMLElement;
  floatingIntervalSelect: HTMLSelectElement;
  floatingParentToggle: HTMLInputElement;
  floatingParentLabel: HTMLElement;
  floatingClose: HTMLButtonElement;
  floatingCount: HTMLElement;
  watchlist: {
    count: HTMLElement;
    head: HTMLElement;
    list: HTMLUListElement;
    empty: HTMLElement;
    add: HTMLButtonElement;
    refresh: HTMLButtonElement;
  };
  patterns: {
    search: HTMLInputElement;
    list: HTMLUListElement;
    count: HTMLSpanElement;
    empty: HTMLParagraphElement;
    strictness: HTMLInputElement;
    strictnessValue: HTMLElement;
  };
  sidePanel: {
    tradingToggle: HTMLButtonElement;
    rails: {
      overview: HTMLButtonElement;
      convergence: HTMLButtonElement;
      social: HTMLButtonElement;
      patterns: HTMLButtonElement;
      watchlist: HTMLButtonElement;
      speed: HTMLButtonElement;
      trading: HTMLButtonElement;
      replay: HTMLButtonElement;
    };
  };
  sideCloseButtons: HTMLButtonElement[];
  workspace: HTMLElement;
}

export function queryAppElements(root: Document = document): AppElements {
  const el = <T extends Element>(selector: string): T =>
    requireElementIn<T>(root, selector);
  return {
    form: el<HTMLFormElement>("#controls"),
    symbolInput: el<HTMLInputElement>("#symbol"),
    intervalSelect: el<HTMLSelectElement>("#interval-select"),
    chartGrid: el<HTMLDivElement>("#chart-grid"),
    chartHeader: el<HTMLDivElement>("#chart-header"),
    trendContainer: el<HTMLDivElement>("#trend-chart"),
    trendReadout: el<HTMLDivElement>("#trend-readout"),
    chartSymbol: el<HTMLSpanElement>("#chart-symbol"),
    chartInterval: el<HTMLSpanElement>("#chart-interval"),
    chartMarket: el<HTMLSpanElement>("#chart-market"),
    chartModeBadge: el<HTMLElement>("#chart-mode"),
    chartStatus: el<HTMLElement>("#chart-status"),
    chartStatusText: el<HTMLElement>("#chart-status-text"),
    viewSwitch: el<HTMLElement>("#view-switch"),
    trendControls: el<HTMLElement>("#trend-controls"),
    trendPeriodInput: el<HTMLInputElement>("#trend-period"),
    trendMultipleInput: el<HTMLInputElement>("#trend-multiple"),
    trendIncompleteToggle: el<HTMLInputElement>("#trend-incomplete"),
    trendJumpLatest: el<HTMLButtonElement>("#trend-jump-latest"),
    side: el<HTMLElement>("#side"),
    appRoot: el<HTMLElement>("#app"),
    panelWatchlist: el<HTMLElement>("#panel-watchlist"),
    panelOverview: el<HTMLElement>("#panel-overview"),
    panelConvergence: el<HTMLElement>("#panel-convergence"),
    panelSocial: el<HTMLElement>("#panel-social"),
    panelSpeed: el<HTMLElement>("#panel-speed"),
    panelPatterns: el<HTMLElement>("#panel-patterns"),
    panelTrading: el<HTMLElement>("#panel-trading"),
    panelReplay: el<HTMLElement>("#panel-replay"),
    shareCardButton: el<HTMLButtonElement>("#share-card"),
    shareCard: {
      root: el<HTMLElement>("#share-card-modal"),
      close: el<HTMLButtonElement>("#share-card-close"),
      size: el<HTMLSelectElement>("#share-card-size"),
      scope: el<HTMLSelectElement>("#share-card-scope"),
      template: el<HTMLSelectElement>("#share-card-template"),
      title: el<HTMLInputElement>("#share-card-title-input"),
      note: el<HTMLTextAreaElement>("#share-card-note"),
      preview: el<HTMLCanvasElement>("#share-card-preview"),
      status: el<HTMLElement>("#share-card-status"),
      download: el<HTMLButtonElement>("#share-card-download"),
      copy: el<HTMLButtonElement>("#share-card-copy"),
      regenerate: el<HTMLButtonElement>("#share-card-regenerate"),
      submit: el<HTMLButtonElement>("#share-card-submit"),
    },
    addIndicatorButton: el<HTMLButtonElement>("#add-indicator"),
    addStrategyButton: el<HTMLButtonElement>("#add-strategy"),
    autoRefreshToggle: el<HTMLButtonElement>("#auto-refresh-toggle"),
    autoRefreshMenu: el<HTMLElement>("#auto-refresh-menu"),
    autoRefreshOptions: Array.from(
      root.querySelectorAll<HTMLButtonElement>("[data-auto-refresh]"),
    ),
    autoRefreshCountdown: el<HTMLElement>("#auto-refresh-countdown"),
    rangeToolButton: el<HTMLButtonElement>("#range-tool"),
    rangeHint: el<HTMLElement>("#range-hint"),
    rangeCapture: el<HTMLElement>("#range-capture"),
    rangeSelectionEl: el<HTMLElement>("#range-selection"),
    drawingToolbar: el<HTMLElement>("#drawing-toolbar"),
    drawingCapture: el<HTMLElement>("#drawing-capture"),
    drawingHint: el<HTMLElement>("#drawing-hint"),
    drawingVisibility: el<HTMLElement>("#drawing-visibility"),
    confirmRoot: el<HTMLElement>("#confirm-modal"),
    confirmTitle: el<HTMLElement>("#confirm-title"),
    confirmDesc: el<HTMLElement>("#confirm-desc"),
    confirmOk: el<HTMLButtonElement>("#confirm-ok"),
    confirmCancel: el<HTMLButtonElement>("#confirm-cancel"),
    confirmBackdrop: el<HTMLElement>("#confirm-backdrop"),
    picker: {
      root: el<HTMLElement>("#picker"),
      tabIndicator: el<HTMLButtonElement>("#picker-tab-indicator"),
      tabStrategy: el<HTMLButtonElement>("#picker-tab-strategy"),
      search: el<HTMLInputElement>("#picker-search"),
      list: el<HTMLUListElement>("#picker-list"),
      empty: el<HTMLParagraphElement>("#picker-empty"),
      close: el<HTMLButtonElement>("#picker-close"),
    },
    timeframeMenuRoot: el<HTMLElement>("#timeframe-menu"),
    timeframeSummary: el<HTMLElement>("#timeframe-summary"),
    timeframeList: el<HTMLElement>("#timeframe-list"),
    timeframeHint: el<HTMLElement>("#timeframe-hint"),
    timeframeClose: el<HTMLButtonElement>("#timeframe-close"),
    timeframeCopy: el<HTMLButtonElement>("#timeframe-copy"),
    floatingRoot: el<HTMLElement>("#floating-chart"),
    floatingHead: el<HTMLElement>("#floating-head"),
    floatingSymbol: el<HTMLElement>("#floating-symbol"),
    floatingIntervalEl: el<HTMLElement>("#floating-interval"),
    floatingRange: el<HTMLElement>("#floating-range"),
    floatingChartHost: el<HTMLElement>("#floating-chart-canvas"),
    floatingStatus: el<HTMLElement>("#floating-status"),
    floatingIntervalSelect: el<HTMLSelectElement>("#floating-interval-select"),
    floatingParentToggle: el<HTMLInputElement>("#floating-parent-toggle"),
    floatingParentLabel: el<HTMLElement>("#floating-parent-label"),
    floatingClose: el<HTMLButtonElement>("#floating-close"),
    floatingCount: el<HTMLElement>("#floating-count"),
    watchlist: {
      count: el<HTMLElement>("#watchlist-count"),
      head: el<HTMLElement>("#watchlist-head"),
      list: el<HTMLUListElement>("#watchlist-list"),
      empty: el<HTMLElement>("#watchlist-empty"),
      add: el<HTMLButtonElement>("#watchlist-add"),
      refresh: el<HTMLButtonElement>("#watchlist-refresh"),
    },
    patterns: {
      search: el<HTMLInputElement>("#pattern-search"),
      list: el<HTMLUListElement>("#pattern-list"),
      count: el<HTMLSpanElement>("#pattern-count"),
      empty: el<HTMLParagraphElement>("#pattern-empty"),
      strictness: el<HTMLInputElement>("#pattern-strictness"),
      strictnessValue: el<HTMLElement>("#pattern-strictness-value"),
    },
    sidePanel: {
      tradingToggle: el<HTMLButtonElement>("#trading-toggle"),
      rails: {
        overview: el<HTMLButtonElement>("#rail-overview"),
        convergence: el<HTMLButtonElement>("#rail-convergence"),
        social: el<HTMLButtonElement>("#rail-social"),
        patterns: el<HTMLButtonElement>("#rail-patterns"),
        watchlist: el<HTMLButtonElement>("#rail-watchlist"),
        speed: el<HTMLButtonElement>("#rail-speed"),
        trading: el<HTMLButtonElement>("#rail-trading"),
        replay: el<HTMLButtonElement>("#rail-replay"),
      },
    },
    sideCloseButtons: Array.from(
      root.querySelectorAll<HTMLButtonElement>(".side-close"),
    ),
    workspace: el<HTMLElement>(".workspace"),
  };
}
