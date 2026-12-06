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
import {
  CHANNEL_COLORS,
  buildChannelMarkers,
  channelLinePoints,
  latestChannelLines,
} from "./trendChannel.ts";
import type {
  Bar,
  Pivot,
  StructureHealthPoint,
  StudyDataset,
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
}

/** 趋势通道自带的骨架用独立配色，避免与独立 AlphaTrend/Zigzag 实例混在一起。 */
const CHANNEL_SKELETON_ALPHA = "#a78bfa";
const CHANNEL_SKELETON_ZIGZAG = "#f472b6";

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

  return { overlays, markers, smcVisible, session, volume, structureHealth };
}
