/** 活动图表上下文：集中维护当前活动面板对应的标的、周期与数据。 */

import type { ChartPane } from "./chartWorkspace.ts";
import type { Instrument } from "./instrument.ts";
import type { ChartResponse } from "./types.ts";

export class ActiveChartSession {
  private activePaneValue: ChartPane;
  private viewValue: ChartPane["view"];
  private instrumentValue: Instrument | null = null;
  private intervalValue = "1h";
  private dataValue: ChartResponse | null = null;

  constructor(initialPane: ChartPane) {
    this.activePaneValue = initialPane;
    this.viewValue = initialPane.view;
    this.instrumentValue = initialPane.instrument;
    this.intervalValue = initialPane.interval;
    this.dataValue = initialPane.data;
  }

  get activePane(): ChartPane {
    return this.activePaneValue;
  }

  get view(): ChartPane["view"] {
    return this.viewValue;
  }

  get instrument(): Instrument | null {
    return this.instrumentValue;
  }

  get interval(): string {
    return this.intervalValue;
  }

  get data(): ChartResponse | null {
    return this.dataValue;
  }

  setInstrument(instrument: Instrument | null): void {
    this.instrumentValue = instrument;
  }

  setInterval(interval: string): void {
    this.intervalValue = interval;
  }

  setActivePane(pane: ChartPane): void {
    this.activePaneValue = pane;
    this.viewValue = pane.view;
    this.instrumentValue = pane.instrument;
    this.intervalValue = pane.interval;
    this.dataValue = pane.data;
  }

  updateActiveData(pane: ChartPane, data: ChartResponse): void {
    this.activePaneValue = pane;
    this.viewValue = pane.view;
    this.instrumentValue = pane.instrument;
    this.intervalValue = data.interval;
    this.dataValue = data;
  }
}
