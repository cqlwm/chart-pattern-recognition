/** 指标实例纯逻辑：创建、命名、参数清洗、v1→v2 迁移。 */

import { getIndicator, INDICATORS, type IndicatorDef } from "./indicators.ts";
import {
  MAX_INDICATOR_INSTANCES,
  canAddIndicatorInstance,
  createIndicatorInstance,
  defaultIndicatorInstances,
  instanceDisplayName,
  migrateLegacyIndicatorStates,
  parseStoredIndicatorInstances,
  restoreIndicatorInstances,
  sanitizeIndicatorParams,
  serializeIndicatorInstances,
  type IndicatorInstance,
  type StoredIndicatorInstance,
} from "./indicatorInstances.ts";

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
  }
}

function assertDeepEqual(actual: unknown, expected: unknown, label: string): void {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(
      `${label}: 期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}`,
    );
  }
}

function assert(condition: boolean, label: string): void {
  if (!condition) {
    throw new Error(label);
  }
}

function indicatorDef(id: string): IndicatorDef {
  const def = getIndicator(id);
  if (def === null) {
    throw new Error(`测试指标不存在：${id}`);
  }
  return def;
}

function idFactory(ids: readonly string[]): () => string {
  let index = 0;
  return () => ids[index++] ?? `fallback-${index}`;
}

function requireInstance(
  instance: IndicatorInstance | null,
  label: string,
): IndicatorInstance {
  if (instance === null) {
    throw new Error(label);
  }
  return instance;
}

// 1. 默认实例：只包含 defaultVisible 的类型，参数取目录默认值
{
  const defaults = defaultIndicatorInstances();
  assertDeepEqual(
    defaults.map((item) => item.instanceId),
    ["alpha_trend", "zigzag", "smc"],
    "默认实例顺序",
  );
  assert(
    defaults.every((item) => item.visible),
    "默认实例必须可见",
  );
  const alpha = defaults[0];
  assertEqual(alpha?.params["period"], 8, "默认 AlphaTrend 周期");
  assertEqual(alpha?.params["atrMultiple"], 1, "默认 AlphaTrend ATR 倍数");
}

// 2. 多实例：同类型可重复添加，单例类型拒绝第二次
{
  const existing: IndicatorInstance[] = [];
  const channelDef = indicatorDef("trend_channel");
  const first = requireInstance(
    createIndicatorInstance(channelDef, existing, idFactory(["c1"])),
    "第一个趋势通道应可添加",
  );
  existing.push(first);
  const second = requireInstance(
    createIndicatorInstance(channelDef, existing, idFactory(["c2"])),
    "第二个趋势通道应可添加",
  );
  existing.push(second);

  assertEqual(first.instanceId, "c1", "第一个实例 ID");
  assertEqual(second.instanceId, "c2", "第二个实例 ID");
  assertEqual(first.visible, true, "新实例默认可见");
  assertEqual(first.params["lineCount"], 2, "趋势通道默认显示 2 条线");
  assertEqual(first.params["showBreaks"], 1, "趋势通道默认显示多空标记");
  assert(
    canAddIndicatorInstance(channelDef, existing),
    "趋势通道应允许继续添加",
  );

  const smc = requireInstance(
    createIndicatorInstance(indicatorDef("smc"), existing, idFactory(["s1"])),
    "第一个 SMC 应可添加",
  );
  existing.push(smc);
  assertEqual(
    createIndicatorInstance(indicatorDef("smc"), existing, idFactory(["s2"])),
    null,
    "SMC 是单例",
  );
  assert(
    !canAddIndicatorInstance(indicatorDef("smc"), existing),
    "SMC 已存在时不可再添加",
  );
}

// 3. 实例上限
{
  const existing: IndicatorInstance[] = [];
  const emaDef = indicatorDef("ema");
  for (let index = 0; index < MAX_INDICATOR_INSTANCES; index += 1) {
    existing.push(
      requireInstance(
        createIndicatorInstance(emaDef, existing, idFactory([`e${index}`])),
        `第 ${index + 1} 个 EMA 应可添加`,
      ),
    );
  }
  assertEqual(existing.length, MAX_INDICATOR_INSTANCES, "实例上限");
  assertEqual(
    createIndicatorInstance(emaDef, existing, idFactory(["overflow"])),
    null,
    "超过上限拒绝添加",
  );
}

// 4. 同类型编号：删除前面的实例后按当前顺序重新编号
{
  const channelDef = indicatorDef("trend_channel");
  const first = requireInstance(
    createIndicatorInstance(channelDef, [], idFactory(["a"])),
    "实例 A",
  );
  const second = requireInstance(
    createIndicatorInstance(channelDef, [first], idFactory(["b"])),
    "实例 B",
  );
  assertEqual(
    instanceDisplayName(channelDef, [first, second], first.instanceId),
    "趋势通道",
    "第一个实例名称",
  );
  assertEqual(
    instanceDisplayName(channelDef, [first, second], second.instanceId),
    "趋势通道 2",
    "第二个实例名称",
  );
  assertEqual(
    instanceDisplayName(channelDef, [second], second.instanceId),
    "趋势通道",
    "删除第一个后重新编号",
  );
}

// 5. 参数清洗：缺失回默认、越界夹取、int 取整、bool 归 0/1
{
  const channelDef = indicatorDef("trend_channel");
  const cleaned = sanitizeIndicatorParams(channelDef, {
    period: 3.6,
    atrMultiple: 0.01,
    lineCount: 99,
    showBreaks: 5,
    lineWidth: 9,
    bogus: 42,
  });
  assertEqual(cleaned["period"], 4, "int 四舍五入");
  assertEqual(cleaned["atrMultiple"], 0.1, "float 下限");
  assertEqual(cleaned["lineCount"], 10, "lineCount 上限");
  assertEqual(cleaned["showBreaks"], 1, "bool 归一");
  assertEqual(cleaned["lineWidth"], 4, "线宽上限");
  assertEqual("bogus" in cleaned, false, "未知参数必须丢弃");

  const defaults = sanitizeIndicatorParams(channelDef, {});
  assertEqual(defaults["period"], 8, "缺失 period 回默认");
  assertEqual(defaults["atrMultiple"], 1, "缺失 atrMultiple 回默认");

  const invalid = sanitizeIndicatorParams(channelDef, {
    period: Number.NaN,
    atrMultiple: Number.POSITIVE_INFINITY,
    showBreaks: 0,
  });
  assertEqual(invalid["period"], 8, "NaN 回默认");
  assertEqual(invalid["atrMultiple"], 1, "Infinity 回默认");
  assertEqual(invalid["showBreaks"], 0, "bool 0 保留");
}

// 6. v2 解析：非数组返回 null，空数组保留，非法项丢弃，params 只留有限数字
{
  assertEqual(parseStoredIndicatorInstances({}), null, "非数组 v2");
  assertDeepEqual(parseStoredIndicatorInstances([]), [], "空 v2");
  const parsed = parseStoredIndicatorInstances([
    {
      instanceId: "a",
      defId: "zigzag",
      params: { lineWidth: 3, bad: "x" },
      visible: true,
    },
    { instanceId: "", defId: "zigzag", params: {}, visible: true },
    { instanceId: "b", defId: "zigzag", params: {}, visible: "yes" },
  ]);
  assertEqual(parsed?.length, 1, "非法 v2 项丢弃");
  assertDeepEqual(parsed?.[0]?.params, { lineWidth: 3 }, "只保留有限数字参数");
}

// 7. v1 迁移：未知类型丢弃、单例去重、保留顺序与参数、空数组仍是空
{
  const legacy = [
    { id: "trend_channel", params: { lineWidth: 3 }, visible: false },
    { id: "smc", params: {}, visible: true },
    { id: "smc", params: {}, visible: true },
    { id: "gone", params: {}, visible: true },
  ];
  const migrated = migrateLegacyIndicatorStates(
    legacy,
    INDICATORS,
    idFactory(["m1", "m2"]),
  );
  assertEqual(migrated?.length, 2, "迁移后保留 2 个实例");
  assertDeepEqual(
    migrated?.map((item) => [item.instanceId, item.defId, item.visible]),
    [
      ["m1", "trend_channel", false],
      ["m2", "smc", true],
    ],
    "迁移顺序与显隐",
  );
  assertDeepEqual(migrated?.[0]?.params, { lineWidth: 3 }, "迁移保留参数");

  assertEqual(migrateLegacyIndicatorStates(null, INDICATORS), null, "无 v1");
  assertDeepEqual(
    migrateLegacyIndicatorStates([], INDICATORS),
    [],
    "空 v1",
  );
  assertDeepEqual(
    migrateLegacyIndicatorStates(
      [{ id: "gone", params: {}, visible: true }],
      INDICATORS,
      idFactory(["x"]),
    ),
    [],
    "全部无效时保持空，而不是复活默认指标",
  );
}

// 8. 恢复：null 用默认、[] 为空、重复 ID 重生成、单例去重、未知类型丢弃
{
  assertDeepEqual(
    restoreIndicatorInstances(null).map((item) => item.instanceId),
    defaultIndicatorInstances().map((item) => item.instanceId),
    "null 使用默认实例",
  );
  assertDeepEqual(restoreIndicatorInstances([]), [], "空配置保持为空");

  const stored: StoredIndicatorInstance[] = [
    {
      instanceId: "x",
      defId: "zigzag",
      params: { lineWidth: 9, period: 3.6, atrMultiple: 0.01 },
      visible: true,
    },
    {
      instanceId: "x",
      defId: "zigzag",
      params: {},
      visible: false,
    },
    {
      instanceId: "s1",
      defId: "smc",
      params: {},
      visible: true,
    },
    {
      instanceId: "s2",
      defId: "smc",
      params: {},
      visible: true,
    },
    {
      instanceId: "gone",
      defId: "gone",
      params: {},
      visible: true,
    },
  ];
  const restored = restoreIndicatorInstances(
    stored,
    INDICATORS,
    idFactory(["r1"]),
  );
  assertEqual(restored.length, 3, "重复 ID 修复 + 单例去重 + 未知类型丢弃");
  assertEqual(restored[0]?.instanceId, "x", "首个实例保留 ID");
  assertEqual(restored[1]?.instanceId, "r1", "重复 ID 重新生成");
  assertEqual(restored[2]?.instanceId, "s1", "单例保留第一个");
  assertEqual(restored[0]?.params["lineWidth"], 4, "恢复时参数夹取");
  assertEqual(restored[0]?.params["period"], 4, "恢复时 int 取整");
  assertEqual(restored[0]?.params["atrMultiple"], 0.1, "恢复时 float 夹取");

  const many: StoredIndicatorInstance[] = Array.from(
    { length: MAX_INDICATOR_INSTANCES + 5 },
    (_, index) => ({
      instanceId: `ema-${index}`,
      defId: "ema",
      params: {},
      visible: true,
    }),
  );
  assertEqual(
    restoreIndicatorInstances(many).length,
    MAX_INDICATOR_INSTANCES,
    "恢复时截断到上限",
  );
}

// 9. 序列化往返
{
  const instances = defaultIndicatorInstances();
  const stored = serializeIndicatorInstances(instances);
  assertDeepEqual(
    stored,
    [
      {
        instanceId: "alpha_trend",
        defId: "alpha_trend",
        params: sanitizeIndicatorParams(indicatorDef("alpha_trend"), {}),
        visible: true,
      },
      {
        instanceId: "zigzag",
        defId: "zigzag",
        params: sanitizeIndicatorParams(indicatorDef("zigzag"), {}),
        visible: true,
      },
      {
        instanceId: "smc",
        defId: "smc",
        params: {},
        visible: true,
      },
    ],
    "序列化字段",
  );
  const parsed = parseStoredIndicatorInstances(stored);
  const restored = restoreIndicatorInstances(parsed);
  assertDeepEqual(
    serializeIndicatorInstances(restored),
    stored,
    "序列化往返",
  );
}

// 10. 缠论：默认不显示、可多实例、显示开关是前端参数
{
  const def = indicatorDef("chanlun");
  assertEqual(def.defaultVisible, false, "缠论默认隐藏");
  assertEqual(def.allowMultiple, true, "缠论允许多实例");
  assertEqual(def.studyKind, "chanlun", "缠论走 study 数据源");
  const created = requireInstance(
    createIndicatorInstance(def, [], idFactory(["cl"])),
    "缠论实例应可创建",
  );
  assertEqual(created.params["showBi"], 1, "默认显示笔");
  assertEqual(created.params["showZhongshu"], 1, "默认显示中枢");
  assert(
    !defaultIndicatorInstances().some((item) => item.def.id === "chanlun"),
    "默认实例不包含缠论",
  );
}

// 11. 日内日线 OHLC：单例、默认隐藏、走 study 数据源
{
  const def = indicatorDef("daily_ohlc");
  assertEqual(def.source, "study", "日线 OHLC 走 study 数据源");
  assertEqual(def.studyKind, "daily_ohlc", "日线 OHLC 对应 study 类型");
  assertEqual(def.defaultVisible, false, "日线 OHLC 默认隐藏");
  assertEqual(def.allowMultiple, false, "日线 OHLC 是单例");
  const created = requireInstance(
    createIndicatorInstance(def, [], idFactory(["dl"])),
    "日线 OHLC 实例应可创建",
  );
  assertEqual(
    createIndicatorInstance(def, [created], idFactory(["dl2"])),
    null,
    "日线 OHLC 拒绝重复添加",
  );
}

console.log("indicatorInstances: 57 checks passed");
