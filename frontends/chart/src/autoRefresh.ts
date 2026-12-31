/**
 * 自动刷新状态机：间隔选择、逐秒倒计时、运行中互斥与执行后重排。
 *
 * 只依赖注入的 host（计时器、可刷新判定、刷新动作与 UI 回调），便于用假计时器测试。
 */

export const AUTO_REFRESH_INTERVALS = [30, 60] as const;

/** 自动刷新间隔（秒）；0 表示不刷新。 */
export type AutoRefreshSeconds = 0 | 30 | 60;

export function isAutoRefreshSeconds(
  value: unknown,
): value is AutoRefreshSeconds {
  return value === 0 || value === 30 || value === 60;
}

export interface AutoRefreshHost {
  canRefresh(): boolean;
  refresh(): Promise<void>;
  setTimer(callback: () => void, delayMs: number): number;
  clearTimer(handle: number): void;
  /** 倒计时变化：剩余秒数；null 表示已关闭、不显示倒计时。 */
  onCountdown(seconds: number | null): void;
  /** 一轮刷新执行结束（无论成败），用于播放按钮刷新动画。 */
  onRefreshed(): void;
}

const COUNTDOWN_TICK_MS = 1_000;

export class AutoRefreshController {
  private seconds: AutoRefreshSeconds = 0;
  private refreshTimer: number | null = null;
  private countdownTimer: number | null = null;
  private remainingCount = 0;
  private running = false;

  private readonly host: AutoRefreshHost;

  constructor(host: AutoRefreshHost) {
    this.host = host;
  }

  get interval(): AutoRefreshSeconds {
    return this.seconds;
  }

  get isEnabled(): boolean {
    return this.seconds > 0;
  }

  /** 当前倒计时剩余秒数（关闭时为 0）。 */
  get remaining(): number {
    return this.remainingCount;
  }

  get isRunning(): boolean {
    return this.running;
  }

  /** 切换刷新间隔（0 表示不刷新），立即取消旧计时器并从完整间隔重新倒计时。 */
  setInterval(seconds: AutoRefreshSeconds): void {
    this.seconds = seconds;
    this.schedule();
  }

  /** 取消旧计时器并按当前间隔重排（手动加载后也会调用，以重置倒计时）。 */
  schedule(): void {
    this.cancel();
    if (this.seconds === 0) {
      this.remainingCount = 0;
      this.host.onCountdown(null);
      return;
    }
    this.remainingCount = this.seconds;
    this.host.onCountdown(this.remainingCount);
    this.scheduleCountdownTick();
    this.refreshTimer = this.host.setTimer(() => {
      this.refreshTimer = null;
      this.cancelCountdownTick();
      this.remainingCount = 0;
      this.host.onCountdown(0);
      void this.run();
    }, this.seconds * 1000);
  }

  cancel(): void {
    this.cancelRefreshTimer();
    this.cancelCountdownTick();
  }

  private cancelRefreshTimer(): void {
    if (this.refreshTimer !== null) {
      this.host.clearTimer(this.refreshTimer);
      this.refreshTimer = null;
    }
  }

  private cancelCountdownTick(): void {
    if (this.countdownTimer !== null) {
      this.host.clearTimer(this.countdownTimer);
      this.countdownTimer = null;
    }
  }

  private scheduleCountdownTick(): void {
    this.cancelCountdownTick();
    this.countdownTimer = this.host.setTimer(() => {
      this.countdownTimer = null;
      if (this.remainingCount > 0) {
        this.remainingCount -= 1;
      }
      this.host.onCountdown(this.remainingCount);
      if (this.remainingCount > 0) {
        this.scheduleCountdownTick();
      }
    }, COUNTDOWN_TICK_MS);
  }

  /** 到达一轮：未启用或不满足条件时跳过，但无论结果都重排下一轮。 */
  async run(): Promise<void> {
    try {
      if (this.seconds === 0 || !this.host.canRefresh()) {
        return;
      }
      await this.runTask(async () => {
        try {
          await this.host.refresh();
        } finally {
          this.host.onRefreshed();
        }
      });
    } finally {
      this.schedule();
    }
  }

  /** 标记运行中并执行任务；供定时刷新与手动静默刷新共用。 */
  async runTask(task: () => Promise<void>): Promise<void> {
    this.running = true;
    try {
      await task();
    } finally {
      this.running = false;
    }
  }
}