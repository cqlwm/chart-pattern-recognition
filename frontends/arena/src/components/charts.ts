/** 图表封装：净值竞速多线图与选手净值对比 BTC 基准。 */

import {
  ColorType,
  CrosshairMode,
  LineSeries,
  LineStyle,
  createChart,
  type LineData,
  type UTCTimestamp,
} from "lightweight-charts";

import { h } from "../dom.ts";
import { selectRaceSeries } from "../raceModel.ts";
import type { EquityPoint, EquityRace } from "../types.ts";

export interface ChartHandle {
  destroy(): void;
}

const _FONT =
  "'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif";

function createBaseChart(host: HTMLElement) {
  return createChart(host, {
    autoSize: true,
    layout: {
      background: { type: ColorType.Solid, color: "#0b1018" },
      textColor: "#8b97a6",
      fontFamily: _FONT,
      fontSize: 11,
      attributionLogo: false,
    },
    grid: {
      vertLines: { color: "rgba(255, 255, 255, 0.04)" },
      horzLines: { color: "rgba(255, 255, 255, 0.04)" },
    },
    rightPriceScale: {
      borderColor: "rgba(255, 255, 255, 0.08)",
      scaleMargins: { top: 0.12, bottom: 0.08 },
    },
    timeScale: {
      borderColor: "rgba(255, 255, 255, 0.08)",
      timeVisible: true,
      secondsVisible: false,
      rightOffset: 4,
    },
    crosshair: {
      mode: CrosshairMode.Normal,
      vertLine: {
        color: "rgba(125, 211, 252, 0.35)",
        labelBackgroundColor: "#151b24",
      },
      horzLine: {
        color: "rgba(125, 211, 252, 0.35)",
        labelBackgroundColor: "#151b24",
      },
    },
  });
}

function toLineData(timestamps: readonly number[], values: readonly number[]): LineData[] {
  return timestamps.map((ts, index) => ({
    time: ts as UTCTimestamp,
    value: values[index] ?? 0,
  }));
}

function toPointData(points: readonly EquityPoint[]): LineData[] {
  return points.map((point) => ({
    time: point.ts as UTCTimestamp,
    value: point.equity,
  }));
}

export function createRaceChart(
  host: HTMLElement,
  race: EquityRace,
  followed: ReadonlySet<string>,
): ChartHandle {
  host.replaceChildren();
  const visible = selectRaceSeries(race, followed, 5);
  if (visible.length === 0 || race.timestamps.length === 0) {
    host.append(h("p", { class: "empty-state", text: "暂无净值数据" }));
    return { destroy: () => undefined };
  }
  const chart = createBaseChart(host);
  for (const series of visible) {
    const line = chart.addSeries(LineSeries, {
      color: series.color,
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: true,
      crosshairMarkerVisible: true,
      title: series.name,
    });
    line.setData(toLineData(race.timestamps, series.values));
  }
  chart.timeScale().fitContent();
  return {
    destroy: () => chart.remove(),
  };
}

export function createEquityChart(
  host: HTMLElement,
  agentColor: string,
  equityCurve: readonly EquityPoint[],
  benchmarkCurve: readonly EquityPoint[],
): ChartHandle {
  host.replaceChildren();
  if (equityCurve.length === 0 && benchmarkCurve.length === 0) {
    host.append(h("p", { class: "empty-state", text: "暂无净值数据" }));
    return { destroy: () => undefined };
  }
  const chart = createBaseChart(host);
  if (equityCurve.length > 0) {
    const line = chart.addSeries(LineSeries, {
      color: agentColor,
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: true,
      crosshairMarkerVisible: true,
    });
    line.setData(toPointData(equityCurve));
  }
  if (benchmarkCurve.length > 0) {
    const line = chart.addSeries(LineSeries, {
      color: "#64748b",
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      priceLineVisible: false,
      lastValueVisible: true,
      crosshairMarkerVisible: false,
    });
    line.setData(toPointData(benchmarkCurve));
  }
  chart.timeScale().fitContent();
  return {
    destroy: () => chart.remove(),
  };
}
