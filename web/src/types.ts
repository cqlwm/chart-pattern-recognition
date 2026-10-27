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

export type PatternKind =
  | "head_shoulders_top"
  | "head_shoulders_bottom"
  | "double_top"
  | "double_bottom"
  | "symmetric_triangle"
  | "rising_wedge"
  | "falling_wedge";

export type PatternDirection = "bullish" | "bearish" | "neutral";

export type PatternStatus = "confirmed" | "forming";

export type FormingReason = "unconfirmed_vertex" | "no_breakout";

export type VertexRole =
  | "left_shoulder"
  | "head"
  | "right_shoulder"
  | "neckline"
  | "first_peak"
  | "second_peak"
  | "first_trough"
  | "second_trough"
  | "high"
  | "low";

export type GuideRole = "neckline" | "upper" | "lower";

export interface PatternPoint {
  time: number;
  value: number;
  role: VertexRole;
  kind: PivotKind;
}

export interface PatternLine {
  role: GuideRole;
  start_time: number;
  start_value: number;
  end_time: number;
  end_value: number;
}

export interface Pattern {
  id: string;
  kind: PatternKind;
  name: string;
  direction: PatternDirection;
  status: PatternStatus;
  forming_reason: FormingReason | null;
  score: number;
  start_time: number;
  end_time: number;
  confirmed_at_time: number | null;
  points: PatternPoint[];
  lines: PatternLine[];
}

export type Market = "spot" | "futures";

export interface ChartResponse {
  symbol: string;
  interval: string;
  market: Market;
  bars: Bar[];
  alpha_trend: AlphaPoint[];
  pivots: Pivot[];
  patterns: Pattern[];
}
