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

import { patternBoxColors, patternBoxLabel } from "./patternAnnotations";
import type { GuideRole, Pattern, PatternLine } from "./types";

const LABEL_COLOR = "#e3e9f0";

const GUIDE_STYLES: Record<
  GuideRole,
  { color: string; lineStyle: LineStyle }
> = {
  neckline: { color: "#f0b90b", lineStyle: LineStyle.Dashed },
  upper: { color: "#a371f7", lineStyle: LineStyle.Solid },
  lower: { color: "#3fb950", lineStyle: LineStyle.Solid },
};

interface PaintedRange {
  from: number;
  to: number;
  fill: string;
  border: string;
  label: string;
}

interface GuideEntry {
  key: string;
  line: PatternLine;
}

/** 在 K 线背景层绘制形态区间（可多个），随缩放/平移实时重算坐标。 */
class RangeHighlightPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApiBase<Time> | null = null;
  private requestUpdate: (() => void) | null = null;
  private ranges: readonly PaintedRange[] = [];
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

  setRanges(ranges: readonly PaintedRange[]): void {
    this.ranges = ranges;
    this.requestUpdate?.();
  }

  clear(): void {
    this.setRanges([]);
  }

  private paint(target: CanvasRenderingTarget2D): void {
    if (this.chart === null || this.ranges.length === 0) {
      return;
    }
    const timeScale = this.chart.timeScale();
    target.useBitmapCoordinateSpace(
      ({
        context,
        horizontalPixelRatio,
        verticalPixelRatio,
        bitmapSize,
      }) => {
        for (const range of this.ranges) {
          const left = timeScale.logicalToCoordinate(range.from as Logical);
          const right = timeScale.logicalToCoordinate(range.to as Logical);
          if (left === null || right === null) {
            continue;
          }
          const leftPx = Math.min(left, right) * horizontalPixelRatio;
          const widthPx = Math.max(
            1,
            Math.abs(right - left) * horizontalPixelRatio,
          );
          context.fillStyle = range.fill;
          context.fillRect(leftPx, 0, widthPx, bitmapSize.height);
          context.strokeStyle = range.border;
          context.lineWidth = Math.max(1, horizontalPixelRatio);
          context.strokeRect(leftPx, 0, widthPx, bitmapSize.height);
          if (range.label !== "") {
            context.fillStyle = LABEL_COLOR;
            context.font = `${Math.round(11 * verticalPixelRatio)}px 'IBM Plex Sans', sans-serif`;
            context.textBaseline = "top";
            context.fillText(
              range.label,
              leftPx + 6 * horizontalPixelRatio,
              8 * verticalPixelRatio,
            );
          }
        }
      },
    );
  }
}

/** 形态叠加层：区间高亮（可多个）+ 颈线/轨道。 */
export class PatternLayer {
  private readonly chart: IChartApi;
  private readonly highlight = new RangeHighlightPrimitive();
  private readonly guides = new Map<string, ISeriesApi<"Line">>();

  constructor(chart: IChartApi, candles: ISeriesApi<"Candlestick">) {
    this.chart = chart;
    candles.attachPrimitive(this.highlight);
  }

  focus(pattern: Pattern, barCount: number): void {
    if (barCount <= 0) {
      return;
    }
    const range = this.patternRange(pattern);
    if (range === null) {
      this.clear();
      return;
    }

    this.scrollIntoView((range.from + range.to) / 2, barCount);
    this.highlight.setRanges([range.painted]);
    this.setGuides(
      pattern.lines.map((line) => ({ key: `${pattern.id}:${line.role}`, line })),
    );
  }

  /**
   * 同时标注多个形态（示例/复盘整窗展示）：每个形态一个区间盒 + 自己的骨架线。
   *
   * 与 `focus` 的区别是不滚动、不改变缩放，便于一屏看完所有形态。
   */
  showPatterns(patterns: readonly Pattern[]): void {
    const painted: PaintedRange[] = [];
    const guides: GuideEntry[] = [];
    for (const pattern of patterns) {
      const range = this.patternRange(pattern);
      if (range !== null) {
        painted.push(range.painted);
      }
      for (const line of pattern.lines) {
        guides.push({ key: `${pattern.id}:${line.role}`, line });
      }
    }
    this.highlight.setRanges(painted);
    this.setGuides(guides);
  }

  /** 把某根 K 线滚到视口中央，不改变缩放；信号与形态共用。 */
  scrollToIndex(index: number, barCount: number): void {
    this.scrollIntoView(index, barCount);
  }

  clear(): void {
    this.highlight.clear();
    for (const series of this.guides.values()) {
      series.setData([]);
    }
  }

  private patternRange(
    pattern: Pattern,
  ): { from: number; to: number; painted: PaintedRange } | null {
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
      return null;
    }
    const from = Number(start);
    const to = Number(end);
    const colors = patternBoxColors(pattern);
    return {
      from,
      to,
      painted: {
        from,
        to,
        fill: colors.fill,
        border: colors.border,
        label: patternBoxLabel(pattern),
      },
    };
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

  private setGuides(entries: readonly GuideEntry[]): void {
    const used = new Set<string>();
    for (const entry of entries) {
      this.guidesFor(entry.key, entry.line.role).setData([
        {
          time: entry.line.start_time as UTCTimestamp,
          value: entry.line.start_value,
        },
        {
          time: entry.line.end_time as UTCTimestamp,
          value: entry.line.end_value,
        },
      ]);
      used.add(entry.key);
    }
    for (const [key, series] of this.guides) {
      if (!used.has(key)) {
        series.setData([]);
      }
    }
  }

  private guidesFor(key: string, role: GuideRole): ISeriesApi<"Line"> {
    const existing = this.guides.get(key);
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
    this.guides.set(key, series);
    return series;
  }
}
