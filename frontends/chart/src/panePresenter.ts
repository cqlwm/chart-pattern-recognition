/** 单面板数据渲染：只更新 pane 自身状态与视图，不触碰活动面板全局状态。 */

import type { ChartQuery } from "./api.ts";
import { timeChartStatus } from "./chartStatus.ts";
import type { ChartPane } from "./chartWorkspace.ts";
import { chartScopeKey, createStudyWorkspace } from "./studyWorkspace.ts";
import type { ChartResponse } from "./types.ts";

export interface PanePresentationHost {
  /** pane 字段更新完成、指标与 study 刷新之前调用，供活动上下文同步。 */
  onPaneUpdated?: (pane: ChartPane, data: ChartResponse) => void;
  applyIndicators: (pane: ChartPane) => void;
  syncStudies: (
    pane: ChartPane,
    data: ChartResponse,
    query: ChartQuery,
  ) => void;
}

export class PanePresenter {
  private readonly host: PanePresentationHost;

  constructor(host: PanePresentationHost) {
    this.host = host;
  }

  /**
   * 把一份行情数据应用到单个面板。
   * 返回是否与面板原数据同标的、同周期（用于活动面板保留形态选中）。
   */
  apply(pane: ChartPane, data: ChartResponse, query: ChartQuery): boolean {
    const nextScopeKey = chartScopeKey(query);
    if (pane.query === null || chartScopeKey(pane.query) !== nextScopeKey) {
      pane.studyAbort?.abort();
      pane.studyAbort = null;
      pane.studyWorkspace = createStudyWorkspace();
    }
    pane.query = query;
    const sameScope =
      pane.data !== null &&
      pane.data.market === data.market &&
      pane.data.symbol === data.symbol &&
      pane.data.interval === data.interval;

    pane.view.render(data);
    pane.data = data;
    pane.instrument = { market: data.market, symbol: data.symbol };
    pane.interval = data.interval;
    pane.updateHeader();
    pane.updateLoadMore();
    const status = timeChartStatus(data);
    pane.setStatus(status.text, status.tone);
    this.host.onPaneUpdated?.(pane, data);

    this.host.applyIndicators(pane);
    this.host.syncStudies(pane, data, query);
    return sameScope;
  }
}
