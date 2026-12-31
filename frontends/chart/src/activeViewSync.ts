/** 活动面板视图同步：统一数据更新与空面板状态下的侧栏/图例/结果刷新顺序。 */

import type { ChartResponse, Pattern, TrendSpeed } from "./types.ts";

export interface ActiveViewHost {
  isReviewActive(): boolean;
  syncHeader(data: ChartResponse): void;
  renderPatterns(patterns: Pattern[], preserveSelection: boolean): void;
  renderTrendSpeed(speed: TrendSpeed | null): void;
  renderLegend(): void;
  hideResults(): void;
  updateWorkspace(): void;
  rerunStrategies(): void;
  showLoadingStatus(): void;
}

export class ActiveViewSync {
  private readonly host: ActiveViewHost;

  constructor(host: ActiveViewHost) {
    this.host = host;
  }

  /** 活动面板拿到新数据后刷新依赖它的头部、形态清单、趋势速度与策略视图。 */
  renderData(
    data: ChartResponse,
    preservePatternSelection: boolean,
    rerun: boolean,
  ): void {
    this.host.syncHeader(data);
    this.host.renderPatterns(data.patterns, preservePatternSelection);
    this.host.renderTrendSpeed(data.trend_speed);
    if (this.host.isReviewActive()) {
      this.host.hideResults();
      this.host.renderLegend();
    } else {
      this.host.updateWorkspace();
    }
    if (rerun) {
      this.host.rerunStrategies();
    }
  }

  /** 活动面板尚无数据时的占位状态。 */
  renderEmpty(): void {
    this.host.showLoadingStatus();
    this.host.renderPatterns([], false);
    this.host.renderTrendSpeed(null);
    this.host.renderLegend();
    this.host.hideResults();
  }
}
