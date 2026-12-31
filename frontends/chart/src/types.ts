export interface Bar {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

/** 一根趋势 K 线：一段 AlphaTrend 方向段的 OHLCV 聚合。 */
export interface TrendBar {
  index: number;
  start_time: number;
  end_time: number;
  bar_count: number;
  duration_sec: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  direction: "up" | "down";
  is_complete: boolean;
  has_gap: boolean;
  start_bar_index: number;
  end_bar_index: number;
}

export interface TrendBarsResponse {
  symbol: string;
  interval: string;
  market: Market;
  atr_period: number;
  atr_multiple: number;
  generated_at: number;
  warmup_bars: number;
  bars: TrendBar[];
  stale: boolean;
  last_bar_time: number | null;
  data_age_seconds: number | null;
  warning: string | null;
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
  label: PivotLabel;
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

export type Market = "spot" | "usdm" | "coinm";

export type TrendBias = "bullish" | "bearish" | "neutral";

export type StructureEventKind = "bos" | "choch";

export type DealingZone = "premium" | "equilibrium" | "discount";

export type LiquidityKind =
  | "swing_high"
  | "swing_low"
  | "equal_highs"
  | "equal_lows";

export interface SmcStructureEvent {
  kind: StructureEventKind;
  direction: TrendBias;
  time: number;
  level_time: number;
  level_price: number;
  level_kind: PivotKind;
  break_price: number;
  trend_before: TrendBias;
  trend_after: TrendBias;
}

export interface SmcDealingRange {
  high: number;
  low: number;
  equilibrium: number;
  premium_low: number;
  discount_high: number;
  zone: DealingZone;
  start_time: number;
  confirm_time: number;
  end_time: number;
  width_atr: number | null;
}

export interface SmcLiquidityPool {
  kind: LiquidityKind;
  price: number;
  price_low: number;
  price_high: number;
  time: number;
  confirm_time: number;
  swept_time: number | null;
  member_count: number;
}

export interface SmcData {
  version: string;
  as_of_time: number;
  structure: SmcStructureEvent[];
  dealing_range: SmcDealingRange | null;
  liquidity: SmcLiquidityPool[];
}

export type TrendShape =
  | "uptrend"
  | "downtrend"
  | "converging"
  | "expanding"
  | "mixed";

export interface TrendSpeedLine {
  role: PivotKind;
  start_time: number;
  start_value: number;
  end_time: number;
  end_value: number;
}

export interface TrendSpeed {
  version: string;
  shape: TrendShape;
  high_speed_pct: number;
  low_speed_pct: number;
  high_change_pct: number;
  low_change_pct: number;
  width_speed_pct: number | null;
  width_change_pct: number | null;
  high_r2: number | null;
  low_r2: number | null;
  high_count: number;
  low_count: number;
  span_bars: number;
  start_time: number;
  end_time: number;
  lines: TrendSpeedLine[];
}

export type ChannelRole = "upper" | "lower";

export type ChannelSide = "long" | "short";

export type BreakTrigger = "break" | "trend_confirm";

export interface TrendChannelBreak {
  time: number;
  break_time: number;
  side: ChannelSide;
  role: ChannelRole;
  trigger: BreakTrigger;
  price: number;
  line_price: number;
  first_time: number;
  second_time: number;
}

export type StudyKind =
  | "alpha_trend"
  | "zigzag"
  | "trend_channel"
  | "structure_health"
  | "chanlun"
  | "daily_ohlc"
  | "squeeze_momentum";

/** 结构健康度六档；只描述状态，不构成信号。 */
export type StructureGrade =
  | "pending"
  | "invalid"
  | "healthy"
  | "watch"
  | "alert"
  | "failed";

export interface StructureHealthPoint {
  time: number;
  grade: StructureGrade;
  /** 1 = 上涨笔受回调威胁，-1 = 下跌笔受反弹威胁。 */
  side: number;
  ratio: number | null;
  amplitude_atr: number | null;
}

export interface StudyWindow {
  first_time: number;
  last_time: number;
  bars: number;
  settled_time: number;
}

export interface StudyChannelLine {
  role: ChannelRole;
  first_time: number;
  first_value: number;
  second_time: number;
  second_value: number;
  valid_from_time: number;
  valid_until_time: number | null;
  draw_end_time: number;
  draw_end_value: number;
}

/** 逐笔筹码分布里的密集峰区。 */
export interface LegChipPeak {
  price: number;
  low: number;
  high: number;
  share: number;
}

/** 逐笔筹码分布的一个价格格子；weight 为占该笔总成交量的比例。 */
export interface LegChipBin {
  low: number;
  high: number;
  center: number;
  weight: number;
}

/** 趋势通道里一笔（相邻 ZigZag 折点连接）的筹码分布。 */
export interface TrendChannelLegChip {
  start_time: number;
  end_time: number;
  start_price: number;
  end_price: number;
  direction: ChanlunDirection;
  confirmed: boolean;
  /** 折点确认时间；未确认末笔为 null。 */
  known_time: number | null;
  total_volume: number;
  average_cost: number;
  poc: number;
  poc_share: number;
  peaks: LegChipPeak[];
  bins: LegChipBin[];
}

export interface AlphaTrendStudyDataset {
  key: string;
  kind: "alpha_trend";
  period: number;
  atr_multiple: number;
  version: string;
  points: AlphaPoint[];
}

export interface ZigzagStudyDataset {
  key: string;
  kind: "zigzag";
  period: number;
  atr_multiple: number;
  version: string;
  pivots: Pivot[];
}

export interface TrendChannelStudyDataset {
  key: string;
  kind: "trend_channel";
  period: number;
  atr_multiple: number;
  version: string;
  leg_chip_version: string;
  alpha_trend: AlphaPoint[];
  pivots: Pivot[];
  lines: StudyChannelLine[];
  breaks: TrendChannelBreak[];
  leg_chips: TrendChannelLegChip[];
}

export interface StructureHealthStudyDataset {
  key: string;
  kind: "structure_health";
  period: number;
  atr_multiple: number;
  version: string;
  points: StructureHealthPoint[];
}

export type ChanlunDirection = "up" | "down";

/** 缠论笔：相邻 Zigzag 折点之间的一腿；末笔可能未确认。 */
export interface ChanlunBi {
  start_time: number;
  end_time: number;
  start_price: number;
  end_price: number;
  direction: ChanlunDirection;
  confirmed: boolean;
  /** 首次可知时间；未确认笔为 null。 */
  known_time: number | null;
}

/** 缠论线段：只输出确认结果。 */
export interface ChanlunSegment {
  start_time: number;
  end_time: number;
  start_price: number;
  end_price: number;
  direction: ChanlunDirection;
  bi_count: number;
  confirmed: boolean;
  known_time: number | null;
}

export type ChanlunZhongshuRelation =
  | "none"
  | "up_trend"
  | "down_trend"
  | "expansion";

/** 缠论中枢：连续三条线段的 [ZD, ZG] 重叠区间。 */
export interface ChanlunZhongshu {
  start_time: number;
  end_time: number;
  zg: number;
  zd: number;
  gg: number;
  dd: number;
  segment_count: number;
  relation: ChanlunZhongshuRelation;
  confirmed: boolean;
  /** 首次可知时间；中枢延伸后可能早于 end_time。 */
  known_time: number | null;
}

export type ChanlunTrendKind = "up" | "down" | "consolidation";

export interface ChanlunTrend {
  kind: ChanlunTrendKind;
  start_time: number;
  end_time: number;
  zhongshu_count: number;
  confirmed: boolean;
  known_time: number | null;
}

export type ChanlunDivergenceKind = "trend" | "consolidation";

export interface ChanlunDivergence {
  time: number;
  price: number;
  kind: ChanlunDivergenceKind;
  direction: ChanlunDirection;
  area_a: number;
  area_c: number;
  ratio: number;
  known_time: number | null;
}

export type ChanlunSignalKind =
  | "buy1"
  | "sell1"
  | "buy2"
  | "sell2"
  | "buy3"
  | "sell3";

export type ChanlunSignalSource = "divergence" | "bi" | "zhongshu";

export interface ChanlunSignal {
  time: number;
  price: number;
  kind: ChanlunSignalKind;
  source: ChanlunSignalSource;
  confirmed: boolean;
  known_time: number | null;
}

export interface ChanlunStudyDataset {
  key: string;
  kind: "chanlun";
  period: number;
  atr_multiple: number;
  version: string;
  bis: ChanlunBi[];
  segments: ChanlunSegment[];
  zhongshus: ChanlunZhongshu[];
  trends: ChanlunTrend[];
  divergences: ChanlunDivergence[];
  signals: ChanlunSignal[];
}

/** 一根 UTC 自然日的日线 OHLC；time 为当日 00:00 UTC。 */
export interface DailyOhlcBar {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
}

export interface DailyOhlcStudyDataset {
  key: string;
  kind: "daily_ohlc";
  period: number;
  atr_multiple: number;
  version: string;
  bars: DailyOhlcBar[];
}

/** 挤压三态：-1 已释放（BB 完全在 KC 外）/ 0 无挤压 / 1 挤压中（BB 完全在 KC 内）。 */
export type SqueezeState = -1 | 0 | 1;

export interface SqueezeMomentumPoint {
  time: number;
  momentum: number;
  state: SqueezeState;
}

export interface SqueezeMomentumStudyDataset {
  key: string;
  kind: "squeeze_momentum";
  period: number;
  atr_multiple: number;
  version: string;
  points: SqueezeMomentumPoint[];
}

export type StudyDataset =
  | AlphaTrendStudyDataset
  | ZigzagStudyDataset
  | TrendChannelStudyDataset
  | StructureHealthStudyDataset
  | ChanlunStudyDataset
  | DailyOhlcStudyDataset
  | SqueezeMomentumStudyDataset;

export interface StudiesResponse {
  symbol: string;
  interval: string;
  market: Market;
  window: StudyWindow;
  datasets: StudyDataset[];
}

export interface ChartResponse {
  symbol: string;
  interval: string;
  market: Market;
  bars: Bar[];
  pivots: Pivot[];
  patterns: Pattern[];
  smc: SmcData;
  trend_speed: TrendSpeed | null;
  stale: boolean;
  last_bar_time: number | null;
  data_age_seconds: number | null;
  warning: string | null;
}

export type StructureState = "uptrend" | "downtrend" | "range" | "unknown";

export type VolBand = "low" | "mid" | "high" | "na";

export type TrendSide = "above" | "below" | "na";

export type PivotLabel = "HH" | "HL" | "LH" | "LL" | "EQH" | "EQL" | "NA";

export type RangeShape =
  | "expanding"
  | "contracting"
  | "box"
  | "mixed"
  | "none";

export type RangeLocation =
  | "na"
  | "inside"
  | "upper_edge"
  | "lower_edge"
  | "breakout_up"
  | "breakout_down";

export type LevelKind = "support" | "resistance";

export type LevelSource = "pivot" | "alpha";

export interface AnalysisPivot {
  index: number;
  time: number | null;
  price: number;
  kind: PivotKind;
  confirmed: boolean;
  confirm_index: number | null;
  label: PivotLabel;
  amplitude_atr: number | null;
}

export interface AnalysisRangeContext {
  shape: RangeShape;
  location: RangeLocation;
  high: number | null;
  low: number | null;
  width_atr: number | null;
  upper_touches: number;
  lower_touches: number;
  label_sequence: PivotLabel[];
}

export interface AnalysisStructure {
  state: StructureState;
  pivots: AnalysisPivot[];
  last_confirmed: AnalysisPivot | null;
  forming: AnalysisPivot | null;
  last_high_label: PivotLabel | null;
  last_low_label: PivotLabel | null;
  range: AnalysisRangeContext | null;
}

export interface AnalysisLevel {
  price: number;
  kind: LevelKind;
  source: LevelSource;
  index: number;
  time: number | null;
  distance_atr: number | null;
}

export interface AnalysisPattern {
  id: string;
  kind: PatternKind;
  direction: PatternDirection;
  status: PatternStatus;
  forming_reason: FormingReason | null;
  score: number;
  start_index: number;
  end_index: number;
  confirmed_at_index: number | null;
}

export interface AnalysisRegime {
  vol: VolBand;
  trend: TrendSide;
  atr_pct: number | null;
  ema_distance_atr: number | null;
}

export interface AnalysisQuality {
  bars: number;
  first_time: number | null;
  last_time: number | null;
  warmup_ok: boolean;
  atr_ready: boolean;
  ema_ready: boolean;
}

export interface AnalysisSnapshot {
  version: string;
  symbol: string;
  interval: string;
  as_of_index: number;
  as_of_time: number | null;
  last_price: number;
  alpha_value: number | null;
  regime: AnalysisRegime;
  structure: AnalysisStructure;
  levels: AnalysisLevel[];
  patterns: AnalysisPattern[];
  quality: AnalysisQuality;
}

export type OverviewStatus = "ok" | "error";

export type BarDirection = "up" | "down" | "flat" | "unknown";

export type AlphaTrendState = "bullish" | "bearish" | "unknown";

export type TouchFact = "close_breach" | "wick" | "none";

export type OverviewLevelSource = "pivot" | "alpha" | "ema";

export type KeyLevelKind =
  | "support"
  | "resistance"
  | "potential_support"
  | "potential_resistance";

export type KeyLevelSource = "pivot" | "alpha" | "ema";

export interface KeyLevelFact {
  price: number;
  kind: KeyLevelKind;
  source: KeyLevelSource;
  formed_time: number | null;
  break_time: number | null;
}

export interface KeyLevelRow extends KeyLevelFact {
  interval: string;
  distance_atr: number | null;
  distance_pct: number | null;
}

export interface BarFact {
  direction: BarDirection;
  change: number | null;
  change_pct: number | null;
  amplitude_pct: number | null;
  atr: number | null;
  atr_pct: number | null;
}

export interface AlphaTrendFact {
  state: AlphaTrendState;
  alpha_value: number | null;
  side: TrendSide;
  distance_atr: number | null;
  distance_pct: number | null;
  touch: TouchFact | null;
  segment_bars: number | null;
}

export interface EmaZigzagIntersection {
  segments_checked: number;
  crossings: number;
  last_time: number | null;
  last_price: number | null;
}

export interface EmaFact {
  value: number | null;
  side: TrendSide;
  distance_atr: number | null;
  distance_pct: number | null;
  zigzag_intersection: EmaZigzagIntersection;
}

export type FormingLabelStatus = "guaranteed" | "borderline" | "unknown";

export interface FormingLabelFact {
  label: PivotLabel | null;
  status: FormingLabelStatus;
  delta_atr: number | null;
  previous_price: number | null;
  running_price: number | null;
}

export interface RangeFact {
  shape: RangeShape;
  location: RangeLocation;
  high: number | null;
  low: number | null;
  width_atr: number | null;
  upper_touches: number;
  lower_touches: number;
  label_sequence: PivotLabel[];
  provisional: boolean;
  provisional_label: PivotLabel | null;
}

export interface ZigzagFact {
  state: StructureState;
  last_high_label: PivotLabel | null;
  last_low_label: PivotLabel | null;
  last_confirmed: AnalysisPivot | null;
  forming: AnalysisPivot | null;
  forming_label: FormingLabelFact;
  range: RangeFact;
}

export interface OverviewLevel {
  price: number;
  kind: LevelKind;
  source: OverviewLevelSource;
  distance_atr: number | null;
  distance_pct: number | null;
}

export interface TimeframeOverview {
  interval: string;
  status: OverviewStatus;
  error: string | null;
  as_of_index: number | null;
  as_of_time: number | null;
  last_price: number | null;
  bar: BarFact | null;
  alpha_trend: AlphaTrendFact | null;
  ema200: EmaFact | null;
  zigzag: ZigzagFact | null;
  patterns: AnalysisPattern[];
  levels: OverviewLevel[];
  key_levels: KeyLevelFact[];
  quality: AnalysisQuality | null;
  stale: boolean;
  data_age_seconds: number | null;
  warning: string | null;
}

export interface MarketOverviewResponse {
  version: string;
  symbol: string;
  market: Market;
  generated_at: number;
  reference_price: number | null;
  key_levels: KeyLevelRow[];
  timeframes: TimeframeOverview[];
}

export type StrategyParamKind = "int" | "float" | "bool";

export interface StrategyParam {
  name: string;
  label: string;
  kind: StrategyParamKind;
  default: number;
  min: number;
  max: number;
  step: number;
}

export interface StrategyRow {
  id: string;
  name: string;
  description: string;
  version: string;
  family: string;
  intervals: string[];
  requires_htf: boolean;
  exit_mode: "dynamic" | "static" | "hybrid";
  params: StrategyParam[];
}

export interface StrategyListResponse {
  strategies: StrategyRow[];
}

export type BacktestSegment = "full" | "train" | "holdout";

export interface BacktestAccountConfig {
  initial_capital: number;
  sizing: "fixed_notional" | "strategy_notional";
  order_notional: number;
  leverage_long: number;
  leverage_short: number;
}

export interface BacktestRequest {
  strategy_id: string;
  market: Market;
  symbol: string;
  interval: string;
  params?: Record<string, number>;
  bars?: number;
  segment?: BacktestSegment;
  start?: string | null;
  end?: string | null;
  all_history?: boolean;
  marker_start?: number | null;
  marker_end?: number | null;
  acknowledge_holdout?: boolean;
  /** 单边比例；0.0005 = 0.05%。 */
  fee?: number;
  /** 单边比例；0.0002 = 0.02%。 */
  slippage?: number;
  account?: BacktestAccountConfig;
}

export interface BacktestWindow {
  stats_start: string;
  stats_end: string;
  bars: number;
  split: string;
  split_time: string;
  chart_start: number | null;
  chart_end: number | null;
}

export type BacktestPathUnit = "r" | "pct";

export interface BacktestMetrics {
  n: number;
  wins: number;
  losses: number;
  win_rate: number;
  total_net: number;
  mean_net: number;
  median_net: number;
  ci_low: number;
  ci_high: number;
  profit_factor: number | null;
  max_drawdown: number;
  avg_bars: number;
  n_long: number;
  n_short: number;
  gross_profit: number;
  gross_loss: number;
  avg_win: number;
  avg_loss: number;
  largest_win: number;
  largest_loss: number;
  fee_cost: number;
  slippage_cost: number;
  net_long: number;
  net_short: number;
  win_rate_long: number;
  win_rate_short: number;
  mean_r: number | null;
  median_r: number | null;
  ci_r_low: number | null;
  ci_r_high: number | null;
  total_r: number | null;
  n_stop: number;
  n_target: number;
  n_timeout: number;
  n_open: number;
  path_unit: BacktestPathUnit;
  n_path: number;
  mean_mae: number | null;
  median_mae: number | null;
  p90_mae: number | null;
  mean_mfe: number | null;
  median_mfe: number | null;
  p90_mfe: number | null;
  mean_capture: number | null;
  median_capture: number | null;
  mean_giveback: number | null;
  median_giveback: number | null;
  winner_mean_mae: number | null;
  winner_p90_mae: number | null;
  loser_mean_mae: number | null;
  loser_p90_mae: number | null;
  mean_bars_to_mfe: number | null;
  mean_bars_to_mae: number | null;
  n_favorable_first: number;
  n_adverse_first: number;
  n_same_bar: number;
  n_favorable_only: number;
  n_adverse_only: number;
  n_flat_path: number;
}

export type BacktestPathShape =
  | "favorable_first"
  | "adverse_first"
  | "same_bar"
  | "favorable_only"
  | "adverse_only"
  | "flat";

export type BacktestExitKind =
  | "signal"
  | "reverse"
  | "stop"
  | "target"
  | "timeout"
  | "open";

export interface BacktestTrade {
  number: number;
  entry_time: number;
  exit_time: number;
  direction: number;
  entry: number;
  exit: number;
  bars: number;
  net: number;
  pnl_u: number;
  cumulative_net: number;
  duration_seconds: number;
  mfe: number;
  mae: number;
  mfe_pct: number;
  mae_pct: number;
  mfe_r: number | null;
  mae_r: number | null;
  r_net: number | null;
  capture: number | null;
  giveback_r: number | null;
  bars_to_mfe: number | null;
  bars_to_mae: number | null;
  path_shape: BacktestPathShape;
  exit_kind: BacktestExitKind;
}

/** 帧末仍未平仓的持仓；`pnl_u` 按账户口径估值并扣往返成本。 */
export interface BacktestOpenPosition {
  entry_time: number;
  last_time: number;
  direction: number;
  entry: number;
  last: number;
  bars: number;
  mfe: number;
  mae: number;
  net: number;
  pnl_u: number;
}

/** 账户口径损益拆分（U）：已实现 + 未实现浮动 = 含浮动总损益。 */
export interface BacktestPnlBreakdown {
  realized_pnl: number;
  unrealized_pnl: number;
  total_pnl: number;
  realized_count: number;
  open_count: number;
}

export type ReviewSide = "LONG" | "SHORT";

export type ReviewProcess = "GOOD" | "WRONG" | "UNCLEAR";

export type ReviewStatus = "PENDING" | "REVIEWED" | "SKIPPED";

export type ReviewMetricsSource = "COMPUTED" | "PARTIAL" | "MISSING";

export type ReviewFillCoverage = "FULL" | "PARTIAL" | "NONE";

export type ReviewFilter = "all" | "todo" | "win" | "loss";

export type ReviewSort = "index" | "pnl_desc" | "hold_desc";

export type ReviewTab = "queue" | "profile";

export interface ReviewDataset {
  id: string;
  name: string;
  source: string;
  total: number;
  reviewed: number;
  updated: string | null;
  description: string | null;
  badge: string | null;
  margin_balance: number | null;
  aum: number | null;
  sharpe: number | null;
  copy_count: number | null;
  total_pnl: number;
  win_rate: number;
}

export interface ReviewDatasetListResponse {
  datasets: ReviewDataset[];
}

export interface ReviewAnnotation {
  trade_id: string;
  reviewed: boolean;
  skipped: boolean;
  process: ReviewProcess | null;
  note: string;
  updated: number | null;
  status: ReviewStatus;
}

export interface ReviewTrade {
  id: string;
  index: number;
  symbol: string;
  side: ReviewSide;
  leverage: number;
  opened: number;
  closed: number;
  entry_px: number;
  exit_px: number;
  qty: number;
  notional: number;
  pnl: number;
  price_pnl_pct: number;
  roi_pct: number;
  hold_hours: number;
  open_month: string;
  concurrent_notional: number;
  size_percentile: number;
  fill_count: number;
  fill_coverage: ReviewFillCoverage;
  annotation: ReviewAnnotation;
}

export interface ReviewTradesResponse {
  dataset: ReviewDataset;
  trades: ReviewTrade[];
}

export interface ReviewMetrics {
  trade_id: string;
  interval: string;
  mae_pct: number | null;
  mfe_pct: number | null;
  capture: number | null;
  mae_multiple: number | null;
  entry_efficiency: number | null;
  post_exit_drift_pct: number | null;
  price_pnl_pct: number | null;
  bars_used: number;
  expected_bars: number;
  window_start: number | null;
  window_end: number | null;
  metrics_source: ReviewMetricsSource;
  warning: string | null;
}

export interface ReviewAnnotationPatch {
  trade_id: string;
  reviewed?: boolean;
  skipped?: boolean;
  process?: ReviewProcess | null;
  note?: string;
}

export interface EquityPoint {
  time: number;
  value: number;
}

export interface AccountStats {
  initial_capital: number;
  risk_pct: number;
  n: number;
  final: number;
  low: number;
  high: number;
  max_drawdown: number;
  total_return: number;
  worst_trade: number;
}

export interface BacktestLedger {
  spec_hash: string;
  family: string;
  attempts: number;
  budget: number;
  holdout_consumed: boolean;
  recorded: boolean;
  trial_id: string | null;
}

export interface TrialRow {
  trial_id: string;
  spec_hash: string;
  hypothesis_id: string;
  family: string;
  version: string;
  tier: string;
  n: number;
  mean: number;
  ci_low: number;
  ci_high: number;
  p_adjusted: number | null;
  data_start: string;
  data_end: string;
  recorded_at: string;
  note: string | null;
}

export interface TrialsResponse {
  as_of: string;
  m_global: number;
  budget: number;
  records: TrialRow[];
}

export type BacktestPeriodGranularity =
  | "daily"
  | "weekly"
  | "quarterly"
  | "yearly";

export interface CurvePoint {
  time: number;
  value: number | null;
}

export interface AccountAnalytics {
  initial_capital: number;
  sizing: "fixed_notional" | "strategy_notional";
  order_notional: number;
  leverage_long: number;
  leverage_short: number;
  final_equity: number;
  total_pnl: number;
  total_return: number;
  max_drawdown: number;
  max_drawdown_pct: number;
  avg_margin_used: number;
  margin_efficiency: number | null;
  margin_calls: number;
  margin_call_bars: number;
  total_liquidations: number;
  equity_curve: CurvePoint[];
  drawdown_curve: CurvePoint[];
  margin_curve: CurvePoint[];
  margin_utilization_curve: CurvePoint[];
}

export interface BenchmarkPoint {
  time: number;
  strategy_pnl_u: number;
  benchmark_pnl_u: number;
}

export interface BenchmarkPeriod {
  period: string;
  strategy_return: number;
  benchmark_return: number;
  strategy_pnl_u: number;
  benchmark_pnl_u: number;
}

export interface BenchmarkAnalytics {
  strategy_return: number;
  buy_hold_return: number;
  excess_return: number;
  correlation: Record<BacktestPeriodGranularity, number | null>;
  curves: BenchmarkPoint[];
  periods: Record<BacktestPeriodGranularity, BenchmarkPeriod[]>;
}

export interface PeriodStats {
  period: string;
  pnl_u: number;
  return: number;
  realized_profit_u: number;
  realized_loss_u: number;
  favorable_excursion_u: number;
  adverse_excursion_u: number;
}

export interface PeriodicalAnalytics {
  cagr: number | null;
  total_return: number;
  sharpe: number | null;
  sortino: number | null;
  periods: Record<BacktestPeriodGranularity, PeriodStats[]>;
}

export interface GrowthSegment {
  kind: "growth" | "decline";
  start_time: number;
  end_time: number;
  duration_seconds: number;
  amplitude_u: number;
  amplitude_pct: number;
}

export interface GrowthDeclineAnalytics {
  avg_growth_duration_seconds: number | null;
  avg_decline_duration_seconds: number | null;
  max_drawdown: number;
  max_drawdown_pct: number;
  current_kind: "growth" | "decline" | null;
  current_amplitude_pct: number | null;
  growth_max_pct: number | null;
  growth_avg_pct: number | null;
  growth_current_pct: number | null;
  decline_max_pct: number | null;
  decline_avg_pct: number | null;
  segments: GrowthSegment[];
}

export interface DistributionBin {
  lower: number;
  upper: number;
  all: number;
  long: number;
  short: number;
}

export interface DistributionAnalytics {
  bin_width: number;
  bins: DistributionBin[];
  expectancy_pct: number;
  expectancy_u: number;
  outlier_pnl_pct: number;
  outlier_pnl_u: number;
  break_even: number;
  break_even_share: number;
}

export interface TradeBrief {
  number: number;
  entry_time: number;
  direction: number;
  net: number;
  pnl_u: number;
}

export interface StreakRun {
  kind: "win" | "loss";
  length: number;
  start_trade: number;
  end_trade: number;
}

export interface StreaksAnalytics {
  longest_win: number;
  longest_loss: number;
  avg_win: number | null;
  avg_loss: number | null;
  runs: StreakRun[];
  best_trades: TradeBrief[];
  worst_trades: TradeBrief[];
}

export interface TimeBucket {
  key: number;
  n: number;
  net: number;
  wins: number;
  losses: number;
  win_rate: number;
}

export interface TimePatternsAnalytics {
  best_entry_hour: number | null;
  best_entry_weekday: number | null;
  best_entry_month: number | null;
  avg_duration_seconds: number;
  by_hour: TimeBucket[];
  by_weekday: TimeBucket[];
  by_month: TimeBucket[];
}

export interface ExcursionPoint {
  number: number;
  net: number;
  mfe: number;
  mae: number;
}

export interface ExcursionsAnalytics {
  unit: "r" | "pct";
  max_mfe: number | null;
  max_mae: number | null;
  mean_mfe: number | null;
  mean_mae: number | null;
  ratio: number | null;
  points: ExcursionPoint[];
}

export interface TradeAnalysisAnalytics {
  distribution: DistributionAnalytics;
  streaks: StreaksAnalytics;
  time_patterns: TimePatternsAnalytics;
  excursions: ExcursionsAnalytics;
}

export interface BacktestAnalytics {
  account: AccountAnalytics;
  benchmark: BenchmarkAnalytics;
  periodical: PeriodicalAnalytics;
  growth_decline: GrowthDeclineAnalytics;
  trade_analysis: TradeAnalysisAnalytics;
}

export interface BacktestResponse {
  strategy_id: string;
  strategy_name: string;
  market: Market;
  symbol: string;
  interval: string;
  segment: BacktestSegment;
  params: Record<string, number>;
  window: BacktestWindow;
  metrics: BacktestMetrics;
  equity: EquityPoint[];
  trades: BacktestTrade[];
  open_positions: BacktestOpenPosition[];
  pnl_breakdown: BacktestPnlBreakdown;
  trades_truncated: boolean;
  ledger: BacktestLedger;
  tier: string;
  tier_reason: string;
  warnings: string[];
  analytics: BacktestAnalytics;
  account?: AccountStats | null;
}

// ---- 逐根回放（L4.10）：一帧 = 这一根收盘时能看到的市场 + 此时账户状态 ----

export type ReplayMode = "manual" | "strategy";

export type ReplayActionType =
  | "open_long"
  | "open_short"
  | "close_long"
  | "close_short"
  | "close_all"
  | "set_stop"
  | "set_target";

/** 手动动作：`open_*` 需要 `notional`（U）；`set_*` 必须显式给出 `price`（null 撤销）。 */
export interface ReplayManualAction {
  type: ReplayActionType;
  notional?: number | null;
  stop?: number | null;
  target?: number | null;
  price?: number | null;
}

export interface ReplaySessionRequest {
  symbol: string;
  market: Market;
  interval: string;
  mode: ReplayMode;
  strategy_id?: string | null;
  params?: Record<string, number>;
  account_notional?: number;
  bars?: number;
  /** UTC 秒闭区间；用来把回放窗口钉在图表已加载的范围上。 */
  start?: number | null;
  end?: number | null;
}

export interface ReplaySessionResponse {
  session_id: string;
  symbol: string;
  market: Market;
  interval: string;
  mode: ReplayMode;
  strategy_id: string | null;
  account_notional: number;
  length: number;
  first_time: number;
  last_time: number;
}

export interface ReplayStepRequest {
  session_id: string;
  index?: number;
  manual?: ReplayManualAction[];
}

export interface ReplayPosition {
  direction: number;
  entry_index: number;
  entry_time: number;
  entry_price: number;
  notional: number;
  stop: number | null;
  target: number | null;
  pnl: number;
  pnl_pct: number;
}

export type ReplayExitKind = BacktestExitKind | "manual";

export interface ReplayFill {
  direction: number;
  entry_index: number;
  entry_time: number;
  exit_index: number;
  exit_time: number;
  entry_price: number;
  exit_price: number;
  pnl: number;
  exit_kind: ReplayExitKind;
}

export interface ReplayAccount {
  index: number;
  realized: number;
  unrealized: number;
  equity: number;
  positions: ReplayPosition[];
  opened: ReplayPosition[];
  closed: ReplayFill[];
}

export interface ReplayFrameResponse {
  session_id: string;
  index: number;
  time: number;
  finished: boolean;
  snapshot: AnalysisSnapshot;
  account: ReplayAccount;
}
