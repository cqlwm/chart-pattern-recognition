/** 逐根回放面板：会话控制、播放/变速/跳转、手动买卖、账户与持仓。 */

import { fetchStrategies } from "./backtestApi.ts";
import type { ChartResponse } from "./types.ts";
import type { Instrument } from "./instrument.ts";
import {
  SPEED_FAST,
  SPEED_NORMAL,
  SPEED_SLOW,
  ReplayPlayer,
  buildOpenAction,
  createBrowserTimer,
  readOptionalNumber,
  type ReplaySpeed,
} from "./replay.ts";
import {
  createReplaySession,
  deleteReplaySession,
  stepReplay,
} from "./replayApi.ts";
import type {
  ReplayAccount,
  ReplayFill,
  ReplayFrameResponse,
  ReplayManualAction,
  ReplayMode,
  ReplayPosition,
  StrategyRow,
} from "./types.ts";

const STORAGE_KEY = "cpr.replay.prefs.v1";

export interface ReplayScope {
  instrument: Instrument;
  interval: string;
  /** 图表当前已加载的整窗数据；回放窗口钉在它的首末时间上。 */
  data: ChartResponse | null;
}

export interface ReplayPanelOptions {
  /** 当前面板的标的/周期/数据；没有图表时返回 null。 */
  scope: () => ReplayScope | null;
  /** 把回放帧画到图表上（只画到 frame.index）。 */
  onFrame: (data: ChartResponse, frame: ReplayFrameResponse) => void;
  /** 结束回放：恢复整窗数据与普通视野。 */
  onEnd: () => void;
  /** 回放进度变化，用于禁用其他会改图的操作。 */
  onActiveChange?: (active: boolean) => void;
}

interface Prefs {
  mode: ReplayMode;
  strategyId: string;
  notional: number;
  startBar: number;
  speed: number;
}

function requireElement<T extends HTMLElement>(root: ParentNode, selector: string): T {
  const element = root.querySelector<T>(selector);
    if (element === null) {
    throw new Error(`缺少回放面板元素：${selector}`);
  }
  return element;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function loadPrefs(): Prefs {
  const fallback: Prefs = {
    mode: "manual",
    strategyId: "",
    notional: 1000,
    startBar: 30,
    speed: 1,
  };
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw === null) {
      return fallback;
    }
    const parsed = JSON.parse(raw) as Partial<Prefs>;
    return { ...fallback, ...parsed };
  } catch {
    return fallback;
  }
}

function savePrefs(prefs: Prefs): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    // localStorage 不可用时静默降级
  }
}

function formatMoney(value: number): string {
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(2)} U`;
}

function formatPrice(value: number): string {
  return value.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 6,
  });
}

/** 权益曲线：折线 SVG，纵轴按整段最大绝对值归一，零轴居中。 */
function sparkline(points: readonly { equity: number }[], width = 220, height = 56): string {
  if (points.length < 2) {
    return `<svg class="replay-spark" viewBox="0 0 ${width} ${height}" aria-hidden="true"></svg>`;
  }
  const values = points.map((point) => point.equity);
  const span = Math.max(...values.map((value) => Math.abs(value)), 1e-9);
  const step = width / (values.length - 1);
  const y = (value: number): number => height / 2 - (value / span) * (height / 2 - 4);
  const path = values
    .map((value, index) => `${index === 0 ? "M" : "L"}${(index * step).toFixed(1)} ${y(value).toFixed(1)}`)
    .join(" ");
  const last = values.at(-1) ?? 0;
  const tone = last >= 0 ? "pos" : "neg";
  return `<svg class="replay-spark ${tone}" viewBox="0 0 ${width} ${height}" aria-hidden="true">
      <line x1="0" y1="${height / 2}" x2="${width}" y2="${height / 2}" class="replay-spark-zero" />
      <path d="${path}" />
    </svg>`;
}

export class ReplayPanel {
  private readonly options: ReplayPanelOptions;
  private readonly modeSelect: HTMLSelectElement;
  private readonly strategySelect: HTMLSelectElement;
  private readonly notionalInput: HTMLInputElement;
  private readonly startBarInput: HTMLInputElement;
  private readonly startButton: HTMLButtonElement;
  private readonly stopButton: HTMLButtonElement;
  private readonly playButton: HTMLButtonElement;
  private readonly stepButton: HTMLButtonElement;
  private readonly speedSelect: HTMLSelectElement;
  private readonly seekRange: HTMLInputElement;
  private readonly progressLabel: HTMLElement;
  private readonly statusLabel: HTMLElement;
  private readonly realizedLabel: HTMLElement;
  private readonly unrealizedLabel: HTMLElement;
  private readonly equityLabel: HTMLElement;
  private readonly equityChart: HTMLElement;
  private readonly positionsBody: HTMLTableSectionElement;
  private readonly positionsEmpty: HTMLElement;
  private readonly fillsBody: HTMLTableSectionElement;
  private readonly fillsEmpty: HTMLElement;
  private readonly tradeNotional: HTMLInputElement;
  private readonly tradeStop: HTMLInputElement;
  private readonly tradeTarget: HTMLInputElement;
  private readonly openLongButton: HTMLButtonElement;
  private readonly openShortButton: HTMLButtonElement;
  private readonly closeButtons: HTMLButtonElement[];
  private readonly setStopButton: HTMLButtonElement;
  private readonly setTargetButton: HTMLButtonElement;
  private readonly manualGroup: HTMLElement;

  private prefs: Prefs;
  private player: ReplayPlayer | null = null;
  private strategies: StrategyRow[] = [];
  private windowData: ChartResponse | null = null;
  private fills: ReplayFill[] = [];
  private equity: { equity: number }[] = [];
  private busy = false;

  constructor(root: HTMLElement, options: ReplayPanelOptions) {
    this.options = options;
    this.prefs = loadPrefs();

    this.modeSelect = requireElement(root, "#replay-mode");
    this.strategySelect = requireElement(root, "#replay-strategy");
    this.notionalInput = requireElement(root, "#replay-notional");
    this.startBarInput = requireElement(root, "#replay-start-bar");
    this.startButton = requireElement(root, "#replay-start");
    this.stopButton = requireElement(root, "#replay-stop");
    this.playButton = requireElement(root, "#replay-play");
    this.stepButton = requireElement(root, "#replay-step");
    this.speedSelect = requireElement(root, "#replay-speed");
    this.seekRange = requireElement(root, "#replay-seek");
    this.progressLabel = requireElement(root, "#replay-progress");
    this.statusLabel = requireElement(root, "#replay-status");
    this.realizedLabel = requireElement(root, "#replay-realized");
    this.unrealizedLabel = requireElement(root, "#replay-unrealized");
    this.equityLabel = requireElement(root, "#replay-equity");
    this.equityChart = requireElement(root, "#replay-equity-chart");
    this.positionsBody = requireElement(root, "#replay-positions");
    this.positionsEmpty = requireElement(root, "#replay-positions-empty");
    this.fillsBody = requireElement(root, "#replay-fills");
    this.fillsEmpty = requireElement(root, "#replay-fills-empty");
    this.tradeNotional = requireElement(root, "#replay-trade-notional");
    this.tradeStop = requireElement(root, "#replay-trade-stop");
    this.tradeTarget = requireElement(root, "#replay-trade-target");
    this.openLongButton = requireElement(root, "#replay-open-long");
    this.openShortButton = requireElement(root, "#replay-open-short");
    this.closeButtons = [
      requireElement(root, "#replay-close-long"),
      requireElement(root, "#replay-close-short"),
      requireElement(root, "#replay-close-all"),
    ];
    this.setStopButton = requireElement(root, "#replay-set-stop");
    this.setTargetButton = requireElement(root, "#replay-set-target");
    this.manualGroup = requireElement(root, "#replay-manual");

    this.bind();
  }

  get active(): boolean {
    return this.player !== null;
  }

  private currentPlayer(): ReplayPlayer | null {
    return this.player;
  }

  async mount(): Promise<void> {
    this.applyPrefs();
    await this.loadStrategies();
    this.renderIdle();
  }

  private applyPrefs(): void {
    this.modeSelect.value = this.prefs.mode;
    this.notionalInput.value = String(this.prefs.notional);
    this.startBarInput.value = String(this.prefs.startBar);
    this.tradeNotional.value = String(this.prefs.notional);
    this.speedSelect.value = String(this.prefs.speed);
    this.syncMode();
  }

  private async loadStrategies(): Promise<void> {
    try {
      const list = await fetchStrategies();
      this.strategies = list.strategies;
    } catch {
      this.strategies = [];
    }
    this.strategySelect.replaceChildren(
      ...this.strategies.map((row) => {
        const option = document.createElement("option");
        option.value = row.id;
        option.textContent = row.name;
        return option;
      }),
    );
    if (this.prefs.strategyId !== "") {
      this.strategySelect.value = this.prefs.strategyId;
    }
    if (this.strategySelect.value === "" && this.strategies.length > 0) {
      this.strategySelect.value = this.strategies[0]?.id ?? "";
    }
  }

  private bind(): void {
    this.modeSelect.addEventListener("change", () => {
      this.syncMode();
      this.savePrefs();
    });
    this.startButton.addEventListener("click", () => void this.start());
    this.stopButton.addEventListener("click", () => void this.stop());
    this.playButton.addEventListener("click", () => {
      if (this.player === null) {
        void this.start(true);
        return;
      }
      this.player.toggle();
      this.renderControls();
    });
    this.stepButton.addEventListener("click", () => void this.stepOnce());
    this.speedSelect.addEventListener("change", () => {
      this.prefs.speed = Number(this.speedSelect.value);
      this.player?.setSpeed(this.speed());
      this.savePrefs();
    });
    this.seekRange.addEventListener("input", () => {
      const target = Number(this.seekRange.value);
      this.progressLabel.textContent = this.progressText(target);
    });
    this.seekRange.addEventListener("change", () => {
      const target = Number(this.seekRange.value);
      void this.jump(target);
    });
    this.openLongButton.addEventListener("click", () => void this.manual("long"));
    this.openShortButton.addEventListener("click", () => void this.manual("short"));
    this.closeButtons[0]?.addEventListener("click", () => void this.action({ type: "close_long" }));
    this.closeButtons[1]?.addEventListener("click", () => void this.action({ type: "close_short" }));
    this.closeButtons[2]?.addEventListener("click", () => void this.action({ type: "close_all" }));
    this.setStopButton.addEventListener("click", () =>
      void this.action({
        type: "set_stop",
        price: readOptionalNumber(this.tradeStop),
      }),
    );
    this.setTargetButton.addEventListener("click", () =>
      void this.action({
        type: "set_target",
        price: readOptionalNumber(this.tradeTarget),
      }),
    );
  }

  private syncMode(): void {
    const mode = this.modeSelect.value === "strategy" ? "strategy" : "manual";
    this.prefs.mode = mode;
    this.strategySelect.disabled = mode !== "strategy";
    this.manualGroup.hidden = mode !== "manual";
  }

  private savePrefs(): void {
    this.prefs.notional = Number(this.notionalInput.value) || this.prefs.notional;
    this.prefs.strategyId = this.strategySelect.value;
    savePrefs(this.prefs);
  }

  private speed(): ReplaySpeed {
    if (this.prefs.speed === 0) {
      return SPEED_SLOW;
    }
    return this.prefs.speed === 2 ? SPEED_FAST : SPEED_NORMAL;
  }

  private progressText(index: number): string {
    const length = this.player?.length ?? 0;
    return `第 ${index + 1} / ${length} 根`;
  }

  // ---- 会话 ----

  private async start(autoPlay = false): Promise<void> {
    if (this.busy || this.player !== null) {
      return;
    }
    const scope = this.options.scope();
    if (scope === null || scope.data === null || scope.data.bars.length < 2) {
      this.setStatus("请先加载图表", true);
      return;
    }
    this.busy = true;
    try {
      const first = scope.data.bars[0]?.time ?? 0;
      const last = scope.data.bars.at(-1)?.time ?? 0;
      const session = await createReplaySession({
        symbol: scope.instrument.symbol,
        market: scope.instrument.market,
        interval: scope.interval,
        mode: this.prefs.mode,
        strategy_id: this.prefs.mode === "strategy" ? this.strategySelect.value : null,
        account_notional: Number(this.notionalInput.value) || 10000,
        start: first,
        end: last,
      });
      this.windowData = scope.data;
      this.fills = [];
      this.equity = [];
      const player = new ReplayPlayer(
        { step: stepReplay },
        session,
        createBrowserTimer(),
      );
      player.setSpeed(this.speed());
      player.subscribe((event) => {
        if (event.type === "frame") {
          this.onFrame(event.frame);
        } else if (event.type === "error") {
          this.setStatus(event.message, true);
        } else {
          this.renderControls();
        }
      });
      this.player = player;
      this.seekRange.max = String(Math.max(session.length - 1, 0));
      this.options.onActiveChange?.(true);
      this.setStatus(
        `${session.mode === "strategy" ? `策略 ${session.strategy_id}` : "手动"} · ${session.length} 根可回放`,
        false,
      );
      const startBar = Math.min(
        Math.max(Number(this.startBarInput.value) || 0, 0),
        session.length - 1,
      );
      await player.seek(startBar);
      if (autoPlay) {
        player.play();
      }
      this.renderControls();
    } catch (error) {
      this.player = null;
      this.setStatus(errorMessage(error), true);
    } finally {
      this.busy = false;
    }
  }

  private async stop(): Promise<void> {
    const player = this.player;
    if (player === null) {
      return;
    }
    player.pause();
    this.player = null;
    this.options.onActiveChange?.(false);
    this.options.onEnd();
    try {
      await deleteReplaySession(player.sessionId);
    } catch {
      // 会话过期后删不掉也没关系
    }
    this.windowData = null;
    this.renderIdle();
  }

  /** 切标的/周期或关闭面板前收摊：解除图表钉住并交还整窗数据。 */
  async abort(): Promise<void> {
    const player = this.player;
    if (player === null) {
      return;
    }
    player.pause();
    this.player = null;
    this.options.onActiveChange?.(false);
    this.options.onEnd();
    try {
      await deleteReplaySession(player.sessionId);
    } catch {
      // 会话过期后删不掉也没关系
    }
    this.windowData = null;
    this.renderIdle();
  }

  private async stepOnce(): Promise<void> {
    if (this.player === null) {
      await this.start(true);
      this.currentPlayer()?.pause();
      return;
    }
    await this.player.step();
  }

  private async jump(index: number): Promise<void> {
    if (this.player === null) {
      return;
    }
    await this.player.seek(index);
    this.renderControls();
  }

  private manual(side: "long" | "short"): Promise<void> {
    let action;
    try {
      action = buildOpenAction(side, {
        notional: Number(this.tradeNotional.value),
        stop: readOptionalNumber(this.tradeStop),
        target: readOptionalNumber(this.tradeTarget),
      });
    } catch (error) {
      this.setStatus(errorMessage(error), true);
      return Promise.resolve();
    }
    return this.action(action);
  }

  private async action(action: ReplayManualAction): Promise<void> {
    if (this.player === null) {
      this.setStatus("先开始回放再下单", true);
      return;
    }
    if (this.busy) {
      return;
    }
    this.busy = true;
    try {
      await this.player.step([action]);
    } finally {
      this.busy = false;
    }
  }

  private onFrame(frame: ReplayFrameResponse): void {
    this.fills = [...this.fills, ...frame.account.closed];
    this.equity = [...this.equity, { equity: frame.account.equity }];
    this.seekRange.value = String(frame.index);
    this.progressLabel.textContent = this.progressText(frame.index);
    this.renderAccount(frame.account);
    this.renderControls();
    if (this.windowData !== null) {
      this.options.onFrame(this.windowData, frame);
    }
    if (frame.finished) {
      this.setStatus("已到最后一根，回放结束", false);
    }
  }

  // ---- 渲染 ----

  private renderIdle(): void {
    this.seekRange.value = "0";
    this.seekRange.max = "0";
    this.progressLabel.textContent = "未开始";
    this.setStatus("选好模式后点「开始回放」", false);
    this.realizedLabel.textContent = "—";
    this.unrealizedLabel.textContent = "—";
    this.equityLabel.textContent = "—";
    this.equityChart.innerHTML = "";
    this.positionsBody.replaceChildren();
    this.positionsEmpty.hidden = false;
    this.fillsBody.replaceChildren();
    this.fillsEmpty.hidden = false;
    this.renderControls();
  }

  private renderControls(): void {
    const player = this.player;
    const running = player !== null;
    this.startButton.disabled = running;
    this.stopButton.disabled = !running;
    this.playButton.disabled = !running || player?.finished === true;
    this.playButton.textContent = player?.playing === true ? "暂停" : "播放";
    this.stepButton.disabled = !running;
    this.seekRange.disabled = !running;
    this.modeSelect.disabled = running;
    this.strategySelect.disabled = running || this.prefs.mode !== "strategy";
    this.notionalInput.disabled = running;
    this.startBarInput.disabled = running;
    for (const button of [
      this.openLongButton,
      this.openShortButton,
      ...this.closeButtons,
      this.setStopButton,
      this.setTargetButton,
    ]) {
      button.disabled = !running || this.prefs.mode !== "manual";
    }
    if (player !== null) {
      this.progressLabel.textContent = this.progressText(player.index);
      this.setStatus(
        player.finished
          ? "已到最后一根，回放结束"
          : player.playing
            ? `播放中 · ${player.speed.label}`
            : `已暂停 · ${player.speed.label}`,
        false,
      );
    }
  }

  private renderAccount(account: ReplayAccount): void {
    this.realizedLabel.textContent = formatMoney(account.realized);
    this.unrealizedLabel.textContent = formatMoney(account.unrealized);
    this.equityLabel.textContent = formatMoney(account.equity);
    this.realizedLabel.classList.toggle("neg", account.realized < 0);
    this.unrealizedLabel.classList.toggle("neg", account.unrealized < 0);
    this.equityLabel.classList.toggle("neg", account.equity < 0);
    this.equityChart.innerHTML = sparkline(this.equity);
    this.renderPositions(account.positions);
    this.renderFills();
  }

  private renderPositions(positions: readonly ReplayPosition[]): void {
    this.positionsBody.replaceChildren(
      ...positions.map((position) => {
        const row = document.createElement("tr");
        row.append(
          this.cell(position.direction > 0 ? "多" : "空", position.direction > 0 ? "pos" : "neg"),
          this.cell(formatPrice(position.entry_price)),
          this.cell(formatMoney(position.pnl), position.pnl >= 0 ? "pos" : "neg"),
          this.cell(`${(position.pnl_pct * 100).toFixed(2)}%`),
          this.cell(position.stop === null ? "—" : formatPrice(position.stop)),
          this.cell(position.target === null ? "—" : formatPrice(position.target)),
          this.cell(`${position.entry_index}`),
        );
        return row;
      }),
    );
    this.positionsEmpty.hidden = positions.length > 0;
  }

  private renderFills(): void {
    this.fillsBody.replaceChildren(
      ...this.fills
        .slice(-12)
        .reverse()
        .map((fill) => {
          const row = document.createElement("tr");
          row.append(
            this.cell(fill.direction > 0 ? "多" : "空", fill.direction > 0 ? "pos" : "neg"),
            this.cell(formatPrice(fill.entry_price)),
            this.cell(formatPrice(fill.exit_price)),
            this.cell(formatMoney(fill.pnl), fill.pnl >= 0 ? "pos" : "neg"),
            this.cell(fill.exit_kind),
            this.cell(`${fill.exit_index}`),
          );
          return row;
        }),
    );
    this.fillsEmpty.hidden = this.fills.length > 0;
  }

  private cell(text: string, className?: string): HTMLTableCellElement {
    const cell = document.createElement("td");
    cell.textContent = text;
    if (className !== undefined) {
      cell.className = className;
    }
    return cell;
  }

  private setStatus(message: string, isError: boolean): void {
    this.statusLabel.textContent = message;
    this.statusLabel.classList.toggle("error", isError);
  }
}

export { formatMoney, formatPrice, sparkline };
