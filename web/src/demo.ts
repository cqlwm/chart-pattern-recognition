/**
 * 示例标注页入口：只读展示离线导出的 `alpha_zigzag.json`。
 *
 * 复用终端的 `ChartView`（K 线、价格轴、十字光标、形态层）与叠加层 API，
 * 不接入指标实例系统：AlphaTrend / Zigzag / 折点标记直接来自导出文件，
 * 因此这一帧与后端实时行情互不影响。
 */

import "./style.css";
import "./demo.css";

import { fetchDemoAlphaZigzag } from "./api.ts";
import { ChartView } from "./chart.ts";
import {
  demoExportText,
  demoPatternRows,
  demoPivotMarkers,
  demoStatsText,
  parseDemoWindow,
} from "./demoChart.ts";
import { requireElement } from "./dom.ts";
import type { OverlayLineSpec } from "./indicatorRender.ts";
import { marketLabel } from "./instrument.ts";
import type { ChartViewStateStore } from "./prefs.ts";
import { formatPrice, inferPricePrecision } from "./priceFormat.ts";
import { formatRangeTime, intervalSeconds } from "./timeframes.ts";
import type { DemoAlphaZigzagResponse, Pivot } from "./types.ts";

const chartHost = requireElement<HTMLDivElement>("#demo-chart");
const readout = requireElement<HTMLDivElement>("#demo-readout");
const jumpLatest = requireElement<HTMLButtonElement>("#demo-jump-latest");
const statusEl = requireElement<HTMLDivElement>("#demo-status");
const symbolEl = requireElement<HTMLElement>("#demo-symbol");
const intervalEl = requireElement<HTMLElement>("#demo-interval");
const marketEl = requireElement<HTMLElement>("#demo-market");
const statsEl = requireElement<HTMLElement>("#demo-stats");
const sourceEl = requireElement<HTMLElement>("#demo-source");
const noteEl = requireElement<HTMLElement>("#demo-note");
const patternList = requireElement<HTMLUListElement>("#demo-patterns");
const pivotList = requireElement<HTMLOListElement>("#demo-pivots");

/** 示例页不持久化视野：刷新后总是回到整窗视图。 */
const viewStore: ChartViewStateStore = {
  load: () => null,
  save: () => undefined,
};

function showStatus(message: string, tone: "ok" | "error" = "ok"): void {
  statusEl.hidden = message === "";
  statusEl.textContent = message;
  statusEl.dataset["tone"] = tone;
}

const view = new ChartView({
  container: chartHost,
  readout,
  jumpLatest,
  viewStore,
  notify: (message) => showStatus(message),
});

function renderHeader(data: DemoAlphaZigzagResponse): void {
  symbolEl.textContent = data.symbol;
  intervalEl.textContent = data.interval;
  marketEl.textContent = marketLabel(data.market);
  statsEl.textContent = demoStatsText(data.counts);
  sourceEl.textContent = demoExportText(data.meta);
  document.title = `CPR · ${data.symbol} ${data.interval} 折点与形态`;
}

function renderPatterns(data: DemoAlphaZigzagResponse): void {
  patternList.replaceChildren(
    ...demoPatternRows(data.patterns).map((row, index) => {
      const pattern = data.patterns[index];
      const item = document.createElement("li");
      item.className = "demo-pattern";
      item.dataset["direction"] = pattern?.direction ?? "neutral";

      const head = document.createElement("div");
      head.className = "demo-pattern-head";
      const title = document.createElement("span");
      title.textContent = row.title;
      const status = document.createElement("span");
      status.className = "demo-pattern-status";
      status.dataset["status"] = pattern?.status ?? "forming";
      status.textContent = row.statusText;
      head.append(title, status);

      const meta = document.createElement("div");
      meta.className = "demo-pattern-meta";
      meta.textContent = row.meta;

      item.append(head, meta);
      return item;
    }),
  );
}

function renderPivots(
  pivots: readonly Pivot[],
  precision: number,
): void {
  pivotList.replaceChildren(
    ...pivots.map((pivot) => {
      const item = document.createElement("li");
      item.className = "demo-pivot";
      item.dataset["kind"] = pivot.kind;
      item.dataset["confirmed"] = String(pivot.confirmed);

      const kind = document.createElement("span");
      kind.className = "demo-pivot-kind";
      kind.textContent = pivot.kind === "high" ? "高" : "低";

      const time = document.createElement("span");
      time.textContent = formatRangeTime(pivot.time);

      const price = document.createElement("span");
      price.className = "demo-pivot-price";
      price.textContent = `${formatPrice(pivot.value, precision)}${pivot.confirmed ? "" : "?"}`;

      item.append(kind, time, price);
      return item;
    }),
  );
}

function demoOverlays(data: DemoAlphaZigzagResponse): OverlayLineSpec[] {
  return [
    {
      id: "demo:alpha",
      points: data.alpha.map((point) => ({
        time: point.time,
        value: point.value,
      })),
      name: "AlphaTrend",
      color: "#a78bfa",
      lineWidth: 1,
      readout: false,
      visible: true,
    },
    {
      id: "demo:zigzag",
      points: data.pivots.map((pivot) => ({
        time: pivot.time,
        value: pivot.value,
      })),
      name: "Zigzag",
      color: "#f0b90b",
      lineWidth: 2,
      readout: false,
      visible: true,
    },
  ];
}

/** `?from=&to=` 只影响首屏视野，便于截图固定同一帧。 */
function applyWindow(data: DemoAlphaZigzagResponse): void {
  const barsWindow = parseDemoWindow(window.location.search, data.bars.length);
  if (barsWindow === null) {
    return;
  }
  const first = data.bars[barsWindow.fromBar];
  const last = data.bars[barsWindow.toBar];
  if (first === undefined || last === undefined) {
    return;
  }
  view.setVisibleTimeWindow({
    fromTime: first.time,
    toTime: last.time + intervalSeconds(data.interval),
  });
}

function render(data: DemoAlphaZigzagResponse): void {
  const precision = inferPricePrecision(data.bars) ?? 2;
  renderHeader(data);
  view.render(data);
  // render 会重建图层，叠加层与形态标注必须在数据落图之后再挂。
  view.syncOverlays("demo:", demoOverlays(data));
  view.syncMarkerContributions("demo:", [
    {
      id: "demo:pivots",
      markers: demoPivotMarkers(data.pivots, precision),
      yieldToPatterns: false,
    },
  ]);
  view.showPatterns(data.patterns);
  renderPatterns(data);
  renderPivots(data.pivots, precision);
  noteEl.textContent = `${data.demo_note}。${data.warning ?? ""}`.trim();
  applyWindow(data);
}

async function boot(): Promise<void> {
  showStatus("加载示例帧…");
  try {
    const data = await fetchDemoAlphaZigzag();
    showStatus("");
    render(data);
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    showStatus(`示例数据加载失败：${message}`, "error");
  }
}

void boot();
