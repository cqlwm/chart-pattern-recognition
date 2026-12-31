/**
 * 绘图交互控制器：左侧浮动工具栏、两次单击定点、选择/拖动/删除。
 *
 * 工具模式用透明捕获层接管图表手势（与区间框选一致）；光标模式在 #chart
 * 捕获阶段先做命中检测，命中时阻止 lightweight-charts 平移并进入拖动。
 */

import {
  DRAWING_TOOLS,
  distanceToSegment,
  drawingHandlePoints,
  drawingSegments,
  drawingToolSpec,
  isDrawingVisibleOn,
  isPositionTool,
  moveDrawingHandle,
  normalizeDrawing,
  normalizeDrawingPoints,
  positionContainsPoint,
  positionGeometry,
  projectDrawingPoints,
  type Drawing,
  type DrawingMode,
  type DrawingPoint,
  type DrawingTool,
} from "./drawings";
import type { DrawingRenderState } from "./drawingLayer";
import {
  cloneDrawings,
  createDrawingHistory,
} from "./drawingHistory.ts";
import { INTERVALS, intervalSeconds, type Interval } from "./timeframes";

export interface DrawingViewport {
  timeToX(time: number): number | null;
  timeAtX(x: number): number | null;
  priceToY(price: number): number | null;
  priceAtY(y: number): number | null;
  /** 当前标的价格轴小数位，测量标签与价格轴保持一致。 */
  pricePrecision(): number;
  /** 磁吸到最近的 OHLC 关键点；不在容差内返回 null。 */
  snapPoint(x: number, y: number): DrawingPoint | null;
  plotWidth(): number;
  plotHeight(): number;
  setInteractionEnabled(enabled: boolean): void;
  setDrawings(state: DrawingRenderState): void;
  setDrawingsVisible(visible: boolean): void;
}

export interface DrawingControllerOptions {
  /** 图表容器（#chart），用于光标模式的前置命中检测。 */
  chartHost: HTMLElement;
  /** 工具模式下的透明捕获层。 */
  capture: HTMLElement;
  toolbar: HTMLElement;
  hint: HTMLElement;
  /** 选中绘图时显示的「可见周期」面板。 */
  visibilityPanel: HTMLElement;
  viewport: DrawingViewport;
  onChange: (drawings: readonly Drawing[]) => void;
  onModeChange?: (active: boolean) => void;
  /** 清空前的确认；由页面提供，避免使用浏览器原生 confirm。 */
  confirm: (message: string) => Promise<boolean>;
  /** 磁吸初始状态；用户切换后通过 onMagnetChange 回传。 */
  initialMagnet: boolean;
  onMagnetChange?: (enabled: boolean) => void;
}

type ToolbarKey = DrawingMode | "magnet" | "hide" | "clear";

interface DrawingHit {
  drawing: Drawing;
  /** null 表示命中线身，数字表示命中该手柄（组合手柄也计入）。 */
  handleIndex: number | null;
}

interface DragState {
  pointerId: number;
  drawingId: string;
  handleIndex: number | null;
  startX: number;
  startY: number;
  startTime: number;
  startPrice: number;
  origin: DrawingPoint[];
  /** 拖动开始前的整表快照；拖动有实际位移时作为一条历史入栈。 */
  before: Drawing[];
  moved: boolean;
}

const HIT_TOLERANCE = 6;
const HANDLE_TOLERANCE = 9;

const CURSOR_ICON = '<path d="m5 3 4.4 13 2.3-5.3L17 8.4z"/>';
const ICONS: Record<DrawingTool, string> = {
  "long-position":
    '<rect x="3.5" y="2.5" width="13" height="6" rx="1"/><rect x="3.5" y="11.5" width="13" height="6" rx="1"/><path d="M10 7V4M8.8 5.2 10 4l1.2 1.2"/>',
  "short-position":
    '<rect x="3.5" y="2.5" width="13" height="6" rx="1"/><rect x="3.5" y="11.5" width="13" height="6" rx="1"/><path d="M10 13v3M8.8 14.8 10 16l1.2-1.2"/>',
  measure:
    '<path d="M3 12.5 12.5 3l4.5 4.5L7.5 17z"/><path d="m6 10 2 2M8.5 7.5l2 2M11 5l2 2"/>',
  "fib-retracement":
    '<path d="M4 5h12M4 10h12M4 15h12"/><path d="M5 15 15 5" stroke-dasharray="2 2"/>',
  "trend-line":
    '<path d="M4 16 16 4"/><circle cx="4" cy="16" r="1.3"/><circle cx="16" cy="4" r="1.3"/>',
  ray: '<path d="M4 16 17 3"/><circle cx="4" cy="16" r="1.3"/><path d="m12 3 5 0 0 5"/>',
  "extended-line":
    '<path d="M3 17 17 3"/><path d="m3 12 0 5 5 0"/><path d="m17 8 0-5-5 0"/>',
  "horizontal-ray":
    '<path d="M4 10h12"/><circle cx="4" cy="10" r="1.3"/><path d="m12 6 4 4-4 4"/>',
  "horizontal-line":
    '<path d="M3 10h14"/><circle cx="10" cy="10" r="1.3"/>',
  "vertical-line":
    '<path d="M10 3v14"/><circle cx="10" cy="10" r="1.3"/>',
  "cross-line": '<path d="M3 10h14M10 3v14"/>',
  arrow: '<path d="M4 16 15 5"/><path d="M9 5h6v6"/>',
  rectangle: '<rect x="3.5" y="5.5" width="13" height="9" rx="1"/>',
};
const HIDE_ICON =
  '<path d="M2 10s3-5 8-5 8 5 8 5-3 5-8 5-8-5-8-5z"/><circle cx="10" cy="10" r="2.2"/>';
const CLEAR_ICON =
  '<path d="M4 6h12"/><path d="M8 6V4h4v2"/><path d="m6 6 1 10h6l1-10"/>';
const MAGNET_ICON =
  '<path d="M5 3.5v6a5 5 0 0 0 10 0v-6"/><path d="M5 6.5h3.5M15 6.5h-3.5"/><path d="M5 3.5h3.5M15 3.5h-3.5"/>';

function isTypingTarget(target: EventTarget | null): boolean {
  return (
    target instanceof HTMLElement &&
    (target instanceof HTMLInputElement ||
      target instanceof HTMLTextAreaElement ||
      target instanceof HTMLSelectElement ||
      target.isContentEditable)
  );
}

function draftDrawing(tool: DrawingTool, points: DrawingPoint[]): Drawing {
  return {
    id: "draft",
    tool,
    points: normalizeDrawingPoints(tool, points),
    visibleIntervals: null,
  };
}

function createId(): string {
  if (typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `d${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
}

export class DrawingController {
  private readonly options: DrawingControllerOptions;
  private readonly buttons = new Map<ToolbarKey, HTMLButtonElement>();
  private readonly intervalButtons = new Map<Interval, HTMLButtonElement>();
  private readonly allVisibilityButton: HTMLButtonElement;
  private drawings: Drawing[] = [];
  private selectedId: string | null = null;
  /** 已落定、尚未提交的锚点；三点工具靠它记录「入场 → 止盈」进度。 */
  private pending: DrawingPoint[] = [];
  private draft: Drawing | null = null;
  private drag: DragState | null = null;
  private mode: DrawingMode = "cursor";
  private enabled = false;
  private visible = true;
  private magnet: boolean;
  private clearing = false;
  private interval = "";
  private readonly history = createDrawingHistory();

  constructor(options: DrawingControllerOptions) {
    this.options = options;
    this.magnet = options.initialMagnet;
    this.allVisibilityButton = this.buildVisibilityPanel();
    this.buildToolbar();
    this.options.chartHost.addEventListener(
      "pointerdown",
      this.handleChartPointerDown,
      true,
    );
    document.addEventListener("keydown", this.handleKeyDown);
    this.updateToolbar();
    this.render();
  }

  /** 数据尚未加载时禁用工具栏，避免在没有坐标系的图上落点。 */
  setEnabled(enabled: boolean): void {
    if (this.enabled === enabled) {
      return;
    }
    this.enabled = enabled;
    if (!enabled) {
      this.setMode("cursor");
    }
    this.updateToolbar();
  }

  /** 多图工作区切换活动面板时，把前置命中检测挂到新的图表容器。 */
  setChartHost(host: HTMLElement): void {
    if (this.options.chartHost === host) {
      return;
    }
    this.options.chartHost.removeEventListener(
      "pointerdown",
      this.handleChartPointerDown,
      true,
    );
    this.options.chartHost = host;
    this.options.chartHost.addEventListener(
      "pointerdown",
      this.handleChartPointerDown,
      true,
    );
  }

  /** 活动面板切换后重绘到新的 ChartView。 */
  refresh(): void {
    this.render();
  }

  getDrawings(): readonly Drawing[] {
    return this.drawings;
  }

  get canUndo(): boolean {
    return this.history.canUndo;
  }

  get canRedo(): boolean {
    return this.history.canRedo;
  }

  /** 撤销上一次绘图变更；无历史或正在拖动时不响应。 */
  undo(): void {
    if (!this.enabled || this.drag !== null) {
      return;
    }
    const snapshot = this.history.undo(this.drawings);
    if (snapshot !== null) {
      this.applySnapshot(snapshot);
    }
  }

  /** 重做被撤销的绘图变更。 */
  redo(): void {
    if (!this.enabled || this.drag !== null) {
      return;
    }
    const snapshot = this.history.redo(this.drawings);
    if (snapshot !== null) {
      this.applySnapshot(snapshot);
    }
  }

  private applySnapshot(drawings: Drawing[]): void {
    this.drawings = drawings;
    this.selectedId = null;
    this.draft = null;
    this.pending = [];
    this.render();
    this.updateVisibilityPanel();
    this.updateToolbar();
    this.options.onChange(this.drawings);
  }

  get isVisible(): boolean {
    return this.visible;
  }

  /** 切换标的/周期时整体替换绘图；当前工具与选中态一并复位，历史栈清空。 */
  setDrawings(drawings: readonly Drawing[]): void {
    this.drawings = cloneDrawings(drawings);
    this.history.reset();
    this.selectedId = null;
    this.draft = null;
    this.pending = [];
    if (this.mode !== "cursor") {
      this.setMode("cursor");
    } else {
      this.render();
    }
    this.updateVisibilityPanel();
    this.updateToolbar();
  }

  /** 当前周期只影响可见性过滤，不修改绘图数据。 */
  setInterval(interval: string): void {
    if (this.interval === interval) {
      return;
    }
    this.interval = interval;
    if (this.selectedId !== null) {
      const selected = this.drawings.find(
        (drawing) => drawing.id === this.selectedId,
      );
      if (selected === undefined || !isDrawingVisibleOn(selected, interval)) {
        this.selectedId = null;
      }
    }
    this.updateVisibilityPanel();
    this.render();
  }

  /** 外部（如「区间」按钮）要求退出当前绘图工具并取消选中。 */
  deactivate(): void {
    if (this.mode !== "cursor") {
      this.setMode("cursor");
    }
    if (this.selectedId !== null) {
      this.selectedId = null;
      this.updateVisibilityPanel();
      this.render();
    }
  }

  /** 当前是否处于绘图工具模式（非光标）；复盘键盘据此让出快捷键。 */
  isDrawingMode(): boolean {
    return this.mode !== "cursor";
  }

  /** 切换到某个工具；再次点击当前工具会回到光标模式。 */
  setMode(mode: DrawingMode): void {
    const next: DrawingMode =
      mode !== "cursor" && mode === this.mode ? "cursor" : mode;
    if (next === this.mode) {
      return;
    }
    this.mode = next;
    this.selectedId = null;
    this.draft = null;
    this.pending = [];
    this.detachCapture();
    this.updateVisibilityPanel();

    if (next !== "cursor") {
      if (!this.visible) {
        this.visible = true;
        this.options.viewport.setDrawingsVisible(true);
      }
      this.options.viewport.setInteractionEnabled(false);
      this.options.capture.hidden = false;
      this.options.hint.hidden = false;
      this.updateHint();
      this.options.capture.addEventListener("click", this.handleCaptureClick);
      this.options.capture.addEventListener(
        "pointermove",
        this.handleCaptureMove,
      );
      this.options.capture.addEventListener(
        "pointerleave",
        this.handleCaptureLeave,
      );
    }

    this.updateToolbar();
    this.render();
    this.options.onModeChange?.(next !== "cursor");
  }

  private detachCapture(): void {
    this.options.capture.hidden = true;
    this.options.hint.hidden = true;
    this.options.viewport.setInteractionEnabled(true);
    this.options.capture.removeEventListener("click", this.handleCaptureClick);
    this.options.capture.removeEventListener(
      "pointermove",
      this.handleCaptureMove,
    );
    this.options.capture.removeEventListener(
      "pointerleave",
      this.handleCaptureLeave,
    );
  }

  private buildToolbar(): void {
    const elements: HTMLElement[] = [];
    elements.push(
      this.createButton("cursor", "选择", CURSOR_ICON),
      this.createSeparator(),
    );
    for (const spec of DRAWING_TOOLS) {
      elements.push(this.createButton(spec.id, spec.label, ICONS[spec.id]));
    }
    elements.push(
      this.createSeparator(),
      this.createButton("magnet", "OHLC 磁吸", MAGNET_ICON),
      this.createButton("hide", "隐藏 / 显示全部绘图", HIDE_ICON),
      this.createButton("clear", "清空该标的全部绘图", CLEAR_ICON),
    );
    this.options.toolbar.replaceChildren(...elements);
  }

  private buildVisibilityPanel(): HTMLButtonElement {
    const label = document.createElement("span");
    label.className = "drawing-visibility-label";
    label.textContent = "可见周期";

    const allButton = document.createElement("button");
    allButton.type = "button";
    allButton.className = "drawing-visibility-chip";
    allButton.textContent = "全部";
    allButton.title = "全部周期可见";
    allButton.addEventListener("click", () => {
      this.setSelectedVisibleIntervals(null);
    });

    const chips: HTMLButtonElement[] = [];
    for (const interval of INTERVALS) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "drawing-visibility-chip";
      button.textContent = interval;
      button.title = `仅在 ${interval} 周期显示`;
      button.addEventListener("click", () => {
        this.toggleVisibleInterval(interval);
      });
      this.intervalButtons.set(interval, button);
      chips.push(button);
    }

    this.options.visibilityPanel.replaceChildren(label, allButton, ...chips);
    this.options.visibilityPanel.hidden = true;
    return allButton;
  }

  private updateVisibilityPanel(): void {
    const drawing = this.drawings.find(
      (item) => item.id === this.selectedId,
    );
    if (drawing === undefined) {
      this.options.visibilityPanel.hidden = true;
      return;
    }
    const all = drawing.visibleIntervals === null;
    this.allVisibilityButton.classList.toggle("active", all);
    this.allVisibilityButton.setAttribute("aria-pressed", String(all));
    for (const [interval, button] of this.intervalButtons) {
      const active =
        all || drawing.visibleIntervals?.includes(interval) === true;
      button.classList.toggle("active", active);
      button.classList.toggle("current", interval === this.interval);
      button.setAttribute("aria-pressed", String(active));
    }
    this.options.visibilityPanel.hidden = false;
  }

  private setSelectedVisibleIntervals(next: Interval[] | null): void {
    const drawing = this.drawings.find(
      (item) => item.id === this.selectedId,
    );
    if (drawing === undefined) {
      return;
    }
    this.history.push(this.drawings);
    drawing.visibleIntervals = next === null ? null : [...next];
    this.options.onChange(this.drawings);
    this.render();
    this.updateVisibilityPanel();
  }

  private toggleVisibleInterval(interval: Interval): void {
    const drawing = this.drawings.find(
      (item) => item.id === this.selectedId,
    );
    if (drawing === undefined) {
      return;
    }
    const selected = new Set<Interval>(
      drawing.visibleIntervals ?? INTERVALS,
    );
    if (selected.has(interval)) {
      if (selected.size === 1) {
        return;
      }
      selected.delete(interval);
    } else {
      selected.add(interval);
    }
    const next = INTERVALS.filter((item) => selected.has(item));
    this.setSelectedVisibleIntervals(
      next.length === INTERVALS.length ? null : next,
    );
  }

  private createButton(
    key: ToolbarKey,
    label: string,
    icon: string,
  ): HTMLButtonElement {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "drawing-tool";
    button.title = label;
    button.setAttribute("aria-label", label);
    button.innerHTML = `<svg viewBox="0 0 20 20" aria-hidden="true">${icon}</svg>`;
    button.addEventListener("click", () => {
      this.handleToolbar(key);
    });
    this.buttons.set(key, button);
    return button;
  }

  private createSeparator(): HTMLElement {
    const separator = document.createElement("div");
    separator.className = "drawing-toolbar-sep";
    return separator;
  }

  private handleToolbar(key: ToolbarKey): void {
    if (!this.enabled) {
      return;
    }
    if (key === "magnet") {
      this.toggleMagnet();
      return;
    }
    if (key === "hide") {
      this.toggleVisible();
      return;
    }
    if (key === "clear") {
      void this.clearAll();
      return;
    }
    this.setMode(key);
  }

  private updateToolbar(): void {
    for (const [key, button] of this.buttons) {
      if (key === "magnet") {
        const label = this.magnet ? "关闭 OHLC 磁吸" : "开启 OHLC 磁吸";
        button.classList.toggle("active", this.magnet);
        button.disabled = !this.enabled;
        button.title = label;
        button.setAttribute("aria-label", label);
        button.setAttribute("aria-pressed", String(this.magnet));
        continue;
      }
      if (key === "hide") {
        button.classList.toggle("active", !this.visible);
        button.disabled = !this.enabled || this.drawings.length === 0;
        button.setAttribute("aria-pressed", String(!this.visible));
        continue;
      }
      if (key === "clear") {
        button.disabled = !this.enabled || this.drawings.length === 0;
        continue;
      }
      const active = this.mode === key;
      button.classList.toggle("active", active);
      button.disabled = !this.enabled;
      button.setAttribute("aria-pressed", String(active));
    }
  }

  private toggleMagnet(): void {
    this.magnet = !this.magnet;
    this.options.onMagnetChange?.(this.magnet);
    this.updateToolbar();
  }

  private isVisibleOnCurrent(drawing: Drawing): boolean {
    return this.interval === "" || isDrawingVisibleOn(drawing, this.interval);
  }

  private render(): void {
    const drawings = this.drawings.filter((drawing) =>
      this.isVisibleOnCurrent(drawing),
    );
    this.options.viewport.setDrawings({
      drawings,
      selectedId: this.selectedId,
      draft: this.draft,
      stepSeconds: intervalSeconds(this.interval),
      priceDigits: this.options.viewport.pricePrecision(),
    });
  }

  private toggleVisible(): void {
    this.visible = !this.visible;
    this.options.viewport.setDrawingsVisible(this.visible);
    if (!this.visible) {
      if (this.mode !== "cursor") {
        this.setMode("cursor");
      }
      this.selectedId = null;
      this.updateVisibilityPanel();
      this.render();
    }
    this.updateToolbar();
  }

  private async clearAll(): Promise<void> {
    if (this.drawings.length === 0 || this.clearing) {
      return;
    }
    this.clearing = true;
    try {
      const confirmed = await this.options.confirm(
        "清空该标的的全部绘图？该操作不可撤销。",
      );
      if (!confirmed) {
        return;
      }
      this.history.push(this.drawings);
      this.drawings = [];
      this.selectedId = null;
      this.draft = null;
      this.setMode("cursor");
      this.render();
      this.updateVisibilityPanel();
      this.updateToolbar();
      this.options.onChange(this.drawings);
    } finally {
      this.clearing = false;
    }
  }

  private removeDrawing(id: string): void {
    const next = this.drawings.filter((drawing) => drawing.id !== id);
    if (next.length === this.drawings.length) {
      return;
    }
    this.history.push(this.drawings);
    this.drawings = next;
    this.selectedId = null;
    this.render();
    this.updateVisibilityPanel();
    this.updateToolbar();
    this.options.onChange(this.drawings);
  }

  private commit(tool: DrawingTool, points: DrawingPoint[]): void {
    const drawing: Drawing = {
      id: createId(),
      tool,
      points: normalizeDrawingPoints(tool, points),
      visibleIntervals: null,
    };
    this.history.push(this.drawings);
    this.drawings = [...this.drawings, drawing];
    this.pending = [];
    this.draft = null;
    this.options.onChange(this.drawings);
    this.setMode("cursor");
    this.selectedId = drawing.id;
    this.render();
    this.updateVisibilityPanel();
    this.updateToolbar();
  }

  private pointAt(x: number, y: number): DrawingPoint | null {
    if (this.magnet) {
      const snapped = this.options.viewport.snapPoint(x, y);
      if (snapped !== null) {
        return snapped;
      }
    }
    const time = this.options.viewport.timeAtX(x);
    const price = this.options.viewport.priceAtY(y);
    if (time === null || price === null) {
      return null;
    }
    return { time, price };
  }

  private inPlot(x: number, y: number): boolean {
    return (
      x >= 0 &&
      x <= this.options.viewport.plotWidth() &&
      y >= 0 &&
      y <= this.options.viewport.plotHeight()
    );
  }

  private eventPoint(
    element: HTMLElement,
    event: MouseEvent | PointerEvent,
  ): { x: number; y: number } {
    const rect = element.getBoundingClientRect();
    const x =
      event.clientX !== 0 ? event.clientX - rect.left : event.offsetX;
    const y =
      event.clientY !== 0 ? event.clientY - rect.top : event.offsetY;
    return { x, y };
  }

  private readonly handleCaptureClick = (event: MouseEvent): void => {
    const mode = this.mode;
    if (!this.enabled || mode === "cursor") {
      return;
    }
    const { x, y } = this.eventPoint(this.options.capture, event);
    if (!this.inPlot(x, y)) {
      return;
    }
    const point = this.pointAt(x, y);
    if (point === null) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();

    const spec = drawingToolSpec(mode);
    if (this.pending.length >= spec.points) {
      return;
    }
    const previous = this.pending[this.pending.length - 1];
    if (
      spec.points === 2 &&
      previous !== undefined &&
      previous.time === point.time &&
      previous.price === point.price
    ) {
      return;
    }
    const next = [...this.pending, point];
    this.pending = next;
    if (next.length >= spec.points) {
      this.commit(mode, next);
      return;
    }
    this.draft = draftDrawing(mode, next);
    this.updateHint();
    this.render();
  };

  private readonly handleCaptureMove = (event: PointerEvent): void => {
    const mode = this.mode;
    if (!this.enabled || mode === "cursor") {
      return;
    }
    const { x, y } = this.eventPoint(this.options.capture, event);
    if (!this.inPlot(x, y)) {
      return;
    }
    const point = this.pointAt(x, y);
    if (point === null) {
      return;
    }
    const spec = drawingToolSpec(mode);
    if (spec.points === 1) {
      this.draft = draftDrawing(mode, [point]);
    } else {
      if (this.pending.length === 0) {
        return;
      }
      this.draft = draftDrawing(mode, [...this.pending, point]);
    }
    this.render();
  };

  private readonly handleCaptureLeave = (): void => {
    const mode = this.mode;
    if (!this.enabled || mode === "cursor") {
      return;
    }
    this.draft =
      this.pending.length > 0
        ? draftDrawing(mode, this.pending)
        : null;
    this.render();
  };

  /** 工具模式下按已落点数切换到下一步提示。 */
  private updateHint(): void {
    if (this.mode === "cursor") {
      return;
    }
    const spec = drawingToolSpec(this.mode);
    const index = Math.min(this.pending.length, spec.hints.length - 1);
    this.options.hint.textContent = spec.hints[index] ?? "";
  }

  private hitTest(x: number, y: number): DrawingHit | null {
    const bounds = {
      width: this.options.viewport.plotWidth(),
      height: this.options.viewport.plotHeight(),
    };
    const selected = this.drawings.find(
      (drawing) =>
        drawing.id === this.selectedId && this.isVisibleOnCurrent(drawing),
    );
    if (selected !== undefined) {
      const anchors = projectDrawingPoints(selected, this.options.viewport);
      const handles =
        anchors === null ? null : drawingHandlePoints(selected, anchors);
      if (handles !== null) {
        for (let index = 0; index < handles.length; index += 1) {
          const handle = handles[index];
          if (
            handle !== undefined &&
            Math.hypot(x - handle.x, y - handle.y) <= HANDLE_TOLERANCE
          ) {
            return { drawing: selected, handleIndex: index };
          }
        }
      }
    }
    for (let index = this.drawings.length - 1; index >= 0; index -= 1) {
      const drawing = this.drawings[index];
      if (
        drawing === undefined ||
        !this.isVisibleOnCurrent(drawing)
      ) {
        continue;
      }
      const anchors = projectDrawingPoints(drawing, this.options.viewport);
      if (anchors === null) {
        continue;
      }
      const segments = drawingSegments(drawing, anchors, bounds);
      const hitLine = segments.some(
        (segment) => distanceToSegment(x, y, segment) <= HIT_TOLERANCE,
      );
      // 仓位工具整块区域都可拖动，不必精确点中细边框。
      const geometry = isPositionTool(drawing.tool)
        ? positionGeometry(anchors)
        : null;
      const hitBox =
        geometry !== null && positionContainsPoint(geometry, x, y);
      if (hitLine || hitBox) {
        return { drawing, handleIndex: null };
      }
    }
    return null;
  }

  private readonly handleChartPointerDown = (event: PointerEvent): void => {
    if (!this.enabled || this.mode !== "cursor" || event.button !== 0) {
      return;
    }
    const { x, y } = this.eventPoint(this.options.chartHost, event);
    if (!this.inPlot(x, y)) {
      return;
    }
    const hit = this.hitTest(x, y);
    if (hit === null) {
      if (this.selectedId !== null) {
        this.selectedId = null;
        this.updateVisibilityPanel();
        this.render();
      }
      return;
    }
    const point = this.pointAt(x, y);
    if (point === null) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    this.selectedId = hit.drawing.id;
    this.updateVisibilityPanel();
    this.drag = {
      pointerId: event.pointerId,
      drawingId: hit.drawing.id,
      handleIndex: hit.handleIndex,
      startX: x,
      startY: y,
      startTime: point.time,
      startPrice: point.price,
      origin: hit.drawing.points.map((anchor) => ({ ...anchor })),
      before: cloneDrawings(this.drawings),
      moved: false,
    };
    window.addEventListener("pointermove", this.handleDragMove);
    window.addEventListener("pointerup", this.handleDragEnd);
    window.addEventListener("pointercancel", this.handleDragEnd);
    this.render();
  };

  private readonly handleDragMove = (event: PointerEvent): void => {
    const drag = this.drag;
    if (drag === null || event.pointerId !== drag.pointerId) {
      return;
    }
    const { x: rawX, y: rawY } = this.eventPoint(
      this.options.chartHost,
      event,
    );
    const x = Math.max(
      0,
      Math.min(this.options.viewport.plotWidth(), rawX),
    );
    const y = Math.max(
      0,
      Math.min(this.options.viewport.plotHeight(), rawY),
    );
    const point = this.pointAt(x, y);
    if (point === null) {
      return;
    }
    const drawing = this.drawings.find(
      (item) => item.id === drag.drawingId,
    );
    if (drawing === undefined) {
      return;
    }
    if (drag.handleIndex !== null) {
      moveDrawingHandle(drawing, drag.handleIndex, point);
    } else {
      const deltaTime = point.time - drag.startTime;
      const deltaPrice = point.price - drag.startPrice;
      drawing.points = drag.origin.map((anchor) => ({
        time: anchor.time + deltaTime,
        price: anchor.price + deltaPrice,
      }));
    }
    // 仓位工具的止损时间跟随止盈右边界，拖动后即时归一化。
    normalizeDrawing(drawing);
    drag.moved =
      drag.moved ||
      Math.abs(rawX - drag.startX) > 1 ||
      Math.abs(rawY - drag.startY) > 1;
    this.render();
  };

  private readonly handleDragEnd = (event: PointerEvent): void => {
    const drag = this.drag;
    if (drag === null || event.pointerId !== drag.pointerId) {
      return;
    }
    this.drag = null;
    window.removeEventListener("pointermove", this.handleDragMove);
    window.removeEventListener("pointerup", this.handleDragEnd);
    window.removeEventListener("pointercancel", this.handleDragEnd);
    if (drag.moved) {
      this.history.push(drag.before);
      this.options.onChange(this.drawings);
    }
    this.render();
  };

  private readonly handleKeyDown = (event: KeyboardEvent): void => {
    if (
      isTypingTarget(event.target) ||
      document.querySelector(".modal:not([hidden])") !== null
    ) {
      return;
    }
    const modifier = event.ctrlKey || event.metaKey;
    if (modifier && (event.key === "z" || event.key === "Z")) {
      event.preventDefault();
      if (event.shiftKey) {
        this.redo();
      } else {
        this.undo();
      }
      return;
    }
    if (modifier && (event.key === "y" || event.key === "Y")) {
      event.preventDefault();
      this.redo();
      return;
    }
    if (event.key === "Escape") {
      if (this.mode !== "cursor") {
        event.preventDefault();
        this.setMode("cursor");
        return;
      }
      if (this.selectedId !== null) {
        event.preventDefault();
        this.selectedId = null;
        this.updateVisibilityPanel();
        this.render();
      }
      return;
    }
    if (
      (event.key === "Delete" || event.key === "Backspace") &&
      this.mode === "cursor" &&
      this.selectedId !== null
    ) {
      event.preventDefault();
      this.removeDrawing(this.selectedId);
    }
  };
}
