/** 分享卡片：尺寸、布局、文案与文件名的纯逻辑，不依赖 DOM。 */

export type ShareCardSize = "16:9" | "4:5";
export type ShareCardScope = "active" | "all";

export interface ShareCardPreset {
  readonly id: ShareCardSize;
  readonly label: string;
  readonly width: number;
  readonly height: number;
}

export const SHARE_CARD_PRESETS: Record<ShareCardSize, ShareCardPreset> = {
  "16:9": { id: "16:9", label: "16:9 横版", width: 1200, height: 675 },
  "4:5": { id: "4:5", label: "4:5 竖版", width: 1080, height: 1350 },
};

export interface ShareCardMeta {
  readonly symbol: string;
  readonly market: string;
  readonly interval: string;
  readonly title: string;
  readonly note: string;
  readonly timestampSeconds: number;
}

export interface ShareCardGrid {
  readonly columns: number;
  readonly rows: number;
}

export interface ShareCardRect {
  readonly x: number;
  readonly y: number;
  readonly width: number;
  readonly height: number;
}

export interface ShareCardLayout {
  readonly header: ShareCardRect;
  readonly charts: readonly ShareCardRect[];
  readonly footer: ShareCardRect;
  readonly grid: ShareCardGrid;
}

const PADDING = 40;
const HEADER_HEIGHT = 104;
const FOOTER_HEIGHT = 190;
const GAP = 14;
const DISCLAIMER = "不构成投资建议，交易有风险。";
const QUOTE_ASSETS = ["USDT", "USDC", "FDUSD", "BUSD", "TUSD", "BTC", "ETH", "BNB"];

/** 从交易对中取基础资产，用于 `$BTC` 标签。 */
export function baseAssetOf(symbol: string): string {
  const upper = symbol.trim().toUpperCase();
  for (const quote of QUOTE_ASSETS) {
    if (upper.endsWith(quote) && upper.length > quote.length) {
      return upper.slice(0, -quote.length);
    }
  }
  return upper;
}

export function shareCardPreset(size: ShareCardSize): ShareCardPreset {
  return SHARE_CARD_PRESETS[size];
}

export function shareCardGrid(chartCount: number, size: ShareCardSize): ShareCardGrid {
  const count = Math.max(1, Math.floor(chartCount));
  if (count === 1) {
    return { columns: 1, rows: 1 };
  }
  if (count === 2) {
    return size === "4:5" ? { columns: 1, rows: 2 } : { columns: 2, rows: 1 };
  }
  return { columns: 2, rows: 2 };
}

export function computeShareCardLayout(
  size: ShareCardSize,
  chartCount: number,
): ShareCardLayout {
  const preset = shareCardPreset(size);
  const grid = shareCardGrid(chartCount, size);
  const header: ShareCardRect = {
    x: PADDING,
    y: PADDING,
    width: preset.width - PADDING * 2,
    height: HEADER_HEIGHT,
  };
  const footer: ShareCardRect = {
    x: PADDING,
    y: preset.height - PADDING - FOOTER_HEIGHT,
    width: preset.width - PADDING * 2,
    height: FOOTER_HEIGHT,
  };
  const area = {
    x: PADDING,
    y: header.y + header.height + GAP,
    width: preset.width - PADDING * 2,
    height:
      footer.y -
      (header.y + header.height + GAP) -
      GAP,
  };
  const cellWidth = (area.width - GAP * (grid.columns - 1)) / grid.columns;
  const cellHeight = (area.height - GAP * (grid.rows - 1)) / grid.rows;
  const charts: ShareCardRect[] = [];
  const count = Math.max(1, Math.floor(chartCount));
  for (let index = 0; index < count; index += 1) {
    const column = index % grid.columns;
    const row = Math.floor(index / grid.columns);
    charts.push({
      x: area.x + column * (cellWidth + GAP),
      y: area.y + row * (cellHeight + GAP),
      width: cellWidth,
      height: cellHeight,
    });
  }
  return { header, charts, footer, grid };
}

export function formatUtcStamp(timestampSeconds: number): string {
  const date = new Date(timestampSeconds * 1000);
  const year = date.getUTCFullYear();
  const month = String(date.getUTCMonth() + 1).padStart(2, "0");
  const day = String(date.getUTCDate()).padStart(2, "0");
  const hour = String(date.getUTCHours()).padStart(2, "0");
  const minute = String(date.getUTCMinutes()).padStart(2, "0");
  return `${year}-${month}-${day} ${hour}:${minute} UTC`;
}

export function defaultShareCardTitle(meta: {
  readonly symbol: string;
  readonly interval: string;
}): string {
  return `$${baseAssetOf(meta.symbol)} · ${meta.interval} 结构速览`;
}

export function defaultShareCardNote(): string {
  return `结构、关键位与失效条件见图中标注。\n${DISCLAIMER}`;
}

export function shareCardText(meta: ShareCardMeta): string {
  const note = meta.note.includes("不构成投资建议")
    ? meta.note.trim()
    : `${meta.note.trim()}\n${DISCLAIMER}`;
  return [
    meta.title.trim(),
    `${meta.symbol} · ${meta.market} · ${meta.interval}`,
    formatUtcStamp(meta.timestampSeconds),
    "",
    note,
    "",
    "数据来源：Binance",
  ].join("\n");
}

function safeFilenamePart(value: string): string {
  const normalized = value
    .trim()
    .replace(/[^a-zA-Z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return normalized.length > 0 ? normalized : "card";
}

export function shareCardFilename(meta: ShareCardMeta, size: ShareCardSize): string {
  const stamp = new Date(meta.timestampSeconds * 1000)
    .toISOString()
    .slice(0, 16)
    .replace(/[-:]/g, "");
  const sizePart = size.replace(":", "x");
  return `${safeFilenamePart(meta.symbol)}-${safeFilenamePart(meta.interval)}-share-${stamp}Z-${sizePart}.png`;
}

/** 按像素宽度换行，保留显式换行；measure 由调用方提供（Canvas measureText 或测试桩）。 */
export function wrapTextByWidth(
  text: string,
  maxWidth: number,
  measure: (value: string) => number,
): string[] {
  const lines: string[] = [];
  for (const paragraph of text.split("\n")) {
    if (paragraph.length === 0) {
      lines.push("");
      continue;
    }
    let current = "";
    for (const char of Array.from(paragraph)) {
      const candidate = current + char;
      if (current.length > 0 && measure(candidate) > maxWidth) {
        lines.push(current);
        current = char;
      } else {
        current = candidate;
      }
    }
    lines.push(current);
  }
  return lines.length > 0 ? lines : [""];
}

export const SHARE_CARD_DISCLAIMER = DISCLAIMER;
