/** 回测概览图表的纯 SVG 生成器：不依赖 DOM，便于 Node 直接断言。 */

import { signedUsd } from "./backtestMetrics.ts";
import { signedPercent } from "./numberFormat.ts";
import type {
  BacktestPeriodGranularity,
  BacktestResponse,
} from "./types.ts";

type AnalyticsHost = Pick<BacktestResponse, "analytics">;

const WIDTH = 720;
const HEIGHT = 180;
const PAD_X = 10;
const PAD_Y = 16;

export interface MainChartOptions {
  view: "performance" | "drawdown";
  unit: "$" | "%";
  showStrategy: boolean;
  showBenchmark: boolean;
  showMargin: boolean;
}

interface SeriesPoint {
  time: number;
  value: number | null;
}

function fixed(value: number): string {
  return value.toFixed(2);
}

function scaleY(value: number, min: number, max: number): number {
  const span = max - min || 1;
  return PAD_Y + ((max - value) / span) * (HEIGHT - PAD_Y * 2);
}

function xAt(index: number, count: number): number {
  if (count <= 1) {
    return WIDTH / 2;
  }
  return PAD_X + (index / (count - 1)) * (WIDTH - PAD_X * 2);
}

function wrapSvg(label: string, content: string): string {
  return `<svg xmlns="http://www.w3.org/2000/svg" class="chart-svg" viewBox="0 0 ${WIDTH} ${HEIGHT}" preserveAspectRatio="none" role="img" aria-label="${label}">${content}</svg>`;
}

function formatUnitValue(value: number, unit: "$" | "%"): string {
  return unit === "$" ? signedUsd(value) : signedPercent(value);
}

function linePath(
  points: readonly SeriesPoint[],
  min: number,
  max: number,
  xScale: (index: number) => number,
): string {
  const parts: string[] = [];
  let started = false;
  points.forEach((point, index) => {
    if (point.value === null) {
      started = false;
      return;
    }
    const x = fixed(xScale(index));
    const y = fixed(scaleY(point.value, min, max));
    parts.push(`${started ? "L" : "M"} ${x} ${y}`);
    started = true;
  });
  return parts.join(" ");
}

function areaPath(
  points: readonly SeriesPoint[],
  min: number,
  max: number,
  xScale: (index: number) => number,
  baselineY: number,
): string {
  const valid = points
    .map((point, index) => ({ point, index }))
    .filter(({ point }) => point.value !== null);
  const first = valid[0];
  const last = valid[valid.length - 1];
  if (valid.length < 2 || first === undefined || last === undefined) {
    return "";
  }
  const line = valid
    .map(({ point, index }, position) => {
      const x = fixed(xScale(index));
      const y = fixed(scaleY(point.value ?? 0, min, max));
      return `${position === 0 ? "M" : "L"} ${x} ${y}`;
    })
    .join(" ");
  return `${line} L ${fixed(xScale(last.index))} ${fixed(baselineY)} L ${fixed(xScale(first.index))} ${fixed(baselineY)} Z`;
}

function strategySeries(run: AnalyticsHost, unit: "$" | "%"): SeriesPoint[] {
  const account = run.analytics.account;
  const initial = account.initial_capital;
  return account.equity_curve.map((point) => ({
    time: point.time,
    value:
      point.value === null
        ? null
        : unit === "$"
          ? point.value - initial
          : (point.value - initial) / initial,
  }));
}

function benchmarkSeries(run: AnalyticsHost, unit: "$" | "%"): SeriesPoint[] {
  const initial = run.analytics.account.initial_capital;
  return run.analytics.benchmark.curves.map((point) => ({
    time: point.time,
    value:
      unit === "$" ? point.benchmark_pnl_u : point.benchmark_pnl_u / initial,
  }));
}

function drawdownSeries(run: AnalyticsHost, unit: "$" | "%"): SeriesPoint[] {
  const initial = run.analytics.account.initial_capital;
  return run.analytics.account.drawdown_curve.map((point) => ({
    time: point.time,
    value:
      point.value === null
        ? null
        : unit === "$"
          ? point.value
          : point.value / initial,
  }));
}

function marginMarkers(
  run: AnalyticsHost,
  options: MainChartOptions,
  count: number,
  xScale: (index: number) => number,
  series: readonly SeriesPoint[],
  min: number,
  max: number,
  fallbackY: number,
): string {
  const account = run.analytics.account;
  if (!options.showMargin || account.margin_calls <= 0) {
    return "";
  }
  const byTime = new Map<number, number | null>();
  for (const point of series) {
    byTime.set(point.time, point.value);
  }
  const parts: string[] = [];
  account.margin_utilization_curve.forEach((point, index) => {
    if (point.value === null || point.value <= 1.0) {
      return;
    }
    const seriesValue = byTime.get(point.time);
    const y =
      seriesValue === undefined || seriesValue === null
        ? fallbackY
        : scaleY(seriesValue, min, max);
    parts.push(
      `<circle class="chart-margin-call" cx="${fixed(xScale(Math.min(index, count - 1)))}" cy="${fixed(y)}" r="2.6" fill="#ef5350" />`,
    );
  });
  return parts.join("");
}

function renderPerformanceChart(
  run: AnalyticsHost,
  options: MainChartOptions,
): string | null {
  const strategy = options.showStrategy
    ? strategySeries(run, options.unit)
    : [];
  const benchmark = options.showBenchmark
    ? benchmarkSeries(run, options.unit)
    : [];
  if (strategy.length === 0 && benchmark.length === 0) {
    return null;
  }
  const values: number[] = [];
  for (const series of [strategy, benchmark]) {
    for (const point of series) {
      if (point.value !== null) {
        values.push(point.value);
      }
    }
  }
  if (values.length === 0) {
    return null;
  }
  const count = Math.max(strategy.length, benchmark.length);
  const xScale = (index: number): number => xAt(index, count);
  const min = Math.min(0, ...values);
  let max = Math.max(0, ...values);
  if (max === min) {
    max = min + 1;
  }
  const baselineY = scaleY(0, min, max);
  const lastStrategy = [...strategy]
    .reverse()
    .find((point) => point.value !== null);
  const color =
    lastStrategy !== undefined &&
    lastStrategy.value !== null &&
    lastStrategy.value < 0
      ? "#ef5350"
      : "#26a69a";
  const parts: string[] = [
    `<line class="chart-zero" x1="${PAD_X}" x2="${WIDTH - PAD_X}" y1="${fixed(baselineY)}" y2="${fixed(baselineY)}" stroke="rgba(255,255,255,0.14)" stroke-dasharray="3 3" />`,
  ];
  if (strategy.length > 0) {
    const area = areaPath(strategy, min, max, xScale, baselineY);
    if (area !== "") {
      parts.push(
        `<path class="chart-area-strategy" d="${area}" fill="${color}" fill-opacity="0.16" />`,
      );
    }
    parts.push(
      `<path class="chart-line-strategy" d="${linePath(strategy, min, max, xScale)}" fill="none" stroke="${color}" stroke-width="1.8" />`,
    );
  }
  if (benchmark.length > 0) {
    parts.push(
      `<path class="chart-line-benchmark" d="${linePath(benchmark, min, max, xScale)}" fill="none" stroke="#8b97a6" stroke-width="1.4" stroke-dasharray="4 3" />`,
    );
  }
  parts.push(
    marginMarkers(
      run,
      options,
      count,
      xScale,
      strategy,
      min,
      max,
      PAD_Y + 4,
    ),
  );
  if (lastStrategy !== undefined && lastStrategy.value !== null) {
    parts.push(
      `<text class="chart-last-value" x="${WIDTH - PAD_X}" y="${PAD_Y - 4}" text-anchor="end" fill="${color}" font-size="10" font-family="monospace">${formatUnitValue(lastStrategy.value, options.unit)}</text>`,
    );
  }
  return wrapSvg("表现曲线", parts.join(""));
}

function renderDrawdownChart(
  run: AnalyticsHost,
  options: MainChartOptions,
): string | null {
  const series = drawdownSeries(run, options.unit);
  const values = series
    .map((point) => point.value)
    .filter((value): value is number => value !== null);
  if (series.length === 0 || values.length === 0) {
    return null;
  }
  const count = series.length;
  const xScale = (index: number): number => xAt(index, count);
  const min = Math.min(0, ...values);
  const max = 0;
  const baselineY = scaleY(0, min, max);
  const parts: string[] = [
    `<line class="chart-zero" x1="${PAD_X}" x2="${WIDTH - PAD_X}" y1="${fixed(baselineY)}" y2="${fixed(baselineY)}" stroke="rgba(255,255,255,0.14)" stroke-dasharray="3 3" />`,
  ];
  const area = areaPath(series, min, max, xScale, baselineY);
  if (area !== "") {
    parts.push(
      `<path class="chart-area-drawdown" d="${area}" fill="#ef5350" fill-opacity="0.18" />`,
    );
  }
  parts.push(
    `<path class="chart-line-drawdown" d="${linePath(series, min, max, xScale)}" fill="none" stroke="#ef5350" stroke-width="1.6" />`,
  );
  parts.push(
    marginMarkers(
      run,
      options,
      count,
      xScale,
      series,
      min,
      max,
      PAD_Y + 4,
    ),
  );
  const last = [...series].reverse().find((point) => point.value !== null);
  if (last !== undefined && last.value !== null) {
    parts.push(
      `<text class="chart-last-value" x="${WIDTH - PAD_X}" y="${PAD_Y - 4}" text-anchor="end" fill="#ef5350" font-size="10" font-family="monospace">${formatUnitValue(last.value, options.unit)}</text>`,
    );
  }
  return wrapSvg("回撤曲线", parts.join(""));
}

export function renderMainChart(
  run: AnalyticsHost,
  options: MainChartOptions,
): string | null {
  if (options.view === "drawdown") {
    return renderDrawdownChart(run, options);
  }
  return renderPerformanceChart(run, options);
}

interface Bar {
  series: string;
  value: number;
  fill: string;
}

function renderGroupedBars(
  label: string,
  groups: readonly (readonly Bar[])[],
): string | null {
  if (groups.length === 0) {
    return null;
  }
  const values: number[] = [];
  for (const group of groups) {
    for (const bar of group) {
      values.push(bar.value);
    }
  }
  const max = Math.max(0, ...values);
  const min = Math.min(0, ...values);
  if (max === 0 && min === 0) {
    return null;
  }
  const baselineY = scaleY(0, min, max);
  const plotWidth = WIDTH - PAD_X * 2;
  const groupWidth = plotWidth / groups.length;
  const barWidth = Math.max(1, Math.min(14, groupWidth / 5));
  const parts: string[] = [
    `<line class="chart-zero" x1="${PAD_X}" x2="${WIDTH - PAD_X}" y1="${fixed(baselineY)}" y2="${fixed(baselineY)}" stroke="rgba(255,255,255,0.14)" />`,
  ];
  groups.forEach((group, groupIndex) => {
    const totalBarsWidth = barWidth * group.length;
    const startX =
      PAD_X + groupIndex * groupWidth + (groupWidth - totalBarsWidth) / 2;
    group.forEach((bar, barIndex) => {
      const y = scaleY(bar.value, min, max);
      const top = Math.min(y, baselineY);
      const height = Math.max(1, Math.abs(y - baselineY));
      parts.push(
        `<rect data-series="${bar.series}" x="${fixed(startX + barIndex * barWidth)}" y="${fixed(top)}" width="${fixed(Math.max(1, barWidth - 0.6))}" height="${fixed(height)}" fill="${bar.fill}" />`,
      );
    });
  });
  return wrapSvg(label, parts.join(""));
}

export function renderPeriodChart(
  run: AnalyticsHost,
  granularity: BacktestPeriodGranularity,
): string | null {
  const rows = run.analytics.periodical.periods[granularity];
  if (rows.length === 0) {
    return null;
  }
  const groups = rows.map((row): Bar[] => [
    { series: "profit", value: row.realized_profit_u, fill: "#26a69a" },
    { series: "loss", value: row.realized_loss_u, fill: "#ef5350" },
    {
      series: "favorable",
      value: row.favorable_excursion_u,
      fill: "rgba(38,166,154,0.45)",
    },
    {
      series: "adverse",
      value: row.adverse_excursion_u,
      fill: "rgba(239,83,80,0.45)",
    },
  ]);
  return renderGroupedBars("周期盈亏", groups);
}

export function renderBenchmarkChart(
  run: AnalyticsHost,
  granularity: BacktestPeriodGranularity,
): string | null {
  const rows = run.analytics.benchmark.periods[granularity];
  if (rows.length === 0) {
    return null;
  }
  const groups = rows.map((row): Bar[] => [
    { series: "strategy", value: row.strategy_pnl_u, fill: "#38bdf8" },
    { series: "benchmark", value: row.benchmark_pnl_u, fill: "#8b97a6" },
  ]);
  return renderGroupedBars("策略与基准", groups);
}

export function renderMarginChart(run: AnalyticsHost): string | null {
  const points = run.analytics.account.margin_utilization_curve;
  const defined = points.filter((point) => point.value !== null);
  if (points.length < 2 || defined.length < 2) {
    return null;
  }
  const values = defined.map((point) => point.value ?? 0);
  const max = Math.max(1.0, ...values);
  const min = 0;
  const count = points.length;
  const xScale = (index: number): number => xAt(index, count);
  const series: SeriesPoint[] = points.map((point) => ({
    time: point.time,
    value: point.value,
  }));
  const thresholdY = scaleY(1.0, min, max);
  const parts: string[] = [
    `<line class="chart-threshold" x1="${PAD_X}" x2="${WIDTH - PAD_X}" y1="${fixed(thresholdY)}" y2="${fixed(thresholdY)}" stroke="rgba(239,83,80,0.55)" stroke-dasharray="4 3" />`,
    `<path class="chart-line-utilization" d="${linePath(series, min, max, xScale)}" fill="none" stroke="#f5a524" stroke-width="1.6" />`,
  ];
  const last = [...defined].reverse()[0];
  if (last !== undefined && last.value !== null) {
    parts.push(
      `<text class="chart-last-value" x="${WIDTH - PAD_X}" y="${PAD_Y - 4}" text-anchor="end" fill="#f5a524" font-size="10" font-family="monospace">${(last.value * 100).toFixed(0)}%</text>`,
    );
  }
  return wrapSvg("保证金利用率", parts.join(""));
}

export function renderGrowthChart(run: AnalyticsHost): string | null {
  const segments = run.analytics.growth_decline.segments;
  if (segments.length === 0) {
    return null;
  }
  const max = Math.max(...segments.map((segment) => segment.amplitude_pct));
  if (max <= 0) {
    return null;
  }
  const plotWidth = WIDTH - PAD_X * 2;
  const groupWidth = plotWidth / segments.length;
  const barWidth = Math.max(1, Math.min(18, groupWidth * 0.6));
  const baselineY = HEIGHT - PAD_Y;
  const parts: string[] = [];
  segments.forEach((segment, index) => {
    const height = (segment.amplitude_pct / max) * (HEIGHT - PAD_Y * 2);
    const x = PAD_X + index * groupWidth + (groupWidth - barWidth) / 2;
    const fill = segment.kind === "growth" ? "#26a69a" : "#ef5350";
    parts.push(
      `<rect data-kind="${segment.kind}" x="${fixed(x)}" y="${fixed(baselineY - height)}" width="${fixed(barWidth)}" height="${fixed(Math.max(1, height))}" fill="${fill}" fill-opacity="0.8" />`,
    );
  });
  return wrapSvg("增长与衰退", parts.join(""));
}

function sampleItems<T>(items: readonly T[], maxPoints: number): T[] {
  if (items.length <= maxPoints) {
    return [...items];
  }
  const step = items.length / maxPoints;
  const sampled: T[] = [];
  for (let index = 0; index < maxPoints; index += 1) {
    const item = items[Math.min(items.length - 1, Math.floor(index * step))];
    if (item !== undefined) {
      sampled.push(item);
    }
  }
  const last = items[items.length - 1];
  if (last !== undefined) {
    sampled[sampled.length - 1] = last;
  }
  return sampled;
}

function renderSingleBars(
  label: string,
  bars: readonly { series: string; value: number; fill: string }[],
): string | null {
  if (bars.length === 0) {
    return null;
  }
  const values = bars.map((bar) => bar.value);
  const max = Math.max(0, ...values);
  const min = Math.min(0, ...values);
  if (max === 0 && min === 0) {
    return null;
  }
  const baselineY = scaleY(0, min, max);
  const plotWidth = WIDTH - PAD_X * 2;
  const slot = plotWidth / bars.length;
  const barWidth = Math.max(1, Math.min(18, slot * 0.72));
  const parts: string[] = [
    `<line class="chart-zero" x1="${PAD_X}" x2="${WIDTH - PAD_X}" y1="${fixed(baselineY)}" y2="${fixed(baselineY)}" stroke="rgba(255,255,255,0.14)" />`,
  ];
  bars.forEach((bar, index) => {
    const y = scaleY(bar.value, min, max);
    const top = Math.min(y, baselineY);
    const height = Math.max(1, Math.abs(y - baselineY));
    const x = PAD_X + index * slot + (slot - barWidth) / 2;
    parts.push(
      `<rect data-series="${bar.series}" x="${fixed(x)}" y="${fixed(top)}" width="${fixed(barWidth)}" height="${fixed(height)}" fill="${bar.fill}" />`,
    );
  });
  return wrapSvg(label, parts.join(""));
}

export function renderDistributionChart(
  run: AnalyticsHost,
  mode: "all" | "long" | "short",
): string | null {
  const bins = run.analytics.trade_analysis.distribution.bins;
  if (bins.length === 0) {
    return null;
  }
  const bars = bins.map((bin) => {
    const count =
      mode === "all" ? bin.all : mode === "long" ? bin.long : bin.short;
    const midpoint = (bin.lower + bin.upper) / 2;
    return {
      series: "bin",
      value: count,
      fill: midpoint < 0 ? "#ef5350" : "#26a69a",
    };
  });
  return renderSingleBars("收益分配", bars);
}

export function renderStreakChart(run: AnalyticsHost): string | null {
  const runs = run.analytics.trade_analysis.streaks.runs;
  if (runs.length === 0) {
    return null;
  }
  const bars = runs.map((run) => ({
    series: run.kind,
    value: run.length,
    fill: run.kind === "win" ? "#26a69a" : "#ef5350",
  }));
  return renderSingleBars("连胜和连败", bars);
}

export function renderTimePatternChart(
  run: AnalyticsHost,
  kind: "hour" | "weekday" | "month",
): string | null {
  const patterns = run.analytics.trade_analysis.time_patterns;
  const buckets =
    kind === "hour"
      ? patterns.by_hour
      : kind === "weekday"
        ? patterns.by_weekday
        : patterns.by_month;
  if (buckets.length === 0) {
    return null;
  }
  const bars = buckets.map((bucket) => ({
    series: "bucket",
    value: bucket.net,
    fill:
      bucket.net > 0
        ? "#26a69a"
        : bucket.net < 0
          ? "#ef5350"
          : "rgba(139,151,166,0.35)",
  }));
  return renderSingleBars("时间形态", bars);
}

export function renderExcursionChart(run: AnalyticsHost): string | null {
  const points = run.analytics.trade_analysis.excursions.points;
  if (points.length === 0) {
    return null;
  }
  const sampled = sampleItems(points, 120);
  const groups = sampled.map((point): Bar[] => [
    {
      series: "net",
      value: point.net,
      fill: point.net >= 0 ? "#26a69a" : "#ef5350",
    },
    { series: "mfe", value: point.mfe, fill: "rgba(38,166,154,0.45)" },
    { series: "mae", value: point.mae, fill: "rgba(239,83,80,0.45)" },
  ]);
  return renderGroupedBars("交易波动", groups);
}
