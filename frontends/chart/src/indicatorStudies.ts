/**
 * studies 的纯逻辑：实例 → 计算规格 → 请求体 → dataset 索引。
 *
 * 不发起请求；`studiesApi.ts` 是唯一 I/O。窗口参数必须与产生当前 chart 的
 * `ChartQuery` 完全一致，服务端才能返回同一帧。
 */

import type { ChartQuery } from "./api.ts";
import type { IndicatorInstance } from "./indicatorInstances.ts";
import type {
  Bar,
  ChartResponse,
  Market,
  StudiesResponse,
  StudyDataset,
  StudyKind,
  StudyWindow,
} from "./types.ts";

/** Zigzag 系 study（AlphaTrend / Zigzag / 通道 / 结构健康度 / 缠论 / 日线）的规格。 */
export interface PeriodStudySpec {
  kind: Exclude<StudyKind, "squeeze_momentum">;
  period: number;
  atrMultiple: number;
}

/** 挤压动量自带五个参数，不参与 period / atr_multiple 约定。 */
export interface SqueezeStudySpec {
  kind: "squeeze_momentum";
  bbLength: number;
  bbMultiple: number;
  kcLength: number;
  kcMultiple: number;
  useTrueRange: boolean;
}

export type StudyComputeSpec = PeriodStudySpec | SqueezeStudySpec;

/** 无周期参数的 study 指标（如 daily_ohlc）使用的服务端默认规格。 */
const DEFAULT_STUDY_PERIOD = 8;
const DEFAULT_STUDY_ATR_MULTIPLE = 1;
const DEFAULT_SQUEEZE_BB_LENGTH = 20;
const DEFAULT_SQUEEZE_BB_MULTIPLE = 1.5;
const DEFAULT_SQUEEZE_KC_LENGTH = 20;
const DEFAULT_SQUEEZE_KC_MULTIPLE = 1.5;

export type StudyRequestSpec =
  | {
      kind: Exclude<StudyKind, "squeeze_momentum">;
      period: number;
      atr_multiple: number;
    }
  | {
      kind: "squeeze_momentum";
      bb_length: number;
      bb_multiple: number;
      kc_length: number;
      kc_multiple: number;
      use_true_range: boolean;
    };

export interface StudiesRequest {
  market: Market;
  symbol: string;
  interval: string;
  limit: number;
  start?: number;
  end?: number;
  studies: StudyRequestSpec[];
}

function finiteNumber(value: number | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/**
 * 与服务端 `StudySpec.key` 完全一致：
 * - 常规 study：`kind:period:atr_multiple(6 位小数)`
 * - squeeze_momentum：`squeeze_momentum:bb_length:bb_multiple:kc_length:kc_multiple:use_true_range`
 */
export function studyKey(spec: StudyComputeSpec): string {
  if (spec.kind === "squeeze_momentum") {
    return (
      `squeeze_momentum:${Math.round(spec.bbLength)}:` +
      `${spec.bbMultiple.toFixed(6)}:${Math.round(spec.kcLength)}:` +
      `${spec.kcMultiple.toFixed(6)}:${spec.useTrueRange ? 1 : 0}`
    );
  }
  return `${spec.kind}:${Math.round(spec.period)}:${spec.atrMultiple.toFixed(6)}`;
}

export function studySpecFor(
  instance: IndicatorInstance,
): StudyComputeSpec | null {
  const def = instance.def;
  if (def.source !== "study" || def.studyKind === undefined) {
    return null;
  }
  if (def.studyKind === "squeeze_momentum") {
    const bbLength = instance.params["bbLength"] ?? DEFAULT_SQUEEZE_BB_LENGTH;
    const bbMultiple =
      instance.params["bbMultiple"] ?? DEFAULT_SQUEEZE_BB_MULTIPLE;
    const kcLength = instance.params["kcLength"] ?? DEFAULT_SQUEEZE_KC_LENGTH;
    const kcMultiple =
      instance.params["kcMultiple"] ?? DEFAULT_SQUEEZE_KC_MULTIPLE;
    if (
      !finiteNumber(bbLength) ||
      !finiteNumber(bbMultiple) ||
      !finiteNumber(kcLength) ||
      !finiteNumber(kcMultiple)
    ) {
      return null;
    }
    return {
      kind: "squeeze_momentum",
      bbLength: Math.round(bbLength),
      bbMultiple,
      kcLength: Math.round(kcLength),
      kcMultiple,
      useTrueRange: (instance.params["useTrueRange"] ?? 1) !== 0,
    };
  }
  const period = instance.params["period"] ?? DEFAULT_STUDY_PERIOD;
  const atrMultiple =
    instance.params["atrMultiple"] ?? DEFAULT_STUDY_ATR_MULTIPLE;
  if (!finiteNumber(period) || !finiteNumber(atrMultiple)) {
    return null;
  }
  return {
    kind: def.studyKind,
    period: Math.round(period),
    atrMultiple,
  };
}

/** 按 key 去重并保持首次出现顺序；隐藏实例也保留，避免切换显隐时重新请求。 */
export function collectStudySpecs(
  instances: readonly IndicatorInstance[],
): StudyComputeSpec[] {
  const specs: StudyComputeSpec[] = [];
  const seen = new Set<string>();
  for (const instance of instances) {
    const spec = studySpecFor(instance);
    if (spec === null) {
      continue;
    }
    const key = studyKey(spec);
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    specs.push(spec);
  }
  return specs;
}

function toRequestSpec(spec: StudyComputeSpec): StudyRequestSpec {
  if (spec.kind === "squeeze_momentum") {
    return {
      kind: "squeeze_momentum",
      bb_length: Math.round(spec.bbLength),
      bb_multiple: spec.bbMultiple,
      kc_length: Math.round(spec.kcLength),
      kc_multiple: spec.kcMultiple,
      use_true_range: spec.useTrueRange,
    };
  }
  return {
    kind: spec.kind,
    period: spec.period,
    atr_multiple: spec.atrMultiple,
  };
}

export function buildStudiesRequest(
  query: ChartQuery,
  instances: readonly IndicatorInstance[],
): StudiesRequest | null {
  const specs = collectStudySpecs(instances);
  if (specs.length === 0) {
    return null;
  }
  return {
    market: query.market,
    symbol: query.symbol,
    interval: query.interval,
    limit: query.limit,
    start: query.start,
    end: query.end,
    studies: specs.map(toRequestSpec),
  };
}

export function indexStudyDatasets(
  datasets: readonly StudyDataset[],
): Map<string, StudyDataset> {
  return new Map(datasets.map((dataset) => [dataset.key, dataset]));
}

export function datasetFor(
  datasets: ReadonlyMap<string, StudyDataset>,
  instance: IndicatorInstance,
): StudyDataset | null {
  const spec = studySpecFor(instance);
  if (spec === null) {
    return null;
  }
  return datasets.get(studyKey(spec)) ?? null;
}

/** 响应窗口必须与 chart 的 bars 完全一致，否则指标会画错位。 */
export function studiesWindowMatches(
  window: StudyWindow,
  bars: readonly Bar[],
): boolean {
  const first = bars[0];
  const last = bars[bars.length - 1];
  return (
    first !== undefined &&
    last !== undefined &&
    window.first_time === first.time &&
    window.last_time === last.time &&
    window.bars === bars.length
  );
}

export function studiesIdentityMatches(
  response: StudiesResponse,
  data: ChartResponse,
): boolean {
  return (
    response.symbol === data.symbol &&
    response.interval === data.interval &&
    response.market === data.market
  );
}
