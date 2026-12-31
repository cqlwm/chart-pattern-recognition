/**
 * 指标实例 → 图表叠加层/标记的纯描述。
 *
 * 不 import `chart.ts`，输出只包含数据与样式；`ChartView` 负责真正创建 series。
 */

import type { SeriesMarker, Time, UTCTimestamp } from "lightweight-charts";

import { emaSeries, type IndicatorDatum } from "./indicators.ts";
import {
  instanceDisplayName,
  type IndicatorInstance,
} from "./indicatorInstances.ts";
import { datasetFor } from "./indicatorStudies.ts";
import type { ReadoutLine, ReadoutPoint } from "./indicatorReadouts.ts";
import { buildFractalSegments } from "./fractalSegments.ts";
import { formatPrice, inferPricePrecision } from "./priceFormat.ts";
import {
  CHANNEL_COLORS,
  buildChannelMarkers,
  channelLinePoints,
  latestChannelLines,
} from "./trendChannel.ts";
import type {
  Bar,
  ChanlunDivergence,
  ChanlunSignal,
  ChanlunSignalKind,
  ChanlunStudyDataset,
  ChanlunZhongshu,
  DailyOhlcBar,
  Pivot,
  SqueezeMomentumPoint,
  SqueezeState,
  StructureHealthPoint,
  StudyDataset,
  TrendChannelLegChip,
  TrendChannelStudyDataset,
} from "./types.ts";

export type LineWidthValue = 1 | 2 | 3 | 4;

export interface OverlayLineSpec {
  id: string;
  points: IndicatorDatum[];
  name: string;
  color: string;
  lineWidth: LineWidthValue;
  lineStyle?: "solid" | "dashed";
  readout: boolean;
  visible: boolean;
  /** 指标实例 id；用于把读数聚合到对应图例行。 */
  owner?: string;
  /** 同一实例多条线时的短标签，如 下沿 / 上沿。 */
  readoutLabel?: string;
}

export interface MarkerContribution {
  id: string;
  markers: SeriesMarker<Time>[];
  yieldToPatterns: boolean;
}

/** 挤压动量柱：value 为线性回归动量，color 按 Pine 四态着色。 */
export interface SqueezeMomentumBarSpec {
  time: number;
  value: number;
  color: string;
}

/** 零轴状态圆点：每个有效动量点都绘制，颜色表示当根挤压状态。 */
export interface SqueezeMomentumStateMarker {
  time: number;
  color: string;
  /** 状态中文短名：挤压 / 释放 / 无挤压。 */
  label: string;
}

/** 单个挤压动量实例的子图描述；由 `ChartView` 在独立副图中渲染。 */
export interface SqueezeMomentumSpec {
  visible: boolean;
  bars: readonly SqueezeMomentumBarSpec[];
  stateMarkers: readonly SqueezeMomentumStateMarker[];
}

/** 单个缠论实例的中枢矩形图层描述；由 `ChartView` 创建/更新 primitive。 */
export interface ChanlunLayerSpec {
  id: string;
  zhongshus: readonly ChanlunZhongshu[];
  strokeColor: string;
  fillColor: string;
}

/** 单个趋势通道实例的逐笔筹码峰图层描述；由 `ChartView` 创建/更新 primitive。 */
export interface LegChipLayerSpec {
  id: string;
  legs: readonly TrendChannelLegChip[];
}

export interface IndicatorRenderPlan {
  overlays: OverlayLineSpec[];
  markers: MarkerContribution[];
  smcVisible: boolean;
  session: { visible: boolean; showAsiaRange: boolean };
  structureHealth: {
    visible: boolean;
    points: readonly StructureHealthPoint[];
  };
  volume: {
    visible: boolean;
    bars: readonly Bar[];
    instanceId: string | null;
  };
  dailyOhlc: {
    visible: boolean;
    bars: readonly DailyOhlcBar[];
  };
  squeezeMomentum: SqueezeMomentumSpec;
  chanlunLayers: ChanlunLayerSpec[];
  legChipLayers: LegChipLayerSpec[];
  /** 缠论/筹码文本读数；与叠加线读数合并进图例行。 */
  readouts: ReadoutLine[];
}

/** 趋势通道自带的骨架用独立配色，避免与独立 AlphaTrend/Zigzag 实例混在一起。 */
const CHANNEL_SKELETON_ALPHA = "#a78bfa";
const CHANNEL_SKELETON_ZIGZAG = "#f472b6";

/** 缠论各结构的固定配色；笔沿用指标定义色，线段按方向分色。 */
const CHANLUN_SEGMENT_UP_COLOR = "#34d399";
const CHANLUN_SEGMENT_DOWN_COLOR = "#fb7185";
const CHANLUN_ZHONGSHU_STROKE = "rgba(232, 121, 249, 0.55)";
const CHANLUN_ZHONGSHU_FILL = "rgba(232, 121, 249, 0.08)";
const CHANLUN_DIVERGENCE_COLOR = "#d29922";
const CHANLUN_BUY_COLOR = "#3fb950";
const CHANLUN_SELL_COLOR = "#ef5350";
const CHANLUN_UNCONFIRMED_COLOR = "#8b949e";

const CHANLUN_SIGNAL_LABELS: Readonly<Record<ChanlunSignalKind, string>> = {
  buy1: "B1",
  sell1: "S1",
  buy2: "B2",
  sell2: "S2",
  buy3: "B3",
  sell3: "S3",
};

export function clampLineWidth(value: number): LineWidthValue {
  const rounded = Number.isFinite(value) ? Math.round(value) : 2;
  return Math.min(4, Math.max(1, rounded)) as LineWidthValue;
}

function finiteParam(
  params: Record<string, number>,
  name: string,
  fallback: number,
): number {
  const value = params[name];
  return typeof value === "number" && Number.isFinite(value)
    ? value
    : fallback;
}

function alphaPoints(points: readonly { time: number; value: number }[]): IndicatorDatum[] {
  return points.map((point) => ({ time: point.time, value: point.value }));
}

function pivotLine(pivots: readonly Pivot[]): IndicatorDatum[] {
  return pivots.map((pivot) => ({
    time: pivot.time,
    value: pivot.value,
    label: pivot.label,
  }));
}

function pivotMarkers(pivots: readonly Pivot[]): SeriesMarker<Time>[] {
  return pivots.map((pivot) => {
    const color = pivot.confirmed
      ? pivot.kind === "high"
        ? "#ff7b72"
        : "#3fb950"
      : "#8b949e";
    const marker: SeriesMarker<Time> = {
      time: pivot.time as UTCTimestamp,
      position: pivot.kind === "high" ? "aboveBar" : "belowBar",
      shape: "circle",
      color,
    };
    if (!pivot.confirmed) {
      marker.text = "?";
    }
    return marker;
  });
}

interface ChanlunLeg {
  start_time: number;
  start_price: number;
  end_time: number;
  end_price: number;
}

/** 相邻折点首尾相接：首段起点 + 每段终点构成一条 polyline。 */
function legPoints(legs: readonly ChanlunLeg[]): IndicatorDatum[] {
  const first = legs[0];
  if (first === undefined) {
    return [];
  }
  const points: IndicatorDatum[] = [
    { time: first.start_time, value: first.start_price },
  ];
  for (const leg of legs) {
    points.push({ time: leg.end_time, value: leg.end_price });
  }
  return points;
}

function legAmplitudePct(leg: ChanlunLeg): number {
  if (leg.start_price === 0) {
    return 0;
  }
  return (
    (Math.abs(leg.end_price - leg.start_price) / Math.abs(leg.start_price)) *
    100
  );
}

function directionArrow(direction: "up" | "down"): string {
  return direction === "up" ? "↑" : "↓";
}

function chanlunOverlays(
  instance: IndicatorInstance,
  dataset: ChanlunStudyDataset,
  name: string,
  lineWidth: LineWidthValue,
): OverlayLineSpec[] {
  const overlays: OverlayLineSpec[] = [];
  if (finiteParam(instance.params, "showBi", 1) !== 0) {
    const confirmed = legPoints(dataset.bis.filter((bi) => bi.confirmed));
    if (confirmed.length > 1) {
      overlays.push({
        id: `ind:${instance.instanceId}:bi`,
        points: confirmed,
        name: `${name} · 笔`,
        color: instance.def.color,
        lineWidth: 1,
        readout: false,
        visible: true,
      });
    }
    const provisional = legPoints(dataset.bis.filter((bi) => !bi.confirmed));
    if (provisional.length > 1) {
      overlays.push({
        id: `ind:${instance.instanceId}:bi-provisional`,
        points: provisional,
        name: `${name} · 笔（未确认）`,
        color: instance.def.color,
        lineWidth: 1,
        lineStyle: "dashed",
        readout: false,
        visible: true,
      });
    }
  }
  if (finiteParam(instance.params, "showSegments", 1) !== 0) {
    dataset.segments.forEach((segment, index) => {
      overlays.push({
        id: `ind:${instance.instanceId}:segment:${index}`,
        points: [
          { time: segment.start_time, value: segment.start_price },
          { time: segment.end_time, value: segment.end_price },
        ],
        name: `${name} · 线段${segment.direction === "up" ? "↑" : "↓"}`,
        color:
          segment.direction === "up"
            ? CHANLUN_SEGMENT_UP_COLOR
            : CHANLUN_SEGMENT_DOWN_COLOR,
        lineWidth,
        readout: false,
        visible: true,
      });
    });
  }
  return overlays;
}

function chanlunSignalMarker(signal: ChanlunSignal): SeriesMarker<Time> {
  const buy = signal.kind.startsWith("buy");
  const label = CHANLUN_SIGNAL_LABELS[signal.kind];
  const marker: SeriesMarker<Time> = {
    time: signal.time as UTCTimestamp,
    position: buy ? "belowBar" : "aboveBar",
    shape: buy ? "arrowUp" : "arrowDown",
    color: signal.confirmed
      ? buy
        ? CHANLUN_BUY_COLOR
        : CHANLUN_SELL_COLOR
      : CHANLUN_UNCONFIRMED_COLOR,
    text: signal.confirmed ? label : `${label}?`,
  };
  return marker;
}

function chanlunDivergenceMarker(
  divergence: ChanlunDivergence,
): SeriesMarker<Time> {
  const marker: SeriesMarker<Time> = {
    time: divergence.time as UTCTimestamp,
    position: divergence.direction === "down" ? "belowBar" : "aboveBar",
    shape: "circle",
    color: CHANLUN_DIVERGENCE_COLOR,
    text: "背",
  };
  return marker;
}

function chanlunMarkers(
  instance: IndicatorInstance,
  dataset: ChanlunStudyDataset,
): MarkerContribution[] {
  const contributions: MarkerContribution[] = [];
  if (
    finiteParam(instance.params, "showSignals", 1) !== 0 &&
    dataset.signals.length > 0
  ) {
    contributions.push({
      id: `ind:${instance.instanceId}:signals`,
      markers: dataset.signals.map(chanlunSignalMarker),
      yieldToPatterns: false,
    });
  }
  if (
    finiteParam(instance.params, "showDivergence", 1) !== 0 &&
    dataset.divergences.length > 0
  ) {
    contributions.push({
      id: `ind:${instance.instanceId}:divergences`,
      markers: dataset.divergences.map(chanlunDivergenceMarker),
      yieldToPatterns: false,
    });
  }
  return contributions;
}

function chanlunZhongshuLayer(
  instance: IndicatorInstance,
  dataset: ChanlunStudyDataset,
): ChanlunLayerSpec | null {
  if (
    finiteParam(instance.params, "showZhongshu", 1) === 0 ||
    dataset.zhongshus.length === 0
  ) {
    return null;
  }
  return {
    id: `ind:${instance.instanceId}:zhongshu`,
    zhongshus: dataset.zhongshus,
    strokeColor: CHANLUN_ZHONGSHU_STROKE,
    fillColor: CHANLUN_ZHONGSHU_FILL,
  };
}

function chanlunReadouts(
  instance: IndicatorInstance,
  dataset: ChanlunStudyDataset,
  priceDigits: number,
): ReadoutLine[] {
  const lines: ReadoutLine[] = [];
  const owner = instance.instanceId;
  if (
    finiteParam(instance.params, "showBi", 1) !== 0 &&
    dataset.bis.length > 0
  ) {
    lines.push({
      owner,
      readout: true,
      readoutLabel: "笔",
      points: dataset.bis.map((bi) => ({
        time: bi.end_time,
        value: bi.end_price,
        text: `${directionArrow(bi.direction)} ${legAmplitudePct(bi).toFixed(2)}%`,
      })),
    });
  }
  if (
    finiteParam(instance.params, "showSegments", 1) !== 0 &&
    dataset.segments.length > 0
  ) {
    lines.push({
      owner,
      readout: true,
      readoutLabel: "线段",
      points: dataset.segments.map((segment) => ({
        time: segment.end_time,
        value: segment.end_price,
        text: `${directionArrow(segment.direction)} ${segment.bi_count}笔`,
      })),
    });
  }
  if (
    finiteParam(instance.params, "showZhongshu", 1) !== 0 &&
    dataset.zhongshus.length > 0
  ) {
    lines.push({
      owner,
      readout: true,
      readoutLabel: "中枢",
      points: dataset.zhongshus.map((zhongshu) => ({
        time: zhongshu.known_time ?? zhongshu.start_time,
        value: zhongshu.zd,
        text: `[${formatPrice(zhongshu.zd, priceDigits)}, ${formatPrice(zhongshu.zg, priceDigits)}]`,
      })),
    });
  }
  if (
    finiteParam(instance.params, "showSignals", 1) !== 0 &&
    dataset.signals.length > 0
  ) {
    lines.push({
      owner,
      readout: true,
      readoutLabel: "信号",
      points: dataset.signals.map((signal) => ({
        time: signal.time,
        value: signal.price,
        text: `${CHANLUN_SIGNAL_LABELS[signal.kind]}${signal.confirmed ? "" : "?"}`,
      })),
    });
  }
  return lines;
}

function channelLegChipLayer(
  instance: IndicatorInstance,
  dataset: TrendChannelStudyDataset,
): LegChipLayerSpec | null {
  if (
    finiteParam(instance.params, "showChips", 1) === 0 ||
    dataset.leg_chips.length === 0
  ) {
    return null;
  }
  return {
    id: `ind:${instance.instanceId}:legchips`,
    legs: dataset.leg_chips,
  };
}

function channelChipReadouts(
  instance: IndicatorInstance,
  dataset: TrendChannelStudyDataset,
  priceDigits: number,
): ReadoutLine[] {
  if (
    finiteParam(instance.params, "showChips", 1) === 0 ||
    dataset.leg_chips.length === 0
  ) {
    return [];
  }
  const points = dataset.leg_chips
    .map((leg) => ({
      time: leg.known_time ?? leg.end_time,
      value: leg.poc,
      text: `POC ${formatPrice(leg.poc, priceDigits)} · ${(leg.poc_share * 100).toFixed(1)}%`,
    }))
    .sort((left, right) => left.time - right.time);
  return [
    {
      owner: instance.instanceId,
      readout: true,
      readoutLabel: "筹码",
      points,
    },
  ];
}

function channelOverlays(
  instance: IndicatorInstance,
  dataset: TrendChannelStudyDataset,
  bars: readonly Bar[] | null,
  name: string,
  lineWidth: LineWidthValue,
): OverlayLineSpec[] {
  const overlays: OverlayLineSpec[] = [
    {
      id: `ind:${instance.instanceId}:alpha`,
      points: alphaPoints(dataset.alpha_trend),
      name: `${name} · Alpha`,
      color: CHANNEL_SKELETON_ALPHA,
      lineWidth: 1,
      readout: false,
      visible: true,
    },
    {
      id: `ind:${instance.instanceId}:zigzag`,
      points: pivotLine(dataset.pivots),
      name: `${name} · Zigzag`,
      color: CHANNEL_SKELETON_ZIGZAG,
      lineWidth: 1,
      readout: false,
      visible: true,
    },
  ];
  if (bars === null) {
    return overlays;
  }

  const lineCount = Math.max(
    1,
    Math.round(finiteParam(instance.params, "lineCount", 2)),
  );
  for (const role of ["lower", "upper"] as const) {
    const selected = latestChannelLines(dataset.lines, role, lineCount);
    selected.forEach((line, index) => {
      const current = line.valid_until_time === null;
      overlays.push({
        id: `ind:${instance.instanceId}:ch:${role}:${index}`,
        points: channelLinePoints(line, bars),
        name: `${name} · ${role === "upper" ? "上沿" : "下沿"}`,
        color: CHANNEL_COLORS[role],
        lineWidth,
        lineStyle: "dashed",
        readout: current,
        visible: true,
        owner: current ? instance.instanceId : undefined,
        readoutLabel: current
          ? role === "upper"
            ? "上沿"
            : "下沿"
          : undefined,
      });
    });
  }
  return overlays;
}

/** Pine 柱色四态：亮绿 / 深绿 / 红 / 暗红，首根用 nz(val[1]) = 0 对齐。 */
const SQUEEZE_RISE_COLOR = "#00e676";
const SQUEEZE_FALL_COLOR = "#2e7d32";
const SQUEEZE_DROP_COLOR = "#ef5350";
const SQUEEZE_RECOVER_COLOR = "#7f1d1d";

/** 零轴状态圆点：挤压中（Pine 黑 → 深色主题用亮白）、无挤压（蓝）、已释放（灰）。 */
const SQUEEZE_STATE_COLORS = {
  [-1]: "#8b98a9",
  0: "#58a6ff",
  1: "#e6edf3",
} as const;

const SQUEEZE_STATE_LABELS: Readonly<Record<SqueezeState, string>> = {
  [-1]: "释放",
  0: "无挤压",
  1: "挤压",
};

const SQUEEZE_STATE_TEXTS: Readonly<Record<SqueezeState, string>> = {
  [-1]: "已释放",
  0: "无挤压",
  1: "挤压中",
};

function squeezeBarColor(value: number, previous: number): string {
  if (value > 0) {
    return value > previous ? SQUEEZE_RISE_COLOR : SQUEEZE_FALL_COLOR;
  }
  return value < previous ? SQUEEZE_DROP_COLOR : SQUEEZE_RECOVER_COLOR;
}

function squeezeRenderSpec(
  instanceId: string,
  points: readonly SqueezeMomentumPoint[],
): { spec: SqueezeMomentumSpec; readout: ReadoutLine } {
  const bars: SqueezeMomentumBarSpec[] = [];
  const stateMarkers: SqueezeMomentumStateMarker[] = [];
  const readoutPoints: ReadoutPoint[] = [];
  let previous = 0;
  for (const point of points) {
    bars.push({
      time: point.time,
      value: point.momentum,
      color: squeezeBarColor(point.momentum, previous),
    });
    previous = point.momentum;
    readoutPoints.push({
      time: point.time,
      value: point.momentum,
      text: `${point.momentum.toFixed(2)} · ${SQUEEZE_STATE_TEXTS[point.state]}`,
    });
    stateMarkers.push({
      time: point.time,
      color: SQUEEZE_STATE_COLORS[point.state],
      label: SQUEEZE_STATE_LABELS[point.state],
    });
  }
  return {
    spec: {
      visible: true,
      bars,
      stateMarkers,
    },
    readout: {
      owner: instanceId,
      readout: true,
      readoutLabel: "动量",
      points: readoutPoints,
    },
  };
}

function emaPoints(
  instance: IndicatorInstance,
  bars: readonly Bar[],
): IndicatorDatum[] {
  const period = Math.max(
    1,
    Math.round(finiteParam(instance.params, "period", 200)),
  );
  const values = emaSeries(
    bars.map((bar) => bar.close),
    period,
  );
  return values.flatMap((value, index) => {
    const bar = bars[index];
    return value === null || bar === undefined
      ? []
      : [{ time: bar.time, value }];
  });
}

/** 生成所有可见实例的线/标记描述；隐藏实例不产生任何内容。 */
export function buildIndicatorRenderPlan(
  instances: readonly IndicatorInstance[],
  datasets: ReadonlyMap<string, StudyDataset>,
  bars: readonly Bar[] | null,
): IndicatorRenderPlan {
  const overlays: OverlayLineSpec[] = [];
  const markers: MarkerContribution[] = [];
  const chanlunLayers: ChanlunLayerSpec[] = [];
  const legChipLayers: LegChipLayerSpec[] = [];
  const readouts: ReadoutLine[] = [];
  let smcVisible = false;
  let structureHealth: {
    visible: boolean;
    points: readonly StructureHealthPoint[];
  } = { visible: false, points: [] };
  let session = { visible: false, showAsiaRange: true };
  let volume: {
    visible: boolean;
    bars: readonly Bar[];
    instanceId: string | null;
  } = {
    visible: false,
    bars: bars ?? [],
    instanceId: null,
  };
  let dailyOhlc: {
    visible: boolean;
    bars: readonly DailyOhlcBar[];
  } = { visible: false, bars: [] };
  let squeezeMomentum: SqueezeMomentumSpec = {
    visible: false,
    bars: [],
    stateMarkers: [],
  };

  for (const instance of instances) {
    const def = instance.def;
    if (def.id === "smc") {
      if (instance.visible) {
        smcVisible = true;
      }
      continue;
    }
    if (def.id === "session") {
      if (instance.visible) {
        session = {
          visible: true,
          showAsiaRange:
            finiteParam(instance.params, "showAsiaRange", 1) !== 0,
        };
      }
      continue;
    }
    if (def.id === "volume") {
      volume = {
        visible: instance.visible && bars !== null,
        bars: bars ?? [],
        instanceId: instance.instanceId,
      };
      continue;
    }
    if (def.id === "structure_health") {
      if (instance.visible) {
        const dataset = datasetFor(datasets, instance);
        structureHealth =
          dataset?.kind === "structure_health"
            ? { visible: true, points: dataset.points }
            : { visible: false, points: [] };
      }
      continue;
    }
    if (def.id === "daily_ohlc") {
      if (instance.visible) {
        const dataset = datasetFor(datasets, instance);
        dailyOhlc =
          dataset?.kind === "daily_ohlc"
            ? { visible: true, bars: dataset.bars }
            : { visible: false, bars: [] };
      }
      continue;
    }
    if (def.id === "squeeze_momentum") {
      if (instance.visible) {
        const dataset = datasetFor(datasets, instance);
        if (dataset?.kind === "squeeze_momentum") {
          const rendered = squeezeRenderSpec(
            instance.instanceId,
            dataset.points,
          );
          squeezeMomentum = rendered.spec;
          readouts.push(rendered.readout);
        }
      }
      continue;
    }
    if (!instance.visible) {
      continue;
    }

    const name = instanceDisplayName(
      def,
      instances,
      instance.instanceId,
    );
    const lineWidth = clampLineWidth(
      finiteParam(instance.params, "lineWidth", 2),
    );
    const dataset = datasetFor(datasets, instance);

    if (def.id === "alpha_trend") {
      if (dataset?.kind !== "alpha_trend") {
        continue;
      }
      overlays.push({
        id: `ind:${instance.instanceId}:alpha`,
        points: alphaPoints(dataset.points),
        name,
        color: def.color,
        lineWidth,
        readout: true,
        visible: true,
        owner: instance.instanceId,
      });
      continue;
    }

    if (def.id === "zigzag") {
      if (dataset?.kind !== "zigzag") {
        continue;
      }
      overlays.push({
        id: `ind:${instance.instanceId}:zigzag`,
        points: pivotLine(dataset.pivots),
        name,
        color: def.color,
        lineWidth,
        readout: true,
        visible: true,
        owner: instance.instanceId,
      });
      markers.push({
        id: `ind:${instance.instanceId}:pivots`,
        markers: pivotMarkers(dataset.pivots),
        yieldToPatterns: true,
      });
      continue;
    }

    if (def.id === "chanlun") {
      if (dataset?.kind !== "chanlun") {
        continue;
      }
      const priceDigits =
        bars === null ? 2 : (inferPricePrecision(bars) ?? 2);
      overlays.push(
        ...chanlunOverlays(instance, dataset, name, lineWidth),
      );
      markers.push(...chanlunMarkers(instance, dataset));
      const layer = chanlunZhongshuLayer(instance, dataset);
      if (layer !== null) {
        chanlunLayers.push(layer);
      }
      readouts.push(...chanlunReadouts(instance, dataset, priceDigits));
      continue;
    }

    if (def.id === "fractal_segments") {
      if (dataset?.kind !== "chanlun") {
        continue;
      }
      buildFractalSegments(dataset.bis).forEach((segment, index) => {
        overlays.push({
          id: `ind:${instance.instanceId}:fractal:${index}`,
          points: [
            { time: segment.startTime, value: segment.startPrice },
            { time: segment.endTime, value: segment.endPrice },
          ],
          name: `${name} · 分型线段`,
          color: def.color,
          lineWidth,
          lineStyle: "dashed",
          readout: false,
          visible: true,
        });
      });
      continue;
    }

    if (def.id === "trend_channel") {
      if (dataset?.kind !== "trend_channel") {
        continue;
      }
      overlays.push(
        ...channelOverlays(
          instance,
          dataset,
          bars,
          name,
          lineWidth,
        ),
      );
      markers.push({
        id: `ind:${instance.instanceId}:pivots`,
        markers: pivotMarkers(dataset.pivots),
        yieldToPatterns: true,
      });
      if (bars !== null && finiteParam(instance.params, "showBreaks", 1) !== 0) {
        markers.push({
          id: `ind:${instance.instanceId}:breaks`,
          markers: buildChannelMarkers(
            dataset.breaks,
            new Set(bars.map((bar) => bar.time)),
          ),
          yieldToPatterns: false,
        });
      }
      if (bars !== null) {
        const chipLayer = channelLegChipLayer(instance, dataset);
        if (chipLayer !== null) {
          legChipLayers.push(chipLayer);
        }
        const priceDigits = inferPricePrecision(bars) ?? 2;
        readouts.push(
          ...channelChipReadouts(instance, dataset, priceDigits),
        );
      }
      continue;
    }

    if (def.id === "ema") {
      if (bars === null) {
        continue;
      }
      overlays.push({
        id: `ind:${instance.instanceId}:ema`,
        points: emaPoints(instance, bars),
        name,
        color: def.color,
        lineWidth,
        readout: true,
        visible: true,
        owner: instance.instanceId,
      });
    }
  }

  return {
    overlays,
    markers,
    smcVisible,
    session,
    volume,
    structureHealth,
    dailyOhlc,
    squeezeMomentum,
    chanlunLayers,
    legChipLayers,
    readouts,
  };
}
