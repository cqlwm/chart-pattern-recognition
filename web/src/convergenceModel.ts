/** 收敛候选的纯展示逻辑：标签、排序与筛选（无 DOM、无请求）。 */

import type {
  ConvergenceCandidate,
  ConvergenceLevel,
  ConvergenceSort,
  ConvergenceState,
} from "./convergenceApi";

export type LevelFilter = "all" | ConvergenceLevel;

export const DEFAULT_CONVERGENCE_INTERVALS: readonly string[] = [
  "1d",
  "4h",
  "1h",
  "30m",
  "15m",
];

export const MAX_CONVERGENCE_UNIVERSE = 1000;

const LEVEL_LABELS: Record<ConvergenceLevel, string> = {
  confirmed_6pt: "6 点确认",
  warning_4pt: "4 点预警",
};

const STATE_LABELS: Record<ConvergenceState, string> = {
  forming: "形成中",
  approaching: "逼近顶点",
  broken_out: "已突破",
  invalidated: "已失效",
  expired: "已过期",
};

const DISPOSITION_LABELS: Record<ConvergenceCandidate["disposition"], string> = {
  none: "待处理",
  handled: "已处理",
  ignored: "已忽略",
};

export function levelLabel(level: ConvergenceLevel): string {
  return LEVEL_LABELS[level];
}

export function stateLabel(state: ConvergenceState): string {
  return STATE_LABELS[state];
}

export function dispositionLabel(
  disposition: ConvergenceCandidate["disposition"],
): string {
  return DISPOSITION_LABELS[disposition];
}

export function isActiveState(state: ConvergenceState): boolean {
  return state === "forming" || state === "approaching";
}

/** 累计突破等级标签；未突破返回 null，由状态标签兜底。 */
export function breakoutLabel(candidate: ConvergenceCandidate): string | null {
  if (candidate.breakout_stage <= 0) {
    return null;
  }
  const arrow =
    candidate.direction === "up"
      ? " ↑"
      : candidate.direction === "down"
        ? " ↓"
        : "";
  return `收敛突破${candidate.breakout_stage}${arrow}`;
}

/** 突破时间：统一 UTC，显示月-日 时:分，和图表 bar 开盘时间一致。 */
export function formatBreakoutTime(at: number | null): string {
  if (at === null || !Number.isFinite(at)) {
    return "—";
  }
  const date = new Date(at * 1000);
  const month = String(date.getUTCMonth() + 1).padStart(2, "0");
  const day = String(date.getUTCDate()).padStart(2, "0");
  const hour = String(date.getUTCHours()).padStart(2, "0");
  const minute = String(date.getUTCMinutes()).padStart(2, "0");
  return `${month}-${day} ${hour}:${minute}`;
}

/** 设置弹窗的纯校验；返回 null 表示通过。 */
export function validateConvergenceSettings(
  universeSize: number,
  intervals: readonly string[],
): string | null {
  if (
    !Number.isInteger(universeSize) ||
    universeSize < 1 ||
    universeSize > MAX_CONVERGENCE_UNIVERSE
  ) {
    return `标的池数量必须是 1–${MAX_CONVERGENCE_UNIVERSE} 的整数`;
  }
  if (intervals.length === 0) {
    return "至少选择一个周期";
  }
  return null;
}

/** 距顶点根数：0 表示顶点在当根，负值表示已经越过。 */
export function distanceLabel(bars: number): string {
  if (bars < 0) {
    return "顶点已过";
  }
  if (bars === 0) {
    return "顶点当根";
  }
  return `剩 ${bars} 根`;
}

/** 紧急度分档，用于卡片左侧色条；不参与排序。 */
export function distanceTone(bars: number): "urgent" | "soon" | "far" {
  if (bars <= 3) {
    return "urgent";
  }
  if (bars <= 12) {
    return "soon";
  }
  return "far";
}

export function formatScore(score: number): string {
  return `${Math.round(score * 100)}%`;
}

export function formatQuoteVolume(value: number): string {
  if (!Number.isFinite(value) || value <= 0) {
    return "—";
  }
  if (value >= 1e8) {
    return `${(value / 1e8).toFixed(1)}亿`;
  }
  if (value >= 1e4) {
    return `${(value / 1e4).toFixed(0)}万`;
  }
  return value.toFixed(0);
}

export function formatPriceValue(value: number | null): string {
  if (value === null || !Number.isFinite(value)) {
    return "—";
  }
  const magnitude = Math.abs(value);
  if (magnitude >= 1000) {
    return value.toFixed(1);
  }
  if (magnitude >= 10) {
    return value.toFixed(2);
  }
  if (magnitude >= 1) {
    return value.toFixed(3);
  }
  if (magnitude >= 0.01) {
    return value.toFixed(5);
  }
  return value.toFixed(7);
}

/** 宽度收缩比：末宽 / 首宽；首宽非正时返回 null。 */
export function widthRatio(candidate: ConvergenceCandidate): number | null {
  if (candidate.width_start <= 0) {
    return null;
  }
  return candidate.width_end / candidate.width_start;
}

export function formatWidthRatio(candidate: ConvergenceCandidate): string {
  const ratio = widthRatio(candidate);
  if (ratio === null) {
    return "—";
  }
  return `${Math.round(ratio * 100)}%`;
}

/**
 * 过滤 + 排序：**关注置顶** → 活跃优先 → 排序键（成交额或发现时间降序）→
 * 活跃按距顶点升序、终结按更新时间倒序；与服务端 `/candidates?sort=` 顺序一致。
 */
export function selectCandidates(
  candidates: readonly ConvergenceCandidate[],
  filter: LevelFilter,
  sort: ConvergenceSort = "volume",
): ConvergenceCandidate[] {
  const filtered =
    filter === "all"
      ? candidates
      : candidates.filter((candidate) => candidate.level === filter);
  return [...filtered].sort((left, right) =>
    compareCandidates(left, right, sort),
  );
}

export function compareCandidates(
  left: ConvergenceCandidate,
  right: ConvergenceCandidate,
  sort: ConvergenceSort = "volume",
): number {
  if (left.favorite !== right.favorite) {
    return left.favorite ? -1 : 1;
  }
  const leftActive = isActiveState(left.state);
  const rightActive = isActiveState(right.state);
  if (leftActive !== rightActive) {
    return leftActive ? -1 : 1;
  }
  if (sort === "time") {
    if (left.created_at !== right.created_at) {
      return right.created_at - left.created_at;
    }
  } else if (left.volume !== right.volume) {
    return right.volume - left.volume;
  }
  if (leftActive && rightActive) {
    if (left.bars_to_apex !== right.bars_to_apex) {
      return left.bars_to_apex - right.bars_to_apex;
    }
  } else if (left.updated_at !== right.updated_at) {
    return right.updated_at - left.updated_at;
  }
  if (left.score !== right.score) {
    return right.score - left.score;
  }
  return right.id - left.id;
}
