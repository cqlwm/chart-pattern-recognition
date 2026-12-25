/** 收敛候选的纯展示逻辑：标签、筛选、排序、详情视图与查询映射（无 DOM、无请求）。 */

import type {
  ConvergenceCandidate,
  ConvergenceDisposition,
  ConvergenceLevel,
  ConvergenceQuery,
  ConvergenceState,
} from "./convergenceApi.ts";
import { displayAlias, marketLabel } from "./instrument.ts";

export type LevelFilter = "all" | ConvergenceLevel;

/** 状态筛选：监控中=形成中+逼近顶点；已失效/过期合并为终结组。 */
export type ConvergenceStatusFilter = "active" | "broken_out" | "closed" | "all";

export type ConvergenceDispositionFilter = "all" | ConvergenceDisposition;

export interface ConvergenceFilter {
  status: ConvergenceStatusFilter;
  level: LevelFilter;
  /** null 表示全部周期。 */
  interval: string | null;
  disposition: ConvergenceDispositionFilter;
  favoritesOnly: boolean;
  search: string;
}

export const DEFAULT_CONVERGENCE_FILTER: ConvergenceFilter = {
  status: "active",
  level: "all",
  interval: null,
  disposition: "all",
  favoritesOnly: false,
  search: "",
};

export type ConvergenceSortKey =
  | "symbol"
  | "state"
  | "distance"
  | "score"
  | "volume"
  | "known_at";

export type SortDirection = "asc" | "desc";

export interface ConvergenceSortState {
  key: ConvergenceSortKey;
  direction: SortDirection;
}

/** 表格一行 = 一个「市场 + 标的」，同一 symbol 的多个周期收进 candidates。 */
export interface ConvergenceSymbolGroup {
  /** 分组键 `market:symbol`；spot 与 usdm 同代码不合并。 */
  key: string;
  market: ConvergenceCandidate["market"];
  symbol: string;
  /** 当前筛选命中的周期候选，按周期固定顺序排列。 */
  candidates: readonly ConvergenceCandidate[];
  /** 综合排序第一的候选；行内数值与默认选中 tab 都取它。 */
  representative: ConvergenceCandidate;
}

export interface ConvergenceDetailItem {
  label: string;
  value: string;
}

export interface ConvergenceAnchorView {
  kind: "high" | "low";
  kindLabel: "高" | "低";
  price: string;
  time: string;
}

export interface ConvergenceDetailView {
  items: readonly ConvergenceDetailItem[];
  anchors: readonly ConvergenceAnchorView[];
  meta: string;
}

export const CONVERGENCE_ACTIVE_LIMIT = 100;
export const CONVERGENCE_BROAD_LIMIT = 500;

export const DEFAULT_CONVERGENCE_INTERVALS: readonly string[] = [
  "1d",
  "4h",
  "1h",
  "30m",
  "15m",
];

/** 周期下拉、行内周期标签与周期 tab 的展示顺序；5m 可被扫描但不在默认设置里。 */
const INTERVAL_DISPLAY_ORDER: readonly string[] = [
  ...DEFAULT_CONVERGENCE_INTERVALS,
  "5m",
];

export const MAX_CONVERGENCE_UNIVERSE = 1000;

const LEVEL_LABELS: Record<ConvergenceLevel, string> = {
  confirmed_6pt: "6 点确认",
  warning_4pt: "4 点预警",
};

const LEVEL_SHORT_LABELS: Record<ConvergenceLevel, string> = {
  confirmed_6pt: "6点",
  warning_4pt: "4点",
};

const STATE_LABELS: Record<ConvergenceState, string> = {
  forming: "形成中",
  approaching: "逼近顶点",
  broken_out: "已突破",
  invalidated: "已失效",
  expired: "已过期",
};

/** 状态列排序用的阶段顺序：活跃在前，终结在后。 */
const STATE_ORDER: Record<ConvergenceState, number> = {
  forming: 0,
  approaching: 1,
  broken_out: 2,
  invalidated: 3,
  expired: 4,
};

const DISPOSITION_LABELS: Record<ConvergenceCandidate["disposition"], string> = {
  none: "待处理",
  handled: "已处理",
  ignored: "已忽略",
};

const SORT_KEYS: readonly ConvergenceSortKey[] = [
  "symbol",
  "state",
  "distance",
  "score",
  "volume",
  "known_at",
];

export function isConvergenceSortKey(value: string): value is ConvergenceSortKey {
  return (SORT_KEYS as readonly string[]).includes(value);
}

export function levelLabel(level: ConvergenceLevel): string {
  return LEVEL_LABELS[level];
}

/** 表格行内与 520px 抽屉共用的短级别标签。 */
export function levelShortLabel(level: ConvergenceLevel): string {
  return LEVEL_SHORT_LABELS[level];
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

/** 表格状态列与详情共用的状态文案：突破等级优先，其次状态 + 方向。 */
export function stateDisplayLabel(candidate: ConvergenceCandidate): string {
  const breakout = breakoutLabel(candidate);
  if (breakout !== null) {
    return breakout;
  }
  const label = stateLabel(candidate.state);
  if (candidate.state === "broken_out" && candidate.direction !== null) {
    return `${label} ${candidate.direction === "up" ? "↑" : "↓"}`;
  }
  return label;
}

/** 统一 UTC，显示月-日 时:分，和图表 bar 开盘时间一致。 */
export function formatUtcTime(at: number | null): string {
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

function formatUtcStamp(at: number): string {
  return `${formatUtcTime(at)} UTC`;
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

/** 紧急度分档，用于表格距顶点着色；不参与排序。 */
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

function matchesStatus(
  candidate: ConvergenceCandidate,
  status: ConvergenceStatusFilter,
): boolean {
  switch (status) {
    case "active":
      return isActiveState(candidate.state);
    case "broken_out":
      return candidate.state === "broken_out";
    case "closed":
      return candidate.state === "invalidated" || candidate.state === "expired";
    case "all":
      return true;
  }
}

/** 本地筛选：所有条件为与关系，搜索命中展示别名 / 原始代码 / 周期。 */
export function filterCandidates(
  candidates: readonly ConvergenceCandidate[],
  filter: ConvergenceFilter,
): ConvergenceCandidate[] {
  const needle = filter.search.trim().toLowerCase();
  return candidates.filter((candidate) => {
    if (!matchesStatus(candidate, filter.status)) {
      return false;
    }
    if (filter.level !== "all" && candidate.level !== filter.level) {
      return false;
    }
    if (filter.interval !== null && candidate.interval !== filter.interval) {
      return false;
    }
    if (
      filter.disposition !== "all" &&
      candidate.disposition !== filter.disposition
    ) {
      return false;
    }
    if (filter.favoritesOnly && !candidate.favorite) {
      return false;
    }
    if (needle.length > 0) {
      const haystack =
        `${displayAlias(candidate)} ${candidate.symbol} ${candidate.interval}`.toLowerCase();
      if (!haystack.includes(needle)) {
        return false;
      }
    }
    return true;
  });
}

/** 是否存在非默认筛选条件（决定「清除筛选」显隐与空态文案）。 */
export function hasActiveFilter(filter: ConvergenceFilter): boolean {
  return (
    filter.status !== DEFAULT_CONVERGENCE_FILTER.status ||
    filter.level !== DEFAULT_CONVERGENCE_FILTER.level ||
    filter.interval !== null ||
    filter.disposition !== DEFAULT_CONVERGENCE_FILTER.disposition ||
    filter.favoritesOnly ||
    filter.search.trim().length > 0
  );
}

/** 状态筛选用服务端参数收窄数据量；其余筛选与排序都在本地完成。 */
export function buildCandidatesQuery(
  filter: ConvergenceFilter,
): ConvergenceQuery {
  switch (filter.status) {
    case "active":
      return { activeOnly: true, limit: CONVERGENCE_ACTIVE_LIMIT };
    case "broken_out":
      return {
        activeOnly: false,
        states: ["broken_out"],
        limit: CONVERGENCE_BROAD_LIMIT,
      };
    case "closed":
      return {
        activeOnly: false,
        states: ["invalidated", "expired"],
        limit: CONVERGENCE_BROAD_LIMIT,
      };
    case "all":
      return { activeOnly: false, limit: CONVERGENCE_BROAD_LIMIT };
  }
}

/** 候选里出现过的周期：展示顺序在前，未知周期按字典序附后。 */
export function convergenceIntervals(
  candidates: readonly ConvergenceCandidate[],
): string[] {
  const seen = new Set(candidates.map((candidate) => candidate.interval));
  const ordered = INTERVAL_DISPLAY_ORDER.filter((interval) =>
    seen.has(interval),
  );
  const extra = [...seen]
    .filter((interval) => !INTERVAL_DISPLAY_ORDER.includes(interval))
    .sort();
  return [...ordered, ...extra];
}

/** 分组键：同一 symbol 的 spot / usdm 是不同标的。 */
export function symbolGroupKey(
  candidate: Pick<ConvergenceCandidate, "market" | "symbol">,
): string {
  return `${candidate.market}:${candidate.symbol}`;
}

/**
 * 按「市场 + 标的」聚合已筛选的候选：组内周期按固定顺序排列（同周期多条未终结在前、再按综合排序），
 * 代表候选取综合排序第一。不修改入参数组。
 */
export function groupCandidates(
  candidates: readonly ConvergenceCandidate[],
): ConvergenceSymbolGroup[] {
  const buckets = new Map<string, ConvergenceCandidate[]>();
  for (const candidate of candidates) {
    const key = symbolGroupKey(candidate);
    const bucket = buckets.get(key);
    if (bucket === undefined) {
      buckets.set(key, [candidate]);
    } else {
      bucket.push(candidate);
    }
  }
  const groups: ConvergenceSymbolGroup[] = [];
  for (const [key, bucket] of buckets) {
    const ordered = [...bucket].sort((left, right) => {
      const byInterval = compareInterval(left.interval, right.interval);
      if (byInterval !== 0) {
        return byInterval;
      }
      // 同周期并存多条结构时，未终结的排前，再按综合排序，保持顺序稳定。
      const leftClosed = isClosedCandidate(left);
      const rightClosed = isClosedCandidate(right);
      if (leftClosed !== rightClosed) {
        return leftClosed ? 1 : -1;
      }
      return compareCandidates(left, right);
    });
    const representative = [...bucket].sort(compareCandidates)[0];
    const first = ordered[0];
    if (representative === undefined || first === undefined) {
      continue;
    }
    groups.push({
      key,
      market: first.market,
      symbol: first.symbol,
      candidates: ordered,
      representative,
    });
  }
  return groups;
}

/** 已失效 / 已过期归为终结状态。 */
function isClosedCandidate(candidate: ConvergenceCandidate): boolean {
  return candidate.state === "invalidated" || candidate.state === "expired";
}

/** 周期顺序：1d → 4h → 1h → 30m → 15m → 5m，未知周期按字典序排后。 */
function compareInterval(left: string, right: string): number {
  const leftIndex = INTERVAL_DISPLAY_ORDER.indexOf(left);
  const rightIndex = INTERVAL_DISPLAY_ORDER.indexOf(right);
  if (leftIndex >= 0 && rightIndex >= 0) {
    return leftIndex - rightIndex;
  }
  if (leftIndex >= 0) {
    return -1;
  }
  if (rightIndex >= 0) {
    return 1;
  }
  return compareText(left, right);
}

/** 每列首次点击的默认方向：文本/阶段/距离升序，数值/时间降序。 */
export function defaultSortDirection(key: ConvergenceSortKey): SortDirection {
  switch (key) {
    case "symbol":
    case "state":
    case "distance":
      return "asc";
    case "score":
    case "volume":
    case "known_at":
      return "desc";
  }
}

/** 表头三态循环：综合（null）→ 默认方向 → 反向 → 综合；换列重置为新列默认方向。 */
export function toggleConvergenceSort(
  current: ConvergenceSortState | null,
  key: ConvergenceSortKey,
): ConvergenceSortState | null {
  if (current === null || current.key !== key) {
    return { key, direction: defaultSortDirection(key) };
  }
  if (current.direction === defaultSortDirection(key)) {
    return { key, direction: current.direction === "asc" ? "desc" : "asc" };
  }
  return null;
}

/**
 * 表格行排序（按每组代表候选比较）：sort 为 null 用综合排序（与历史默认一致：
 * 关注置顶 → 活跃优先 → 成交额降序 → 距顶点升序 / 终结按更新时间降序 → 评分降序 → id 降序）；
 * 显式列排序是纯单键 + 代表候选 id 降序兜底，不关注置顶也不活跃优先。不修改入参数组。
 */
export function sortGroups(
  groups: readonly ConvergenceSymbolGroup[],
  sort: ConvergenceSortState | null,
): ConvergenceSymbolGroup[] {
  const copy = [...groups];
  if (sort === null) {
    return copy.sort((left, right) =>
      compareCandidates(left.representative, right.representative),
    );
  }
  const { key, direction } = sort;
  return copy.sort((left, right) => {
    const order = compareByKey(left.representative, right.representative, key);
    if (order !== 0) {
      return direction === "asc" ? order : -order;
    }
    return right.representative.id - left.representative.id;
  });
}

export function compareCandidates(
  left: ConvergenceCandidate,
  right: ConvergenceCandidate,
): number {
  if (left.favorite !== right.favorite) {
    return left.favorite ? -1 : 1;
  }
  const leftActive = isActiveState(left.state);
  const rightActive = isActiveState(right.state);
  if (leftActive !== rightActive) {
    return leftActive ? -1 : 1;
  }
  if (left.volume !== right.volume) {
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

function compareByKey(
  left: ConvergenceCandidate,
  right: ConvergenceCandidate,
  key: ConvergenceSortKey,
): number {
  switch (key) {
    case "symbol":
      return compareText(displayAlias(left), displayAlias(right));
    case "state":
      return STATE_ORDER[left.state] - STATE_ORDER[right.state];
    case "distance":
      return compareDistance(left.bars_to_apex, right.bars_to_apex);
    case "score":
      return left.score - right.score;
    case "volume":
      return left.volume - right.volume;
    case "known_at":
      return left.known_at - right.known_at;
  }
}

function compareText(left: string, right: string): number {
  if (left === right) {
    return 0;
  }
  return left < right ? -1 : 1;
}

/** 距顶点排序：非负根数越小越靠前，「顶点已过」统一排最后/最前。 */
function compareDistance(left: number, right: number): number {
  const leftRank = left < 0 ? Number.POSITIVE_INFINITY : left;
  const rightRank = right < 0 ? Number.POSITIVE_INFINITY : right;
  if (leftRank === rightRank) {
    return 0;
  }
  return leftRank < rightRank ? -1 : 1;
}

/** 展开详情行的纯视图模型：12 个字段 + 锚点列表 + 元信息。 */
export function buildDetailView(
  candidate: ConvergenceCandidate,
): ConvergenceDetailView {
  const items: ConvergenceDetailItem[] = [
    { label: "级别", value: levelLabel(candidate.level) },
    { label: "状态", value: stateDisplayLabel(candidate) },
    { label: "突破等级", value: breakoutLabel(candidate) ?? "—" },
    {
      label: "收缩比",
      value:
        `${formatWidthRatio(candidate)}（${formatPriceValue(candidate.width_start)}` +
        ` → ${formatPriceValue(candidate.width_end)}）`,
    },
    {
      label: "边界区间",
      value:
        `${formatPriceValue(candidate.lower_price)} – ` +
        `${formatPriceValue(candidate.upper_price)}`,
    },
    { label: "距顶点", value: distanceLabel(candidate.bars_to_apex) },
    { label: "顶点时间", value: formatUtcStamp(candidate.apex_time) },
    { label: "确认时间", value: formatUtcStamp(candidate.known_at) },
    { label: "过期时间", value: formatUtcStamp(candidate.expires_at) },
    {
      label: "突破时间",
      value:
        candidate.breakout_at === null
          ? "—"
          : formatUtcStamp(candidate.breakout_at),
    },
    { label: "当前处置", value: dispositionLabel(candidate.disposition) },
    { label: "市场", value: marketLabel(candidate.market) },
  ];
  const anchors: ConvergenceAnchorView[] = candidate.anchors.map((anchor) => ({
    kind: anchor.kind,
    kindLabel: anchor.kind === "high" ? "高" : "低",
    price: formatPriceValue(anchor.price),
    time: formatUtcTime(anchor.time),
  }));
  return {
    items,
    anchors,
    meta:
      `#${candidate.id} · 首次发现 ${formatUtcStamp(candidate.created_at)}` +
      ` · 更新 ${formatUtcStamp(candidate.updated_at)}`,
  };
}