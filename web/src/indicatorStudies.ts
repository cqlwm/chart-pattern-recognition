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

export interface StudyComputeSpec {
  kind: StudyKind;
  period: number;
  atrMultiple: number;
}

/** 无周期参数的 study 指标（如 daily_ohlc）使用的服务端默认规格。 */
const DEFAULT_STUDY_PERIOD = 8;
const DEFAULT_STUDY_ATR_MULTIPLE = 1;

export interface StudyRequestSpec {
  kind: StudyKind;
  period: number;
  atr_multiple: number;
}

export interface StudiesRequest {
  market: Market;
  symbol: string;
  interval: string;
  limit: number;
  start?: number;
  end?: number;
  studies: StudyRequestSpec[];
}

/** 与服务端 `StudySpec.key` 完全一致：kind:period:atr_multiple(6 位小数)。 */
export function studyKey(
  kind: StudyKind,
  period: number,
  atrMultiple: number,
): string {
  return `${kind}:${Math.round(period)}:${atrMultiple.toFixed(6)}`;
}

export function studySpecFor(
  instance: IndicatorInstance,
): StudyComputeSpec | null {
  const def = instance.def;
  if (def.source !== "study" || def.studyKind === undefined) {
    return null;
  }
  const period = instance.params["period"] ?? DEFAULT_STUDY_PERIOD;
  const atrMultiple =
    instance.params["atrMultiple"] ?? DEFAULT_STUDY_ATR_MULTIPLE;
  if (
    typeof period !== "number" ||
    !Number.isFinite(period) ||
    typeof atrMultiple !== "number" ||
    !Number.isFinite(atrMultiple)
  ) {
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
    const key = studyKey(spec.kind, spec.period, spec.atrMultiple);
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    specs.push(spec);
  }
  return specs;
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
    studies: specs.map((spec) => ({
      kind: spec.kind,
      period: spec.period,
      atr_multiple: spec.atrMultiple,
    })),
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
  return (
    datasets.get(studyKey(spec.kind, spec.period, spec.atrMultiple)) ?? null
  );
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
