/** 竞技场 API 传输类型：字段与后端 DTO 保持一致（snake_case）。 */

export type AgentStatus =
  | "trading"
  | "holding"
  | "reviewing"
  | "working"
  | "bankrupt";

export type WorkJob = "brick" | "delivery" | "mining" | "coding";

export type EventKind =
  | "trade_open"
  | "trade_close"
  | "liquidation"
  | "work_start"
  | "work_end"
  | "review"
  | "rank_change"
  | "milestone";

export type LeaderboardPeriod = "day" | "week" | "season";

export type DecisionAction =
  | "open_long"
  | "open_short"
  | "close"
  | "hold"
  | "no_trade"
  | "cancel"
  | "review";

export type OrderStatus = "open" | "filled" | "canceled" | "rejected";

export type ExitReason =
  | "target"
  | "stop"
  | "signal"
  | "timeout"
  | "liquidation"
  | "manual";

export type ReviewPeriod = "day" | "week";

export type PositionSide = "long" | "short";

export type OrderSide = "buy" | "sell";

export type OrderType = "market" | "limit";

export interface Season {
  name: string;
  day: number;
  started_at: number;
  tick_seconds: number;
}

export interface Summary {
  total_agents: number;
  trading_count: number;
  holding_count: number;
  reviewing_count: number;
  working_count: number;
  bankrupt_count: number;
  total_equity: number;
  total_initial: number;
  avg_pnl_pct: number;
}

export interface WorkState {
  job: WorkJob;
  started_at: number;
  ends_at: number;
  wage_per_hour: number;
  earned: number;
  total_wage: number;
  progress_pct: number;
  remaining_seconds: number;
}

export interface AgentCard {
  id: string;
  name: string;
  initials: string;
  color: string;
  model: string;
  persona: string;
  tagline: string;
  status: AgentStatus;
  rank: number;
  rank_change: number;
  equity: number;
  initial_balance: number;
  pnl: number;
  pnl_pct: number;
  daily_pnl_pct: number;
  max_drawdown_pct: number;
  win_rate: number;
  profit_factor: number;
  trades_count: number;
  streak: number;
  position_summary: string | null;
  liquidation_distance_pct: number | null;
  work: WorkState | null;
}

export interface RaceSeries {
  agent_id: string;
  name: string;
  color: string;
  rank: number;
  values: number[];
}

export interface EquityRace {
  timestamps: number[];
  series: RaceSeries[];
}

export interface ArenaEvent {
  id: number;
  ts: number;
  kind: EventKind;
  agent_id: string | null;
  agent_name: string;
  agent_color: string;
  symbol: string | null;
  message: string;
}

export interface Highlight {
  kind: string;
  label: string;
  agent_id: string;
  agent_name: string;
  agent_color: string;
  value: string;
  detail: string;
}

export interface ArenaOverview {
  season: Season;
  server_time: number;
  next_tick_at: number;
  summary: Summary;
  top_agents: AgentCard[];
  cards: AgentCard[];
  race: EquityRace;
  events: ArenaEvent[];
  highlights: Highlight[];
}

export interface AgentProfile {
  id: string;
  name: string;
  initials: string;
  color: string;
  model: string;
  persona: string;
  tagline: string;
  status: AgentStatus;
  rank: number;
  rank_change: number;
  equity: number;
  balance: number;
  initial_balance: number;
  pnl: number;
  pnl_pct: number;
  daily_pnl_pct: number;
  weekly_pnl_pct: number;
  max_drawdown_pct: number;
  win_rate: number;
  profit_factor: number;
  trades_count: number;
  streak: number;
  created_at: number;
}

export interface EquityPoint {
  ts: number;
  equity: number;
}

export interface Position {
  id: string;
  symbol: string;
  side: PositionSide;
  leverage: number;
  quantity: number;
  entry_price: number;
  mark_price: number;
  liquidation_price: number;
  notional: number;
  margin: number;
  unrealized_pnl: number;
  unrealized_pct: number;
  liquidation_distance_pct: number;
  opened_at: number;
}

export interface Order {
  id: string;
  symbol: string;
  side: OrderSide;
  position_side: PositionSide;
  order_type: OrderType;
  price: number;
  quantity: number;
  notional: number;
  status: OrderStatus;
  reduce_only: boolean;
  created_at: number;
  filled_at: number | null;
}

export interface Trade {
  id: string;
  symbol: string;
  side: PositionSide;
  leverage: number;
  quantity: number;
  entry_price: number;
  exit_price: number;
  pnl: number;
  pnl_pct: number;
  opened_at: number;
  closed_at: number;
  exit_reason: ExitReason;
}

export interface Decision {
  id: string;
  ts: number;
  action: DecisionAction;
  symbol: string | null;
  summary: string;
  reason: string;
  snapshot_hash: string;
  tool_calls: string[];
  no_trade_reason: string | null;
}

export interface Review {
  id: string;
  ts: number;
  period: ReviewPeriod;
  title: string;
  content: string;
  tags: string[];
  result_pct: number | null;
}

export interface AgentDetail {
  profile: AgentProfile;
  equity_curve: EquityPoint[];
  benchmark_curve: EquityPoint[];
  positions: Position[];
  orders: Order[];
  trades: Trade[];
  decisions: Decision[];
  reviews: Review[];
  work: WorkState | null;
  events: ArenaEvent[];
}

export interface LeaderboardEntry {
  rank: number;
  previous_rank: number;
  rank_change: number;
  id: string;
  name: string;
  initials: string;
  color: string;
  model: string;
  persona: string;
  status: AgentStatus;
  equity: number;
  streak: number;
  pnl: number;
  pnl_pct: number;
  max_drawdown_pct: number;
  win_rate: number;
  profit_factor: number;
  trades_count: number;
}

export interface Leaderboard {
  period: LeaderboardPeriod;
  entries: LeaderboardEntry[];
}

export interface LLMModel {
  provider_id: string;
  id: string;
  model_name: string;
  display_name: string;
  enabled: boolean;
  temperature: number | null;
  sort_order: number;
  updated_at: number;
}

export interface LLMProvider {
  id: string;
  name: string;
  base_url: string;
  api_key_env: string;
  api_key_available: boolean;
  enabled: boolean;
  temperature: number;
  timeout_seconds: number;
  updated_at: number;
  models: LLMModel[];
}

export interface AgentLLMConfig {
  agent_id: string;
  name: string;
  initials: string;
  color: string;
  persona: string;
  tagline: string;
  display_model: string;
  provider: string;
  model: string;
  provider_name: string;
  model_display_name: string;
  model_name: string;
  system_prompt: string | null;
  default_system_prompt: string;
  enabled: boolean;
  cadence_ticks: number;
  max_steps: number;
  temperature: number | null;
  effective_temperature: number;
  provider_enabled: boolean;
  model_enabled: boolean;
  api_key_available: boolean;
  ready: boolean;
  warnings: string[];
}

export interface EngineConfig {
  symbols: string[];
  initial_balance: number;
  taker_fee: number;
  maker_fee: number;
  slippage: number;
  max_leverage: number;
  maintenance_margin_rate: number;
  funding_interval_seconds: number;
  default_funding_rate: number;
  wage_per_hour: number;
  tick_seconds: number;
  history_bars: number;
  max_equity_points: number;
  min_work_seconds: number;
  max_work_seconds: number;
}

export interface ArenaConfig {
  providers: LLMProvider[];
  agents: AgentLLMConfig[];
  engine: EngineConfig;
  engine_defaults: EngineConfig;
  engine_updated_at: number | null;
  default_system_prompt: string;
}

export interface ProviderInput {
  name: string;
  base_url: string;
  api_key_env: string;
  enabled: boolean;
  temperature: number;
  timeout_seconds: number;
}

export interface ModelInput {
  model_name: string;
  display_name: string | null;
  enabled: boolean;
  temperature: number | null;
  sort_order: number;
}

export interface AgentConfigInput {
  provider: string;
  model: string;
  system_prompt: string | null;
  enabled: boolean;
  cadence_ticks: number;
  max_steps: number;
  temperature: number | null;
}
