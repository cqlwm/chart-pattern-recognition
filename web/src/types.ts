export interface Bar {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface AlphaPoint {
  time: number;
  value: number;
}

export type PivotKind = "high" | "low";

export interface Pivot {
  time: number;
  value: number;
  kind: PivotKind;
  confirmed: boolean;
}

export interface ChartResponse {
  symbol: string;
  interval: string;
  bars: Bar[];
  alpha_trend: AlphaPoint[];
  pivots: Pivot[];
}
