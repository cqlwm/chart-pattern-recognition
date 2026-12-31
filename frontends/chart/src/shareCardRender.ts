/** 分享卡片画布合成：把图表截图、标题、文案与免责声明画到同一张 PNG。 */

import {
  SHARE_CARD_DISCLAIMER,
  computeShareCardLayout,
  formatUtcStamp,
  wrapTextByWidth,
  type ShareCardLayout,
  type ShareCardMeta,
  type ShareCardPreset,
  type ShareCardRect,
} from "./shareCard.ts";

export interface ShareCardRenderChart {
  readonly label: string;
  readonly canvas: HTMLCanvasElement;
}

const SCALE = 2;
const BG = "#07090d";
const PANEL = "#0a0e14";
const TEXT = "#e3e9f0";
const MUTED = "#8b97a6";
const ACCENT = "#f0b90b";
const BORDER = "rgba(255, 255, 255, 0.10)";
const FONT =
  "'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif";

export function drawShareCard(
  target: HTMLCanvasElement,
  preset: ShareCardPreset,
  meta: ShareCardMeta,
  charts: readonly ShareCardRenderChart[],
): void {
  target.width = preset.width * SCALE;
  target.height = preset.height * SCALE;
  const ctx = target.getContext("2d");
  if (ctx === null) {
    throw new Error("无法创建分享卡片画布");
  }

  ctx.save();
  ctx.scale(SCALE, SCALE);
  ctx.fillStyle = BG;
  ctx.fillRect(0, 0, preset.width, preset.height);
  ctx.fillStyle = ACCENT;
  ctx.fillRect(0, 0, preset.width, 4);

  const safeCharts = charts.filter(
    (chart) => chart.canvas.width > 0 && chart.canvas.height > 0,
  );
  const layout = computeShareCardLayout(
    preset.id,
    Math.min(Math.max(safeCharts.length, 1), 4),
  );
  drawHeader(ctx, meta, layout.header);
  drawCharts(ctx, safeCharts, layout);
  drawFooter(ctx, meta, layout.footer);
  ctx.restore();
}

export function downloadCanvas(canvas: HTMLCanvasElement, filename: string): void {
  // 同步取 data URL，保证仍在用户点击手势内触发下载；异步 toBlob 会被浏览器拦截。
  const url = canvas.toDataURL("image/png");
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
}

function drawHeader(ctx: CanvasRenderingContext2D, meta: ShareCardMeta, rect: ShareCardRect): void {
  ctx.fillStyle = ACCENT;
  ctx.fillRect(rect.x, rect.y + 4, 4, 30);

  const titleX = rect.x + 18;
  const titleWidth = rect.width - 200;
  ctx.fillStyle = TEXT;
  ctx.font = `600 26px ${FONT}`;
  ctx.textBaseline = "top";
  const titleLines = wrapTextByWidth(meta.title, titleWidth, (value) =>
    ctx.measureText(value).width,
  ).slice(0, 2);
  titleLines.forEach((line, index) => {
    ctx.fillText(line, titleX, rect.y + index * 32);
  });

  ctx.fillStyle = MUTED;
  ctx.font = `400 13px ${FONT}`;
  const metaLine = `${meta.symbol} · ${meta.market} · ${meta.interval} · ${formatUtcStamp(meta.timestampSeconds)}`;
  ctx.fillText(metaLine, titleX, rect.y + rect.height - 20);

  ctx.textAlign = "right";
  ctx.fillStyle = "rgba(139, 151, 166, 0.82)";
  ctx.font = `500 11px ${FONT}`;
  ctx.fillText("chart-pattern-recognition", rect.x + rect.width, rect.y + 8);
  ctx.textAlign = "left";
}

function drawCharts(
  ctx: CanvasRenderingContext2D,
  charts: readonly ShareCardRenderChart[],
  layout: ShareCardLayout,
): void {
  const count = Math.max(charts.length, 1);
  for (let index = 0; index < count; index += 1) {
    const rect = layout.charts[index];
    if (rect === undefined) {
      continue;
    }
    const chart = charts[index];
    roundedRect(ctx, rect.x, rect.y, rect.width, rect.height, 10);
    ctx.fillStyle = PANEL;
    ctx.fill();
    ctx.strokeStyle = BORDER;
    ctx.lineWidth = 1;
    ctx.stroke();

    if (chart === undefined) {
      continue;
    }

    ctx.save();
    roundedRect(ctx, rect.x, rect.y, rect.width, rect.height, 10);
    ctx.clip();
    drawImageContain(ctx, chart.canvas, rect);
    ctx.restore();

    drawPill(ctx, chart.label, rect.x + 10, rect.y + 10);
  }

  if (charts.length === 0) {
    const rect = layout.charts[0];
    if (rect !== undefined) {
      ctx.fillStyle = MUTED;
      ctx.font = `400 14px ${FONT}`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("图表尚未加载", rect.x + rect.width / 2, rect.y + rect.height / 2);
      ctx.textAlign = "left";
      ctx.textBaseline = "top";
    }
  }
}

function drawFooter(ctx: CanvasRenderingContext2D, meta: ShareCardMeta, rect: ShareCardRect): void {
  ctx.strokeStyle = BORDER;
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(rect.x, rect.y);
  ctx.lineTo(rect.x + rect.width, rect.y);
  ctx.stroke();

  const note = meta.note.replace(SHARE_CARD_DISCLAIMER, "").trim();
  const noteTop = rect.y + 14;
  const noteLineHeight = 18;
  const bottomReserve = 40;
  if (note.length > 0) {
    ctx.fillStyle = TEXT;
    ctx.font = `400 13px ${FONT}`;
    ctx.textBaseline = "top";
    const lines = wrapTextByWidth(note, rect.width, (value) =>
      ctx.measureText(value).width,
    );
    const maxLines = Math.max(1, Math.floor((rect.height - bottomReserve) / noteLineHeight));
    const visible = lines.slice(0, maxLines);
    if (lines.length > maxLines) {
      visible[visible.length - 1] = `${visible[visible.length - 1]}…`;
    }
    visible.forEach((line, index) => {
      ctx.fillText(line, rect.x, noteTop + index * noteLineHeight);
    });
  }

  ctx.fillStyle = MUTED;
  ctx.font = `400 11px ${FONT}`;
  ctx.fillText(
    "数据来源：Binance · 图表由 chart-pattern-recognition 生成",
    rect.x,
    rect.y + rect.height - 30,
  );
  ctx.fillStyle = "rgba(139, 151, 166, 0.9)";
  ctx.fillText(SHARE_CARD_DISCLAIMER, rect.x, rect.y + rect.height - 14);
  ctx.textBaseline = "alphabetic";
}

function drawPill(
  ctx: CanvasRenderingContext2D,
  label: string,
  x: number,
  y: number,
): void {
  if (label.length === 0) {
    return;
  }
  ctx.font = `600 12px ${FONT}`;
  const textWidth = ctx.measureText(label).width;
  const width = textWidth + 16;
  const height = 22;
  roundedRect(ctx, x, y, width, height, 6);
  ctx.fillStyle = "rgba(7, 9, 13, 0.72)";
  ctx.fill();
  ctx.fillStyle = TEXT;
  ctx.textBaseline = "middle";
  ctx.fillText(label, x + 8, y + height / 2);
  ctx.textBaseline = "top";
}

function drawImageContain(
  ctx: CanvasRenderingContext2D,
  image: HTMLCanvasElement,
  rect: ShareCardRect,
): void {
  const scale = Math.min(rect.width / image.width, rect.height / image.height);
  const width = image.width * scale;
  const height = image.height * scale;
  const x = rect.x + (rect.width - width) / 2;
  const y = rect.y + (rect.height - height) / 2;
  ctx.drawImage(image, x, y, width, height);
}

function roundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
): void {
  const r = Math.min(radius, width / 2, height / 2);
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + width, y, x + width, y + height, r);
  ctx.arcTo(x + width, y + height, x, y + height, r);
  ctx.arcTo(x, y + height, x, y, r);
  ctx.arcTo(x, y, x + width, y, r);
  ctx.closePath();
}
