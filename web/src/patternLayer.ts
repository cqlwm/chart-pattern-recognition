import {
  LineSeries,
  LineStyle,
  type IChartApi,
  type IChartApiBase,
  type IPrimitivePaneRenderer,
  type IPrimitivePaneView,
  type ISeriesApi,
  type ISeriesPrimitive,
  type Logical,
  type SeriesAttachedParameter,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import type { CanvasRenderingTarget2D } from "fancy-canvas";

import type { GuideRole, Pattern, PatternLine } from "./types";

const HIGHLIGHT_COLOR = "rgba(88, 166, 255, 0.18)";
const HIGHLIGHT_BORDER = "rgba(88, 166, 255, 0.55)";

const GUIDE_STYLES: Record<
  GuideRole,
  { color: string; lineStyle: LineStyle }
> = {
  neckline: { color: "#f0b90b", lineStyle: LineStyle.Dashed },
  upper: { color: "#a371f7", lineStyle: LineStyle.Solid },
  lower: { color: "#3fb950", lineStyle: LineStyle.Solid },
};

/** 在 K 线背景层绘制形态区间，随缩放/平移实时重算坐标。 */
class RangeHighlightPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApiBase<Time> | null = null;
  private requestUpdate: (() => void) | null = null;
  private from = -1;
  private to = -1;
  private readonly renderer: IPrimitivePaneRenderer;
  private readonly views: readonly IPrimitivePaneView[];

  constructor() {
    this.renderer = {
      draw: () => undefined,
      drawBackground: (target) => {
        this.paint(target);
      },
    };
    this.views = [
      {
        zOrder: () => "bottom",
        renderer: () => this.renderer,
      },
    ];
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.chart = param.chart;
    this.requestUpdate = param.requestUpdate;
  }

  detached(): void {
    this.chart = null;
    this.requestUpdate = null;
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this.views;
  }

  setRange(from: number, to: number): void {
    this.from = from;
    this.to = to;
    this.requestUpdate?.();
  }

  clear(): void {
    this.from = -1;
    this.to = -1;
    this.requestUpdate?.();
  }

  private paint(target: CanvasRenderingTarget2D): void {
    if (this.chart === null || this.from < 0 || this.to < this.from) {
      return;
    }
    const timeScale = this.chart.timeScale();
    const left = timeScale.logicalToCoordinate(this.from as Logical);
    const right = timeScale.logicalToCoordinate(this.to as Logical);
    if (left === null || right === null) {
      return;
    }
    target.useBitmapCoordinateSpace(
      ({ context, horizontalPixelRatio, bitmapSize }) => {
        const leftPx = left * horizontalPixelRatio;
        const widthPx = Math.max(1, (right - left) * horizontalPixelRatio);
        context.fillStyle = HIGHLIGHT_COLOR;
        context.fillRect(leftPx, 0, widthPx, bitmapSize.height);
        context.strokeStyle = HIGHLIGHT_BORDER;
        context.lineWidth = Math.max(1, horizontalPixelRatio);
        context.strokeRect(leftPx, 0, widthPx, bitmapSize.height);
      },
    );
  }
}

/** 形态叠加层：区间高亮 + 颈线/轨道。 */
export class PatternLayer {
  private readonly chart: IChartApi;
  private readonly highlight = new RangeHighlightPrimitive();
  private readonly guides = new Map<GuideRole, ISeriesApi<"Line">>();

  constructor(chart: IChartApi, candles: ISeriesApi<"Candlestick">) {
    this.chart = chart;
    candles.attachPrimitive(this.highlight);
  }

  focus(pattern: Pattern, barCount: number): void {
    if (barCount <= 0) {
      return;
    }
    const timeScale = this.chart.timeScale();
    const start = timeScale.timeToIndex(
      pattern.start_time as UTCTimestamp,
      false,
    );
    const end = timeScale.timeToIndex(
      (pattern.confirmed_at_time ?? pattern.end_time) as UTCTimestamp,
      false,
    );
    if (start === null || end === null) {
      this.clear();
      return;
    }

    const from = Number(start);
    const to = Number(end);
    this.scrollIntoView((from + to) / 2, barCount);
    this.highlight.setRange(from, to);
    this.setGuides(pattern.lines);
  }

  /** 把某根 K 线滚到视口中央，不改变缩放；信号与形态共用。 */
  scrollToIndex(index: number, barCount: number): void {
    this.scrollIntoView(index, barCount);
  }

  /**
   * 只横向滚动、不改变缩放：把指定位置移到视口中央，barSpacing 保持用户当前的选择。
   * `setVisibleLogicalRange` 会按区间重算 barSpacing（见 lightweight-charts 的
   * `_internal_setVisibleRange`），所以这里改为换算成 rightOffset 再滚。
   */
  private scrollIntoView(center: number, barCount: number): void {
    const timeScale = this.chart.timeScale();
    const barSpacing = timeScale.options().barSpacing;
    const width = timeScale.width();
    if (!Number.isFinite(barSpacing) || barSpacing <= 0 || width <= 0) {
      return;
    }
    const visibleBars = width / barSpacing;
    // rightOffset = 目标位置 - 最后一根索引 + 半屏；上限半屏，正好把最新 K 线居中。
    const rightOffset = Math.min(
      center - (barCount - 1) + visibleBars / 2,
      visibleBars / 2,
    );
    timeScale.scrollToPosition(rightOffset, false);
  }

  clear(): void {
    this.highlight.clear();
    for (const series of this.guides.values()) {
      series.setData([]);
    }
  }

  private setGuides(lines: PatternLine[]): void {
    const used = new Set<GuideRole>();
    for (const line of lines) {
      this.guidesFor(line.role).setData([
        {
          time: line.start_time as UTCTimestamp,
          value: line.start_value,
        },
        {
          time: line.end_time as UTCTimestamp,
          value: line.end_value,
        },
      ]);
      used.add(line.role);
    }
    for (const [role, series] of this.guides) {
      if (!used.has(role)) {
        series.setData([]);
      }
    }
  }

  private guidesFor(role: GuideRole): ISeriesApi<"Line"> {
    const existing = this.guides.get(role);
    if (existing !== undefined) {
      return existing;
    }
    const style = GUIDE_STYLES[role];
    const series = this.chart.addSeries(LineSeries, {
      color: style.color,
      lineWidth: 1,
      lineStyle: style.lineStyle,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
      pointMarkersVisible: false,
    });
    this.guides.set(role, series);
    return series;
  }
}
