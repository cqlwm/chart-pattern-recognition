/**
 * 自动刷新状态机：定时调度、运行中互斥与执行后重排。
 *
 * 只依赖注入的 host（计时器、可刷新判定、实际刷新动作），便于用假计时器测试。
 */

export interface AutoRefreshHost {
  canRefresh(): boolean;
  refresh(): Promise<void>;
  setTimer(callback: () => void, delayMs: number): number;
  clearTimer(handle: number): void;
}

export class AutoRefreshController {
  private enabled = false;
  private timer: number | null = null;
  private running = false;

  private readonly host: AutoRefreshHost;
  private readonly intervalMs: number;

  constructor(host: AutoRefreshHost, intervalMs: number) {
    this.host = host;
    this.intervalMs = intervalMs;
  }

  get isEnabled(): boolean {
    return this.enabled;
  }

  get isRunning(): boolean {
    return this.running;
  }

  setEnabled(enabled: boolean): void {
    this.enabled = enabled;
    this.schedule();
  }

  /** 取消旧计时器并按当前开关重排。 */
  schedule(): void {
    this.cancel();
    if (!this.enabled) {
      return;
    }
    this.timer = this.host.setTimer(() => {
      this.timer = null;
      void this.run();
    }, this.intervalMs);
  }

  cancel(): void {
    if (this.timer !== null) {
      this.host.clearTimer(this.timer);
      this.timer = null;
    }
  }

  /** 到达一轮：未启用或不满足条件时跳过，但无论结果都重排下一轮。 */
  async run(): Promise<void> {
    try {
      if (!this.enabled || !this.host.canRefresh()) {
        return;
      }
      await this.runTask(() => this.host.refresh());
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
