/**
 * 绘图交互控制器：左侧浮动工具栏、两次单击定点、选择/拖动/删除。
 *
 * 工具模式用透明捕获层接管图表手势（与区间框选一致）；光标模式在 #chart
 * 捕获阶段先做命中检测，命中时阻止 lightweight-charts 平移并进入拖动。
 */

import {
  DRAWING_TOOLS,
  distanceToSegment,
  drawingSegments,
  drawingToolSpec,
  projectDrawingPoints,
  type Drawing,
  type DrawingMode,
  type DrawingPoint,
  type DrawingTool,
} from "./drawings";
import type { DrawingRenderState } from "./drawingLayer";

export interface DrawingViewport {
  timeToX(time: number): number | null;
  timeAtX(x: number): number | null;
  priceToY(price: number): number | null;
  priceAtY(y: number): number | null;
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
  /** null 表示命中线身，数字表示命中该锚点手柄。 */
  anchorIndex: number | null;
}

interface DragState {
  pointerId: number;
  drawingId: string;
  anchorIndex: number | null;
  startX: number;
  startY: number;
  startTime: number;
  startPrice: number;
  origin: DrawingPoint[];
  moved: boolean;
}

const HIT_TOLERANCE = 6;
const HANDLE_TOLERANCE = 9;

const CURSOR_ICON = '<path d="m5 3 4.4 13 2.3-5.3L17 8.4z"/>';
const ICONS: Record<DrawingTool, string> = {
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

function createId(): string {
  if (typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `d${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
}

export class DrawingController {
  private readonly options: DrawingControllerOptions;
  private readonly buttons = new Map<ToolbarKey, HTMLButtonElement>();
  private drawings: Drawing[] = [];
  private selectedId: string | null = null;
  private draft: Drawing | null = null;
  private drag: DragState | null = null;
  private mode: DrawingMode = "cursor";
  private enabled = false;
  private visible = true;
  private magnet: boolean;
  private clearing = false;

  constructor(options: DrawingControllerOptions) {
    this.options = options;
    this.magnet = options.initialMagnet;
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

  /** 切换标的/周期时整体替换绘图；当前工具与选中态一并复位。 */
  setDrawings(drawings: readonly Drawing[]): void {
    this.drawings = drawings.map((drawing) => ({
      id: drawing.id,
      tool: drawing.tool,
      points: drawing.points.map((point) => ({ ...point })),
    }));
    this.selectedId = null;
    this.draft = null;
    if (this.mode !== "cursor") {
      this.setMode("cursor");
    } else {
      this.render();
    }
    this.updateToolbar();
  }

  /** 外部（如「区间」按钮）要求退出当前绘图工具。 */
  deactivate(): void {
    if (this.mode !== "cursor") {
      this.setMode("cursor");
    }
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
    this.detachCapture();

    if (next !== "cursor") {
      if (!this.visible) {
        this.visible = true;
        this.options.viewport.setDrawingsVisible(true);
      }
      this.options.viewport.setInteractionEnabled(false);
      this.options.capture.hidden = false;
      this.options.hint.hidden = false;
      this.options.hint.textContent = drawingToolSpec(next).hint;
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
      this.createButton("clear", "清空当前周期全部绘图", CLEAR_ICON),
    );
    this.options.toolbar.replaceChildren(...elements);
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

  private render(): void {
    this.options.viewport.setDrawings({
      drawings: this.drawings,
      selectedId: this.selectedId,
      draft: this.draft,
    });
  }

  private toggleVisible(): void {
    this.visible = !this.visible;
    this.options.viewport.setDrawingsVisible(this.visible);
    if (!this.visible) {
      this.setMode("cursor");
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
        "清空当前周期的全部绘图？该操作不可撤销。",
      );
      if (!confirmed) {
        return;
      }
      this.drawings = [];
      this.selectedId = null;
      this.draft = null;
      this.setMode("cursor");
      this.render();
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
    this.drawings = next;
    this.selectedId = null;
    this.render();
    this.updateToolbar();
    this.options.onChange(this.drawings);
  }

  private commit(tool: DrawingTool, points: DrawingPoint[]): void {
    const drawing: Drawing = { id: createId(), tool, points };
    this.drawings = [...this.drawings, drawing];
    this.draft = null;
    this.options.onChange(this.drawings);
    this.setMode("cursor");
    this.selectedId = drawing.id;
    this.render();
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

    if (drawingToolSpec(mode).points === 1) {
      this.commit(mode, [point]);
      return;
    }
    const draft = this.draft;
    if (draft === null) {
      this.draft = { id: "draft", tool: mode, points: [point] };
      this.options.hint.textContent =
        "移动鼠标预览，再次单击完成 · Esc 取消";
      this.render();
      return;
    }
    const first = draft.points[0];
    if (first === undefined) {
      return;
    }
    if (first.time === point.time && first.price === point.price) {
      return;
    }
    this.commit(mode, [first, point]);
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
      this.draft = { id: "draft", tool: mode, points: [point] };
    } else {
      const first = this.draft?.points[0];
      if (first === undefined) {
        return;
      }
      this.draft = { id: "draft", tool: mode, points: [first, point] };
    }
    this.render();
  };

  private readonly handleCaptureLeave = (): void => {
    const mode = this.mode;
    if (!this.enabled || mode === "cursor" || this.draft === null) {
      return;
    }
    const first = this.draft.points[0];
    this.draft =
      drawingToolSpec(mode).points === 2 && first !== undefined
        ? { id: "draft", tool: mode, points: [first] }
        : null;
    this.render();
  };

  private hitTest(x: number, y: number): DrawingHit | null {
    const bounds = {
      width: this.options.viewport.plotWidth(),
      height: this.options.viewport.plotHeight(),
    };
    const selected = this.drawings.find(
      (drawing) => drawing.id === this.selectedId,
    );
    if (selected !== undefined) {
      const anchors = projectDrawingPoints(selected, this.options.viewport);
      if (anchors !== null) {
        for (let index = 0; index < anchors.length; index += 1) {
          const anchor = anchors[index];
          if (
            anchor !== undefined &&
            Math.hypot(x - anchor.x, y - anchor.y) <= HANDLE_TOLERANCE
          ) {
            return { drawing: selected, anchorIndex: index };
          }
        }
      }
    }
    for (let index = this.drawings.length - 1; index >= 0; index -= 1) {
      const drawing = this.drawings[index];
      if (drawing === undefined) {
        continue;
      }
      const anchors = projectDrawingPoints(drawing, this.options.viewport);
      if (anchors === null) {
        continue;
      }
      const segments = drawingSegments(drawing, anchors, bounds);
      if (
        segments.some(
          (segment) => distanceToSegment(x, y, segment) <= HIT_TOLERANCE,
        )
      ) {
        return { drawing, anchorIndex: null };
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
    this.drag = {
      pointerId: event.pointerId,
      drawingId: hit.drawing.id,
      anchorIndex: hit.anchorIndex,
      startX: x,
      startY: y,
      startTime: point.time,
      startPrice: point.price,
      origin: hit.drawing.points.map((anchor) => ({ ...anchor })),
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
    if (drag.anchorIndex !== null) {
      const anchor = drawing.points[drag.anchorIndex];
      if (anchor === undefined) {
        return;
      }
      anchor.time = point.time;
      anchor.price = point.price;
    } else {
      const deltaTime = point.time - drag.startTime;
      const deltaPrice = point.price - drag.startPrice;
      drawing.points = drag.origin.map((anchor) => ({
        time: anchor.time + deltaTime,
        price: anchor.price + deltaPrice,
      }));
    }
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
    if (event.key === "Escape") {
      if (this.mode !== "cursor") {
        event.preventDefault();
        this.setMode("cursor");
        return;
      }
      if (this.selectedId !== null) {
        event.preventDefault();
        this.selectedId = null;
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
