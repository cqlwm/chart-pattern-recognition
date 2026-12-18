/** 展示格式化纯函数：数字、百分比、时间与枚举标签。 */

import type {
  AgentStatus,
  DecisionAction,
  EventKind,
  ExitReason,
  LeaderboardPeriod,
  OrderSide,
  OrderStatus,
  OrderType,
  PositionSide,
  ReviewPeriod,
  WorkJob,
} from "./types.ts";

export type PnlTone = "up" | "down" | "flat";

const _STATUS_LABELS: Record<AgentStatus, string> = {
  trading: "交易中",
  holding: "持仓中",
  reviewing: "复盘中",
  working: "打工中",
  bankrupt: "破产",
};

const _WORK_JOB_LABELS: Record<WorkJob, string> = {
  brick: "搬砖",
  delivery: "送外卖",
  mining: "挖矿",
  coding: "写代码",
};

const _EVENT_KIND_LABELS: Record<EventKind, string> = {
  trade_open: "开仓",
  trade_close: "平仓",
  liquidation: "爆仓",
  work_start: "打工",
  work_end: "复工",
  review: "复盘",
  rank_change: "排名",
  milestone: "里程碑",
};

const _DECISION_ACTION_LABELS: Record<DecisionAction, string> = {
  open_long: "开多",
  open_short: "开空",
  close: "平仓",
  hold: "持有",
  no_trade: "观望",
  cancel: "撤单",
  review: "复盘",
};

const _ORDER_STATUS_LABELS: Record<OrderStatus, string> = {
  open: "挂单中",
  filled: "已成交",
  canceled: "已撤销",
  rejected: "已拒绝",
};

const _EXIT_REASON_LABELS: Record<ExitReason, string> = {
  target: "止盈",
  stop: "止损",
  signal: "信号",
  timeout: "超时",
  liquidation: "强平",
  manual: "手动",
};

const _PERIOD_LABELS: Record<LeaderboardPeriod, string> = {
  day: "今日",
  week: "本周",
  season: "赛季",
};

const _POSITION_SIDE_LABELS: Record<PositionSide, string> = {
  long: "多",
  short: "空",
};

const _ORDER_SIDE_LABELS: Record<OrderSide, string> = {
  buy: "买入",
  sell: "卖出",
};

const _ORDER_TYPE_LABELS: Record<OrderType, string> = {
  market: "市价",
  limit: "限价",
};

const _REVIEW_PERIOD_LABELS: Record<ReviewPeriod, string> = {
  day: "日度",
  week: "周度",
};

function pad2(value: number): string {
  return String(value).padStart(2, "0");
}

export function formatMoney(value: number, digits = 2): string {
  return new Intl.NumberFormat("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value);
}

export function formatSignedPct(value: number): string {
  const body = `${Math.abs(value).toFixed(2)}%`;
  if (value > 0) {
    return `+${body}`;
  }
  if (value < 0) {
    return `-${body}`;
  }
  return body;
}

export function formatPct(value: number): string {
  return `${value.toFixed(2)}%`;
}

export function formatPrice(value: number): string {
  const abs = Math.abs(value);
  const digits = abs >= 100 ? 2 : abs >= 1 ? 3 : 5;
  return new Intl.NumberFormat("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value);
}

export function formatSignedUsdt(value: number): string {
  const body = `${formatMoney(Math.abs(value))} USDT`;
  if (value > 0) {
    return `+${body}`;
  }
  if (value < 0) {
    return `-${body}`;
  }
  return body;
}

export function formatCountdown(seconds: number): string {
  const total = Math.max(0, Math.ceil(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) {
    return `${pad2(hours)}:${pad2(minutes)}:${pad2(secs)}`;
  }
  return `${pad2(minutes)}:${pad2(secs)}`;
}

export function secondsUntil(targetTs: number, nowMs: number): number {
  return Math.max(0, Math.ceil(targetTs - nowMs / 1000));
}

export function formatDurationShort(seconds: number): string {
  const total = Math.max(0, Math.round(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (hours > 0) {
    return `${hours}h ${pad2(minutes)}m`;
  }
  if (total >= 60) {
    return `${minutes}m`;
  }
  return `${total}s`;
}

export function formatTime(ts: number): string {
  const date = new Date(ts * 1000);
  return `${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
}

export function formatDateTime(ts: number): string {
  const date = new Date(ts * 1000);
  return `${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(
    date.getHours(),
  )}:${pad2(date.getMinutes())}`;
}

export function pnlTone(value: number): PnlTone {
  if (value > 0) {
    return "up";
  }
  if (value < 0) {
    return "down";
  }
  return "flat";
}

export function rankChangeText(change: number): string {
  if (change > 0) {
    return `↑${change}`;
  }
  if (change < 0) {
    return `↓${Math.abs(change)}`;
  }
  return "—";
}

export function formatLeverage(leverage: number): string {
  return Number.isInteger(leverage)
    ? `${leverage.toFixed(0)}x`
    : `${leverage.toFixed(1)}x`;
}

export function formatRate(rate: number): string {
  return `${(rate * 100).toFixed(1)}%`;
}

export function formatProfitFactor(value: number): string {
  return value > 0 ? value.toFixed(2) : "—";
}

export function formatStreak(streak: number): string {
  if (streak > 0) {
    return `${streak} 连胜`;
  }
  if (streak < 0) {
    return `${Math.abs(streak)} 连败`;
  }
  return "—";
}

export function statusLabel(status: AgentStatus): string {
  return _STATUS_LABELS[status];
}

export function workJobLabel(job: WorkJob): string {
  return _WORK_JOB_LABELS[job];
}

export function eventKindLabel(kind: EventKind): string {
  return _EVENT_KIND_LABELS[kind];
}

export function decisionActionLabel(action: DecisionAction): string {
  return _DECISION_ACTION_LABELS[action];
}

export function orderStatusLabel(status: OrderStatus): string {
  return _ORDER_STATUS_LABELS[status];
}

export function exitReasonLabel(reason: ExitReason): string {
  return _EXIT_REASON_LABELS[reason];
}

export function periodLabel(period: LeaderboardPeriod): string {
  return _PERIOD_LABELS[period];
}

export function positionSideLabel(side: PositionSide): string {
  return _POSITION_SIDE_LABELS[side];
}

export function orderSideLabel(side: OrderSide): string {
  return _ORDER_SIDE_LABELS[side];
}

export function orderTypeLabel(orderType: OrderType): string {
  return _ORDER_TYPE_LABELS[orderType];
}

export function reviewPeriodLabel(period: ReviewPeriod): string {
  return _REVIEW_PERIOD_LABELS[period];
}

export interface OrderIntentLike {
  side: OrderSide;
  position_side: PositionSide;
  reduce_only: boolean;
}

export function formatOrderIntent(order: OrderIntentLike): string {
  const prefix = order.reduce_only ? "平" : "开";
  return `${prefix}${_POSITION_SIDE_LABELS[order.position_side]}`;
}
