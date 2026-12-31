/** 图表叠加指标：只负责展示层的元数据与轻量计算，不参与策略/回测判定。 */

import type { StudyKind } from "./types.ts";

export type IndicatorId =
  | "alpha_trend"
  | "zigzag"
  | "trend_channel"
  | "structure_health"
  | "chanlun"
  | "fractal_segments"
  | "daily_ohlc"
  | "squeeze_momentum"
  | "smc"
  | "session"
  | "ema"
  | "volume";

export type IndicatorKind = "line" | "histogram" | "overlay";

export type IndicatorParamKind = "int" | "float" | "bool";

/** 指标数据的来源：study 走后端，local 前端计算，layer 是全局单例图层。 */
export type IndicatorSource = "study" | "local" | "layer";

export interface IndicatorParam {
  name: string;
  label: string;
  kind: IndicatorParamKind;
  default: number;
  min: number;
  max: number;
  step: number;
}

export interface IndicatorDef {
  id: IndicatorId;
  name: string;
  description: string;
  kind: IndicatorKind;
  color: string;
  defaultVisible: boolean;
  source: IndicatorSource;
  studyKind?: StudyKind;
  /** 是否允许同一类型添加多个实例；false 为单例（SMC / Volume）。 */
  allowMultiple: boolean;
  params: IndicatorParam[];
}

export interface IndicatorDatum {
  time: number;
  value: number;
  color?: string;
  /** 折点标签（HH/HL 等）；仅用于图例实时读数。 */
  label?: string;
}

export const INDICATORS: readonly IndicatorDef[] = [
  {
    id: "alpha_trend",
    name: "AlphaTrend",
    description: "ATR 棘轮趋势线；方向切换处即趋势段起点。",
    kind: "line",
    color: "#58a6ff",
    defaultVisible: true,
    source: "study",
    studyKind: "alpha_trend",
    allowMultiple: true,
    params: [
      {
        name: "period",
        label: "周期",
        kind: "int",
        default: 8,
        min: 2,
        max: 200,
        step: 1,
      },
      {
        name: "atrMultiple",
        label: "ATR 倍数",
        kind: "float",
        default: 1,
        min: 0.1,
        max: 10,
        step: 0.1,
      },
      {
        name: "lineWidth",
        label: "线宽",
        kind: "int",
        default: 2,
        min: 1,
        max: 4,
        step: 1,
      },
    ],
  },
  {
    id: "zigzag",
    name: "Zigzag",
    description: "由 AlphaTrend 趋势段提取的交替高低点，折点连线构成结构骨架。",
    kind: "line",
    color: "#f0b90b",
    defaultVisible: true,
    source: "study",
    studyKind: "zigzag",
    allowMultiple: true,
    params: [
      {
        name: "period",
        label: "周期",
        kind: "int",
        default: 8,
        min: 2,
        max: 200,
        step: 1,
      },
      {
        name: "atrMultiple",
        label: "ATR 倍数",
        kind: "float",
        default: 1,
        min: 0.1,
        max: 10,
        step: 0.1,
      },
      {
        name: "lineWidth",
        label: "线宽",
        kind: "int",
        default: 2,
        min: 1,
        max: 4,
        step: 1,
      },
    ],
  },
  {
    id: "trend_channel",
    name: "趋势通道",
    description:
      "AlphaTrend + Zigzag 合成的两点趋势通道；破线还需 AlphaTrend 同向确认：已同向则突破根标记，方向不符则等价格守住线上、AlphaTrend 转向确认后标记。可叠加逐笔筹码峰：沿 Zigzag 每一笔的价格带画横向成交量分布与 POC。",
    kind: "overlay",
    color: "#f97316",
    defaultVisible: false,
    source: "study",
    studyKind: "trend_channel",
    allowMultiple: true,
    params: [
      {
        name: "period",
        label: "周期",
        kind: "int",
        default: 8,
        min: 2,
        max: 200,
        step: 1,
      },
      {
        name: "atrMultiple",
        label: "ATR 倍数",
        kind: "float",
        default: 1,
        min: 0.1,
        max: 10,
        step: 0.1,
      },
      {
        name: "lineCount",
        label: "显示最近线数",
        kind: "int",
        default: 2,
        min: 1,
        max: 10,
        step: 1,
      },
      {
        name: "showBreaks",
        label: "多空标记",
        kind: "bool",
        default: 1,
        min: 0,
        max: 1,
        step: 1,
      },
      {
        name: "showChips",
        label: "逐笔筹码",
        kind: "bool",
        default: 1,
        min: 0,
        max: 1,
        step: 1,
      },
      {
        name: "lineWidth",
        label: "线宽",
        kind: "int",
        default: 2,
        min: 1,
        max: 4,
        step: 1,
      },
    ],
  },
  {
    id: "structure_health",
    name: "结构健康度",
    description:
      "当前笔被反向段侵蚀的程度：反弹/回调相对笔幅度的比例。背景色带六档（pending/invalid/healthy/watch/alert/failed），只做状态标注，不产生交易信号。",
    kind: "overlay",
    color: "#38bdf8",
    defaultVisible: false,
    source: "study",
    studyKind: "structure_health",
    allowMultiple: false,
    params: [
      {
        name: "period",
        label: "周期",
        kind: "int",
        default: 8,
        min: 2,
        max: 200,
        step: 1,
      },
      {
        name: "atrMultiple",
        label: "ATR 倍数",
        kind: "float",
        default: 1,
        min: 0.1,
        max: 10,
        step: 0.1,
      },
    ],
  },
  {
    id: "chanlun",
    name: "缠论结构",
    description:
      "AlphaTrend 折点作为笔，笔构成线段，线段重叠成中枢；线段按方向着色（向上绿、向下玫红），标注背驰与三类买卖点。只做结构标注，不产生交易信号。",
    kind: "overlay",
    color: "#e879f9",
    defaultVisible: false,
    source: "study",
    studyKind: "chanlun",
    allowMultiple: true,
    params: [
      {
        name: "period",
        label: "周期",
        kind: "int",
        default: 8,
        min: 2,
        max: 200,
        step: 1,
      },
      {
        name: "atrMultiple",
        label: "ATR 倍数",
        kind: "float",
        default: 1,
        min: 0.1,
        max: 10,
        step: 0.1,
      },
      {
        name: "lineWidth",
        label: "线段线宽",
        kind: "int",
        default: 2,
        min: 1,
        max: 4,
        step: 1,
      },
      {
        name: "showBi",
        label: "笔",
        kind: "bool",
        default: 1,
        min: 0,
        max: 1,
        step: 1,
      },
      {
        name: "showSegments",
        label: "线段",
        kind: "bool",
        default: 1,
        min: 0,
        max: 1,
        step: 1,
      },
      {
        name: "showZhongshu",
        label: "中枢",
        kind: "bool",
        default: 1,
        min: 0,
        max: 1,
        step: 1,
      },
      {
        name: "showSignals",
        label: "买卖点",
        kind: "bool",
        default: 1,
        min: 0,
        max: 1,
        step: 1,
      },
      {
        name: "showDivergence",
        label: "背驰",
        kind: "bool",
        default: 1,
        min: 0,
        max: 1,
        step: 1,
      },
    ],
  },
  {
    id: "fractal_segments",
    name: "分型线段原型",
    description:
      "实验性对照：下降笔特征序列找顶分型、上升笔找底分型，顶底交替连接；不做正式线段的破坏校验，不参与策略。",
    kind: "overlay",
    color: "#fb923c",
    defaultVisible: false,
    source: "study",
    studyKind: "chanlun",
    allowMultiple: false,
    params: [
      {
        name: "period",
        label: "周期",
        kind: "int",
        default: 8,
        min: 2,
        max: 200,
        step: 1,
      },
      {
        name: "atrMultiple",
        label: "ATR 倍数",
        kind: "float",
        default: 1,
        min: 0.1,
        max: 10,
        step: 0.1,
      },
      {
        name: "lineWidth",
        label: "线宽",
        kind: "int",
        default: 2,
        min: 1,
        max: 4,
        step: 1,
      },
    ],
  },
  {
    id: "daily_ohlc",
    name: "日内日线 OHLC",
    description:
      "日内周期以虚线叠加每日开盘/收盘/最高/最低价：开收盘按日线涨跌着红/绿/灰，最高最低统一灰色；1d 及以上周期自动隐藏。",
    kind: "overlay",
    color: "#26a69a",
    defaultVisible: false,
    source: "study",
    studyKind: "daily_ohlc",
    allowMultiple: false,
    params: [],
  },
  {
    id: "squeeze_momentum",
    name: "Squeeze Momentum",
    description:
      "LazyBear 挤压动量（SQZMOM）：布林带完全收进肯特纳通道判定挤压，柱体为最高最低均值与收盘均值的差对 KC 周期的线性回归；柱色四态（亮绿/深绿/红/暗红），零轴圆点逐根标记当根挤压状态。只做展示，不产生交易信号。",
    kind: "histogram",
    color: "#00e676",
    defaultVisible: false,
    source: "study",
    studyKind: "squeeze_momentum",
    allowMultiple: false,
    params: [
      {
        name: "bbLength",
        label: "BB 周期",
        kind: "int",
        default: 20,
        min: 2,
        max: 200,
        step: 1,
      },
      {
        name: "bbMultiple",
        label: "BB 倍数",
        kind: "float",
        default: 1.5,
        min: 0.5,
        max: 5,
        step: 0.1,
      },
      {
        name: "kcLength",
        label: "KC 周期",
        kind: "int",
        default: 20,
        min: 2,
        max: 200,
        step: 1,
      },
      {
        name: "kcMultiple",
        label: "KC 倍数",
        kind: "float",
        default: 1.5,
        min: 0.5,
        max: 5,
        step: 0.1,
      },
      {
        name: "useTrueRange",
        label: "KC 用真实波幅",
        kind: "bool",
        default: 1,
        min: 0,
        max: 1,
        step: 1,
      },
    ],
  },
  {
    id: "smc",
    name: "SMC 结构",
    description:
      "BOS/CHoCH 结构事件、溢价/折价区间与未扫流动性池；只做结构标注，不产生交易信号。",
    kind: "overlay",
    color: "#c297ff",
    defaultVisible: true,
    source: "layer",
    allowMultiple: false,
    params: [],
  },
  {
    id: "session",
    name: "交易时段",
    description:
      "ICT killzone 背景色带（纽约时间）：亚洲 20–00、伦敦 02–05、纽约 07–10、伦敦收盘 10–12；附最近亚洲区间高低点。",
    kind: "overlay",
    color: "#58a6ff",
    defaultVisible: false,
    source: "layer",
    allowMultiple: false,
    params: [
      {
        name: "showAsiaRange",
        label: "亚洲区间高低点",
        kind: "bool",
        default: 1,
        min: 0,
        max: 1,
        step: 1,
      },
    ],
  },
  {
    id: "ema",
    name: "EMA",
    description: "指数移动平均线，默认 200 周期，用于观察价格相对长期均线的位置。",
    kind: "line",
    color: "#a371f7",
    defaultVisible: false,
    source: "local",
    allowMultiple: true,
    params: [
      {
        name: "period",
        label: "周期",
        kind: "int",
        default: 200,
        min: 5,
        max: 500,
        step: 1,
      },
      {
        name: "lineWidth",
        label: "线宽",
        kind: "int",
        default: 2,
        min: 1,
        max: 4,
        step: 1,
      },
    ],
  },
  {
    id: "volume",
    name: "成交量",
    description: "K 线成交量柱；上涨根为绿色，下跌根为红色。",
    kind: "histogram",
    color: "#8b98a9",
    defaultVisible: false,
    source: "local",
    allowMultiple: false,
    params: [],
  },
];

export const STRATEGY_COLORS: readonly string[] = [
  "#38bdf8",
  "#f59e0b",
  "#34d399",
  "#f472b6",
  "#a78bfa",
  "#fb7185",
  "#22d3ee",
  "#facc15",
];

export function getIndicator(id: string): IndicatorDef | null {
  return INDICATORS.find((item) => item.id === id) ?? null;
}

export function defaultIndicatorParams(
  indicator: IndicatorDef,
): Record<string, number> {
  return Object.fromEntries(
    indicator.params.map((param) => [param.name, param.default]),
  );
}

export function indicatorParamSummary(
  indicator: IndicatorDef,
  params: Record<string, number>,
): string {
  if (indicator.params.length === 0) {
    return "默认参数";
  }
  return indicator.params
    .map((param) => `${param.label} ${formatParam(param, params[param.name] ?? param.default)}`)
    .join(" · ");
}

export function formatParam(param: IndicatorParam, value: number): string {
  if (param.kind === "bool") {
    return value !== 0 ? "显示" : "隐藏";
  }
  if (param.kind === "int") {
    return String(Math.round(value));
  }
  return Number.isInteger(value) ? String(value) : value.toFixed(2);
}

/** 计算 EMA；warmup 区直接跳过，返回与输入等长的 null 数组。 */
export function emaSeries(values: number[], period: number): Array<number | null> {
  if (period <= 0 || values.length === 0) {
    return [];
  }
  const result: Array<number | null> = new Array<number | null>(values.length).fill(null);
  const multiplier = 2 / (period + 1);
  let sum = 0;
  for (let index = 0; index < values.length; index += 1) {
    const value = values[index];
    if (value === undefined) {
      continue;
    }
    if (index < period) {
      sum += value;
      if (index === period - 1) {
        result[index] = sum / period;
      }
      continue;
    }
    const previous = result[index - 1];
    result[index] = (value - (previous ?? value)) * multiplier + (previous ?? value);
  }
  return result;
}
