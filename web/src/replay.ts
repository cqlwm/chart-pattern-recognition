/** 逐根回放的播放器状态机：与 DOM、fetch 解耦，便于用 node 直接测试。 */

import type {
  ReplayFrameResponse,
  ReplayManualAction,
  ReplaySessionResponse,
  ReplayStepRequest,
} from "./types";

export interface ReplaySpeed {
  label: string;
  barsPerSecond: number;
}

export const SPEED_SLOW: ReplaySpeed = { label: "1 根/秒", barsPerSecond: 1 };
export const SPEED_NORMAL: ReplaySpeed = { label: "4 根/秒", barsPerSecond: 4 };
export const SPEED_FAST: ReplaySpeed = { label: "10 根/秒", barsPerSecond: 10 };

export const REPLAY_SPEEDS: readonly ReplaySpeed[] = [
  SPEED_SLOW,
  SPEED_NORMAL,
  SPEED_FAST,
];

/** 传输层：真正发请求的地方；测试里换成内存实现。 */
export interface ReplayTransport {
  step(request: ReplayStepRequest): Promise<ReplayFrameResponse>;
}

/** 定时器：浏览器用 setTimeout，测试里手动触发。 */
export interface ReplayTimer {
  set(callback: () => void, ms: number): void;
  clear(): void;
}

export interface EquityPoint {
  index: number;
  equity: number;
}

export type ReplayPlayerEvent =
  | { type: "frame"; frame: ReplayFrameResponse }
  | { type: "state" }
  | { type: "error"; message: string };

export type ReplayPlayerListener = (event: ReplayPlayerEvent) => void;

export class ReplayPlayer {
  readonly sessionId: string;
  readonly length: number;
  readonly mode: ReplaySessionResponse["mode"];

  /** 当前游标；-1 表示尚未推进。 */
  index = -1;
  playing = false;
  finished = false;
  speed: ReplaySpeed = SPEED_NORMAL;

  private readonly transport: ReplayTransport;
  private readonly timer: ReplayTimer;
  private readonly listeners = new Set<ReplayPlayerListener>();
  private readonly equity: EquityPoint[] = [];
  private busy = false;
  private frame: ReplayFrameResponse | null = null;

  constructor(
    transport: ReplayTransport,
    session: Pick<ReplaySessionResponse, "session_id" | "length" | "mode">,
    timer: ReplayTimer,
  ) {
    this.transport = transport;
    this.sessionId = session.session_id;
    this.length = session.length;
    this.mode = session.mode;
    this.timer = timer;
  }

  subscribe(listener: ReplayPlayerListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  current(): ReplayFrameResponse | null {
    return this.frame;
  }

  equityPoints(): readonly EquityPoint[] {
    return this.equity;
  }

  /** 推进一根并应用手动动作；上一帧未返回时忽略本次（避免乱序）。 */
  step(manual: ReplayManualAction[] = []): Promise<void> {
    return this.request(
      manual.length === 0
        ? { session_id: this.sessionId }
        : { session_id: this.sessionId, manual },
    );
  }

  /** 前进到指定下标：先暂停，跨越期间的手动动作不会发生，止损止盈照常触发。 */
  seek(index: number): Promise<void> {
    this.pause();
    const target = Math.min(Math.max(index, 0), this.length - 1);
    if (target <= this.index) {
      return Promise.resolve();
    }
    return this.request({ session_id: this.sessionId, index: target });
  }

  play(): void {
    if (this.playing || this.finished) {
      return;
    }
    this.playing = true;
    this.emit({ type: "state" });
    // 播放的第一帧立即推进，之后按速度排程：点「播放」当场就看到下一根，
    // 而不是先空等一个间隔。
    void this.tick();
  }

  pause(): void {
    if (!this.playing) {
      return;
    }
    this.playing = false;
    this.timer.clear();
    this.emit({ type: "state" });
  }

  toggle(): void {
    if (this.playing) {
      this.pause();
    } else {
      this.play();
    }
  }

  setSpeed(speed: ReplaySpeed): void {
    this.speed = speed;
    this.emit({ type: "state" });
    if (this.playing) {
      // 换速度后下一帧按新间隔到来，不再补一帧「立刻」的，避免变速时连跳两根。
      this.timer.clear();
      this.schedule(this.intervalMs());
    }
  }

  private schedule(delayMs: number): void {
    this.timer.set(() => void this.tick(), delayMs);
  }

  private async tick(): Promise<void> {
    if (!this.playing) {
      return;
    }
    if (this.busy) {
      this.schedule(this.intervalMs());
      return;
    }
    await this.step();
    if (this.playing && !this.finished) {
      this.schedule(this.intervalMs());
    }
  }

  private intervalMs(): number {
    return Math.max(1, Math.round(1000 / this.speed.barsPerSecond));
  }

  private async request(body: ReplayStepRequest): Promise<void> {
    if (this.busy) {
      return;
    }
    this.busy = true;
    try {
      const frame = await this.transport.step(body);
      this.frame = frame;
      this.index = frame.index;
      this.finished = frame.finished;
      this.equity.push({ index: frame.index, equity: frame.account.equity });
      if (this.finished) {
        this.pause();
      }
      this.emit({ type: "frame", frame });
    } catch (error) {
      this.pause();
      this.emit({
        type: "error",
        message: error instanceof Error ? error.message : String(error),
      });
    } finally {
      this.busy = false;
    }
  }

  private emit(event: ReplayPlayerEvent): void {
    for (const listener of this.listeners) {
      listener(event);
    }
  }
}

export function createBrowserTimer(): ReplayTimer {
  let handle: ReturnType<typeof setTimeout> | null = null;
  return {
    set(callback, ms) {
      this.clear();
      handle = setTimeout(() => {
        handle = null;
        callback();
      }, ms);
    },
    clear() {
      if (handle !== null) {
        clearTimeout(handle);
        handle = null;
      }
    },
  };
}

/** 手动开仓表单 → 动作；名义必须为正数，止损/止盈可留空。 */
export interface OpenForm {
  notional: number;
  stop: number | null;
  target: number | null;
}

export function buildOpenAction(
  side: "long" | "short",
  form: OpenForm,
): ReplayManualAction {
  if (!Number.isFinite(form.notional) || form.notional <= 0) {
    throw new Error("开仓名义必须是正数（U）");
  }
  const optional = (value: number | null): number | null =>
    value === null || Number.isFinite(value) ? value : null;
  return {
    type: side === "long" ? "open_long" : "open_short",
    notional: form.notional,
    stop: optional(form.stop),
    target: optional(form.target),
  };
}

/** 把数字输入框读成 `number | null`；空字符串与非法值都是 null。 */
export function readOptionalNumber(input: HTMLInputElement | null): number | null {
  if (input === null || input.value.trim() === "") {
    return null;
  }
  const value = Number(input.value);
  return Number.isFinite(value) ? value : null;
}
