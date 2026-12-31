/** 复盘模式状态：进入时记住主图上下文，退出时给出应恢复的标的与周期。 */

import type { Instrument } from "./instrument";

export interface PreReviewState {
  instrument: Instrument;
  interval: string;
}

export interface ReviewRestoreTarget {
  instrument: Instrument | null;
  interval: string;
}

export class ReviewMode {
  private active = false;
  private before: PreReviewState | null = null;

  get isActive(): boolean {
    return this.active;
  }

  /** 进入复盘；重复进入不覆盖首次记住的主图上下文。 */
  enter(current: PreReviewState | null): void {
    if (this.active) {
      return;
    }
    this.active = true;
    this.before =
      current === null
        ? null
        : {
            instrument: {
              market: current.instrument.market,
              symbol: current.instrument.symbol,
            },
            interval: current.interval,
          };
  }

  /** 退出复盘；没有记录过上下文时只把周期退回 1h。 */
  exit(): ReviewRestoreTarget {
    this.active = false;
    const before = this.before;
    this.before = null;
    if (before === null) {
      return { instrument: null, interval: "1h" };
    }
    return { instrument: before.instrument, interval: before.interval };
  }
}
