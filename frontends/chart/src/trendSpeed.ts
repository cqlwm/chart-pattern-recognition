/** 趋势速度面板：把 TrendSpeed 转成可展示的数据行并渲染。 */

import { requireElement } from "./dom.ts";
import { formatRangeTime } from "./timeframes.ts";
import type { TrendShape, TrendSpeed } from "./types.ts";

const TREND_SHAPE_LABELS: Record<TrendShape, string> = {
  uptrend: "上升趋势",
  downtrend: "下降趋势",
  converging: "收敛",
  expanding: "扩散",
  mixed: "混合 / 震荡",
};

export interface TrendSpeedRow {
  label: string;
  value: string;
}

export interface TrendSpeedViewData {
  shapeLabel: string;
  shapeClass: string;
  rangeText: string;
  rows: TrendSpeedRow[];
}

export interface TrendSpeedElements {
  shape: HTMLElement;
  range: HTMLElement;
  facts: HTMLElement;
  empty: HTMLElement;
}

export function formatSignedPct(value: number, digits = 2): string {
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(digits)}%`;
}

function widthRow(speed: TrendSpeed): TrendSpeedRow {
  if (speed.width_speed_pct === null || speed.width_change_pct === null) {
    return { label: "宽度变化", value: "—" };
  }
  const direction =
    speed.width_change_pct < 0
      ? "收窄"
      : speed.width_change_pct > 0
        ? "扩张"
        : "持平";
  return {
    label: "宽度变化",
    value:
      `${direction} ${Math.abs(speed.width_change_pct).toFixed(2)}%（首末） · ` +
      `${formatSignedPct(speed.width_speed_pct, 3)}/根`,
  };
}

/** 纯数据转换：null 表示没有足够样本。 */
export function trendSpeedViewData(
  speed: TrendSpeed | null,
): TrendSpeedViewData | null {
  if (speed === null) {
    return null;
  }
  const r2 = (value: number | null): string =>
    value === null ? "—" : value.toFixed(2);
  return {
    shapeLabel: TREND_SHAPE_LABELS[speed.shape],
    shapeClass: `speed-shape ${speed.shape}`,
    rangeText:
      `${formatRangeTime(speed.start_time)} → ${formatRangeTime(speed.end_time)}` +
      ` · ${speed.span_bars} 根`,
    rows: [
      {
        label: "高点速度",
        value: `${formatSignedPct(speed.high_speed_pct, 3)}/根 · 累计 ${formatSignedPct(speed.high_change_pct)}`,
      },
      {
        label: "低点速度",
        value: `${formatSignedPct(speed.low_speed_pct, 3)}/根 · 累计 ${formatSignedPct(speed.low_change_pct)}`,
      },
      widthRow(speed),
      {
        label: "样本",
        value: `${speed.high_count} 高 · ${speed.low_count} 低`,
      },
      {
        label: "拟合 R²",
        value: `高 ${r2(speed.high_r2)} · 低 ${r2(speed.low_r2)}`,
      },
    ],
  };
}

export class TrendSpeedPanel {
  private readonly elements: TrendSpeedElements;

  constructor(elements: TrendSpeedElements) {
    this.elements = elements;
  }

  render(speed: TrendSpeed | null): void {
    const { shape, range, facts, empty } = this.elements;
    facts.replaceChildren();
    const data = trendSpeedViewData(speed);
    if (data === null) {
      shape.textContent = "样本不足";
      shape.className = "speed-shape";
      range.textContent = "";
      empty.hidden = false;
      empty.textContent = "至少需要 6 个已确认 zigzag 折点";
      return;
    }

    empty.hidden = true;
    shape.textContent = data.shapeLabel;
    shape.className = data.shapeClass;
    range.textContent = data.rangeText;
    for (const row of data.rows) {
      const term = document.createElement("dt");
      term.textContent = row.label;
      const detail = document.createElement("dd");
      detail.textContent = row.value;
      facts.append(term, detail);
    }
  }
}

export function createTrendSpeedPanel(): TrendSpeedPanel {
  return new TrendSpeedPanel({
    shape: requireElement<HTMLElement>("#speed-shape"),
    range: requireElement<HTMLElement>("#speed-range"),
    facts: requireElement<HTMLElement>("#speed-facts"),
    empty: requireElement<HTMLElement>("#speed-empty"),
  });
}
