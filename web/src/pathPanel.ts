/** 回测结果抽屉的「路径」页签：MAE/MFE 散点、捕获率滚动序列与形态计数。 */

import { percent, signedPercent, signedR } from "./numberFormat.ts";
import {
  buildPathPoints,
  PATH_SHAPE_LABELS,
  pathBounds,
  pathShapeCounts,
  rollingMedian,
  type PathPoint,
} from "./pathModel.ts";
import type {
  BacktestMetrics,
  BacktestPathUnit,
  BacktestResponse,
} from "./types.ts";

const SVG_NS = "http://www.w3.org/2000/svg";
const SCATTER_WIDTH = 460;
const SCATTER_HEIGHT = 236;
const SCATTER_MARGIN = { top: 14, right: 14, bottom: 34, left: 44 };
const ROLLING_WIDTH = 460;
const ROLLING_HEIGHT = 220;
const ROLLING_MARGIN = { top: 14, right: 14, bottom: 30, left: 44 };
const ROLLING_WINDOW = 20;
const MIN_SMOOTH_SAMPLES = 30;

export class PathPanel {
  constructor(private readonly root: HTMLElement) {}

  clear(): void {
    this.root.replaceChildren();
  }

  render(run: BacktestResponse): void {
    this.root.replaceChildren();
    const { unit, points, mixed } = buildPathPoints(run.trades);
    if (points.length === 0) {
      const empty = document.createElement("p");
      empty.className = "path-empty";
      empty.textContent = "本次回测没有可统计的成交路径。";
      this.root.append(empty);
      return;
    }

    this.root.append(
      this.renderSummary(points, run.metrics, unit),
      this.renderCharts(points, unit),
      this.renderShapes(points),
      this.renderNote(unit, mixed),
    );
  }

  private renderSummary(
    points: PathPoint[],
    metrics: BacktestMetrics,
    unit: BacktestPathUnit,
  ): HTMLElement {
    const summary = document.createElement("div");
    summary.className = "path-summary";
    summary.append(
      kpi(
        "路径样本",
        `${points.length} / ${metrics.n} 笔`,
        unit === "r" ? "R 口径 · 全部带止损" : "入场价百分比",
      ),
      kpi(
        "MAE 中位数",
        formatHeat(metrics.median_mae, unit),
        metrics.winner_mean_mae === null
          ? "赢家热度 —"
          : `赢家 ${formatHeat(metrics.winner_mean_mae, unit)}`,
      ),
      kpi(
        "MFE 中位数",
        formatHeat(metrics.median_mfe, unit),
        metrics.p90_mfe === null
          ? "p90 —"
          : `p90 ${formatHeat(metrics.p90_mfe, unit)}`,
      ),
      kpi(
        "捕获率中位数",
        metrics.median_capture === null ? "—" : percent(metrics.median_capture),
        metrics.median_giveback === null
          ? "回吐 —"
          : `回吐 ${formatHeat(metrics.median_giveback, unit)}`,
      ),
    );
    return summary;
  }

  private renderCharts(
    points: PathPoint[],
    unit: BacktestPathUnit,
  ): HTMLElement {
    const grid = document.createElement("div");
    grid.className = "path-grid";
    grid.append(
      pathCard(
        "逆势 — 顺势散点",
        `横轴逆势 · 纵轴顺势 · 单位 ${unit === "r" ? "R" : "%"}`,
        this.renderScatter(points, unit),
      ),
      pathCard(
        "捕获率滚动中位数",
        `${ROLLING_WINDOW} 笔窗口 · 阴影 Q1–Q3`,
        this.renderRolling(points),
      ),
    );
    return grid;
  }

  private renderScatter(
    points: PathPoint[],
    unit: BacktestPathUnit,
  ): HTMLElement {
    const container = document.createElement("div");
    container.className = "path-chart";
    const bounds = pathBounds(points);
    const plotWidth = SCATTER_WIDTH - SCATTER_MARGIN.left - SCATTER_MARGIN.right;
    const plotHeight = SCATTER_HEIGHT - SCATTER_MARGIN.top - SCATTER_MARGIN.bottom;

    const chart = svg("svg", {
      viewBox: `0 0 ${SCATTER_WIDTH} ${SCATTER_HEIGHT}`,
      role: "img",
      "aria-label": "最大逆势与最大顺势散点图",
    });

    for (const ratio of [0, 0.25, 0.5, 0.75, 1]) {
      const x = SCATTER_MARGIN.left + ratio * plotWidth;
      const y = SCATTER_MARGIN.top + (1 - ratio) * plotHeight;
      chart.append(
        svg("line", {
          class: "path-grid-line",
          x1: x,
          y1: SCATTER_MARGIN.top,
          x2: x,
          y2: SCATTER_MARGIN.top + plotHeight,
        }),
        svg("line", {
          class: "path-grid-line",
          x1: SCATTER_MARGIN.left,
          y1: y,
          x2: SCATTER_MARGIN.left + plotWidth,
          y2: y,
        }),
      );
      if (ratio > 0) {
        chart.append(
          text(formatAxis(bounds.maxHeat * ratio), {
            class: "path-axis-label",
            x,
            y: SCATTER_MARGIN.top + plotHeight + 14,
            "text-anchor": "middle",
          }),
          text(formatAxis(bounds.maxMfe * ratio), {
            class: "path-axis-label",
            x: SCATTER_MARGIN.left - 8,
            y: y + 3,
            "text-anchor": "end",
          }),
        );
      }
    }

    for (const point of points) {
      const heat = Math.min(point.heat, bounds.maxHeat);
      const mfe = Math.min(point.mfe, bounds.maxMfe);
      const cx = SCATTER_MARGIN.left + (heat / bounds.maxHeat) * plotWidth;
      const cy =
        SCATTER_MARGIN.top + plotHeight - (mfe / bounds.maxMfe) * plotHeight;
      const dot = svg("circle", {
        class: point.result > 0 ? "path-dot-win" : "path-dot-loss",
        cx,
        cy,
        r: 3,
      });
      const title = document.createElementNS(SVG_NS, "title");
      title.textContent =
        `#${point.index} · 逆势 ${formatHeat(point.heat, unit)} · ` +
        `顺势 ${formatHeat(point.mfe, unit)} · ` +
        `捕获 ${point.capture === null ? "—" : percent(point.capture)} · ` +
        `回吐 ${formatHeat(point.giveback, unit)} · ` +
        `净 ${formatResult(point.result, unit)} · ` +
        `${PATH_SHAPE_LABELS[point.shape]}`;
      dot.append(title);
      chart.append(dot);
    }

    chart.append(
      text(`最大逆势（${unit === "r" ? "R" : "%"}）`, {
        class: "path-axis-title",
        x: SCATTER_MARGIN.left + plotWidth / 2,
        y: SCATTER_HEIGHT - 2,
        "text-anchor": "middle",
      }),
    );
    container.append(chart, legend());
    return container;
  }

  private renderRolling(points: PathPoint[]): HTMLElement {
    const container = document.createElement("div");
    container.className = "path-chart";
    if (points.length < MIN_SMOOTH_SAMPLES) {
      const note = document.createElement("p");
      note.className = "path-empty";
      note.textContent =
        `样本 ${points.length} < ${MIN_SMOOTH_SAMPLES}，只展示散点与形态，` +
        "不画平滑线，也不据此下结论。";
      container.append(note);
      return container;
    }

    const rolling = rollingMedian(points, "capture", ROLLING_WINDOW);
    if (rolling.length < 2) {
      const note = document.createElement("p");
      note.className = "path-empty";
      note.textContent = "可用捕获率样本不足，无法绘制滚动序列。";
      container.append(note);
      return container;
    }

    const plotWidth = ROLLING_WIDTH - ROLLING_MARGIN.left - ROLLING_MARGIN.right;
    const plotHeight = ROLLING_HEIGHT - ROLLING_MARGIN.top - ROLLING_MARGIN.bottom;
    const values = rolling.flatMap((point) => [point.low, point.high, 0]);
    const rawMin = Math.min(...values);
    const rawMax = Math.max(...values);
    const pad = Math.max(0.05, (rawMax - rawMin) * 0.12);
    const minValue = rawMin - pad;
    const maxValue = rawMax + pad;
    const span = maxValue - minValue;
    const firstIndex = rolling[0]?.index ?? 0;
    const lastIndex = rolling[rolling.length - 1]?.index ?? firstIndex;
    const xSpan = Math.max(1, lastIndex - firstIndex);
    const x = (index: number) =>
      ROLLING_MARGIN.left + ((index - firstIndex) / xSpan) * plotWidth;
    const y = (value: number) =>
      ROLLING_MARGIN.top + plotHeight - ((value - minValue) / span) * plotHeight;

    const chart = svg("svg", {
      viewBox: `0 0 ${ROLLING_WIDTH} ${ROLLING_HEIGHT}`,
      role: "img",
      "aria-label": "捕获率滚动中位数与四分位带",
    });

    const zeroY = y(0);
    chart.append(
      svg("line", {
        class: "path-zero-line",
        x1: ROLLING_MARGIN.left,
        y1: zeroY,
        x2: ROLLING_MARGIN.left + plotWidth,
        y2: zeroY,
      }),
    );

    const highPath = rolling
      .map((point, index) => {
        const command = index === 0 ? "M" : "L";
        return `${command}${x(point.index).toFixed(2)} ${y(point.high).toFixed(2)}`;
      })
      .join(" ");
    const lowPath = [...rolling]
      .reverse()
      .map((point) => `L${x(point.index).toFixed(2)} ${y(point.low).toFixed(2)}`)
      .join(" ");
    chart.append(
      svg("path", {
        class: "path-band",
        d: `${highPath} ${lowPath} Z`,
      }),
    );
    chart.append(
      svg("path", {
        class: "path-median",
        d: rolling
          .map((point, index) => {
            const command = index === 0 ? "M" : "L";
            return `${command}${x(point.index).toFixed(2)} ${y(point.median).toFixed(2)}`;
          })
          .join(" "),
      }),
    );

    chart.append(
      text(percent(maxValue), {
        class: "path-axis-label",
        x: ROLLING_MARGIN.left - 8,
        y: ROLLING_MARGIN.top + 4,
        "text-anchor": "end",
      }),
      text(percent(minValue), {
        class: "path-axis-label",
        x: ROLLING_MARGIN.left - 8,
        y: ROLLING_MARGIN.top + plotHeight + 4,
        "text-anchor": "end",
      }),
      text(`#${firstIndex}`, {
        class: "path-axis-label",
        x: ROLLING_MARGIN.left,
        y: ROLLING_HEIGHT - 4,
        "text-anchor": "start",
      }),
      text(`#${lastIndex}`, {
        class: "path-axis-label",
        x: ROLLING_MARGIN.left + plotWidth,
        y: ROLLING_HEIGHT - 4,
        "text-anchor": "end",
      }),
    );

    container.append(chart);
    return container;
  }

  private renderShapes(points: PathPoint[]): HTMLElement {
    const counts = pathShapeCounts(points);
    const maxCount = Math.max(1, ...counts.map((item) => item.count));
    const body = document.createElement("div");
    body.className = "path-shapes";
    for (const item of counts) {
      const row = document.createElement("div");
      row.className = "path-shape-row";
      const label = document.createElement("span");
      label.className = "path-shape-label";
      label.textContent = item.label;
      const track = document.createElement("span");
      track.className = "path-shape-track";
      const fill = document.createElement("span");
      fill.className = `path-shape-fill ${shapeTone(item.shape)}`;
      fill.style.width = `${(item.count / maxCount) * 100}%`;
      track.append(fill);
      const count = document.createElement("span");
      count.className = "path-shape-count";
      count.textContent = `${item.count}`;
      row.append(label, track, count);
      body.append(row);
    }
    return pathCard("路径形态", "两个极值的先后关系", body);
  }

  private renderNote(
    unit: BacktestPathUnit,
    mixed: boolean,
  ): HTMLElement {
    const note = document.createElement("p");
    note.className = "results-note";
    const lines = [
      unit === "r"
        ? "路径指标只做诊断；策略带止损，按 R 归一，R = 入场时初始止损距离。"
        : "路径指标只做诊断；策略无止损，按入场价百分比统计。",
      "MAE 热度取 |mae|，止损/止盈触发侧截断到出场价。",
      "散点坐标上限取 p95，超出部分贴边显示。",
    ];
    if (mixed) {
      lines.push("部分成交没有止损，统一退回百分比口径，避免混用单位。");
    }
    note.textContent = lines.join(" ｜ ");
    return note;
  }
}

function pathCard(title: string, hint: string, body: HTMLElement): HTMLElement {
  const section = document.createElement("section");
  section.className = "overview-card path-card";
  const header = document.createElement("header");
  header.className = "overview-card-head";
  const heading = document.createElement("h3");
  heading.textContent = title;
  const detail = document.createElement("span");
  detail.textContent = hint;
  header.append(heading, detail);
  section.append(header, body);
  return section;
}

function kpi(label: string, value: string, hint: string): HTMLElement {
  const cell = document.createElement("div");
  cell.className = "path-kpi";
  const name = document.createElement("span");
  name.className = "path-kpi-label";
  name.textContent = label;
  const main = document.createElement("strong");
  main.className = "path-kpi-value";
  main.textContent = value;
  const sub = document.createElement("em");
  sub.className = "path-kpi-hint";
  sub.textContent = hint;
  cell.append(name, main, sub);
  return cell;
}

function legend(): HTMLElement {
  const row = document.createElement("div");
  row.className = "path-legend";
  for (const [className, label] of [
    ["path-legend-win", "盈利"],
    ["path-legend-loss", "亏损"],
  ] as const) {
    const item = document.createElement("span");
    item.className = `path-legend-item ${className}`;
    item.textContent = label;
    row.append(item);
  }
  return row;
}

function shapeTone(shape: string): string {
  if (shape === "adverse_first" || shape === "adverse_only") {
    return "warn";
  }
  if (shape === "favorable_first" || shape === "favorable_only") {
    return "win";
  }
  return "neutral";
}

function formatHeat(value: number | null, unit: BacktestPathUnit): string {
  if (value === null) {
    return "—";
  }
  return unit === "r" ? `${value.toFixed(2)}R` : `${(value * 100).toFixed(2)}%`;
}

function formatResult(value: number, unit: BacktestPathUnit): string {
  return unit === "r" ? signedR(value) : signedPercent(value);
}

function formatAxis(value: number): string {
  return value >= 10 ? value.toFixed(0) : value.toFixed(1);
}

function svg(
  tag: string,
  attributes: Record<string, string | number>,
): SVGElement {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [name, value] of Object.entries(attributes)) {
    node.setAttribute(name, String(value));
  }
  return node;
}

function text(
  content: string,
  attributes: Record<string, string | number>,
): SVGTextElement {
  const node = svg("text", attributes) as SVGTextElement;
  node.textContent = content;
  return node;
}
