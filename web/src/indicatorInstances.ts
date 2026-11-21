/**
 * 指标实例的纯逻辑：创建、命名、参数清洗与 v1→v2 迁移。
 *
 * 这里不碰 DOM 与 ChartView；`main.ts` 只负责把实例接到数据与图例上。
 */

import {
  INDICATORS,
  defaultIndicatorParams,
  type IndicatorDef,
} from "./indicators.ts";

export interface IndicatorInstance {
  instanceId: string;
  def: IndicatorDef;
  params: Record<string, number>;
  visible: boolean;
}

export interface StoredIndicatorInstance {
  instanceId: string;
  defId: string;
  params: Record<string, number>;
  visible: boolean;
}

/** 图表上指标实例总数上限，避免一次 studies 请求过大。 */
export const MAX_INDICATOR_INSTANCES = 20;

function defaultInstanceId(): string {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return crypto.randomUUID();
  }
  return `ind-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function numberRecord(value: unknown): Record<string, number> | null {
  if (!isRecord(value)) {
    return null;
  }
  const result: Record<string, number> = {};
  for (const [key, item] of Object.entries(value)) {
    if (typeof item === "number" && Number.isFinite(item)) {
      result[key] = item;
    }
  }
  return result;
}

function nextUniqueId(
  base: string,
  taken: Iterable<string>,
): string {
  const used = new Set<string>(taken);
  if (!used.has(base)) {
    return base;
  }
  let suffix = 2;
  while (used.has(`${base}-${suffix}`)) {
    suffix += 1;
  }
  return `${base}-${suffix}`;
}

export function defaultIndicatorInstances(
  defs: readonly IndicatorDef[] = INDICATORS,
): IndicatorInstance[] {
  return defs
    .filter((def) => def.defaultVisible)
    .map((def) => ({
      instanceId: def.id,
      def,
      params: defaultIndicatorParams(def),
      visible: true,
    }));
}

export function canAddIndicatorInstance(
  def: IndicatorDef,
  existing: readonly IndicatorInstance[],
): boolean {
  if (existing.length >= MAX_INDICATOR_INSTANCES) {
    return false;
  }
  if (
    !def.allowMultiple &&
    existing.some((item) => item.def.id === def.id)
  ) {
    return false;
  }
  return true;
}

export function createIndicatorInstance(
  def: IndicatorDef,
  existing: readonly IndicatorInstance[],
  idFactory: () => string = defaultInstanceId,
): IndicatorInstance | null {
  if (!canAddIndicatorInstance(def, existing)) {
    return null;
  }
  const instanceId = nextUniqueId(
    idFactory(),
    existing.map((item) => item.instanceId),
  );
  return {
    instanceId,
    def,
    params: defaultIndicatorParams(def),
    visible: true,
  };
}

export function instanceDisplayName(
  def: IndicatorDef,
  instances: readonly IndicatorInstance[],
  instanceId: string,
): string {
  const sameType = instances.filter((item) => item.def.id === def.id);
  const index = sameType.findIndex((item) => item.instanceId === instanceId);
  return index <= 0 ? def.name : `${def.name} ${index + 1}`;
}

/** 用当前参数目录校正值：缺失/非法回默认，越界夹取，int 取整，bool 归 0/1。 */
export function sanitizeIndicatorParams(
  def: IndicatorDef,
  values: Record<string, number>,
): Record<string, number> {
  const merged: Record<string, number> = {};
  for (const param of def.params) {
    const raw = values[param.name];
    const base =
      typeof raw === "number" && Number.isFinite(raw) ? raw : param.default;
    if (param.kind === "bool") {
      merged[param.name] = base !== 0 ? 1 : 0;
      continue;
    }
    const clamped = Math.min(param.max, Math.max(param.min, base));
    merged[param.name] =
      param.kind === "int" ? Math.round(clamped) : clamped;
  }
  return merged;
}

export function parseStoredIndicatorInstances(
  value: unknown,
): StoredIndicatorInstance[] | null {
  if (!Array.isArray(value)) {
    return null;
  }
  const parsed: StoredIndicatorInstance[] = [];
  for (const item of value as unknown[]) {
    if (!isRecord(item)) {
      continue;
    }
    const instanceId = item["instanceId"];
    const defId = item["defId"];
    const visible = item["visible"];
    if (
      typeof instanceId !== "string" ||
      instanceId.length === 0 ||
      typeof defId !== "string" ||
      defId.length === 0 ||
      typeof visible !== "boolean"
    ) {
      continue;
    }
    parsed.push({
      instanceId,
      defId,
      params: numberRecord(item["params"]) ?? {},
      visible,
    });
  }
  return parsed;
}

/**
 * v1 `{id, params, visible}` → v2 实例。未知类型丢弃，单例只保留第一个；
 * 输入非数组返回 null，空数组保持空（用户曾明确清空全部指标）。
 */
export function migrateLegacyIndicatorStates(
  value: unknown,
  defs: readonly IndicatorDef[] = INDICATORS,
  idFactory: () => string = defaultInstanceId,
): StoredIndicatorInstance[] | null {
  if (!Array.isArray(value)) {
    return null;
  }
  const migrated: StoredIndicatorInstance[] = [];
  const seenSingletons = new Set<string>();
  for (const item of value as unknown[]) {
    if (!isRecord(item)) {
      continue;
    }
    const id = item["id"];
    const visible = item["visible"];
    if (typeof id !== "string" || typeof visible !== "boolean") {
      continue;
    }
    const def = defs.find((candidate) => candidate.id === id);
    if (def === undefined) {
      continue;
    }
    if (!def.allowMultiple && seenSingletons.has(def.id)) {
      continue;
    }
    seenSingletons.add(def.id);
    migrated.push({
      instanceId: nextUniqueId(
        idFactory(),
        migrated.map((entry) => entry.instanceId),
      ),
      defId: def.id,
      params: numberRecord(item["params"]) ?? {},
      visible,
    });
  }
  return migrated;
}

/** 按当前指标目录恢复；重复 ID 重生成，单例去重，未知类型丢弃，超限截断。 */
export function restoreIndicatorInstances(
  stored: readonly StoredIndicatorInstance[] | null,
  defs: readonly IndicatorDef[] = INDICATORS,
  idFactory: () => string = defaultInstanceId,
): IndicatorInstance[] {
  if (stored === null) {
    return defaultIndicatorInstances(defs);
  }
  const restored: IndicatorInstance[] = [];
  const seenIds = new Set<string>();
  const seenSingletons = new Set<string>();
  for (const item of stored) {
    if (restored.length >= MAX_INDICATOR_INSTANCES) {
      break;
    }
    const def = defs.find((candidate) => candidate.id === item.defId);
    if (def === undefined) {
      continue;
    }
    if (!def.allowMultiple && seenSingletons.has(def.id)) {
      continue;
    }
    const instanceId = seenIds.has(item.instanceId)
      ? nextUniqueId(idFactory(), seenIds)
      : nextUniqueId(item.instanceId, seenIds);
    seenIds.add(instanceId);
    seenSingletons.add(def.id);
    restored.push({
      instanceId,
      def,
      params: sanitizeIndicatorParams(def, item.params),
      visible: item.visible,
    });
  }
  return restored;
}

export function serializeIndicatorInstances(
  instances: readonly IndicatorInstance[],
): StoredIndicatorInstance[] {
  return instances.map((item) => ({
    instanceId: item.instanceId,
    defId: item.def.id,
    params: item.params,
    visible: item.visible,
  }));
}
