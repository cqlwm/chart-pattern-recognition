/** 指标渲染描述：实例 + dataset → overlay/marker，不依赖 DOM。 */

import { getIndicator, type IndicatorDef } from "./indicators.ts";
import { buildIndicatorRenderPlan } from "./indicatorRender.ts";
import type { IndicatorInstance } from "./indicatorInstances.ts";
import { indexStudyDatasets } from "./indicatorStudies.ts";
import type {
  Bar,
  ChanlunBi,
  ChanlunStudyDataset,
  Pivot,
  StudyChannelLine,
  StudyDataset,
  TrendChannelBreak,
  TrendChannelLegChip,
} from "./types.ts";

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

function legChip(
  startTime: number,
  endTime: number,
  direction: "up" | "down",
  confirmed: boolean,
): TrendChannelLegChip {
  return {
    start_time: startTime,
    end_time: endTime,
    start_price: direction === "up" ? 110 : 130,
    end_price: direction === "up" ? 130 : 110,
    direction,
    confirmed,
    known_time: confirmed ? endTime + 100 : null,
    total_volume: 100,
    average_cost: 120,
    poc: 127.5,
    poc_share: 0.4,
    peaks: [{ price: 127.5, low: 125, high: 130, share: 0.4 }],
    bins: [
      { low: 120, high: 125, center: 122.5, weight: 0.6 },
      { low: 125, high: 130, center: 127.5, weight: 0.4 },
    ],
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
    leg_chip_version: "leg-chip-distribution-v1",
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
    leg_chips: [
      legChip(200, 300, "up", true),
      legChip(300, 500, "down", false),
    ],
  };
  const chanlun: ChanlunStudyDataset = {
    key: "chanlun:8:1.000000",
    kind: "chanlun",
    period: 8,
    atr_multiple: 1,
    version: "chanlun-v1",
    bis: [
      {
        start_time: 100,
        end_time: 200,
        start_price: 100,
        end_price: 110,
        direction: "up",
        confirmed: true,
        known_time: 200,
      },
      {
        start_time: 200,
        end_time: 300,
        start_price: 110,
        end_price: 105,
        direction: "down",
        confirmed: true,
        known_time: 300,
      },
      {
        start_time: 300,
        end_time: 400,
        start_price: 105,
        end_price: 115,
        direction: "up",
        confirmed: false,
        known_time: null,
      },
    ],
    segments: [
      {
        start_time: 100,
        end_time: 300,
        start_price: 100,
        end_price: 105,
        direction: "down",
        bi_count: 3,
        confirmed: true,
        known_time: 300,
      },
      {
        start_time: 300,
        end_time: 450,
        start_price: 105,
        end_price: 120,
        direction: "up",
        bi_count: 5,
        confirmed: true,
        known_time: 450,
      },
    ],
    zhongshus: [
      {
        start_time: 150,
        end_time: 350,
        zg: 112,
        zd: 104,
        gg: 118,
        dd: 98,
        segment_count: 3,
        relation: "none",
        confirmed: true,
        known_time: 300,
      },
    ],
    trends: [],
    divergences: [
      {
        time: 400,
        price: 115,
        kind: "trend",
        direction: "up",
        area_a: 10,
        area_c: 5,
        ratio: 0.5,
        known_time: 400,
      },
    ],
    signals: [
      {
        time: 400,
        price: 115,
        kind: "buy1",
        source: "divergence",
        confirmed: true,
        known_time: 400,
      },
    ],
  };
  return indexStudyDatasets([alpha, zigzag, channel, chanlun]);
}

const FRACTAL_PRICES = [
  1698.48, 1663.46, 1687.31, 1656.22, 1684.4, 1637.38, 1670.97, 1480.0,
  1625.28, 1564.19, 1665.0, 1534.68, 1597.87, 1300.0, 1419.6, 1378.24,
  1424.1, 1243.2, 1341.4, 1273.13, 1379.36, 1300.16, 1350.53, 1312.65,
  1454.21, 1407.91, 1464.74, 1435.11, 1462.5, 1416.83, 1518.35, 1437.7,
  1485.15, 1441.57, 1476.39,
];

function fractalDatasets(): Map<string, StudyDataset> {
  const bis: ChanlunBi[] = [];
  for (let index = 1; index < FRACTAL_PRICES.length; index += 1) {
    const start = FRACTAL_PRICES[index - 1];
    const end = FRACTAL_PRICES[index];
    if (start === undefined || end === undefined) {
      continue;
    }
    bis.push({
      start_time: (index - 1) * 10,
      end_time: index * 10,
      start_price: start,
      end_price: end,
      direction: end > start ? "up" : "down",
      confirmed: true,
      known_time: null,
    });
  }
  const dataset: ChanlunStudyDataset = {
    key: "chanlun:8:1.000000",
    kind: "chanlun",
    period: 8,
    atr_multiple: 1,
    version: "chanlun-v1",
    bis,
    segments: [],
    zhongshus: [],
    trends: [],
    divergences: [],
    signals: [],
  };
  return new Map([[dataset.key, dataset]]);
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

  assertEqual(plan.legChipLayers.length, 1, "逐笔筹码图层");
  assertEqual(plan.legChipLayers[0]?.id, "ind:c:legchips", "筹码图层 id");
  assertEqual(plan.legChipLayers[0]?.legs.length, 2, "两笔筹码");
  const chipReadout = plan.readouts.find(
    (line) => line.readoutLabel === "筹码",
  );
  assert(chipReadout !== undefined, "筹码读数存在");
  assertEqual(chipReadout?.owner, "c", "筹码读数归属实例");
  assertEqual(chipReadout?.points.length, 2, "筹码读数点数");
  assertEqual(chipReadout?.points[0]?.time, 400, "确认笔读数用 known_time");
  assertEqual(chipReadout?.points[1]?.time, 500, "未确认笔读数用 end_time");
  assert(
    chipReadout?.points[0]?.text?.includes("POC") === true,
    "筹码读数包含 POC",
  );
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

// 5b. showChips=0 不画量筹码图层，也不出筹码读数
{
  const plan = buildIndicatorRenderPlan(
    [instance("c", "trend_channel", { showChips: 0 })],
    datasets(),
    BARS,
  );
  assertEqual(plan.legChipLayers.length, 0, "隐藏筹码图层");
  assertEqual(
    plan.readouts.filter((line) => line.readoutLabel === "筹码").length,
    0,
    "隐藏筹码读数",
  );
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
  assertEqual(plan.legChipLayers.length, 0, "隐藏实例无筹码图层");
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

// 12. 缠论：笔/线段叠加线 + 中枢图层 + 背驰/买卖点 marker + 文本读数
{
  const plan = buildIndicatorRenderPlan(
    [instance("cl", "chanlun")],
    datasets(),
    BARS,
  );
  const ids = plan.overlays.map((overlay) => overlay.id);
  assertEqual(ids.length, 4, "缠论叠加层数量");
  assert(ids.includes("ind:cl:bi"), "确认笔连线");
  assert(ids.includes("ind:cl:bi-provisional"), "未确认笔独立连线");
  assert(ids.includes("ind:cl:segment:0"), "第一段线段连线");
  assert(ids.includes("ind:cl:segment:1"), "第二段线段连线");

  const provisional = plan.overlays.find(
    (overlay) => overlay.id === "ind:cl:bi-provisional",
  );
  assertEqual(provisional?.lineStyle, "dashed", "未确认笔虚线");
  assertEqual(provisional?.points.length, 2, "未确认笔两点");
  const confirmedBi = plan.overlays.find((overlay) => overlay.id === "ind:cl:bi");
  assertEqual(confirmedBi?.lineWidth, 1, "笔细线");
  const downSegment = plan.overlays.find(
    (overlay) => overlay.id === "ind:cl:segment:0",
  );
  const upSegment = plan.overlays.find(
    (overlay) => overlay.id === "ind:cl:segment:1",
  );
  assertEqual(downSegment?.lineWidth, 2, "线段线宽取参数");
  assertEqual(downSegment?.color, "#fb7185", "向下线段玫红");
  assertEqual(upSegment?.color, "#34d399", "向上线段绿色");
  assertEqual(downSegment?.readout, false, "缠论线不走数值读数");

  assertEqual(plan.markers.length, 2, "买卖点 + 背驰两组 marker");
  assertEqual(plan.markers[0]?.id, "ind:cl:signals", "买卖点 marker 组");
  assertEqual(plan.markers[0]?.markers[0]?.text, "B1", "1 买标签");
  assertEqual(plan.markers[1]?.id, "ind:cl:divergences", "背驰 marker 组");
  assertEqual(plan.markers[1]?.markers[0]?.text, "背", "背驰标签");

  assertEqual(plan.chanlunLayers.length, 1, "中枢图层数量");
  assertEqual(
    plan.chanlunLayers[0]?.id,
    "ind:cl:zhongshu",
    "中枢图层 id",
  );
  assertEqual(
    plan.chanlunLayers[0]?.zhongshus.length,
    1,
    "中枢数据带入图层",
  );

  assertDeepEqual(
    plan.readouts.map((line) => line.readoutLabel),
    ["笔", "线段", "中枢", "信号"],
    "缠论读数组",
  );
  assertEqual(
    plan.readouts[0]?.points[1]?.text,
    "↓ 4.55%",
    "笔方向与幅度读数",
  );
  assertEqual(
    plan.readouts[1]?.points[0]?.text,
    "↓ 3笔",
    "向下线段方向与笔数读数",
  );
  assertEqual(
    plan.readouts[1]?.points[1]?.text,
    "↑ 5笔",
    "向上线段方向与笔数读数",
  );
  assertEqual(
    plan.readouts[2]?.points[0]?.text,
    "[104, 112]",
    "中枢区间读数",
  );
  assertEqual(plan.readouts[3]?.points[0]?.text, "B1", "信号读数");
}

// 13. 缠论显示开关只影响图层，不影响 study 参数
{
  const plan = buildIndicatorRenderPlan(
    [
      instance("cl", "chanlun", {
        showBi: 0,
        showSegments: 0,
        showZhongshu: 0,
        showSignals: 0,
        showDivergence: 0,
      }),
    ],
    datasets(),
    BARS,
  );
  assertEqual(plan.overlays.length, 0, "关闭后无笔/线段");
  assertEqual(plan.markers.length, 0, "关闭后无 marker");
  assertEqual(plan.chanlunLayers.length, 0, "关闭后无中枢图层");
  assertEqual(plan.readouts.length, 0, "关闭后无文本读数");
}

// 14. 隐藏实例不产生缠论任何内容
{
  const plan = buildIndicatorRenderPlan(
    [instance("cl", "chanlun", {}, false)],
    datasets(),
    BARS,
  );
  assertEqual(plan.overlays.length, 0, "隐藏实例无叠加线");
  assertEqual(plan.markers.length, 0, "隐藏实例无 marker");
  assertEqual(plan.chanlunLayers.length, 0, "隐藏实例无中枢图层");
  assertEqual(plan.readouts.length, 0, "隐藏实例无读数");
}

// 15. 分型线段原型：使用 chanlun dataset 的笔，画橙色虚线 overlay
{
  const plan = buildIndicatorRenderPlan(
    [instance("fs", "fractal_segments")],
    fractalDatasets(),
    null,
  );
  assertEqual(plan.overlays.length, 3, "分型原型 overlay 数量");
  const first = plan.overlays[0];
  assertEqual(first?.id, "ind:fs:fractal:0", "分型原型 id");
  assertEqual(first?.lineStyle, "dashed", "分型原型虚线");
  assertEqual(first?.color, "#fb923c", "分型原型颜色");
  assertEqual(first?.points[0]?.value, 1480, "分型原型起点价");
  assertEqual(first?.points[1]?.value, 1665, "分型原型终点价");
  assertEqual(plan.markers.length, 0, "分型原型无 marker");
  assertEqual(plan.readouts.length, 0, "分型原型无文本读数");
}

// 16. 日内日线 OHLC：可见实例透传日线 bars，隐藏或缺 dataset 不绘制
{
  const daily: StudyDataset = {
    key: "daily_ohlc:8:1.000000",
    kind: "daily_ohlc",
    period: 8,
    atr_multiple: 1,
    version: "daily-ohlc-v1",
    bars: [
      { time: 1_699_920_000, open: 100, high: 112, low: 98, close: 108 },
      {
        time: 1_700_006_400,
        open: 110,
        high: 115,
        low: 104,
        close: 105,
      },
    ],
  };
  const map = new Map<string, StudyDataset>([[daily.key, daily]]);
  const plan = buildIndicatorRenderPlan(
    [instance("dl", "daily_ohlc")],
    map,
    BARS,
  );
  assertEqual(plan.dailyOhlc.visible, true, "日线 OHLC 可见");
  assertEqual(plan.dailyOhlc.bars.length, 2, "透传两日日线 bars");
  assertEqual(plan.dailyOhlc.bars[0]?.open, 100, "日线开盘价原样传递");
  assertEqual(plan.overlays.length, 0, "日线 OHLC 走独立图层不生成 overlay");
  const hidden = buildIndicatorRenderPlan(
    [instance("dl", "daily_ohlc", {}, false)],
    map,
    BARS,
  );
  assertEqual(hidden.dailyOhlc.visible, false, "隐藏实例不显示日线 OHLC");
  assertEqual(hidden.dailyOhlc.bars.length, 0, "隐藏实例清空日线 bars");
  const missing = buildIndicatorRenderPlan(
    [instance("dl", "daily_ohlc")],
    datasets(),
    BARS,
  );
  assertEqual(missing.dailyOhlc.visible, false, "缺少 dataset 时不显示");
}

// 17. 挤压动量：Pine 四态柱色、逐根状态圆点与图例读数
{
  const squeeze: StudyDataset = {
    key: "squeeze_momentum:20:1.500000:20:1.500000:1",
    kind: "squeeze_momentum",
    period: 8,
    atr_multiple: 1,
    version: "squeeze-momentum-v1",
    points: [
      { time: 100, momentum: 2, state: 0 },
      { time: 200, momentum: 3, state: 1 },
      { time: 300, momentum: 1, state: 1 },
      { time: 400, momentum: -1, state: -1 },
      { time: 500, momentum: -0.5, state: -1 },
      { time: 600, momentum: 0, state: 1 },
    ],
  };
  const map = new Map<string, StudyDataset>([[squeeze.key, squeeze]]);
  const plan = buildIndicatorRenderPlan(
    [instance("sq", "squeeze_momentum")],
    map,
    BARS,
  );
  assertEqual(plan.squeezeMomentum.visible, true, "挤压动量可见");
  assertEqual(plan.overlays.length, 0, "挤压动量走独立副图不生成 overlay");
  assertDeepEqual(
    plan.squeezeMomentum.bars.map((bar) => bar.value),
    [2, 3, 1, -1, -0.5, 0],
    "柱体逐根对应动量",
  );
  assertDeepEqual(
    plan.squeezeMomentum.bars.map((bar) => bar.color),
    [
      "#00e676",
      "#00e676",
      "#2e7d32",
      "#ef5350",
      "#7f1d1d",
      "#7f1d1d",
    ],
    "柱色按 Pine 四态：亮绿/深绿/红/暗红（含 val=0 的暗红）",
  );
  assertDeepEqual(
    plan.squeezeMomentum.stateMarkers.map((marker) => [
      marker.time,
      marker.color,
    ]),
    [
      [100, "#58a6ff"],
      [200, "#e6edf3"],
      [300, "#e6edf3"],
      [400, "#8b98a9"],
      [500, "#8b98a9"],
      [600, "#e6edf3"],
    ],
    "每个有效动量点都在零轴绘制状态配色圆点（对齐 Pine 逐根 plot 0）",
  );
  assertDeepEqual(
    plan.readouts.map((line) => line.readoutLabel),
    ["动量"],
    "挤压动量产生一条图例读数",
  );
  assertDeepEqual(
    plan.readouts[0]?.points.map((point) => point.text),
    [
      "2.00 · 无挤压",
      "3.00 · 挤压中",
      "1.00 · 挤压中",
      "-1.00 · 已释放",
      "-0.50 · 已释放",
      "0.00 · 挤压中",
    ],
    "读数带两位小数动量与状态文案",
  );

  const hidden = buildIndicatorRenderPlan(
    [instance("sq", "squeeze_momentum", {}, false)],
    map,
    BARS,
  );
  assertEqual(hidden.squeezeMomentum.visible, false, "隐藏实例不显示挤压动量");
  assertEqual(hidden.squeezeMomentum.bars.length, 0, "隐藏实例清空柱体");
  assertEqual(hidden.readouts.length, 0, "隐藏实例不产生读数");

  const missing = buildIndicatorRenderPlan(
    [instance("sq", "squeeze_momentum")],
    datasets(),
    BARS,
  );
  assertEqual(missing.squeezeMomentum.visible, false, "缺少 dataset 时不显示");

  const custom = buildIndicatorRenderPlan(
    [
      instance("sq", "squeeze_momentum", {
        bbLength: 10,
        bbMultiple: 1.8,
        kcLength: 12,
        kcMultiple: 2.2,
        useTrueRange: 0,
      }),
    ],
    map,
    BARS,
  );
  assertEqual(
    custom.squeezeMomentum.visible,
    false,
    "参数变化后旧 key 的 dataset 不匹配",
  );
}

console.log("indicatorRender: 116 checks passed");
