/** 图表模式视图：标题/状态栏、趋势渲染与时间/趋势容器显隐。 */

import {
  trendChartStatus,
  type ChartStatusTone,
} from "./chartStatus.ts";
import type { ChartPane } from "./chartWorkspace.ts";
import { displayAlias, marketLabel } from "./instrument.ts";
import type { ChartMode, TrendParams } from "./prefs.ts";
import type { ChartResponse, TrendBarsResponse } from "./types.ts";

const STALE_ERROR_FALLBACK = "行情源不可用，当前显示缓存数据。";

export interface TrendChartPort {
  setVisible(visible: boolean): void;
  render(
    data: TrendBarsResponse,
    showIncomplete: boolean,
    resetView: boolean,
  ): void;
}

export interface ChartModeElements {
  body: HTMLElement;
  chartGrid: HTMLElement;
  chartHeader: HTMLElement;
  trendContainer: HTMLElement;
  trendReadout: HTMLElement;
  chartSymbol: HTMLElement;
  chartInterval: HTMLElement;
  chartMarket: HTMLElement;
  chartModeBadge: HTMLElement;
  chartStatus: HTMLElement;
  chartStatusText: HTMLElement;
  viewSwitch: HTMLElement;
  trendControls: HTMLElement;
  trendPeriodInput: HTMLInputElement;
  trendMultipleInput: HTMLInputElement;
  trendIncompleteToggle: HTMLInputElement;
  trendJumpLatest: HTMLButtonElement;
}

export interface ChartModeFeedbackPort {
  showError(message: string): void;
  hideError(): void;
}

export interface ChartModeHost {
  isTrendMode(): boolean;
  visiblePanes(): readonly ChartPane[];
  feedback: ChartModeFeedbackPort;
  setDrawingEnabled(enabled: boolean): void;
  closeLayoutMenu(): void;
  cancelRangeSelection(): void;
  clearAllSelection(): void;
  closeAddMenu(): void;
  hideResults(): void;
  showEmptySidePanel(): void;
  requestFrame(callback: () => void): void;
  createTrendView(): TrendChartPort;
}

export class ChartModeUi {
  private readonly elements: ChartModeElements;
  private readonly host: ChartModeHost;
  private trendView: TrendChartPort | null = null;

  constructor(elements: ChartModeElements, host: ChartModeHost) {
    this.elements = elements;
    this.host = host;
  }

  syncTrendHeader(data: TrendBarsResponse): void {
    const { chartSymbol, chartInterval, chartMarket } = this.elements;
    chartSymbol.textContent = displayAlias(data);
    chartInterval.textContent = data.interval;
    chartMarket.textContent = marketLabel(data.market);
    const status = trendChartStatus(data);
    this.setStatus(status.text, status.tone);
    this.syncStaleNotice(data.stale, data.warning);
  }

  /** 时间图状态已下放到每个面板头部；活动面板只负责错误条显隐。 */
  syncTimeHeader(data: ChartResponse): void {
    this.syncStaleNotice(data.stale, data.warning);
  }

  /** 更新趋势图头部状态点与文案（加载中、失败或段数统计）。 */
  setStatus(text: string, tone: ChartStatusTone = "ok"): void {
    const { chartStatus, chartStatusText } = this.elements;
    chartStatusText.textContent = text;
    chartStatus.classList.toggle("busy", tone === "busy");
    chartStatus.classList.toggle("error", tone === "error");
  }

  renderTrend(
    data: TrendBarsResponse,
    params: TrendParams,
    resetView: boolean,
  ): void {
    if (!this.host.isTrendMode()) {
      return;
    }
    const view = this.ensureTrendView();
    view.setVisible(true);
    view.render(data, params.showIncomplete, resetView);
  }

  applyTrendInputs(params: TrendParams): void {
    const { trendPeriodInput, trendMultipleInput, trendIncompleteToggle } =
      this.elements;
    trendPeriodInput.value = String(params.period);
    trendMultipleInput.value = String(params.multiple);
    trendIncompleteToggle.checked = params.showIncomplete;
  }

  applyModeUi(mode: ChartMode): void {
    const trend = mode === "trend";
    const {
      body,
      trendControls,
      chartModeBadge,
      chartHeader,
      chartGrid,
      trendContainer,
      trendReadout,
      trendJumpLatest,
      viewSwitch,
    } = this.elements;
    body.classList.toggle("trend-mode", trend);
    trendControls.hidden = !trend;
    chartModeBadge.hidden = !trend;
    chartHeader.hidden = !trend;
    chartGrid.hidden = trend;
    trendContainer.hidden = !trend;
    trendReadout.hidden = !trend;
    if (!trend) {
      trendJumpLatest.hidden = true;
    }
    for (const button of viewSwitch.querySelectorAll<HTMLButtonElement>(
      "button",
    )) {
      button.classList.toggle("active", button.dataset["view"] === mode);
    }
    for (const pane of this.host.visiblePanes()) {
      pane.view.setInteractionEnabled(!trend);
    }
    this.host.setDrawingEnabled(!trend);
    if (trend) {
      this.host.closeLayoutMenu();
      this.host.cancelRangeSelection();
      this.host.clearAllSelection();
      this.host.closeAddMenu();
      this.host.hideResults();
      this.host.showEmptySidePanel();
      this.ensureTrendView().setVisible(true);
    } else {
      this.host.requestFrame(() => {
        for (const pane of this.host.visiblePanes()) {
          pane.view.refreshLayout();
        }
      });
    }
  }

  /** 缺失 stale 信息时仍以状态栏与错误条同时提示，避免静默展示旧 K 线。 */
  private syncStaleNotice(stale: boolean, warning: string | null): void {
    if (stale) {
      this.host.feedback.showError(warning ?? STALE_ERROR_FALLBACK);
    } else {
      this.host.feedback.hideError();
    }
  }

  private ensureTrendView(): TrendChartPort {
    if (this.trendView === null) {
      this.trendView = this.host.createTrendView();
    }
    return this.trendView;
  }
}
