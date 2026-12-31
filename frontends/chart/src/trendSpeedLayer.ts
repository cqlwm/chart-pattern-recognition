import {
  LineSeries,
  LineStyle,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from "lightweight-charts";

import type { PivotKind, TrendSpeed } from "./types";

const LINE_COLORS: Record<PivotKind, string> = {
  high: "#ff7b72",
  low: "#3fb950",
};

/** 趋势速度叠加层：高点/低点各一条拟合轨道线。 */
export class TrendSpeedLayer {
  private readonly chart: IChartApi;
  private readonly series = new Map<PivotKind, ISeriesApi<"Line">>();

  constructor(chart: IChartApi) {
    this.chart = chart;
  }

  setData(speed: TrendSpeed | null): void {
    const lines = new Map(
      (speed?.lines ?? []).map((line) => [line.role, line]),
    );
    for (const role of ["high", "low"] as const) {
      const line = lines.get(role);
      const series = this.seriesFor(role);
      series.setData(
        line === undefined
          ? []
          : [
              {
                time: line.start_time as UTCTimestamp,
                value: line.start_value,
              },
              {
                time: line.end_time as UTCTimestamp,
                value: line.end_value,
              },
            ],
      );
    }
  }

  setVisible(visible: boolean): void {
    for (const series of this.series.values()) {
      series.applyOptions({ visible });
    }
  }

  clear(): void {
    for (const series of this.series.values()) {
      series.setData([]);
    }
  }

  private seriesFor(role: PivotKind): ISeriesApi<"Line"> {
    const existing = this.series.get(role);
    if (existing !== undefined) {
      return existing;
    }
    const series = this.chart.addSeries(LineSeries, {
      color: LINE_COLORS[role],
      lineWidth: 2,
      lineStyle: LineStyle.Dashed,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
      pointMarkersVisible: false,
    });
    this.series.set(role, series);
    return series;
  }
}
