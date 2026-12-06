/** 指标渲染描述：实例 + dataset → overlay/marker，不依赖 DOM。 */

import { getIndicator, type IndicatorDef } from "./indicators.ts";
import { buildIndicatorRenderPlan } from "./indicatorRender.ts";
import type { IndicatorInstance } from "./indicatorInstances.ts";
import { indexStudyDatasets } from "./indicatorStudies.ts";
import type {
  Bar,
  Pivot,
  StudyChannelLine,
  StudyDataset,
  TrendChannelBreak,
} from "./types.ts";

function assertEqual<T>(actual: T, expected: T, label: string): void {
  if (actual !== expected) {
    throw new Error(`${label}: 期望 ${String(expected)}，实际 ${String(actual)}`);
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

function instance(
  id: string,
  defId: string,
  params: Record<string, number> = {},
  visible = true,
): IndicatorInstance {
  const def = indicatorDef(defId);
  const defaults: Record<string, number> = {};
  for (const param of def.params) {
    defaults[param.name] = param.default;
  }
  return { instanceId: id, def, params: { ...defaults, ...params }, visible };
}

function bar(time: number, close = 100): Bar {
  return { time, open: close, high: close + 1, low: close - 1, close, volume: 1 };
}

const BARS = [100, 200, 300, 400, 500].map((time) => bar(time));

function pivot(time: number, value: number, kind: "high" | "low"): Pivot {
  return { time, value, kind, confirmed: true, label: kind === "high" ? "HH" : "HL" };
}

function channelLine(
  role: "upper" | "lower",
  firstTime: number,
  drawEndTime: number,
  validUntil: number | null,
): StudyChannelLine {
  return {
    role,
    first_time: firstTime,
    first_value: 100,
    second_time: firstTime + 100,
    second_value: 110,
    valid_from_time: firstTime + 100,
    valid_until_time: validUntil,
    draw_end_time: drawEndTime,
    draw_end_value: 120,
  };
}

function channelBreak(time: number): TrendChannelBreak {
  return {
    time,
    break_time: time,
    side: "long",
    role: "upper",
    trigger: "break",
    price: 120,
    line_price: 110,
    first_time: 100,
    second_time: 200,
  };
}

function datasets(): Map<string, StudyDataset> {
  const alpha: StudyDataset = {
    key: "alpha_trend:8:1.000000",
    kind: "alpha_trend",
    period: 8,
    atr_multiple: 1,
    version: "alpha-trend-v1",
    points: [
      { time: 100, value: 100 },
      { time: 200, value: 110 },
    ],
  };
  const zigzag: StudyDataset = {
    key: "zigzag:8:1.000000",
    kind: "zigzag",
    period: 8,
    atr_multiple: 1,
    version: "zigzag-v1",
    pivots: [pivot(200, 110, "low"), pivot(300, 130, "high")],
  };
  const channel: StudyDataset = {
    key: "trend_channel:8:1.000000",
    kind: "trend_channel",
    period: 8,
    atr_multiple: 1,
    version: "trend-channel-v4",
    alpha_trend: [
      { time: 100, value: 100 },
      { time: 200, value: 110 },
    ],
    pivots: [pivot(200, 110, "low"), pivot(300, 130, "high")],
    lines: [
      channelLine("lower", 100, 300, 300),
      channelLine("lower", 200, 500, null),
      channelLine("upper", 200, 500, null),
    ],
    breaks: [channelBreak(400)],
  };
  return indexStudyDatasets([alpha, zigzag, channel]);
}

// 1. AlphaTrend：一条带读数的线，无 marker
{
  const plan = buildIndicatorRenderPlan(
    [instance("a", "alpha_trend")],
    datasets(),
    BARS,
  );
  assertEqual(plan.overlays.length, 1, "AlphaTrend 叠加层数量");
  const overlay = plan.overlays[0];
  assertEqual(overlay?.id, "ind:a:alpha", "AlphaTrend id");
  assertEqual(overlay?.readout, true, "AlphaTrend 进入读数");
  assertEqual(overlay?.owner, "a", "AlphaTrend 读数归属实例");
  assertEqual(overlay?.points.length, 2, "AlphaTrend 点数");
  assertEqual(plan.markers.length, 0, "AlphaTrend 无 marker");
}

// 2. Zigzag：折线 + 折点 marker，折点让位形态
{
  const plan = buildIndicatorRenderPlan(
    [instance("z", "zigzag")],
    datasets(),
    BARS,
  );
  assertEqual(plan.overlays.length, 1, "Zigzag 叠加层数量");
  assertEqual(plan.overlays[0]?.id, "ind:z:zigzag", "Zigzag id");
  assertEqual(plan.markers.length, 1, "Zigzag marker 组");
  assertEqual(plan.markers[0]?.id, "ind:z:pivots", "Zigzag marker id");
  assertEqual(plan.markers[0]?.markers.length, 2, "Zigzag 折点数");
  assertEqual(plan.markers[0]?.yieldToPatterns, true, "折点让位形态");
  assertEqual(plan.overlays[0]?.points[0]?.label, "HL", "Zigzag 折点标签");
}

// 3. 趋势通道：骨架 + 最近 N 条线 + 折点/破线 marker
{
  const plan = buildIndicatorRenderPlan(
    [instance("c", "trend_channel")],
    datasets(),
    BARS,
  );
  const ids = plan.overlays.map((overlay) => overlay.id);
  assertEqual(ids.length, 5, "骨架 2 条 + 通道 3 条");
  assert(ids.includes("ind:c:alpha"), "通道自带 Alpha 骨架");
  assert(ids.includes("ind:c:zigzag"), "通道自带 Zigzag 骨架");
  assert(ids.includes("ind:c:ch:lower:0"), "历史下沿");
  assert(ids.includes("ind:c:ch:lower:1"), "当前下沿");
  assert(ids.includes("ind:c:ch:upper:0"), "当前上沿");

  const historical = plan.overlays.find((item) => item.id === "ind:c:ch:lower:0");
  const currentLower = plan.overlays.find((item) => item.id === "ind:c:ch:lower:1");
  assertEqual(historical?.readout, false, "历史线不读数");
  assertEqual(currentLower?.readout, true, "当前线读数");
  assertEqual(currentLower?.owner, "c", "通道线归属实例");
  assertEqual(currentLower?.readoutLabel, "下沿", "下沿线标签");
  assertEqual(
    plan.overlays.find((item) => item.id === "ind:c:ch:upper:0")?.readoutLabel,
    "上沿",
    "上沿线标签",
  );
  assertEqual(historical?.owner, undefined, "历史线不归属读数");
  assertEqual(historical?.lineStyle, "dashed", "通道线虚线");
  assertEqual(plan.markers.length, 2, "折点 + 破线两组 marker");
  assertEqual(plan.markers[0]?.yieldToPatterns, true, "折点让位");
  assertEqual(plan.markers[1]?.id, "ind:c:breaks", "破线 marker 组");
  assertEqual(plan.markers[1]?.yieldToPatterns, false, "破线不让位");
}

// 4. lineCount 只控制通道线条数
{
  const plan = buildIndicatorRenderPlan(
    [instance("c", "trend_channel", { lineCount: 1 })],
    datasets(),
    BARS,
  );
  assertEqual(plan.overlays.length, 4, "骨架 2 条 + 每边 1 条");
  assertEqual(
    plan.overlays.filter((item) => item.id.includes(":ch:")).length,
    2,
    "每边一条",
  );
}

// 5. showBreaks=0 只隐藏破线 marker，线和骨架保留
{
  const plan = buildIndicatorRenderPlan(
    [instance("c", "trend_channel", { showBreaks: 0 })],
    datasets(),
    BARS,
  );
  assertEqual(plan.overlays.length, 5, "通道线不受影响");
  assertEqual(plan.markers.length, 1, "只剩折点 marker");
  assertEqual(plan.markers[0]?.id, "ind:c:pivots", "折点 marker");
}

// 6. 隐藏实例不产生任何图层
{
  const plan = buildIndicatorRenderPlan(
    [instance("c", "trend_channel", {}, false)],
    datasets(),
    BARS,
  );
  assertEqual(plan.overlays.length, 0, "隐藏实例无线");
  assertEqual(plan.markers.length, 0, "隐藏实例无 marker");
}

// 7. 缺少 dataset 时不画，也不抛错
{
  const plan = buildIndicatorRenderPlan(
    [instance("a", "alpha_trend", { period: 5 })],
    datasets(),
    BARS,
  );
  assertEqual(plan.overlays.length, 0, "缺 dataset 不画");
}

// 8. EMA 本地计算；多实例 id 唯一
{
  const plan = buildIndicatorRenderPlan(
    [
      instance("e1", "ema", { period: 2 }),
      instance("e2", "ema", { period: 3 }),
    ],
    datasets(),
    BARS,
  );
  assertEqual(plan.overlays.length, 2, "两个 EMA 实例");
  assertEqual(plan.overlays[0]?.id, "ind:e1:ema", "EMA 实例 1 id");
  assertEqual(plan.overlays[1]?.id, "ind:e2:ema", "EMA 实例 2 id");
  assert(plan.overlays[0]?.points.length === 4, "EMA warmup 应跳过首根");
}

// 9. SMC / Volume 单例开关
{
  const smc = buildIndicatorRenderPlan(
    [instance("s", "smc")],
    datasets(),
    BARS,
  );
  assertEqual(smc.smcVisible, true, "SMC 可见");
  const volume = buildIndicatorRenderPlan(
    [instance("v", "volume")],
    datasets(),
    BARS,
  );
  assertEqual(volume.volume.visible, true, "Volume 可见");
  assertEqual(volume.volume.instanceId, "v", "Volume 读数归属实例");
  assertEqual(volume.volume.bars.length, BARS.length, "Volume 使用 bars");
  const hidden = buildIndicatorRenderPlan(
    [instance("s", "smc", {}, false)],
    datasets(),
    BARS,
  );
  assertEqual(hidden.smcVisible, false, "SMC 隐藏");
}

// 10. 交易时段单例开关与亚洲区间参数
{
  const plan = buildIndicatorRenderPlan(
    [instance("t", "session")],
    datasets(),
    BARS,
  );
  assertEqual(plan.session.visible, true, "交易时段可见");
  assertEqual(plan.session.showAsiaRange, true, "默认显示亚洲区间");
  const off = buildIndicatorRenderPlan(
    [instance("t", "session", { showAsiaRange: 0 })],
    datasets(),
    BARS,
  );
  assertEqual(off.session.showAsiaRange, false, "关闭亚洲区间");
  const hidden = buildIndicatorRenderPlan(
    [instance("t", "session", {}, false)],
    datasets(),
    BARS,
  );
  assertEqual(hidden.session.visible, false, "交易时段隐藏");
}

// 11. 结构健康度：逐根分级进入 plan，自身不产生任何线
{
  const shi: StudyDataset = {
    key: "structure_health:8:1.000000",
    kind: "structure_health",
    period: 8,
    atr_multiple: 1,
    version: "shi-v1",
    points: [
      { time: 100, grade: "healthy", side: -1, ratio: 0.21, amplitude_atr: 9.2 },
      { time: 200, grade: "alert", side: -1, ratio: 0.81, amplitude_atr: 9.2 },
      { time: 300, grade: "failed", side: -1, ratio: 1.4, amplitude_atr: 9.2 },
    ],
  };
  const map = new Map<string, StudyDataset>([[shi.key, shi]]);
  const plan = buildIndicatorRenderPlan(
    [instance("shi", "structure_health")],
    map,
    BARS,
  );
  assertEqual(plan.structureHealth.visible, true, "结构健康度可见");
  assertEqual(plan.structureHealth.points.length, 3, "逐根点全部带入");
  assertEqual(plan.overlays.length, 0, "结构健康度不产生线");
  const hidden = buildIndicatorRenderPlan(
    [instance("shi", "structure_health", {}, false)],
    map,
    BARS,
  );
  assertEqual(hidden.structureHealth.visible, false, "隐藏时不渲染");
  assertEqual(hidden.structureHealth.points.length, 0, "隐藏时点清空");
}

console.log("indicatorRender: 54 checks passed");
