/** 实验性分型线段：全局特征序列分型 + 顶底交替连接。
 *
 * 与后端 `analysis/chanlun/fractal_segments.py` 同一口径，用于前端对照 overlay：
 * 下降笔特征序列找顶分型、上升笔特征序列找底分型，按时间排序；
 * 连续同类分型取最低的底、最高的顶（同价取较晚）。
 * 不做前三笔重叠、奇数笔、三笔破坏校验与缺口确认，不参与正式线段/策略。
 */

import type { ChanlunBi } from "./types.ts";

export type FractalKind = "top" | "bottom";

export interface FractalPoint {
  time: number;
  price: number;
  kind: FractalKind;
}

export interface FractalSegment {
  startTime: number;
  startPrice: number;
  endTime: number;
  endPrice: number;
  direction: "up" | "down";
  startKind: FractalKind;
  endKind: FractalKind;
}

interface FeatureElement {
  high: number;
  low: number;
  firstBi: number;
  lastBi: number;
}

type Direction = "up" | "down";

export function buildFractalSegments(
  bis: readonly ChanlunBi[],
): FractalSegment[] {
  const confirmed = bis.filter((bi) => bi.confirmed);
  if (confirmed.length < 3) {
    return [];
  }
  const points = selectExtremePoints(collectFractalPoints(confirmed));
  const segments: FractalSegment[] = [];
  for (let index = 1; index < points.length; index += 1) {
    const start = points[index - 1];
    const end = points[index];
    if (start === undefined || end === undefined) {
      continue;
    }
    segments.push({
      startTime: start.time,
      startPrice: start.price,
      endTime: end.time,
      endPrice: end.price,
      direction: start.kind === "bottom" ? "up" : "down",
      startKind: start.kind,
      endKind: end.kind,
    });
  }
  return segments;
}

function collectFractalPoints(bis: readonly ChanlunBi[]): FractalPoint[] {
  const points = [...topPoints(bis), ...bottomPoints(bis)];
  points.sort((left, right) => left.time - right.time);
  const unique: FractalPoint[] = [];
  for (const point of points) {
    const last = unique[unique.length - 1];
    if (last !== undefined && last.time === point.time) {
      unique[unique.length - 1] = point;
      continue;
    }
    unique.push(point);
  }
  return unique;
}

function topPoints(bis: readonly ChanlunBi[]): FractalPoint[] {
  const merged = mergeElements(buildElements(bis, "down"), "up");
  const points: FractalPoint[] = [];
  for (let index = 1; index < merged.length - 1; index += 1) {
    const middle = merged[index];
    if (middle === undefined || !isTopFractal(merged, index)) {
      continue;
    }
    const endBi = fractalEndBi(bis, middle, "up");
    const bi = bis[endBi];
    if (bi === undefined) {
      continue;
    }
    points.push({ time: bi.end_time, price: bi.end_price, kind: "top" });
  }
  return points;
}

function bottomPoints(bis: readonly ChanlunBi[]): FractalPoint[] {
  const merged = mergeElements(buildElements(bis, "up"), "down");
  const points: FractalPoint[] = [];
  for (let index = 1; index < merged.length - 1; index += 1) {
    const middle = merged[index];
    if (middle === undefined || !isBottomFractal(merged, index)) {
      continue;
    }
    const endBi = fractalEndBi(bis, middle, "down");
    const bi = bis[endBi];
    if (bi === undefined) {
      continue;
    }
    points.push({ time: bi.end_time, price: bi.end_price, kind: "bottom" });
  }
  return points;
}

function buildElements(
  bis: readonly ChanlunBi[],
  direction: Direction,
): FeatureElement[] {
  const elements: FeatureElement[] = [];
  for (let index = 0; index < bis.length; index += 1) {
    const bi = bis[index];
    if (bi === undefined || bi.direction !== direction) {
      continue;
    }
    elements.push({
      high: Math.max(bi.start_price, bi.end_price),
      low: Math.min(bi.start_price, bi.end_price),
      firstBi: index,
      lastBi: index,
    });
  }
  return elements;
}

function mergeElements(
  elements: readonly FeatureElement[],
  initialDirection: Direction,
): FeatureElement[] {
  const first = elements[0];
  if (first === undefined) {
    return [];
  }
  const merged: FeatureElement[] = [first];
  let direction = initialDirection;
  for (let index = 1; index < elements.length; index += 1) {
    const element = elements[index];
    const last = merged[merged.length - 1];
    if (element === undefined || last === undefined) {
      continue;
    }
    const lastContains = last.high >= element.high && last.low <= element.low;
    const elementContains =
      element.high >= last.high && element.low <= last.low;
    if (lastContains || elementContains) {
      const high =
        direction === "up"
          ? Math.max(last.high, element.high)
          : Math.min(last.high, element.high);
      const low =
        direction === "up"
          ? Math.max(last.low, element.low)
          : Math.min(last.low, element.low);
      merged[merged.length - 1] = {
        high,
        low,
        firstBi: last.firstBi,
        lastBi: element.lastBi,
      };
      continue;
    }
    merged.push(element);
    direction = element.high > last.high ? "up" : "down";
  }
  return merged;
}

function isTopFractal(
  elements: readonly FeatureElement[],
  index: number,
): boolean {
  const left = elements[index - 1];
  const middle = elements[index];
  const right = elements[index + 1];
  if (left === undefined || middle === undefined || right === undefined) {
    return false;
  }
  return middle.high > left.high && middle.high > right.high;
}

function isBottomFractal(
  elements: readonly FeatureElement[],
  index: number,
): boolean {
  const left = elements[index - 1];
  const middle = elements[index];
  const right = elements[index + 1];
  if (left === undefined || middle === undefined || right === undefined) {
    return false;
  }
  return middle.low < left.low && middle.low < right.low;
}

function fractalEndBi(
  bis: readonly ChanlunBi[],
  middle: FeatureElement,
  direction: Direction,
): number {
  const featureDirection = direction === "up" ? "down" : "up";
  let target = -1;
  let best = direction === "up" ? -Infinity : Infinity;
  for (let index = middle.firstBi; index <= middle.lastBi; index += 1) {
    const bi = bis[index];
    if (bi === undefined || bi.direction !== featureDirection) {
      continue;
    }
    const value = bi.start_price;
    if (direction === "up" ? value > best : value < best) {
      best = value;
      target = index;
    }
  }
  return target - 1;
}

export function selectExtremePoints(
  points: readonly FractalPoint[],
): FractalPoint[] {
  const kept: FractalPoint[] = [];
  for (const point of points) {
    const last = kept[kept.length - 1];
    if (last === undefined || last.kind !== point.kind) {
      kept.push(point);
      continue;
    }
    const moreExtreme =
      point.kind === "bottom"
        ? point.price <= last.price
        : point.price >= last.price;
    if (moreExtreme) {
      kept[kept.length - 1] = point;
    }
  }
  return kept;
}
